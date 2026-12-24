from __future__ import annotations

import csv
from difflib import SequenceMatcher
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import APP_VERSION, db
from app.business_browser import BusinessBrowserManager
from app.scanner import ScannerManager
from app.tagger import (
    parse_artist_title_from_filename,
    read_audio_tags,
    read_full_audio_tags,
    write_full_audio_tags,
)
from app.url_parser import AUDIO_EXTENSIONS, build_track_filename
from app.watcher import (
    DownloadWatcherManager,
    _unique_destination,
    archive_or_delete_track,
    archive_or_delete_track_file,
    cleanup_and_flatten_music_dir,
    delete_playlist_with_folder,
    download_direct_audio_track,
    ensure_playlist_folder,
    move_single_track_file_to_playlist,
    move_track_to_playlist,
    permanently_delete_track,
    permanently_delete_track_file,
    rename_playlist_with_folder,
    restore_deleted_track,
    restore_deleted_track_file,
)

STATIC_DIR = db.RESOURCE_DIR / "app" / "static"
AUTOFILL_EXT_DIR = db.BASE_DIR / "chrome_extension_autofill"
BUNDLED_EXT_DIR = db.RESOURCE_DIR / "chrome_extension_autofill"

scanner = ScannerManager()
watcher = DownloadWatcherManager()
business_browser = BusinessBrowserManager(on_download_saved=watcher.handle_candidate)
watcher.set_redirect_handler(business_browser.open_link)


def _ensure_extension_folder() -> None:
    """When running as a packaged .exe, ensure chrome_extension_autofill/ exists next to the .exe."""
    if BUNDLED_EXT_DIR.exists() and BUNDLED_EXT_DIR.resolve() != AUTOFILL_EXT_DIR.resolve():
        if not AUTOFILL_EXT_DIR.exists():
            try:
                shutil.copytree(BUNDLED_EXT_DIR, AUTOFILL_EXT_DIR)
            except OSError:
                pass


def _sync_autofill_extension_config() -> None:
    _ensure_extension_folder()
    if not AUTOFILL_EXT_DIR.exists():
        return
    settings = db.get_settings()
    cfg = {
        "name": (settings.get("autofill_name") or "").strip(),
        "email": (settings.get("autofill_email") or "").strip(),
        "comment": (settings.get("autofill_comment") or "").strip(),
        "enabled": settings.get("autofill_enabled", "true").lower() == "true",
        "auto_close_popup_tabs": settings.get("auto_close_popup_tabs", "true").lower() == "true",
        "auto_close_popup_seconds": max(2, int(settings.get("auto_close_popup_seconds", "10") or "10")),
        "auto_close_download_tab": settings.get("auto_close_download_tab", "true").lower() == "true",
        "minimize_browser_on_download": settings.get("minimize_browser_on_download", "true").lower() == "true",
        "mute_business_browser": settings.get("mute_business_browser", "true").lower() == "true",
        "highlight_buttons": settings.get("highlight_buttons", "true").lower() == "true",
        "focus_auth_tab": settings.get("focus_auth_tab", "true").lower() == "true",
        "block_duplicate_downloads": settings.get("block_duplicate_downloads", "true").lower() == "true",
    }
    config_js = f"window.__SC_AUTOFILL_CONFIG__ = {json.dumps(cfg, indent=2)};\n"
    try:
        (AUTOFILL_EXT_DIR / "config.js").write_text(config_js, encoding="utf-8")
    except OSError:
        pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    _sync_autofill_extension_config()
    watcher.start_or_reload()
    try:
        yield
    finally:
        watcher.stop()
        scanner.close_browser()
        business_browser.close_browser()


app = FastAPI(title="SoundCloud Likes & Download Manager", lifespan=lifespan)


@app.middleware("http")
async def _no_cache_static_middleware(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------- Pydantic Models ----------


class TrackUpdateRequest(BaseModel):
    status: str | None = None
    notes: str | None = None
    playlist_id: int | None = None
    download_url: str | None = None


class PlaylistRequest(BaseModel):
    name: str


class TrackFileUpdateRequest(BaseModel):
    playlist_id: int | None = None


class BulkPlaylistMoveRequest(BaseModel):
    track_ids: list[int] = []
    file_ids: list[int] = []
    playlist_id: int | None = None


class TagUpdateRequest(BaseModel):
    title: str = ""
    artist: str = ""
    album: str = ""
    genre: str = ""
    bpm: str = ""
    key: str = ""
    year: str = ""
    comment: str = ""
    rename_file: bool = False


class RecoverTrackFilesRequest(BaseModel):
    file_paths: list[str]
    remove_missing: bool = True
    mark_downloaded: bool = True
    move_external_to_music: bool = True


class ScanLikesRequest(BaseModel):
    max_likes: int = 50
    open_track_pages: bool = True
    rescan_existing: bool = False


class ScanDetailsRequest(BaseModel):
    batch_size: int = 25
    rescan_existing: bool = False
    only_no_link: bool = False


class ActiveTrackRequest(BaseModel):
    track_id: int | None = None


class BusinessOpenRequest(BaseModel):
    track_id: int
    url: str | None = None


class DownloadCompletedReport(BaseModel):
    filename: str
    tab_url: str | None = None
    initial_url: str | None = None
    download_url: str | None = None


class TabClosedReport(BaseModel):
    tab_url: str | None = None
    initial_url: str | None = None


class ActiveDownloadsReport(BaseModel):
    downloads: list[dict[str, Any]] = []


class LinkFileRequest(BaseModel):
    file_path: str
    track_id: int


class SettingsUpdateRequest(BaseModel):
    downloads_dir: str | None = None
    music_dir: str | None = None
    archive_deleted_files: bool | None = None
    archive_dir: str | None = None
    auto_organize: bool | None = None
    auto_extract_zips: bool | None = None
    flatten_music_dir: bool | None = None
    preferred_audio_format: str | None = None
    auto_tag_audio: bool | None = None
    sort_by_domain_folder: bool | None = None
    watcher_enabled: bool | None = None
    page_batch_size: int | None = None
    scan_delay_ms: int | None = None
    scan_open_track_pages: bool | None = None
    autofill_name: str | None = None
    autofill_email: str | None = None
    autofill_comment: str | None = None
    autofill_enabled: bool | None = None
    auto_close_popup_tabs: bool | None = None
    auto_close_popup_seconds: int | None = None
    auto_close_download_tab: bool | None = None
    minimize_browser_on_download: bool | None = None
    mute_business_browser: bool | None = None
    highlight_buttons: bool | None = None
    focus_auth_tab: bool | None = None
    block_duplicate_downloads: bool | None = None
    github_repo: str | None = None
    check_updates_on_start: bool | None = None


# ---------- Routes ----------


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/api/stats")
def api_stats() -> dict[str, Any]:
    return {
        "version": APP_VERSION,
        "stats": db.get_stats(),
        "domains": db.get_domain_summary(),
        "playlists": db.list_playlists(),
    }


# ---------- GitHub Release Update Checker ----------

_UPDATE_CACHE: dict[str, Any] = {"ts": 0.0, "repo": "", "result": None}
_UPDATE_CACHE_TTL_SECONDS = 900.0  # 15 minutes


def _normalize_github_repo(raw: str | None) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    val = re.sub(r"^https?://(www\.)?github\.com/", "", val, flags=re.I)
    val = val.strip("/")
    parts = [p for p in val.split("/") if p]
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1].removesuffix('.git')}"
    return ""


def _parse_semver(tag: str | None) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(tag or ""))
    if not nums:
        return (0,)
    parts = [int(n) for n in nums[:4]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


@app.get("/api/updates/check")
def api_check_updates(force: bool = Query(default=False)) -> dict[str, Any]:
    settings = db.get_settings()
    repo = _normalize_github_repo(settings.get("github_repo") or db.DEFAULT_SETTINGS["github_repo"])
    if not repo:
        return {
            "ok": False,
            "current_version": APP_VERSION,
            "update_available": False,
            "error": "Geen geldige GitHub-repository ingesteld.",
        }

    now = time.time()
    if (
        not force
        and _UPDATE_CACHE.get("result") is not None
        and _UPDATE_CACHE.get("repo") == repo
        and (now - float(_UPDATE_CACHE.get("ts") or 0.0)) < _UPDATE_CACHE_TTL_SECONDS
    ):
        return dict(_UPDATE_CACHE["result"])

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    fallback_url = f"https://github.com/{repo}/releases"
    try:
        resp = httpx.get(
            api_url,
            timeout=6.0,
            follow_redirects=True,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"SCMusicManager/{APP_VERSION}",
            },
        )
        if resp.status_code == 404:
            result = {
                "ok": True,
                "current_version": APP_VERSION,
                "latest_version": APP_VERSION,
                "update_available": False,
                "release_name": "",
                "release_url": fallback_url,
                "published_at": "",
                "notes": "",
                "repo": repo,
                "message": "Nog geen gepubliceerde release gevonden op GitHub.",
            }
        elif resp.status_code != 200:
            return {
                "ok": False,
                "current_version": APP_VERSION,
                "update_available": False,
                "repo": repo,
                "release_url": fallback_url,
                "error": f"GitHub antwoordde met status {resp.status_code}.",
            }
        else:
            data = resp.json()
            raw_tag = str(data.get("tag_name") or "").strip()
            latest_clean = raw_tag.lstrip("vV. ") or APP_VERSION
            is_newer = _parse_semver(latest_clean) > _parse_semver(APP_VERSION)
            result = {
                "ok": True,
                "current_version": APP_VERSION,
                "latest_version": latest_clean,
                "tag_name": raw_tag,
                "update_available": is_newer,
                "release_name": str(data.get("name") or raw_tag or f"v{latest_clean}"),
                "release_url": str(data.get("html_url") or fallback_url),
                "published_at": str(data.get("published_at") or ""),
                "notes": str(data.get("body") or "")[:600],
                "repo": repo,
            }
    except Exception as exc:
        return {
            "ok": False,
            "current_version": APP_VERSION,
            "update_available": False,
            "repo": repo,
            "release_url": fallback_url,
            "error": f"Kon niet verbinden met GitHub: {exc}",
        }

    _UPDATE_CACHE["ts"] = now
    _UPDATE_CACHE["repo"] = repo
    _UPDATE_CACHE["result"] = result
    return dict(result)


@app.get("/api/playlists")
def api_list_playlists() -> dict[str, Any]:
    return {"playlists": db.list_playlists()}


@app.post("/api/playlists")
def api_create_playlist(body: PlaylistRequest) -> dict[str, Any]:
    try:
        pl = db.create_playlist(body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    folder = ensure_playlist_folder(pl["folder_name"])
    return {"playlist": pl, "folder": str(folder)}


@app.patch("/api/playlists/{playlist_id}")
def api_rename_playlist(playlist_id: int, body: PlaylistRequest) -> dict[str, Any]:
    try:
        pl = rename_playlist_with_folder(playlist_id, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not pl:
        raise HTTPException(status_code=404, detail="Playlist niet gevonden.")
    return {"playlist": pl}


@app.delete("/api/playlists/{playlist_id}")
def api_delete_playlist(playlist_id: int) -> dict[str, Any]:
    ok = delete_playlist_with_folder(playlist_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Playlist niet gevonden.")
    return {"ok": True}


@app.get("/api/tracks")
def api_list_tracks(
    domain: str | None = Query(default=None),
    playlist_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    link_type: str | None = Query(default=None),
    search: str | None = Query(default=None),
    only_with_link: bool = Query(default=False),
    sort_by: str = Query(default="like_index"),
) -> dict[str, Any]:
    tracks = db.list_tracks(
        domain=domain,
        playlist_id=playlist_id,
        status=status,
        link_type=link_type,
        search=search,
        only_with_link=only_with_link,
        sort_by=sort_by,
    )
    return {"tracks": tracks, "count": len(tracks)}


@app.patch("/api/tracks/{track_id}")
def api_update_track(track_id: int, body: TrackUpdateRequest) -> dict[str, Any]:
    moved_files = 0
    updated: dict[str, Any] | None = None

    try:
        if "playlist_id" in body.model_fields_set:
            updated, moved_files = move_track_to_playlist(track_id, body.playlist_id)
            if updated is None:
                raise HTTPException(status_code=404, detail="Track niet gevonden.")
        has_dl_url = "download_url" in body.model_fields_set
        if body.status is not None or body.notes is not None or has_dl_url:
            updated = db.update_track(
                track_id,
                status=body.status,
                notes=body.notes,
                download_url=body.download_url,
                update_download_url=has_dl_url,
            )
        elif updated is None:
            updated = db.get_track(track_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not updated:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")
    return {"track": updated, "moved_files": moved_files}


@app.post("/api/tracks/playlist/bulk")
def api_bulk_move_to_playlist(body: BulkPlaylistMoveRequest) -> dict[str, Any]:
    track_ids = [int(tid) for tid in dict.fromkeys(body.track_ids) if int(tid) > 0]
    file_ids = [int(fid) for fid in dict.fromkeys(body.file_ids) if int(fid) > 0]
    if not track_ids and not file_ids:
        raise HTTPException(status_code=400, detail="Geen tracks of bestanden geselecteerd.")

    pl_name = "Import"
    if body.playlist_id is not None:
        pl = db.get_playlist(int(body.playlist_id))
        if not pl:
            raise HTTPException(status_code=404, detail="Playlist niet gevonden.")
        pl_name = pl["name"]

    moved_tracks = 0
    moved_subfiles = 0
    total_moved_files = 0
    track_id_set = set(track_ids)

    try:
        for tid in track_ids:
            updated, moved = move_track_to_playlist(tid, body.playlist_id)
            if updated is not None:
                moved_tracks += 1
                total_moved_files += moved

        for fid in file_ids:
            sub = db.get_track_file(fid)
            if not sub or sub.get("track_id") in track_id_set:
                continue
            updated_f, moved = move_single_track_file_to_playlist(fid, body.playlist_id)
            if updated_f is not None:
                moved_subfiles += 1
                if moved:
                    total_moved_files += 1
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "ok": True,
        "playlist_id": body.playlist_id,
        "playlist_name": pl_name,
        "moved_tracks": moved_tracks,
        "moved_subfiles": moved_subfiles,
        "moved_files": total_moved_files,
    }


AUDIO_MEDIA_TYPES: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".alac": "audio/mp4",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
}


def _serve_audio_file(path: Path) -> FileResponse:
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Audiobestand niet gevonden op schijf.")
    media_type = AUDIO_MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media_type, filename=path.name)


@app.get("/api/audio/file/{file_id}")
def api_stream_track_file(file_id: int) -> FileResponse:
    tf = db.get_track_file(file_id)
    if not tf:
        raise HTTPException(status_code=404, detail="Bestand niet gevonden.")
    return _serve_audio_file(Path(tf["file_path"]))


@app.get("/api/audio/track/{track_id}")
def api_stream_track(track_id: int) -> FileResponse:
    track = db.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")
    subfiles = db.list_track_files(track_id)
    for sf in subfiles:
        if sf.get("is_deleted"):
            continue
        p = Path(sf["file_path"])
        if p.is_file():
            return _serve_audio_file(p)
    for p in db.get_track_local_files(track):
        if p.is_file():
            return _serve_audio_file(p)
    raise HTTPException(status_code=404, detail="Geen lokaal audiobestand beschikbaar voor deze track.")


@app.post("/api/tracks/{track_id}/delete")
def api_archive_or_delete_track(track_id: int) -> dict[str, Any]:
    try:
        res = archive_or_delete_track(track_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, **res}


@app.post("/api/tracks/{track_id}/restore")
def api_restore_track(track_id: int) -> dict[str, Any]:
    try:
        res = restore_deleted_track(track_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, **res}


@app.delete("/api/tracks/{track_id}/permanent")
def api_permanently_delete_track(track_id: int) -> dict[str, Any]:
    try:
        res = permanently_delete_track(track_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, **res}


@app.post("/api/track-files/{file_id}/delete")
def api_archive_or_delete_track_file(file_id: int) -> dict[str, Any]:
    try:
        res = archive_or_delete_track_file(file_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, **res}


@app.post("/api/track-files/{file_id}/restore")
def api_restore_track_file(file_id: int) -> dict[str, Any]:
    try:
        res = restore_deleted_track_file(file_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, **res}


@app.delete("/api/track-files/{file_id}/permanent")
def api_permanently_delete_track_file(file_id: int) -> dict[str, Any]:
    try:
        res = permanently_delete_track_file(file_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, **res}


@app.patch("/api/track-files/{file_id}")
def api_update_track_file(file_id: int, body: TrackFileUpdateRequest) -> dict[str, Any]:
    try:
        updated, moved = move_single_track_file_to_playlist(file_id, body.playlist_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Bestand niet gevonden.")
    return {"file": updated, "moved": moved}


# ---------- ID3 / Audio Tag Editor Routes ----------


def _empty_tags_dict() -> dict[str, str]:
    return {
        "title": "",
        "artist": "",
        "album": "",
        "genre": "",
        "bpm": "",
        "key": "",
        "year": "",
        "comment": "",
    }


def _rename_audio_file_if_requested(
    current_path: Path, artist: str, title: str
) -> tuple[Path, bool, str | None]:
    if not current_path.is_file() or not (artist.strip() or title.strip()):
        return current_path, False, None
    desired_name = build_track_filename(artist, title, current_path.suffix)
    if desired_name == current_path.name:
        return current_path, False, None
    if desired_name.lower() == current_path.name.lower():
        dest = current_path.parent / desired_name
    else:
        dest = _unique_destination(current_path.parent, desired_name)
    try:
        current_path.rename(dest)
        return dest, True, None
    except OSError as exc:
        return (
            current_path,
            False,
            f"Tags zijn opgeslagen, maar hernoemen mislukte (bestand mogelijk in gebruik): {exc}",
        )


def _sync_track_paths_from_subfiles(track_id: int) -> None:
    subfiles = db.list_track_files(track_id)
    active_paths = [sf["file_path"] for sf in subfiles if not sf.get("is_deleted")]
    if active_paths:
        db.update_track(
            track_id,
            local_file_path=active_paths[0],
            local_files=active_paths,
        )


@app.get("/api/tags/file/{file_id}")
def api_get_file_tags(file_id: int) -> dict[str, Any]:
    tf = db.get_track_file(file_id)
    if not tf:
        raise HTTPException(status_code=404, detail="Bestand niet gevonden.")
    path = Path(tf["file_path"])
    has_file = path.is_file()
    tags = read_full_audio_tags(path) if has_file else _empty_tags_dict()
    if not tags["artist"] and tf.get("artist"):
        tags["artist"] = tf["artist"]
    if not tags["title"] and tf.get("title"):
        tags["title"] = tf["title"]
    parsed_artist, parsed_title = parse_artist_title_from_filename(tf.get("filename") or path.name)
    return {
        "target_type": "file",
        "target_id": file_id,
        "track_id": tf["track_id"],
        "has_file": has_file,
        "is_multi_file": False,
        "file_count": 1,
        "filename": tf.get("filename") or path.name,
        "file_path": tf["file_path"],
        "ext": (tf.get("ext") or path.suffix.lstrip(".")).lower(),
        "tags": tags,
        "parsed_from_filename": {"artist": parsed_artist, "title": parsed_title},
    }


@app.put("/api/tags/file/{file_id}")
def api_save_file_tags(file_id: int, body: TagUpdateRequest) -> dict[str, Any]:
    tf = db.get_track_file(file_id)
    if not tf:
        raise HTTPException(status_code=404, detail="Bestand niet gevonden.")
    path = Path(tf["file_path"])
    payload = body.model_dump(exclude={"rename_file"})
    written_to_file = False
    warning: str | None = None

    if path.is_file():
        try:
            tags_saved = write_full_audio_tags(path, payload)
            written_to_file = True
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Kon tags niet schrijven (bestand mogelijk in gebruik): {exc}",
            ) from exc
    else:
        tags_saved = {k: str(payload.get(k) or "").strip() for k in _empty_tags_dict()}

    new_path = path
    renamed = False
    if body.rename_file and path.is_file():
        new_path, renamed, warning = _rename_audio_file_if_requested(
            path, tags_saved["artist"], tags_saved["title"]
        )

    db.update_track_file(
        file_id,
        file_path=str(new_path),
        filename=new_path.name,
        artist=tags_saved["artist"],
        title=tags_saved["title"],
    )
    if renamed:
        _sync_track_paths_from_subfiles(tf["track_id"])

    # Keep parent track artist/title synced if this is the only active file
    active_subs = [sf for sf in db.list_track_files(tf["track_id"]) if not sf.get("is_deleted")]
    if len(active_subs) == 1 and active_subs[0]["id"] == file_id:
        db.update_track(
            tf["track_id"],
            artist=tags_saved["artist"],
            title=tags_saved["title"],
        )

    return {
        "ok": True,
        "written_to_file": written_to_file,
        "renamed": renamed,
        "warning": warning,
        "filename": new_path.name,
        "file_path": str(new_path),
        "tags": tags_saved,
    }


def _resolve_single_track_file(track: dict[str, Any]) -> tuple[dict[str, Any] | None, Path | None, int]:
    """Return (subfile_row_or_none, single_file_path_or_none, active_file_count)."""
    active_subs = [sf for sf in db.list_track_files(track["id"]) if not sf.get("is_deleted")]
    if len(active_subs) > 1:
        return None, None, len(active_subs)
    if len(active_subs) == 1:
        sf = active_subs[0]
        p = Path(sf["file_path"])
        return sf, (p if p.is_file() else None), 1
    local_files = db.get_track_local_files(track)
    if len(local_files) == 1:
        return None, local_files[0], 1
    if len(local_files) > 1:
        return None, None, len(local_files)
    return None, None, 0


@app.get("/api/tags/track/{track_id}")
def api_get_track_tags(track_id: int) -> dict[str, Any]:
    track = db.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")

    sf, single_path, file_count = _resolve_single_track_file(track)
    has_file = single_path is not None and single_path.is_file()
    is_multi = file_count > 1

    tags = read_full_audio_tags(single_path) if has_file else _empty_tags_dict()
    if not tags["artist"] and track.get("artist"):
        tags["artist"] = track["artist"]
    if not tags["title"] and track.get("title"):
        tags["title"] = track["title"]

    parse_source = (
        (sf.get("filename") if sf else None)
        or (single_path.name if single_path else None)
        or (track.get("title") or "")
    )
    parsed_artist, parsed_title = parse_artist_title_from_filename(
        parse_source, fallback_artist=track.get("artist") or None
    )

    return {
        "target_type": "track",
        "target_id": track_id,
        "track_id": track_id,
        "has_file": has_file,
        "is_multi_file": is_multi,
        "file_count": file_count,
        "filename": single_path.name if single_path else "",
        "file_path": str(single_path) if single_path else "",
        "ext": single_path.suffix.lstrip(".").lower() if single_path else "",
        "tags": tags,
        "parsed_from_filename": {"artist": parsed_artist, "title": parsed_title},
    }


@app.put("/api/tags/track/{track_id}")
def api_save_track_tags(track_id: int, body: TagUpdateRequest) -> dict[str, Any]:
    track = db.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")

    sf, single_path, _file_count = _resolve_single_track_file(track)
    payload = body.model_dump(exclude={"rename_file"})
    written_to_file = False
    renamed = False
    warning: str | None = None
    new_path = single_path

    if single_path is not None and single_path.is_file():
        try:
            tags_saved = write_full_audio_tags(single_path, payload)
            written_to_file = True
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Kon tags niet schrijven (bestand mogelijk in gebruik): {exc}",
            ) from exc

        if body.rename_file:
            new_path, renamed, warning = _rename_audio_file_if_requested(
                single_path, tags_saved["artist"], tags_saved["title"]
            )

        if sf is not None:
            db.update_track_file(
                sf["id"],
                file_path=str(new_path),
                filename=new_path.name,
                artist=tags_saved["artist"],
                title=tags_saved["title"],
            )
            if renamed:
                _sync_track_paths_from_subfiles(track_id)
        elif renamed and new_path is not None:
            db.update_track(
                track_id,
                local_file_path=str(new_path),
                local_files=[str(new_path)],
            )
    else:
        tags_saved = {k: str(payload.get(k) or "").strip() for k in _empty_tags_dict()}

    db.update_track(
        track_id,
        artist=tags_saved["artist"],
        title=tags_saved["title"],
    )

    return {
        "ok": True,
        "written_to_file": written_to_file,
        "renamed": renamed,
        "warning": warning,
        "filename": new_path.name if new_path else "",
        "file_path": str(new_path) if new_path else "",
        "tags": tags_saved,
    }


@app.delete("/api/tracks/{track_id}")
def api_delete_track(track_id: int) -> dict[str, Any]:
    deleted = db.delete_track(track_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")
    return {"ok": True}


@app.post("/api/tracks/{track_id}/direct-download")
def api_direct_download(track_id: int) -> dict[str, Any]:
    active_dls = watcher.get_active_browser_downloads()
    if active_dls:
        cur_name = active_dls[0].get("name") or "een bestand"
        raise HTTPException(
            status_code=409,
            detail=f"Er loopt al een download ({cur_name}). Wacht even tot deze klaar is voordat je een nieuwe download start.",
        )
    ok, message, target_path = download_direct_audio_track(track_id)
    if not ok:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "target_path": target_path, "track": db.get_track(track_id)}


@app.get("/api/tracks/export/csv")
def api_export_csv() -> StreamingResponse:
    tracks = db.list_tracks(sort_by="domain")
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "Like #",
            "Artiest",
            "Titel",
            "Playlist",
            "Domein",
            "Type",
            "Status",
            "Importdatum",
            "Downloaddatum",
            "Download/Koop URL",
            "SoundCloud URL",
            "Lokaal bestand",
            "Notities",
        ]
    )
    for t in tracks:
        writer.writerow(
            [
                t.get("like_index") or "",
                t.get("artist") or "",
                t.get("title") or "",
                t.get("playlist_name") or "",
                t.get("domain") or "",
                t.get("link_type") or "",
                t.get("status") or "",
                t.get("created_at") or "",
                t.get("downloaded_at") or "",
                t.get("decoded_url") or "",
                t.get("track_url") or "",
                t.get("local_file_path") or "",
                t.get("notes") or "",
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="soundcloud_likes_export.csv"'},
    )


# ---------- Scanner Routes ----------


@app.post("/api/scanner/login")
def api_scanner_login() -> dict[str, Any]:
    ok, msg = scanner.open_login_browser()
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return {"ok": True, "message": msg}


@app.post("/api/scanner/scan-likes")
def api_scanner_scan_likes(body: ScanLikesRequest) -> dict[str, Any]:
    ok, msg = scanner.start_likes_scan(
        max_likes=body.max_likes,
        open_track_pages=body.open_track_pages,
        rescan_existing=body.rescan_existing,
    )
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return {"ok": True, "message": msg}


@app.post("/api/scanner/scan-details")
def api_scanner_scan_details(body: ScanDetailsRequest) -> dict[str, Any]:
    ok, msg = scanner.start_detail_scan(
        batch_size=body.batch_size,
        rescan_existing=body.rescan_existing,
        only_no_link=body.only_no_link,
    )
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return {"ok": True, "message": msg}


@app.post("/api/scanner/stop")
def api_scanner_stop() -> dict[str, Any]:
    scanner.stop()
    return {"ok": True, "message": "Stop-signaal verstuurd."}


@app.post("/api/scanner/close-browser")
def api_scanner_close_browser() -> dict[str, Any]:
    scanner.close_browser()
    return {"ok": True, "message": "Browser wordt gesloten."}


@app.get("/api/scanner/status")
def api_scanner_status() -> dict[str, Any]:
    return scanner.get_status()


# ---------- Watcher & Organizer Routes ----------


@app.get("/api/business-browser/status")
def api_business_status() -> dict[str, Any]:
    return business_browser.get_status()


@app.post("/api/business-browser/login")
def api_business_login() -> dict[str, Any]:
    ok, msg = business_browser.open_login()
    return {"ok": ok, "message": msg}


@app.post("/api/business-browser/open")
def api_business_open(body: BusinessOpenRequest) -> dict[str, Any]:
    active_dls = watcher.get_active_browser_downloads()
    if active_dls:
        cur_name = active_dls[0].get("name") or "een bestand"
        raise HTTPException(
            status_code=409,
            detail=f"Er loopt al een download ({cur_name}). Wacht even tot deze klaar is voordat je een nieuwe download start.",
        )
    track = db.get_track(body.track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")
    target_url = body.url or track.get("decoded_url") or track.get("track_url")
    if not target_url:
        raise HTTPException(status_code=400, detail="Geen URL beschikbaar voor deze track.")
    watcher.add_open_track(body.track_id, opened_url=target_url)
    ok, msg = business_browser.open_link(target_url)
    return {"ok": ok, "message": msg, "active_track": track}


@app.post("/api/business-browser/close")
def api_business_close() -> dict[str, Any]:
    business_browser.close_browser()
    return {"ok": True, "message": "Download-browser wordt gesloten."}


@app.get("/api/watcher/status")
def api_watcher_status() -> dict[str, Any]:
    status = watcher.get_status()
    status["events"] = db.list_download_events(limit=15)
    return status


@app.post("/api/watcher/active-track")
def api_set_active_track(body: ActiveTrackRequest) -> dict[str, Any]:
    track = watcher.set_active_track(body.track_id)
    return {"ok": True, "active_track": track}


@app.delete("/api/watcher/open-tracks/{track_id}")
def api_remove_open_track(track_id: int) -> dict[str, Any]:
    watcher.remove_open_track(track_id)
    return {"ok": True}


@app.post("/api/watcher/download-completed")
def api_watcher_download_completed(body: DownloadCompletedReport) -> dict[str, Any]:
    return watcher.report_browser_download(
        filename=body.filename,
        tab_url=body.tab_url,
        initial_url=body.initial_url,
        download_url=body.download_url,
    )


@app.post("/api/watcher/tab-closed")
def api_watcher_tab_closed(body: TabClosedReport) -> dict[str, Any]:
    return watcher.report_tab_closed(
        tab_url=body.tab_url,
        initial_url=body.initial_url,
    )


@app.post("/api/watcher/active-downloads")
def api_watcher_active_downloads(body: ActiveDownloadsReport) -> dict[str, Any]:
    return watcher.update_active_browser_downloads(body.downloads)


@app.post("/api/watcher/link-file")
def api_link_file(body: LinkFileRequest) -> dict[str, Any]:
    ok, msg, target = watcher.link_unmatched_file(body.file_path, body.track_id)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg, "target_path": target}


# ---------- Settings & Utilities ----------


@app.get("/api/autofill-config")
def api_autofill_config() -> dict[str, Any]:
    settings = db.get_settings()
    return {
        "name": (settings.get("autofill_name") or "").strip(),
        "email": (settings.get("autofill_email") or "").strip(),
        "comment": (settings.get("autofill_comment") or "").strip(),
        "enabled": settings.get("autofill_enabled", "true").lower() == "true",
        "auto_close_popup_tabs": settings.get("auto_close_popup_tabs", "true").lower() == "true",
        "auto_close_popup_seconds": max(2, int(settings.get("auto_close_popup_seconds", "10") or "10")),
        "auto_close_download_tab": settings.get("auto_close_download_tab", "true").lower() == "true",
        "minimize_browser_on_download": settings.get("minimize_browser_on_download", "true").lower() == "true",
        "mute_business_browser": settings.get("mute_business_browser", "true").lower() == "true",
        "highlight_buttons": settings.get("highlight_buttons", "true").lower() == "true",
        "focus_auth_tab": settings.get("focus_auth_tab", "true").lower() == "true",
        "block_duplicate_downloads": settings.get("block_duplicate_downloads", "true").lower() == "true",
        "extension_dir": str(AUTOFILL_EXT_DIR),
    }


@app.get("/api/settings")
def api_get_settings() -> dict[str, str]:
    return db.get_settings()


@app.patch("/api/settings")
def api_update_settings(body: SettingsUpdateRequest) -> dict[str, str]:
    payload = {k: v for k, v in body.model_dump().items() if v is not None}
    updated = db.update_settings(payload)
    if any(k in payload for k in ("downloads_dir", "watcher_enabled")):
        watcher.start_or_reload()
    if any(
        k in payload
        for k in (
            "autofill_name",
            "autofill_email",
            "autofill_comment",
            "autofill_enabled",
            "auto_close_popup_tabs",
            "auto_close_popup_seconds",
            "auto_close_download_tab",
            "minimize_browser_on_download",
            "mute_business_browser",
            "highlight_buttons",
            "focus_auth_tab",
            "block_duplicate_downloads",
        )
    ):
        _sync_autofill_extension_config()
    return updated


@app.post("/api/music/cleanup")
def api_cleanup_music_folder() -> dict[str, Any]:
    result = cleanup_and_flatten_music_dir()
    return {"ok": True, **result}


@app.post("/api/open-folder")
def api_open_music_folder() -> dict[str, Any]:
    settings = db.get_settings()
    music_dir = Path(settings.get("music_dir") or db.DEFAULT_MUSIC_DIR)
    music_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(music_dir)])
    elif hasattr(os, "startfile"):
        os.startfile(str(music_dir))
    else:
        subprocess.Popen(["xdg-open", str(music_dir)])
    return {"ok": True, "path": str(music_dir)}


@app.post("/api/open-downloads-folder")
def api_open_downloads_folder() -> dict[str, Any]:
    settings = db.get_settings()
    downloads_dir = Path(settings.get("downloads_dir") or db.DEFAULT_SETTINGS["downloads_dir"])
    downloads_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(downloads_dir)])
    elif hasattr(os, "startfile"):
        os.startfile(str(downloads_dir))
    else:
        subprocess.Popen(["xdg-open", str(downloads_dir)])
    return {"ok": True, "path": str(downloads_dir)}


def _reveal_path_in_explorer(target: Path) -> tuple[str, bool]:
    """Open Windows Explorer or macOS Finder and select target file (or open folder)."""
    resolved = target.resolve()
    if resolved.is_file():
        if sys.platform == "win32":
            subprocess.Popen(["explorer.exe", "/select,", str(resolved)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(resolved)])
        elif hasattr(os, "startfile"):
            os.startfile(str(resolved.parent))
        else:
            subprocess.Popen(["xdg-open", str(resolved.parent)])
        return str(resolved), True
    if resolved.is_dir():
        if sys.platform == "win32":
            subprocess.Popen(["explorer.exe", str(resolved)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(resolved)])
        elif hasattr(os, "startfile"):
            os.startfile(str(resolved))
        else:
            subprocess.Popen(["xdg-open", str(resolved)])
        return str(resolved), False
    raise FileNotFoundError(str(resolved))


@app.post("/api/reveal/file/{file_id}")
def api_reveal_track_file(file_id: int) -> dict[str, Any]:
    tf = db.get_track_file(file_id)
    if not tf:
        raise HTTPException(status_code=404, detail="Bestand niet gevonden.")
    path = Path(tf["file_path"])
    target = path if path.is_file() else (path.parent if path.parent.is_dir() else None)
    if target is None:
        raise HTTPException(status_code=404, detail="Bestandslocatie niet gevonden op schijf.")
    opened_path, selected_file = _reveal_path_in_explorer(target)
    return {"ok": True, "path": opened_path, "selected_file": selected_file}


@app.post("/api/reveal/track/{track_id}")
def api_reveal_track(track_id: int) -> dict[str, Any]:
    track = db.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")

    subfiles = db.list_track_files(track_id)
    # Prefer active existing file, then any existing subfile (e.g. in archive/), then legacy local_file_path
    ordered_candidates: list[Path] = []
    for sf in subfiles:
        if not sf.get("is_deleted"):
            ordered_candidates.append(Path(sf["file_path"]))
    for sf in subfiles:
        if sf.get("is_deleted"):
            ordered_candidates.append(Path(sf["file_path"]))
    ordered_candidates.extend(db.get_track_local_files(track))
    if track.get("local_file_path"):
        ordered_candidates.append(Path(track["local_file_path"]))

    target: Path | None = None
    for cand in ordered_candidates:
        if cand.is_file():
            target = cand
            break
    if target is None:
        for cand in ordered_candidates:
            if cand.parent.is_dir():
                target = cand.parent
                break
    if target is None:
        raise HTTPException(
            status_code=404,
            detail="Geen lokaal bestand op schijf gevonden voor deze track.",
        )

    opened_path, selected_file = _reveal_path_in_explorer(target)
    return {"ok": True, "path": opened_path, "selected_file": selected_file}


# ---------- Missing File Recovery & Subitem Linking Routes ----------

_RECOVERY_STOPWORDS = {
    "the",
    "and",
    "feat",
    "ft",
    "with",
    "free",
    "download",
    "edit",
    "edits",
    "remix",
    "mashup",
    "mashups",
    "pack",
    "vol",
    "part",
    "pt",
    "original",
    "mix",
    "extended",
    "short",
    "radio",
    "club",
    "version",
    "vip",
    "bootleg",
    "official",
    "audio",
    "track",
    "mp3",
    "wav",
    "flac",
    "zip",
    "music",
    "bestanden",
    "user",
    "dj",
}


def _recovery_tokens(text: str) -> set[str]:
    raw = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {tok for tok in raw if len(tok) >= 3 and tok not in _RECOVERY_STOPWORDS}


def _score_candidate_for_track(track: dict[str, Any], file_path: Path) -> float:
    stem_lower = file_path.stem.lower()
    artist = (track.get("artist") or "").strip()
    title = (track.get("title") or "").strip()
    old_local = (track.get("local_file_path") or "").strip()
    old_stem = Path(old_local).stem if old_local and not old_local.lower().startswith(("1 ", "2 ", "3 ", "4 ", "5 ", "6 ", "7 ", "8 ", "9 ")) else ""

    track_tokens = _recovery_tokens(f"{artist} {title} {old_stem}")
    file_tokens = _recovery_tokens(file_path.stem)

    score = 0.0
    if track_tokens and file_tokens:
        overlap = track_tokens & file_tokens
        if overlap:
            # Strong boost for distinctive shared words (e.g. "goudvis", "draaien", "feestcollege", "bbhmm")
            score += min(0.85, 0.35 + 0.22 * (len(overlap) - 1))

    # Direct artist or clean-artist substring match inside filename
    artist_norm = re.sub(r"\bdj\b", "", artist.lower()).strip()
    if len(artist_norm) >= 4 and artist_norm in stem_lower:
        score = max(score, 0.72)

    # SequenceMatcher similarity against combined title/artist
    ref = f"{artist} {title}".strip().lower()
    if ref:
        seq = SequenceMatcher(None, ref, stem_lower).ratio()
        score = max(score, seq * 0.9)
    if title:
        seq_t = SequenceMatcher(None, title.lower(), stem_lower).ratio()
        score = max(score, seq_t * 0.92)

    return round(min(1.0, score), 3)


def _scan_recovery_candidates(track: dict[str, Any]) -> list[dict[str, Any]]:
    settings = db.get_settings()
    music_dir = Path(settings.get("music_dir") or db.DEFAULT_MUSIC_DIR)
    archive_dir = Path(settings.get("archive_dir") or db.DEFAULT_ARCHIVE_DIR)
    downloads_dir = Path(settings.get("downloads_dir") or db.DEFAULT_SETTINGS["downloads_dir"])

    linked_map = db.list_all_linked_file_paths()
    track_id = int(track["id"])

    seen_paths: set[str] = set()
    candidates: list[dict[str, Any]] = []

    def _add_candidate(p: Path, location_label: str) -> None:
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXTENSIONS:
            return
        try:
            resolved = str(p.resolve())
        except OSError:
            resolved = str(p)
        key = resolved.lower()
        if key in seen_paths:
            return
        seen_paths.add(key)

        owners = linked_map.get(key) or []
        linked_to_this = any(o["track_id"] == track_id for o in owners)
        other_owners = [o for o in owners if o["track_id"] != track_id]
        linked_to_other = len(other_owners) > 0
        is_open = not linked_to_this and not linked_to_other

        try:
            size_bytes = p.stat().st_size
        except OSError:
            size_bytes = 0

        score = _score_candidate_for_track(track, p)
        candidates.append(
            {
                "file_path": resolved,
                "filename": p.name,
                "ext": p.suffix.lower().lstrip("."),
                "size_bytes": size_bytes,
                "location": location_label,
                "is_open": is_open,
                "linked_to_this": linked_to_this,
                "linked_to_other": linked_to_other,
                "other_track_id": other_owners[0]["track_id"] if other_owners else None,
                "linked_track_labels": [o["label"] for o in other_owners],
                "score": score,
                "recommended": is_open and score >= 0.35,
            }
        )

    # 1. Scan music_dir recursively (root + playlist folders)
    if music_dir.exists():
        for p in music_dir.rglob("*"):
            if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS:
                try:
                    rel_parent = p.parent.relative_to(music_dir)
                    loc = "music/" if str(rel_parent) == "." else f"music/{rel_parent.as_posix()}/"
                except ValueError:
                    loc = "music/"
                _add_candidate(p, loc)

    # 2. Scan archive_dir
    if archive_dir.exists():
        for p in archive_dir.rglob("*"):
            if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS:
                _add_candidate(p, "archive/")

    # 3. Scan downloads_dir (top-level only for speed)
    if downloads_dir.exists():
        try:
            for p in downloads_dir.iterdir():
                if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS:
                    _add_candidate(p, "Downloads/")
        except OSError:
            pass

    candidates.sort(
        key=lambda c: (
            0 if c["is_open"] else (1 if c["linked_to_other"] else 2),
            -c["score"],
            c["filename"].lower(),
        )
    )
    return candidates


@app.get("/api/recovery/track/{track_id}")
def api_get_track_recovery(track_id: int) -> dict[str, Any]:
    track = db.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")
    subfiles = db.list_track_files(track_id)
    missing_count = sum(1 for sf in subfiles if not sf.get("is_deleted") and not sf.get("exists_on_disk"))
    candidates = _scan_recovery_candidates(track)
    open_count = sum(1 for c in candidates if c["is_open"])
    linked_count = len(candidates) - open_count
    return {
        "track": track,
        "subfiles": subfiles,
        "missing_count": missing_count,
        "counts": {
            "open": open_count,
            "linked": linked_count,
            "all": len(candidates),
        },
        "candidates": candidates,
    }


@app.post("/api/recovery/track/{track_id}/link")
def api_link_recovery_files(track_id: int, body: RecoverTrackFilesRequest) -> dict[str, Any]:
    track = db.get_track(track_id)
    if not track:
        raise HTTPException(status_code=404, detail="Track niet gevonden.")

    settings = db.get_settings()
    music_dir = Path(settings.get("music_dir") or db.DEFAULT_MUSIC_DIR)
    music_dir.mkdir(parents=True, exist_ok=True)
    music_dir_resolved = music_dir.resolve()

    # Playlist lookup by folder_name so files already inside music/<playlist>/ keep their playlist
    playlists = db.list_playlists()
    folder_to_pl = {p["folder_name"].lower(): p["id"] for p in playlists}

    # Target folder for files moved in from outside music_dir
    target_pl_id = track.get("playlist_id")
    target_dir = music_dir
    if target_pl_id is not None:
        pl = db.get_playlist(int(target_pl_id))
        if pl:
            target_dir = music_dir / pl["folder_name"]
            target_dir.mkdir(parents=True, exist_ok=True)

    removed_missing = 0
    if body.remove_missing:
        for sf in db.list_track_files(track_id):
            if not sf.get("is_deleted") and not sf.get("exists_on_disk"):
                if db.delete_track_file_record(sf["id"]):
                    removed_missing += 1

    entries_to_add: list[dict[str, Any]] = []
    for raw_path in body.file_paths:
        src = Path(str(raw_path).strip())
        if not src.is_file() or src.suffix.lower() not in AUDIO_EXTENSIONS:
            continue

        final_path = src.resolve()
        in_music_dir = False
        try:
            rel = final_path.relative_to(music_dir_resolved)
            in_music_dir = True
        except ValueError:
            rel = None

        file_pl_id = target_pl_id
        if in_music_dir and rel is not None:
            if len(rel.parts) >= 2:
                file_pl_id = folder_to_pl.get(rel.parts[0].lower(), target_pl_id)
            else:
                file_pl_id = None
        elif body.move_external_to_music:
            dest = _unique_destination(target_dir, final_path.name)
            try:
                shutil.move(str(final_path), str(dest))
                final_path = dest.resolve()
            except OSError:
                pass

        tag_artist, tag_title = read_audio_tags(final_path)
        parsed_artist, parsed_title = parse_artist_title_from_filename(
            final_path.name, fallback_artist=track.get("artist") or None
        )
        entries_to_add.append(
            {
                "file_path": str(final_path),
                "filename": final_path.name,
                "ext": final_path.suffix.lower().lstrip("."),
                "artist": tag_artist or parsed_artist or track.get("artist") or "",
                "title": tag_title or parsed_title or final_path.stem,
                "playlist_id": file_pl_id,
                "source_zip": "",
            }
        )

    if entries_to_add:
        db.replace_track_files(track_id, entries_to_add, append=True)

    # Sync parent track paths & status
    all_subs = db.list_track_files(track_id)
    active_paths = [sf["file_path"] for sf in all_subs if not sf.get("is_deleted") and sf.get("exists_on_disk")]
    update_kwargs: dict[str, Any] = {}
    if active_paths:
        update_kwargs["local_file_path"] = active_paths[0]
        update_kwargs["local_files"] = active_paths
        if body.mark_downloaded:
            update_kwargs["status"] = "gedownload"
    elif removed_missing > 0 and not all_subs:
        update_kwargs["local_file_path"] = ""
        update_kwargs["local_files"] = []

    if update_kwargs:
        db.update_track(track_id, **update_kwargs)

    return {
        "ok": True,
        "linked_count": len(entries_to_add),
        "removed_missing_count": removed_missing,
        "total_files": len(all_subs),
        "track": db.get_track(track_id),
    }


@app.delete("/api/track-files/{file_id}/unlink")
def api_unlink_track_file(file_id: int) -> dict[str, Any]:
    tf = db.get_track_file(file_id)
    if not tf:
        raise HTTPException(status_code=404, detail="Bestand niet gevonden.")
    track_id = int(tf["track_id"])
    db.delete_track_file_record(file_id)
    _sync_track_paths_from_subfiles(track_id)
    if not db.list_track_files(track_id):
        db.update_track(track_id, local_file_path="", local_files=[])
    return {"ok": True, "track_id": track_id}


@app.post("/api/recovery/browse")
def api_recovery_browse_files() -> dict[str, Any]:
    """Open native Windows multi-file chooser dialog to pick local audio files."""
    import tkinter as tk
    from tkinter import filedialog

    settings = db.get_settings()
    initial_dir = str(Path(settings.get("music_dir") or db.DEFAULT_MUSIC_DIR))

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    try:
        selected = filedialog.askopenfilenames(
            title="Selecteer een of meer audiobestanden om te koppelen",
            initialdir=initial_dir if Path(initial_dir).is_dir() else None,
            filetypes=[
                ("Audiobestanden", "*.wav *.mp3 *.flac *.aiff *.aif *.m4a *.ogg *.opus *.aac *.alac"),
                ("Alle bestanden", "*.*"),
            ],
        )
    finally:
        root.destroy()

    paths = [str(Path(p).resolve()) for p in selected if p and Path(p).is_file()]
    return {"ok": True, "paths": paths}
