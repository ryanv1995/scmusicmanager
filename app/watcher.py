from __future__ import annotations

import io
import re
import shutil
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from app import db
from app.tagger import ensure_audio_tags, parse_artist_title_from_filename, tag_music_dir
from app.url_parser import AUDIO_EXTENSIONS, WATCHED_EXTENSIONS, build_track_filename, sanitize_filename

TEMP_SUFFIXES = {".crdownload", ".part", ".tmp", ".download", ".opdownload"}
JUNK_FILENAMES = {".ds_store", "thumbs.db", "desktop.ini"}

# Format priority tables keyed by preferred_audio_format setting
AUDIO_FORMAT_TABLES: dict[str, dict[str, int]] = {
    "wav": {
        ".wav": 1,
        ".aiff": 2,
        ".aif": 2,
        ".flac": 3,
        ".alac": 3,
        ".m4a": 4,
        ".aac": 4,
        ".ogg": 5,
        ".opus": 5,
        ".mp3": 6,
    },
    "flac": {
        ".flac": 1,
        ".alac": 1,
        ".wav": 2,
        ".aiff": 3,
        ".aif": 3,
        ".m4a": 4,
        ".aac": 4,
        ".ogg": 5,
        ".opus": 5,
        ".mp3": 6,
    },
    "mp3": {
        ".mp3": 1,
        ".m4a": 2,
        ".aac": 2,
        ".ogg": 3,
        ".opus": 3,
        ".flac": 4,
        ".alac": 4,
        ".wav": 5,
        ".aiff": 6,
        ".aif": 6,
    },
}


def _get_preferred_format(preferred_format: str | None = None) -> str:
    if preferred_format is not None:
        return preferred_format.lower()
    return db.get_settings().get("preferred_audio_format", "wav").lower()


def _format_rank(ext: str, preferred_format: str | None = None) -> int:
    pref = _get_preferred_format(preferred_format)
    table = AUDIO_FORMAT_TABLES.get(pref, AUDIO_FORMAT_TABLES["wav"])
    return table.get(ext.lower(), 99)


def _norm_stem(stem: str) -> str:
    return " ".join(sanitize_filename(stem).split()).lower()


def _resolve_existing_duplicate(
    target_dir: Path, filename: str, preferred_format: str | None = None
) -> tuple[bool, list[Path]]:
    """
    Check if target_dir already has the same track stem in another audio format.
    Returns (should_write_new_file, lower_quality_files_to_remove).
    """
    pref = _get_preferred_format(preferred_format)
    if pref == "keep_all":
        return True, []

    new_path = Path(filename)
    new_stem = _norm_stem(new_path.stem)
    new_rank = _format_rank(new_path.suffix, pref)
    to_remove: list[Path] = []

    if not target_dir.exists():
        return True, []

    for existing in target_dir.iterdir():
        if not existing.is_file():
            continue
        if existing.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        if _norm_stem(existing.stem) != new_stem:
            continue

        existing_rank = _format_rank(existing.suffix, pref)
        if existing_rank < new_rank:
            return False, []
        if existing_rank > new_rank:
            to_remove.append(existing)

    return True, to_remove


def deduplicate_music_dir(music_dir: Path, preferred_format: str | None = None) -> int:
    """Remove lower-priority duplicate audio files in music_dir based on preferred_audio_format."""
    pref = _get_preferred_format(preferred_format)
    if pref == "keep_all" or not music_dir.exists():
        return 0

    groups: dict[str, list[Path]] = {}
    for item in music_dir.iterdir():
        if not item.is_file() or item.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        key = _norm_stem(item.stem)
        groups.setdefault(key, []).append(item)

    removed = 0
    for files in groups.values():
        if len(files) < 2:
            continue
        files.sort(key=lambda p: (_format_rank(p.suffix, pref), -p.stat().st_size, p.name.lower()))
        best_rank = _format_rank(files[0].suffix, pref)
        for candidate in files[1:]:
            if _format_rank(candidate.suffix, pref) > best_rank:
                try:
                    candidate.unlink()
                    removed += 1
                except OSError:
                    pass
    return removed


def _unique_destination(dest_dir: Path, filename: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 2
    while True:
        alt = dest_dir / f"{stem} ({counter}){suffix}"
        if not alt.exists():
            return alt
        counter += 1


def _wait_until_file_ready(path: Path, timeout_sec: float = 45.0) -> bool:
    """Wait until a downloaded file exists, is non-empty, stable in size, and unlocked."""
    deadline = time.time() + timeout_sec
    last_size = -1
    stable_ticks = 0

    while time.time() < deadline:
        if not path.exists() or not path.is_file():
            return False
        try:
            size = path.stat().st_size
        except OSError:
            time.sleep(0.4)
            continue

        if size > 0 and size == last_size:
            # Verify file is readable and not exclusively locked
            try:
                with open(path, "rb"):
                    pass
                stable_ticks += 1
                if stable_ticks >= 3:
                    return True
            except OSError:
                stable_ticks = 0
        else:
            last_size = size
            stable_ticks = 0

        time.sleep(0.4)

    return False


def _is_junk_zip_entry(entry_name: str) -> bool:
    parts = [p for p in entry_name.replace("\\", "/").split("/") if p]
    if not parts:
        return True
    if any(p == "__MACOSX" for p in parts):
        return True
    base = parts[-1]
    if base.startswith("._") or base.lower() in JUNK_FILENAMES:
        return True
    return False


def _collect_best_format_ranks_in_zip(
    zf: zipfile.ZipFile,
    best_ranks: dict[str, int],
    *,
    preferred_format: str,
    depth: int = 0,
) -> None:
    """Record the highest-preference audio format rank per normalized stem inside a zip."""
    for info in zf.infolist():
        if info.is_dir() or _is_junk_zip_entry(info.filename):
            continue
        base = Path(info.filename.replace("\\", "/")).name
        ext = Path(base).suffix.lower()
        if ext in AUDIO_EXTENSIONS:
            key = _norm_stem(Path(base).stem)
            rank = _format_rank(ext, preferred_format)
            if key not in best_ranks or rank < best_ranks[key]:
                best_ranks[key] = rank
        elif ext == ".zip" and depth < 2:
            try:
                with zf.open(info, "r") as src:
                    nested_bytes = src.read()
                with zipfile.ZipFile(io.BytesIO(nested_bytes), "r") as nested_zf:
                    _collect_best_format_ranks_in_zip(
                        nested_zf, best_ranks, preferred_format=preferred_format, depth=depth + 1
                    )
            except zipfile.BadZipFile:
                pass


def _stream_extract_audio_from_zip(
    zf: zipfile.ZipFile,
    target_dir: Path,
    *,
    best_ranks: dict[str, int],
    preferred_format: str,
    auto_tag: bool,
    single_track_info: tuple[str | None, str | None] | None,
    use_track_name: bool,
    extracted_paths: list[Path],
    depth: int = 0,
) -> None:
    """Stream audio entries directly from zip to disk, honoring preferred_audio_format & auto_tag."""
    for info in zf.infolist():
        if info.is_dir() or _is_junk_zip_entry(info.filename):
            continue
        base = Path(info.filename.replace("\\", "/")).name
        ext = Path(base).suffix.lower()
        if ext in AUDIO_EXTENSIONS:
            key = _norm_stem(Path(base).stem)
            if (
                preferred_format != "keep_all"
                and key in best_ranks
                and _format_rank(ext, preferred_format) > best_ranks[key]
            ):
                continue

            if use_track_name and single_track_info is not None:
                filename = build_track_filename(single_track_info[0], single_track_info[1], ext)
            else:
                filename = f"{sanitize_filename(Path(base).stem)}{ext}"

            should_write, to_remove = _resolve_existing_duplicate(
                target_dir, filename, preferred_format
            )
            if not should_write:
                continue

            # If an identical file already exists in target_dir (same filename & matching size
            # within small ID3-tag tolerance), reuse it instead of creating " (2)" / " (3)" copies.
            exact_existing = target_dir / filename
            if exact_existing.is_file():
                try:
                    existing_size = exact_existing.stat().st_size
                except OSError:
                    existing_size = -1
                if existing_size > 0 and abs(existing_size - int(info.file_size or 0)) <= 4096:
                    extracted_paths.append(exact_existing)
                    continue

            dest = _unique_destination(target_dir, filename)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            if auto_tag:
                fb_artist = single_track_info[0] if (use_track_name and single_track_info) else None
                ensure_audio_tags(dest, fallback_artist=fb_artist)
            extracted_paths.append(dest)

            for old in to_remove:
                try:
                    old.unlink()
                except OSError:
                    pass
        elif ext == ".zip" and depth < 2:
            try:
                with zf.open(info, "r") as src:
                    nested_bytes = src.read()
                with zipfile.ZipFile(io.BytesIO(nested_bytes), "r") as nested_zf:
                    _stream_extract_audio_from_zip(
                        nested_zf,
                        target_dir,
                        best_ranks=best_ranks,
                        preferred_format=preferred_format,
                        auto_tag=auto_tag,
                        single_track_info=single_track_info,
                        use_track_name=use_track_name,
                        extracted_paths=extracted_paths,
                        depth=depth + 1,
                    )
            except zipfile.BadZipFile:
                pass


def extract_zip_flat(
    zip_path: Path,
    target_dir: Path,
    *,
    single_track_info: tuple[str | None, str | None] | None = None,
    delete_zip_on_success: bool = True,
) -> tuple[bool, list[Path], str]:
    """
    Unpack audio files from a ZIP into target_dir (flat by default or subfolder if flatten_music_dir=false).
    Honors preferred_audio_format and auto_tag_audio settings, and skips __MACOSX junk.
    """
    settings = db.get_settings()
    preferred_format = settings.get("preferred_audio_format", "wav").lower()
    auto_tag = settings.get("auto_tag_audio", "true").lower() == "true"
    flatten = settings.get("flatten_music_dir", "true").lower() == "true"

    target_dir.mkdir(parents=True, exist_ok=True)
    extracted_paths: list[Path] = []

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            best_ranks: dict[str, int] = {}
            _collect_best_format_ranks_in_zip(zf, best_ranks, preferred_format=preferred_format)
            if not best_ranks:
                return False, [], f"Geen muziekbestanden gevonden in {zip_path.name}."
            use_track_name = len(best_ranks) == 1 and single_track_info is not None
            dest_dir = target_dir
            if not flatten and len(best_ranks) > 1:
                dest_dir = target_dir / sanitize_filename(zip_path.stem)
                dest_dir.mkdir(parents=True, exist_ok=True)
            _stream_extract_audio_from_zip(
                zf,
                dest_dir,
                best_ranks=best_ranks,
                preferred_format=preferred_format,
                auto_tag=auto_tag,
                single_track_info=single_track_info,
                use_track_name=use_track_name,
                extracted_paths=extracted_paths,
            )
    except zipfile.BadZipFile:
        return False, [], f"Ongeldig of beschadigd zip-bestand: {zip_path.name}"
    except Exception as exc:
        return False, [], f"Fout bij lezen van zip {zip_path.name}: {exc}"

    if not extracted_paths:
        if delete_zip_on_success:
            try:
                zip_path.unlink()
            except OSError:
                pass
        return True, [], f"Zip gecontroleerd: voorkeursformaat ({preferred_format}) stond al in {target_dir.name}/."

    if delete_zip_on_success:
        try:
            zip_path.unlink()
        except OSError:
            pass

    if len(extracted_paths) == 1:
        msg = f"Zip uitgepakt naar {extracted_paths[0].name}."
    else:
        msg = f"Zip uitgepakt: {len(extracted_paths)} muziekbestanden direct in {dest_dir.name}/ geplaatst."
    return True, extracted_paths, msg


def _get_music_dir() -> Path:
    settings = db.get_settings()
    music_dir = Path(settings.get("music_dir") or db.DEFAULT_MUSIC_DIR)
    music_dir.mkdir(parents=True, exist_ok=True)
    return music_dir


def _get_archive_dir() -> Path:
    settings = db.get_settings()
    archive_dir = Path(settings.get("archive_dir") or db.DEFAULT_ARCHIVE_DIR)
    archive_dir.mkdir(parents=True, exist_ok=True)
    return archive_dir


def archive_or_delete_track(track_id: int) -> dict[str, Any]:
    """
    Mark a track and all of its subitems as inactive ('verwijderd').
    If archive_deleted_files is enabled, move local audio files into archive_dir;
    otherwise delete the local audio files from disk.
    """
    track = db.get_track(track_id)
    if not track:
        raise ValueError("Track niet gevonden.")

    settings = db.get_settings()
    use_archive = settings.get("archive_deleted_files", "true").lower() == "true"
    archive_dir = _get_archive_dir() if use_archive else None

    subitems = db.list_track_files(track_id)
    archived_paths: list[str] = []
    affected_files = 0

    if subitems:
        for tf in subitems:
            src = Path(tf["file_path"])
            final_path_str = str(src)
            if src.is_file():
                if use_archive and archive_dir is not None:
                    if src.parent.resolve() != archive_dir.resolve():
                        dest = _unique_destination(archive_dir, src.name)
                        shutil.move(str(src), str(dest))
                        final_path_str = str(dest)
                    archived_paths.append(final_path_str)
                    affected_files += 1
                else:
                    try:
                        src.unlink()
                        affected_files += 1
                    except OSError:
                        pass
            db.update_track_file(
                tf["id"],
                file_path=final_path_str,
                filename=Path(final_path_str).name,
                clear_playlist=True,
                is_deleted=True,
            )
    else:
        for src in db.get_track_local_files(track):
            if not src.is_file():
                continue
            if use_archive and archive_dir is not None:
                if src.parent.resolve() != archive_dir.resolve():
                    dest = _unique_destination(archive_dir, src.name)
                    shutil.move(str(src), str(dest))
                    archived_paths.append(str(dest))
                else:
                    archived_paths.append(str(src))
                affected_files += 1
            else:
                try:
                    src.unlink()
                    affected_files += 1
                except OSError:
                    pass

    saved_ref = (
        archived_paths[0]
        if len(archived_paths) == 1
        else (f"{len(archived_paths)} bestanden in archief" if archived_paths else "")
    )
    updated = db.update_track(
        track_id,
        status="verwijderd",
        clear_playlist=True,
        local_file_path=saved_ref,
        local_files=archived_paths,
    )
    action = "archived" if use_archive else "deleted"
    msg = (
        f"Verplaatst naar archief ({affected_files} bestand(en))."
        if use_archive and affected_files
        else (
            f"Definitief verwijderd ({affected_files} bestand(en))."
            if affected_files
            else "Track gemarkeerd als verwijderd."
        )
    )
    db.add_download_event(
        track_id=track_id,
        source_path=track.get("local_file_path") or "",
        target_path=saved_ref or None,
        action=action,
        message=msg,
    )
    return {"track": updated, "archived": use_archive, "affected_files": affected_files, "message": msg}


def restore_deleted_track(track_id: int) -> dict[str, Any]:
    """Restore a deleted/archived track and move any archived files back into music/."""
    track = db.get_track(track_id)
    if not track:
        raise ValueError("Track niet gevonden.")

    music_dir = _get_music_dir()
    subitems = db.list_track_files(track_id)
    restored_paths: list[str] = []
    restored_files = 0

    if subitems:
        for tf in subitems:
            src = Path(tf["file_path"])
            final_path_str = str(src)
            if src.is_file():
                if src.parent.resolve() != music_dir.resolve():
                    dest = _unique_destination(music_dir, src.name)
                    shutil.move(str(src), str(dest))
                    final_path_str = str(dest)
                restored_paths.append(final_path_str)
                restored_files += 1
            db.update_track_file(
                tf["id"],
                file_path=final_path_str,
                filename=Path(final_path_str).name,
                is_deleted=False,
            )
    else:
        for src in db.get_track_local_files(track):
            if src.is_file():
                if src.parent.resolve() != music_dir.resolve():
                    dest = _unique_destination(music_dir, src.name)
                    shutil.move(str(src), str(dest))
                    restored_paths.append(str(dest))
                else:
                    restored_paths.append(str(src))
                restored_files += 1

    new_status = "gedownload" if restored_paths else ("nieuw" if (track.get("decoded_url") or track.get("has_native_download")) else "geen_link")
    saved_ref = (
        restored_paths[0]
        if len(restored_paths) == 1
        else (f"{len(restored_paths)} bestanden in {music_dir}" if restored_paths else "")
    )
    updated = db.update_track(
        track_id,
        status=new_status,
        local_file_path=saved_ref,
        local_files=restored_paths,
    )
    msg = (
        f"Track hersteld ({restored_files} bestand(en) teruggezet in music/)."
        if restored_files
        else "Track hersteld."
    )
    return {"track": updated, "restored_files": restored_files, "message": msg}


def archive_or_delete_track_file(file_id: int) -> dict[str, Any]:
    """Archive or delete one single subitem file and mark it inactive."""
    tf = db.get_track_file(file_id)
    if not tf:
        raise ValueError("Bestand niet gevonden.")

    settings = db.get_settings()
    use_archive = settings.get("archive_deleted_files", "true").lower() == "true"
    archive_dir = _get_archive_dir() if use_archive else None

    src = Path(tf["file_path"])
    final_path_str = str(src)
    affected = False

    if src.is_file():
        if use_archive and archive_dir is not None:
            if src.parent.resolve() != archive_dir.resolve():
                dest = _unique_destination(archive_dir, src.name)
                shutil.move(str(src), str(dest))
                final_path_str = str(dest)
            affected = True
        else:
            try:
                src.unlink()
                affected = True
            except OSError:
                pass

    updated_tf = db.update_track_file(
        file_id,
        file_path=final_path_str,
        filename=Path(final_path_str).name,
        clear_playlist=True,
        is_deleted=True,
    )

    # Check if all subitems of this parent track are now deleted
    siblings = db.list_track_files(tf["track_id"])
    active_siblings = [s for s in siblings if not s.get("is_deleted")]
    if siblings and not active_siblings:
        db.update_track(tf["track_id"], status="verwijderd", clear_playlist=True)

    msg = (
        f"'{tf['filename']}' verplaatst naar archief."
        if use_archive and affected
        else (f"'{tf['filename']}' definitief verwijderd." if affected else f"'{tf['filename']}' gemarkeerd als verwijderd.")
    )
    return {"file": updated_tf, "archived": use_archive, "message": msg}


def restore_deleted_track_file(file_id: int) -> dict[str, Any]:
    """Restore one archived subitem file back to music/ (or its parent's playlist folder)."""
    tf = db.get_track_file(file_id)
    if not tf:
        raise ValueError("Bestand niet gevonden.")

    parent = db.get_track(tf["track_id"])
    dest_dir = get_track_target_dir(parent) if parent else _get_music_dir()
    src = Path(tf["file_path"])
    final_path_str = str(src)
    restored = False

    if src.is_file():
        if src.parent.resolve() != dest_dir.resolve():
            dest = _unique_destination(dest_dir, src.name)
            shutil.move(str(src), str(dest))
            final_path_str = str(dest)
        restored = True

    updated_tf = db.update_track_file(
        file_id,
        file_path=final_path_str,
        filename=Path(final_path_str).name,
        playlist_id=parent.get("playlist_id") if parent else None,
        is_deleted=False,
    )

    if parent and parent.get("status") == "verwijderd":
        db.update_track(parent["id"], status="gedownload")

    msg = (
        f"'{Path(final_path_str).name}' hersteld naar {dest_dir.name}/."
        if restored
        else f"'{tf['filename']}' weer actief gezet."
    )
    return {"file": updated_tf, "restored": restored, "message": msg}


def permanently_delete_track(track_id: int) -> dict[str, Any]:
    """Permanently delete a track from SQLite and remove all its files from disk (archive/music)."""
    track = db.get_track(track_id)
    if not track:
        raise ValueError("Track niet gevonden.")

    subitems = db.list_track_files(track_id)
    paths_to_remove: list[Path] = []
    seen: set[str] = set()

    for tf in subitems:
        fp = (tf.get("file_path") or "").strip()
        if fp and fp not in seen:
            seen.add(fp)
            paths_to_remove.append(Path(fp))

    for p in db.get_track_local_files(track):
        ps = str(p)
        if ps not in seen:
            seen.add(ps)
            paths_to_remove.append(p)

    deleted_files = 0
    for p in paths_to_remove:
        if p.is_file():
            try:
                p.unlink()
                deleted_files += 1
            except OSError:
                pass

    db.delete_track(track_id)
    label = f"{track.get('artist') or ''} - {track.get('title') or track.get('track_url') or track_id}".strip(" -")
    msg = (
        f"'{label}' definitief verwijderd ({deleted_files} bestand(en) gewist)."
        if deleted_files
        else f"'{label}' definitief uit het overzicht verwijderd."
    )
    return {"deleted_files": deleted_files, "message": msg}


def permanently_delete_track_file(file_id: int) -> dict[str, Any]:
    """Permanently delete a single subitem file from disk and SQLite."""
    tf = db.get_track_file(file_id)
    if not tf:
        raise ValueError("Bestand niet gevonden.")

    track_id = tf["track_id"]
    filename = tf.get("filename") or Path(tf["file_path"]).name
    src = Path(tf["file_path"])
    deleted_disk = False
    if src.is_file():
        try:
            src.unlink()
            deleted_disk = True
        except OSError:
            pass

    db.delete_track_file_record(file_id)

    remaining = db.list_track_files(track_id)
    remaining_paths = [f["file_path"] for f in remaining]
    ref = (
        remaining_paths[0]
        if len(remaining_paths) == 1
        else (f"{len(remaining_paths)} bestanden" if remaining_paths else "")
    )
    db.update_track(track_id, local_file_path=ref, local_files=remaining_paths)

    msg = (
        f"'{filename}' definitief van schijf verwijderd."
        if deleted_disk
        else f"'{filename}' definitief uit het overzicht verwijderd."
    )
    return {"deleted_file": deleted_disk, "message": msg}


def get_track_target_dir(track: dict[str, Any]) -> Path:
    """Return music/<playlist_folder> if the track is in a playlist, else music/ root."""
    music_dir = _get_music_dir()
    folder = (track.get("playlist_folder") or "").strip()
    if folder:
        target = music_dir / folder
        target.mkdir(parents=True, exist_ok=True)
        return target
    return music_dir


def ensure_playlist_folder(folder_name: str) -> Path:
    target = _get_music_dir() / folder_name
    target.mkdir(parents=True, exist_ok=True)
    return target


def _record_track_files(
    track_id: int,
    paths: list[Path],
    *,
    playlist_id: int | None,
    source_zip: str = "",
    fallback_artist: str | None = None,
    append: bool = True,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for p in paths:
        if not p.is_file():
            continue
        parsed_artist, parsed_title = parse_artist_title_from_filename(
            p.name, fallback_artist=fallback_artist
        )
        try:
            size_bytes = p.stat().st_size
        except OSError:
            size_bytes = 0
        items.append(
            {
                "file_path": str(p),
                "filename": p.name,
                "ext": p.suffix.lower().lstrip("."),
                "size_bytes": size_bytes,
                "artist": parsed_artist,
                "title": parsed_title,
                "playlist_id": playlist_id,
                "source_zip": source_zip,
            }
        )
    if not items:
        return db.list_track_files(track_id)
    return db.replace_track_files(track_id, items, append=append)


def move_single_track_file_to_playlist(
    file_id: int, playlist_id: int | None
) -> tuple[dict[str, Any] | None, bool]:
    """Move one subitem file into a playlist folder (or back to music/ root)."""
    tf = db.get_track_file(file_id)
    if not tf:
        return None, False

    music_dir = _get_music_dir()
    if playlist_id is not None:
        playlist = db.get_playlist(playlist_id)
        if not playlist:
            raise ValueError("Playlist niet gevonden.")
        dest_dir = music_dir / playlist["folder_name"]
        dest_dir.mkdir(parents=True, exist_ok=True)
    else:
        dest_dir = music_dir

    src = Path(tf["file_path"])
    new_path_str = str(src)
    moved = False

    if src.is_file() and src.parent.resolve() != dest_dir.resolve():
        dest = _unique_destination(dest_dir, src.name)
        shutil.move(str(src), str(dest))
        new_path_str = str(dest)
        moved = True

    updated_tf = db.update_track_file(
        file_id,
        file_path=new_path_str,
        filename=Path(new_path_str).name,
        playlist_id=playlist_id,
        clear_playlist=(playlist_id is None),
    )

    # Keep parent track's local_files_json synchronized
    all_files = db.list_track_files(tf["track_id"])
    all_paths = [f["file_path"] for f in all_files]
    if all_paths:
        ref = all_paths[0] if len(all_paths) == 1 else f"{len(all_paths)} bestanden"
        db.update_track(tf["track_id"], local_file_path=ref, local_files=all_paths)

    return updated_tf, moved


def move_track_to_playlist(
    track_id: int, playlist_id: int | None
) -> tuple[dict[str, Any] | None, int]:
    """
    Assign (or unassign when playlist_id is None) a track's playlist and move
    all of its downloaded audio files (including zip subitems) into the matching folder on disk.
    Returns (updated_track, moved_file_count).
    """
    track = db.get_track(track_id)
    if not track:
        return None, 0

    music_dir = _get_music_dir()
    if playlist_id is not None:
        playlist = db.get_playlist(playlist_id)
        if not playlist:
            raise ValueError("Playlist niet gevonden.")
        dest_dir = music_dir / playlist["folder_name"]
        dest_dir.mkdir(parents=True, exist_ok=True)
    else:
        dest_dir = music_dir

    subitems = db.list_track_files(track_id)
    new_paths: list[str] = []
    moved_count = 0

    if subitems:
        for tf in subitems:
            src = Path(tf["file_path"])
            final_path_str = str(src)
            if src.is_file() and src.parent.resolve() != dest_dir.resolve():
                dest = _unique_destination(dest_dir, src.name)
                try:
                    shutil.move(str(src), str(dest))
                    final_path_str = str(dest)
                    moved_count += 1
                except OSError:
                    pass
            db.update_track_file(
                tf["id"],
                file_path=final_path_str,
                filename=Path(final_path_str).name,
                playlist_id=playlist_id,
                clear_playlist=(playlist_id is None),
            )
            new_paths.append(final_path_str)
    else:
        for src in db.get_track_local_files(track):
            if not src.is_file():
                continue
            if src.parent.resolve() == dest_dir.resolve():
                new_paths.append(str(src))
                continue
            dest = _unique_destination(dest_dir, src.name)
            try:
                shutil.move(str(src), str(dest))
                new_paths.append(str(dest))
                moved_count += 1
            except OSError:
                new_paths.append(str(src))

    saved_ref: str | None = None
    if len(new_paths) == 1:
        saved_ref = new_paths[0]
    elif len(new_paths) > 1:
        saved_ref = f"{len(new_paths)} bestanden in {dest_dir}"

    updated = db.update_track(
        track_id,
        playlist_id=playlist_id,
        clear_playlist=(playlist_id is None),
        local_file_path=saved_ref if new_paths else None,
        local_files=new_paths if new_paths else None,
    )
    return updated, moved_count


def rename_playlist_with_folder(playlist_id: int, new_name: str) -> dict[str, Any] | None:
    """Rename playlist in DB, rename its folder inside music/, and update stored file paths."""
    old_pl = db.get_playlist(playlist_id)
    if not old_pl:
        return None
    old_folder_name = old_pl["folder_name"]
    updated_pl = db.rename_playlist(playlist_id, new_name)
    if not updated_pl:
        return None

    new_folder_name = updated_pl["folder_name"]
    music_dir = _get_music_dir()
    old_dir = music_dir / old_folder_name
    new_dir = music_dir / new_folder_name

    if old_folder_name != new_folder_name:
        if old_dir.exists() and not new_dir.exists():
            try:
                old_dir.rename(new_dir)
            except OSError:
                new_dir.mkdir(parents=True, exist_ok=True)
                for item in list(old_dir.iterdir()):
                    shutil.move(str(item), str(_unique_destination(new_dir, item.name)))
                try:
                    old_dir.rmdir()
                except OSError:
                    pass
        else:
            new_dir.mkdir(parents=True, exist_ok=True)

        # Update track_files paths inside this renamed playlist folder
        old_prefix = str(old_dir.resolve())
        for tf in db.list_files_in_playlist(playlist_id):
            p = Path(tf["file_path"])
            try:
                if str(p.parent.resolve()) == old_prefix:
                    db.update_track_file(tf["id"], file_path=str(new_dir / p.name))
            except OSError:
                pass

        # Update local_file_path & local_files_json for all tracks in this playlist
        old_prefix = str(old_dir.resolve())
        for t in db.list_tracks(playlist_id=playlist_id):
            rebuilt: list[str] = []
            # Check old tracked paths mapped into new_dir
            raw_candidates: list[str] = []
            if t.get("local_files_json"):
                try:
                    import json as _json
                    raw_candidates.extend(_json.loads(t["local_files_json"]))
                except Exception:
                    pass
            if t.get("local_file_path") and Path(t["local_file_path"]).suffix:
                if t["local_file_path"] not in raw_candidates:
                    raw_candidates.append(t["local_file_path"])

            for p_str in raw_candidates:
                p = Path(p_str)
                try:
                    if str(p.parent.resolve()) == old_prefix:
                        rebuilt.append(str(new_dir / p.name))
                    else:
                        rebuilt.append(p_str)
                except OSError:
                    rebuilt.append(p_str)

            if rebuilt:
                ref = rebuilt[0] if len(rebuilt) == 1 else f"{len(rebuilt)} bestanden in {new_dir}"
                db.update_track(t["id"], local_file_path=ref, local_files=rebuilt)
    else:
        new_dir.mkdir(parents=True, exist_ok=True)

    return updated_pl


def delete_playlist_with_folder(playlist_id: int) -> bool:
    """Move all tracks' files back to music/ root, delete playlist, and remove empty playlist folder."""
    pl = db.get_playlist(playlist_id)
    if not pl:
        return False

    music_dir = _get_music_dir()
    pl_dir = music_dir / pl["folder_name"]

    # Move any individual subitem files in this playlist back to music/ root
    for tf in db.list_files_in_playlist(playlist_id):
        move_single_track_file_to_playlist(tf["id"], None)

    for t in db.list_tracks(playlist_id=playlist_id):
        move_track_to_playlist(t["id"], None)

    deleted = db.delete_playlist(playlist_id)
    if pl_dir.exists():
        try:
            if not any(pl_dir.iterdir()):
                pl_dir.rmdir()
        except OSError:
            pass
    return deleted


def _cleanup_single_folder(
    folder: Path,
    *,
    protected_subdirs: set[Path],
    auto_extract_zips: bool,
    flatten: bool,
    preferred_format: str,
    auto_tag: bool,
) -> dict[str, Any]:
    zips_unpacked = 0
    files_extracted = 0
    files_moved_up = 0
    folders_removed = 0
    errors: list[str] = []

    def is_inside_protected(p: Path) -> bool:
        resolved = p.resolve()
        for prot in protected_subdirs:
            if resolved == prot or prot in resolved.parents:
                return True
        return False

    # 1. Unpack zips in this folder (skipping protected playlist subfolders)
    if auto_extract_zips:
        for zip_file in sorted(folder.rglob("*.zip")):
            if not zip_file.is_file() or is_inside_protected(zip_file):
                continue
            ok, extracted, msg = extract_zip_flat(
                zip_file, folder, single_track_info=None, delete_zip_on_success=True
            )
            if ok:
                zips_unpacked += 1
                files_extracted += len(extracted)
            else:
                errors.append(msg)

    # 2. Flatten non-protected subfolders directly up into `folder`
    if flatten:
        for item in sorted(folder.rglob("*")):
            if not item.is_file() or item.parent == folder or is_inside_protected(item):
                continue
            if item.name.lower() in JUNK_FILENAMES or item.name.startswith("._"):
                try:
                    item.unlink()
                except OSError:
                    pass
                continue
            if item.suffix.lower() in AUDIO_EXTENSIONS:
                clean_name = f"{sanitize_filename(item.stem)}{item.suffix.lower()}"
                dest = _unique_destination(folder, clean_name)
                try:
                    shutil.move(str(item), str(dest))
                    files_moved_up += 1
                except Exception as exc:
                    errors.append(f"Kon {item.name} niet verplaatsen: {exc}")

        all_dirs = sorted(
            [p for p in folder.rglob("*") if p.is_dir() and not is_inside_protected(p)],
            key=lambda p: len(p.parts),
            reverse=True,
        )
        for d in all_dirs:
            try:
                if d.name == "__MACOSX":
                    shutil.rmtree(d, ignore_errors=True)
                    folders_removed += 1
                    continue
                if not any(d.iterdir()):
                    d.rmdir()
                    folders_removed += 1
            except OSError:
                pass

    duplicates_removed = deduplicate_music_dir(folder, preferred_format=preferred_format)
    tag_result = tag_music_dir(folder) if auto_tag else {"updated": 0, "errors": []}

    return {
        "zips_unpacked": zips_unpacked,
        "files_extracted": files_extracted,
        "files_moved_up": files_moved_up,
        "folders_removed": folders_removed,
        "duplicates_removed": duplicates_removed,
        "tags_updated": tag_result.get("updated", 0),
        "errors": errors + tag_result.get("errors", []),
    }


def cleanup_and_flatten_music_dir(music_dir: Path | None = None) -> dict[str, Any]:
    """
    Run configured automatic cleanup across music_dir AND each playlist folder
    while preserving playlist folders intact.
    """
    settings = db.get_settings()
    if music_dir is None:
        music_dir = Path(settings.get("music_dir") or db.DEFAULT_MUSIC_DIR)

    auto_extract_zips = settings.get("auto_extract_zips", "true").lower() == "true"
    flatten = settings.get("flatten_music_dir", "true").lower() == "true"
    preferred_format = settings.get("preferred_audio_format", "wav").lower()
    auto_tag = settings.get("auto_tag_audio", "true").lower() == "true"

    music_dir.mkdir(parents=True, exist_ok=True)

    # Protect all known playlist folders from being flattened/removed
    playlist_dirs: list[Path] = []
    for pl in db.list_playlists():
        pl_path = music_dir / pl["folder_name"]
        if pl_path.exists() and pl_path.is_dir():
            playlist_dirs.append(pl_path)

    protected = {p.resolve() for p in playlist_dirs}

    totals = _cleanup_single_folder(
        music_dir,
        protected_subdirs=protected,
        auto_extract_zips=auto_extract_zips,
        flatten=flatten,
        preferred_format=preferred_format,
        auto_tag=auto_tag,
    )

    for pl_dir in playlist_dirs:
        sub = _cleanup_single_folder(
            pl_dir,
            protected_subdirs=set(),
            auto_extract_zips=auto_extract_zips,
            flatten=flatten,
            preferred_format=preferred_format,
            auto_tag=auto_tag,
        )
        for k in (
            "zips_unpacked",
            "files_extracted",
            "files_moved_up",
            "folders_removed",
            "duplicates_removed",
            "tags_updated",
        ):
            totals[k] += sub[k]
        totals["errors"].extend(sub["errors"])

    return {"music_dir": str(music_dir), **totals}


TEXT_LINK_EXTENSIONS = {".txt", ".url", ".webloc", ".md", ".html", ".htm", ".rtf"}
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)
_SOCIAL_IGNORE_HOSTS = {
    "instagram.com",
    "tiktok.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "youtu.be",
    "spotify.com",
    "soundcloud.com",
}


def extract_link_from_zip(zip_path: Path) -> str | None:
    """
    Inspect small text/.url/.html files inside a zip (for DJ packs that upload a
    tiny zip containing a Dropbox/Google Drive/MEGA link due to gate file-size limits).
    """
    candidates: list[str] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir() or _is_junk_zip_entry(info.filename):
                    continue
                ext = Path(info.filename).suffix.lower()
                if ext not in TEXT_LINK_EXTENSIONS or info.file_size > 512 * 1024:
                    continue
                raw = zf.read(info).decode("utf-8", errors="ignore")
                for match in _URL_IN_TEXT_RE.findall(raw):
                    cleaned = match.rstrip(".,;:")
                    host = (urlparse(cleaned).hostname or "").lower()
                    if host.startswith("www."):
                        host = host[4:]
                    if not host or any(host == s or host.endswith("." + s) for s in _SOCIAL_IGNORE_HOSTS):
                        continue
                    candidates.append(cleaned)
    except Exception:
        return None

    if not candidates:
        return None

    # Prefer known file-hosting services first
    preferred_hosts = (
        "dropbox.com",
        "drive.google.com",
        "mega.nz",
        "wetransfer.com",
        "we.tl",
        "mediafire.com",
        "swisstransfer.com",
        "pixeldrain.com",
        "gofile.io",
        "box.com",
        "krakenfiles.com",
        "onedrive.live.com",
    )
    for url in candidates:
        host = (urlparse(url).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in preferred_hosts):
            return url
    return candidates[0]


def organize_file_for_track(
    source_path: Path,
    track_id: int,
    *,
    on_redirect_url: Any = None,
) -> tuple[bool, str, str | None]:
    """Move/unpack a downloaded file into the track's playlist folder (or music/ root) and mark downloaded."""
    track = db.get_track(track_id)
    if not track:
        return False, f"Track #{track_id} niet gevonden.", None

    if not source_path.exists():
        return False, f"Bestand bestaat niet meer: {source_path}", None

    settings = db.get_settings()
    target_dir = get_track_target_dir(track)
    auto_extract_zips = settings.get("auto_extract_zips", "true").lower() == "true"
    preferred_format = settings.get("preferred_audio_format", "wav").lower()
    auto_tag = settings.get("auto_tag_audio", "true").lower() == "true"

    # Unpack .zip files automatically when auto_extract_zips is enabled
    if source_path.suffix.lower() == ".zip" and auto_extract_zips:
        ok, extracted, msg = extract_zip_flat(
            source_path,
            target_dir,
            single_track_info=(track.get("artist"), track.get("title")),
            delete_zip_on_success=True,
        )
        if not ok:
            # Check if this is a pointer .zip containing a Dropbox/Drive/MEGA link in a .txt/.url file
            embedded_url = extract_link_from_zip(source_path)
            if embedded_url:
                try:
                    source_path.unlink()
                except OSError:
                    pass
                db.upsert_track(
                    track_url=track["track_url"],
                    raw_buy_url=embedded_url,
                    buy_label="Link uit zip",
                    scanned_detail=True,
                )
                host = (urlparse(embedded_url).hostname or embedded_url).replace("www.", "")
                link_msg = f"Downloadlink gevonden in zip ({host}) — geopend in Download-browser!"
                db.add_download_event(
                    track_id=track_id,
                    source_path=str(source_path),
                    target_path=embedded_url,
                    action="zip_redirect_link",
                    message=link_msg,
                )
                if callable(on_redirect_url):
                    try:
                        on_redirect_url(track_id, embedded_url)
                    except Exception:
                        pass
                return True, link_msg, f"REDIRECT:{embedded_url}"

            db.add_download_event(
                track_id=track_id,
                source_path=str(source_path),
                target_path=None,
                action="error",
                message=msg,
            )
            return False, msg, None

        saved_ref = (
            str(extracted[0])
            if len(extracted) == 1
            else f"{len(extracted)} bestanden in {target_dir}"
        )
        _record_track_files(
            track_id,
            extracted,
            playlist_id=track.get("playlist_id"),
            source_zip=source_path.name,
            fallback_artist=track.get("artist") if len(extracted) == 1 else None,
            append=True,
        )
        all_tf = db.list_track_files(track_id)
        all_paths = [f["file_path"] for f in all_tf] or [str(p) for p in extracted]
        db.update_track(
            track_id,
            status="gedownload",
            local_file_path=saved_ref,
            local_files=all_paths,
        )
        db.add_download_event(
            track_id=track_id,
            source_path=str(source_path),
            target_path=saved_ref,
            action="zip_extracted",
            message=msg,
        )
        return True, msg, saved_ref

    filename = build_track_filename(track.get("artist"), track.get("title"), source_path.suffix)
    should_write, to_remove = (
        _resolve_existing_duplicate(target_dir, filename, preferred_format)
        if source_path.suffix.lower() in AUDIO_EXTENSIONS
        else (True, [])
    )
    if not should_write:
        try:
            source_path.unlink()
        except OSError:
            pass
        existing_best = next(
            (
                p
                for p in target_dir.iterdir()
                if p.is_file() and _norm_stem(p.stem) == _norm_stem(Path(filename).stem)
            ),
            None,
        )
        saved_ref = str(existing_best) if existing_best else str(target_dir)
        db.update_track(
            track_id,
            status="gedownload",
            local_file_path=saved_ref,
            local_files=[saved_ref] if existing_best else None,
        )
        msg = f"Voorkeursformaat ({existing_best.name if existing_best else preferred_format}) bestond al; {source_path.name} overgeslagen."
        db.add_download_event(
            track_id=track_id,
            source_path=str(source_path),
            target_path=saved_ref,
            action="deduplicated",
            message=msg,
        )
        return True, msg, saved_ref

    target_path = _unique_destination(target_dir, filename)

    try:
        shutil.move(str(source_path), str(target_path))
    except Exception as exc:
        msg = f"Kon bestand niet verplaatsen: {exc}"
        db.add_download_event(
            track_id=track_id,
            source_path=str(source_path),
            target_path=None,
            action="error",
            message=msg,
        )
        return False, msg, None

    for old in to_remove:
        try:
            old.unlink()
        except OSError:
            pass

    if auto_tag and target_path.suffix.lower() in AUDIO_EXTENSIONS:
        ensure_audio_tags(target_path, fallback_artist=track.get("artist"))

    _record_track_files(
        track_id,
        [target_path],
        playlist_id=track.get("playlist_id"),
        source_zip="",
        fallback_artist=track.get("artist"),
        append=True,
    )
    all_tf = db.list_track_files(track_id)
    all_paths = [f["file_path"] for f in all_tf] or [str(target_path)]
    db.update_track(
        track_id,
        status="gedownload",
        local_file_path=str(target_path) if len(all_paths) == 1 else f"{len(all_paths)} bestanden",
        local_files=all_paths,
    )
    msg = f"Verplaatst naar {target_path.name} en gemarkeerd als gedownload."
    db.add_download_event(
        track_id=track_id,
        source_path=str(source_path),
        target_path=str(target_path),
        action="organized",
        message=msg,
    )
    return True, msg, str(target_path)


def download_direct_audio_track(track_id: int) -> tuple[bool, str, str | None]:
    """Download a direct audio URL (e.g. .mp3/.wav/.flac) straight into the music folder."""
    track = db.get_track(track_id)
    if not track:
        return False, "Track niet gevonden.", None

    url = track.get("decoded_url")
    if not url:
        return False, "Deze track heeft geen directe URL.", None

    settings = db.get_settings()
    target_dir = get_track_target_dir(track)

    ext = Path(url.split("?")[0]).suffix.lower()
    if ext not in AUDIO_EXTENSIONS:
        return False, "Deze link wijst niet direct naar een audiobestand. Open de link in je browser.", None

    filename = build_track_filename(track.get("artist"), track.get("title"), ext)
    target_path = _unique_destination(target_dir, filename)

    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as resp:
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/html" in ctype:
                return False, "URL gaf een webpagina terug i.p.v. audio. Open de link in je browser.", None
            with open(target_path, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    f.write(chunk)
    except Exception as exc:
        if target_path.exists():
            try:
                target_path.unlink()
            except OSError:
                pass
        return False, f"Direct downloaden mislukt: {exc}", None

    if settings.get("auto_tag_audio", "true").lower() == "true":
        ensure_audio_tags(target_path, fallback_artist=track.get("artist"))
    _record_track_files(
        track_id,
        [target_path],
        playlist_id=track.get("playlist_id"),
        source_zip="",
        fallback_artist=track.get("artist"),
        append=True,
    )
    all_tf = db.list_track_files(track_id)
    all_paths = [f["file_path"] for f in all_tf] or [str(target_path)]
    db.update_track(
        track_id,
        status="gedownload",
        local_file_path=str(target_path) if len(all_paths) == 1 else f"{len(all_paths)} bestanden",
        local_files=all_paths,
    )
    msg = f"Direct gedownload naar {target_path.name}."
    db.add_download_event(
        track_id=track_id,
        source_path=url,
        target_path=str(target_path),
        action="direct_download",
        message=msg,
    )
    return True, msg, str(target_path)


class _DownloadEventHandler(FileSystemEventHandler):
    def __init__(self, manager: "DownloadWatcherManager") -> None:
        super().__init__()
        self._manager = manager

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._manager.handle_candidate(Path(event.src_path))

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory and getattr(event, "dest_path", None):
            self._manager.handle_candidate(Path(event.dest_path))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._manager.handle_candidate(Path(event.src_path))


_MATCH_STOPWORDS = {
    "the",
    "and",
    "feat",
    "ft",
    "remix",
    "rmx",
    "edit",
    "edits",
    "mashup",
    "mashups",
    "bootleg",
    "mix",
    "free",
    "download",
    "official",
    "audio",
    "track",
    "extended",
    "short",
    "radio",
    "club",
    "original",
    "version",
    "vip",
    "pack",
    "vol",
    "pt",
    "part",
    "dj",
    "mp3",
    "wav",
    "flac",
    "zip",
}


def _tokenize_for_match(text: str) -> set[str]:
    low = (text or "").lower()
    # Combine volume/part markers ("vol. 1" -> "vol1", "pt.3" -> "pt3") so VOL.1 vs VOL.2 stay distinct
    low = re.sub(r"\b(vol|pt|part)[\s._-]*(\d+)\b", r"\1\2", low)
    tokens = re.findall(r"[a-z0-9]+", low)
    return {t for t in tokens if len(t) >= 2 and t not in _MATCH_STOPWORDS}


def _normalize_url_key(raw: str | None) -> tuple[str, str]:
    if not raw:
        return "", ""
    try:
        p = urlparse(raw.strip())
    except Exception:
        return "", ""
    host = (p.hostname or "").lower()
    for pref in ("www.", "m."):
        if host.startswith(pref):
            host = host[len(pref) :]
    path = (p.path or "").rstrip("/").lower()
    return host, path


def _urls_match(url_a: str | None, url_b: str | None) -> bool:
    ha, pa = _normalize_url_key(url_a)
    hb, pb = _normalize_url_key(url_b)
    if not ha or not hb or ha != hb:
        return False
    if pa == pb and pa != "":
        return True
    # Handle Droploud /gate/<uuid> redirecting to /track/<uuid>
    last_a = pa.rsplit("/", 1)[-1] if pa else ""
    last_b = pb.rsplit("/", 1)[-1] if pb else ""
    if last_a and last_a == last_b and len(last_a) >= 5:
        return True
    return False


def _extract_candidate_text_for_matching(path: Path) -> str:
    parts = [path.stem]
    if path.suffix.lower() == ".zip" and path.exists():
        try:
            with zipfile.ZipFile(path, "r") as zf:
                for info in zf.infolist()[:30]:
                    if not info.is_dir() and not _is_junk_zip_entry(info.filename):
                        parts.append(Path(info.filename).stem)
        except Exception:
            pass
    return " ".join(parts)


class DownloadWatcherManager:
    """
    Monitors the user's Downloads folder and supports parallel multi-tab downloads:
    - Tracks multiple open download pages simultaneously (open_tracks queue).
    - Layer 1: Exact tab-URL + filename match reported by the Chrome extension on download completion.
    - Layer 2: Watchdog fallback with fuzzy filename/zip-content matching against open tracks.
    """

    def __init__(self, on_redirect_url: Any = None) -> None:
        self._lock = threading.RLock()
        self._on_redirect_url = on_redirect_url
        self._observer: Observer | None = None
        self._watched_dir: Path | None = None
        self._open_tracks: dict[int, dict[str, Any]] = {}  # track_id -> {opened_url, opened_at}
        self._in_progress_files: set[str] = set()
        self._claimed_by_extension: set[str] = set()
        self._unmatched_files: deque[dict[str, Any]] = deque(maxlen=25)
        self._active_browser_downloads: list[dict[str, Any]] = []
        self._active_downloads_updated_at: float = 0.0
        self._recent_processed: dict[tuple[str, int], float] = {}
        self._last_notice: dict[str, Any] | None = None

    @staticmethod
    def _normalize_download_base_name(path: Path) -> str:
        stem = re.sub(r"\s*\(\d+\)\s*$", "", path.stem).strip().lower()
        return f"{stem}{path.suffix.lower()}"

    def _is_recent_duplicate(self, path: Path, window_sec: float = 90.0) -> bool:
        try:
            size = path.stat().st_size
        except OSError:
            return False
        if size <= 0:
            return False
        sig = (self._normalize_download_base_name(path), size)
        now = time.time()
        with self._lock:
            # Prune old entries
            expired = [k for k, ts in self._recent_processed.items() if now - ts > window_sec]
            for k in expired:
                self._recent_processed.pop(k, None)
            prev_ts = self._recent_processed.get(sig)
            return prev_ts is not None and (now - prev_ts) <= window_sec

    def _remember_processed(self, path: Path) -> None:
        try:
            size = path.stat().st_size
        except OSError:
            return
        if size <= 0:
            return
        sig = (self._normalize_download_base_name(path), size)
        with self._lock:
            self._recent_processed[sig] = time.time()

    def set_redirect_handler(self, handler: Any) -> None:
        self._on_redirect_url = handler

    def _handle_zip_redirect(self, track_id: int, new_url: str) -> None:
        # Keep the track in open_tracks with the newly discovered file-host URL
        self.add_open_track(track_id, opened_url=new_url)
        if callable(self._on_redirect_url):
            self._on_redirect_url(new_url)

    def start_or_reload(self) -> None:
        with self._lock:
            self.stop()
            settings = db.get_settings()
            if settings.get("watcher_enabled", "true").lower() != "true":
                return

            watch_path = Path(settings.get("downloads_dir") or Path.home() / "Downloads")
            if not watch_path.exists():
                return

            observer = Observer()
            handler = _DownloadEventHandler(self)
            observer.schedule(handler, str(watch_path), recursive=False)
            observer.daemon = True
            observer.start()
            self._observer = observer
            self._watched_dir = watch_path

    def stop(self) -> None:
        with self._lock:
            if self._observer is not None:
                try:
                    self._observer.stop()
                    self._observer.join(timeout=3.0)
                except Exception:
                    pass
                self._observer = None
                self._watched_dir = None

    def add_open_track(self, track_id: int, opened_url: str | None = None) -> dict[str, Any] | None:
        track = db.get_track(track_id)
        if not track:
            return None
        with self._lock:
            self._open_tracks[track_id] = {
                "opened_url": opened_url or track.get("decoded_url") or track.get("track_url") or "",
                "opened_at": time.time(),
            }
            return track

    def remove_open_track(self, track_id: int) -> None:
        with self._lock:
            self._open_tracks.pop(track_id, None)

    def report_tab_closed(
        self,
        *,
        tab_url: str | None = None,
        initial_url: str | None = None,
    ) -> dict[str, Any]:
        """Remove a track from open_tracks when the user closes its browser tab without downloading."""
        clean_urls = [u for u in (tab_url, initial_url) if u]
        if not clean_urls:
            return {"ok": True, "removed_track_id": None}

        with self._lock:
            open_snapshot = list(self._open_tracks.items())

        for tid, meta in open_snapshot:
            track = db.get_track(tid)
            track_urls = [meta.get("opened_url")]
            if track:
                track_urls.extend(
                    [
                        track.get("decoded_url"),
                        track.get("raw_buy_url"),
                        track.get("track_url"),
                    ]
                )
            if any(_urls_match(cu, tu) for cu in clean_urls for tu in track_urls):
                with self._lock:
                    self._open_tracks.pop(tid, None)
                return {"ok": True, "removed_track_id": tid}

        return {"ok": True, "removed_track_id": None}

    def clear_open_tracks(self) -> None:
        with self._lock:
            self._open_tracks.clear()

    def set_active_track(self, track_id: int | None) -> dict[str, Any] | None:
        """Backwards-compatible helper: None clears open tracks, int adds track to open queue."""
        if track_id is None:
            self.clear_open_tracks()
            return None
        return self.add_open_track(track_id)

    def update_active_browser_downloads(
        self, downloads: list[dict[str, Any]]
    ) -> dict[str, Any]:
        cleaned: list[dict[str, Any]] = []
        for item in downloads:
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("filename") or "").strip()
            name = Path(raw_name).name if raw_name else "Download"
            received = max(0, int(item.get("bytes_received") or 0))
            total = max(0, int(item.get("total_bytes") or 0))
            pct = item.get("percent")
            if pct is None and total > 0:
                pct = min(100, round((received / total) * 100))
            cleaned.append(
                {
                    "id": item.get("id"),
                    "name": name,
                    "filename": raw_name,
                    "bytes_received": received,
                    "total_bytes": total,
                    "percent": pct,
                    "paused": bool(item.get("paused")),
                }
            )
        with self._lock:
            self._active_browser_downloads = cleaned
            self._active_downloads_updated_at = time.time()
        return {"ok": True, "count": len(cleaned)}

    def get_active_browser_downloads(self) -> list[dict[str, Any]]:
        with self._lock:
            if (time.time() - self._active_downloads_updated_at) <= 12.0:
                return list(self._active_browser_downloads)
            return []

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            open_tracks: list[dict[str, Any]] = []
            stale_ids: list[int] = []
            for tid in list(self._open_tracks.keys()):
                t = db.get_track(tid)
                if t:
                    open_tracks.append(t)
                else:
                    stale_ids.append(tid)
            for tid in stale_ids:
                self._open_tracks.pop(tid, None)

            active_track = open_tracks[-1] if open_tracks else None
            valid_unmatched = [
                item for item in self._unmatched_files if Path(item["path"]).exists()
            ]
            # Auto-expire active downloads if extension hasn't reported in >12s (e.g. Chrome closed)
            active_dls = (
                list(self._active_browser_downloads)
                if (time.time() - self._active_downloads_updated_at) <= 12.0
                else []
            )
            return {
                "running": self._observer is not None and self._observer.is_alive(),
                "watched_dir": str(self._watched_dir) if self._watched_dir else None,
                "active_track_id": active_track["id"] if active_track else None,
                "active_track": active_track,
                "open_track_ids": [t["id"] for t in open_tracks],
                "open_tracks": open_tracks,
                "active_browser_downloads": active_dls,
                "unmatched_files": valid_unmatched,
                "last_notice": self._last_notice,
            }

    def _match_track_by_urls(self, candidate_urls: list[str]) -> int | None:
        clean_urls = [u for u in candidate_urls if u]
        if not clean_urls:
            return None

        with self._lock:
            open_snapshot = list(self._open_tracks.items())

        # 1. Check currently open tracks first (exact/slug URL match)
        for tid, meta in open_snapshot:
            track = db.get_track(tid)
            if not track:
                continue
            track_urls = [
                meta.get("opened_url"),
                track.get("decoded_url"),
                track.get("raw_buy_url"),
                track.get("track_url"),
            ]
            for cu in clean_urls:
                if any(_urls_match(cu, tu) for tu in track_urls):
                    return tid

        # 2. Fallback: check tracks with status 'nieuw' in DB for an exact decoded_url match
        for track in db.list_tracks(status="nieuw"):
            track_urls = [track.get("decoded_url"), track.get("raw_buy_url")]
            for cu in clean_urls:
                if any(_urls_match(cu, tu) for tu in track_urls):
                    return track["id"]

        return None

    def _score_track_for_tokens(
        self, file_tokens: set[str], track: dict[str, Any]
    ) -> tuple[int, float]:
        track_tokens = _tokenize_for_match(
            f"{track.get('artist') or ''} {track.get('title') or ''}"
        )
        if not file_tokens or not track_tokens:
            return 0, 0.0
        overlap = len(file_tokens & track_tokens)
        ratio = overlap / max(1, min(len(file_tokens), len(track_tokens)))
        return overlap, ratio

    def _find_strong_db_match(
        self,
        path: Path,
        *,
        preferred_ids: list[int] | None = None,
        exclude_tid: int | None = None,
    ) -> int | None:
        """
        Check if `path` has a strong, unambiguous filename match with a track in DB.
        Used as a safety cross-check so a file clearly named after Track B is never
        misassigned to Track A (e.g. after switching browser tabs while a download starts).
        """
        file_tokens = _tokenize_for_match(_extract_candidate_text_for_matching(path))
        if not file_tokens:
            return None

        pref_set = set(preferred_ids or [])
        all_tracks = [t for t in db.list_tracks() if t.get("status") != "verwijderd"]
        scored: list[tuple[int, float, int, int, int]] = []
        for track in all_tracks:
            tid = int(track["id"])
            if exclude_tid is not None and tid == exclude_tid:
                continue
            overlap, ratio = self._score_track_for_tokens(file_tokens, track)
            if overlap <= 0:
                continue
            is_open = 1 if tid in pref_set else 0
            is_nieuw = 1 if track.get("status") == "nieuw" else 0
            scored.append((overlap, ratio, is_open, is_nieuw, tid))

        if not scored:
            return None

        scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
        best_ov, best_ratio, best_open, _best_nieuw, best_tid = scored[0]
        second_ov = scored[1][0] if len(scored) > 1 else 0
        second_ratio = scored[1][1] if len(scored) > 1 else 0.0

        # Require a clear, decisive match
        strictly_better = best_ov > second_ov or (
            best_ov == second_ov and best_ratio >= second_ratio + 0.15
        )
        if not strictly_better:
            return None
        if best_ov >= 2 and best_ratio >= 0.45:
            return best_tid
        if best_open and best_ov >= 1 and best_ratio >= 0.5:
            return best_tid
        return None

    def _match_track_by_filename(self, path: Path, open_ids: list[int]) -> int | None:
        if not open_ids:
            return None

        file_tokens = _tokenize_for_match(_extract_candidate_text_for_matching(path))

        if len(open_ids) == 1:
            only_tid = open_ids[0]
            only_track = db.get_track(only_tid)
            if only_track and file_tokens:
                ov, _ratio = self._score_track_for_tokens(file_tokens, only_track)
                if ov == 0:
                    # Safety cross-check: if this filename clearly belongs to a DIFFERENT track
                    # in the DB (e.g. Goudvis VOL.1 while only Ratata is open), route it there!
                    better_tid = self._find_strong_db_match(
                        path, preferred_ids=open_ids, exclude_tid=only_tid
                    )
                    if better_tid is not None:
                        return better_tid
            return only_tid

        if not file_tokens:
            return None

        scored: list[tuple[int, float, int]] = []
        for tid in open_ids:
            track = db.get_track(tid)
            if not track:
                continue
            overlap, ratio = self._score_track_for_tokens(file_tokens, track)
            scored.append((overlap, ratio, tid))

        if not scored:
            return None

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        best_overlap, best_ratio, best_tid = scored[0]
        second_overlap = scored[1][0] if len(scored) > 1 else 0

        if (best_overlap >= 2 or (best_overlap >= 1 and best_ratio >= 0.5)) and best_overlap > second_overlap:
            return best_tid

        # If none of the open tracks matched well, check if another DB track is an exact strong match
        return self._find_strong_db_match(path, preferred_ids=open_ids)

    def report_browser_download(
        self,
        *,
        filename: str,
        tab_url: str | None = None,
        initial_url: str | None = None,
        download_url: str | None = None,
    ) -> dict[str, Any]:
        """Layer 1: Called by the Chrome extension immediately when a download completes."""
        path = Path(filename)
        if not path.exists():
            return {"ok": False, "matched": False, "message": "Bestand niet gevonden op schijf."}

        suffix = path.suffix.lower()
        if suffix in TEMP_SUFFIXES or suffix not in WATCHED_EXTENSIONS:
            return {"ok": True, "matched": False, "message": "Geen audiobestand of zip."}

        if self._is_recent_duplicate(path):
            try:
                path.unlink()
            except OSError:
                pass
            return {"ok": True, "matched": False, "duplicate": True, "message": f"Dubbele download overgeslagen: {path.name}"}

        key = str(path.resolve())
        with self._lock:
            open_ids = list(self._open_tracks.keys())

        candidate_urls = [u for u in (tab_url, initial_url, download_url) if u]
        matched_tid = self._match_track_by_urls(candidate_urls)

        # Cross-check URL match against filename: if the user switched tabs right as a
        # download started, Chrome may report the newly focused tab (e.g. Ratata) for a
        # file clearly named after another track (e.g. Goudvis VOL.1.zip).
        if matched_tid is not None:
            url_track = db.get_track(matched_tid)
            file_tokens = _tokenize_for_match(_extract_candidate_text_for_matching(path))
            if url_track and file_tokens:
                ov, _ratio = self._score_track_for_tokens(file_tokens, url_track)
                if ov == 0:
                    better_tid = self._find_strong_db_match(
                        path, preferred_ids=open_ids, exclude_tid=matched_tid
                    )
                    if better_tid is not None:
                        matched_tid = better_tid

        if matched_tid is None:
            matched_tid = self._match_track_by_filename(path, open_ids)

        if matched_tid is None:
            return {"ok": True, "matched": False, "message": "Geen matchende open track gevonden."}

        with self._lock:
            self._claimed_by_extension.add(key)

        t = threading.Thread(
            target=self._organize_claimed_file,
            args=(path, key, matched_tid),
            daemon=True,
            name="dl-ext-organizer",
        )
        t.start()
        return {"ok": True, "matched": True, "track_id": matched_tid}

    def _organize_claimed_file(self, path: Path, key: str, track_id: int) -> None:
        try:
            if not _wait_until_file_ready(path):
                return
            if self._is_recent_duplicate(path):
                try:
                    path.unlink()
                except OSError:
                    pass
                return
            self._remember_processed(path)
            ok, msg, target = organize_file_for_track(
                path, track_id, on_redirect_url=self._handle_zip_redirect
            )
            is_redirect = isinstance(target, str) and target.startswith("REDIRECT:")
            with self._lock:
                if ok and not is_redirect:
                    self._open_tracks.pop(track_id, None)
                    self._unmatched_files = deque(
                        [item for item in self._unmatched_files if item["path"] != str(path)],
                        maxlen=25,
                    )
                self._last_notice = {
                    "ok": ok,
                    "track_id": track_id,
                    "message": msg,
                    "target_path": target,
                    "timestamp": time.time(),
                }
        finally:
            with self._lock:
                self._claimed_by_extension.discard(key)

    def handle_candidate(self, path: Path) -> None:
        suffix = path.suffix.lower()
        if suffix in TEMP_SUFFIXES or suffix not in WATCHED_EXTENSIONS:
            return

        key = str(path.resolve()) if path.exists() else str(path)
        with self._lock:
            if key in self._in_progress_files or key in self._claimed_by_extension:
                return
            self._in_progress_files.add(key)

        t = threading.Thread(
            target=self._process_candidate, args=(path, key), daemon=True, name="dl-organizer"
        )
        t.start()

    def _process_candidate(self, path: Path, key: str) -> None:
        try:
            if not _wait_until_file_ready(path):
                return

            # Brief grace period so the Chrome extension's exact tab-URL report arrives first
            time.sleep(1.2)
            with self._lock:
                if key in self._claimed_by_extension:
                    return
            if not path.exists():
                return

            if self._is_recent_duplicate(path):
                try:
                    path.unlink()
                except OSError:
                    pass
                with self._lock:
                    self._last_notice = {
                        "ok": True,
                        "track_id": None,
                        "message": f"Dubbele download overgeslagen en opgeruimd: {path.name}",
                        "target_path": None,
                        "timestamp": time.time(),
                    }
                return

            settings = db.get_settings()
            auto_organize = settings.get("auto_organize", "true").lower() == "true"

            with self._lock:
                open_ids = list(self._open_tracks.keys())

            matched_tid = (
                self._match_track_by_filename(path, open_ids)
                if (auto_organize and open_ids)
                else None
            )

            if matched_tid is not None:
                self._remember_processed(path)
                ok, msg, target = organize_file_for_track(
                    path, matched_tid, on_redirect_url=self._handle_zip_redirect
                )
                is_redirect = isinstance(target, str) and target.startswith("REDIRECT:")
                with self._lock:
                    if ok and not is_redirect:
                        self._open_tracks.pop(matched_tid, None)
                    self._last_notice = {
                        "ok": ok,
                        "track_id": matched_tid,
                        "message": msg,
                        "target_path": target,
                        "timestamp": time.time(),
                    }
            else:
                with self._lock:
                    existing_paths = {item["path"] for item in self._unmatched_files}
                    str_path = str(path)
                    if str_path not in existing_paths and path.exists():
                        self._unmatched_files.appendleft(
                            {
                                "path": str_path,
                                "name": path.name,
                                "size_mb": round(path.stat().st_size / (1024 * 1024), 2),
                                "timestamp": time.time(),
                            }
                        )
                        db.add_download_event(
                            track_id=None,
                            source_path=str_path,
                            target_path=None,
                            action="detected",
                            message=f"Nieuw bestand gedetecteerd in Downloads: {path.name}",
                        )
        finally:
            with self._lock:
                self._in_progress_files.discard(key)

    def link_unmatched_file(self, file_path: str, track_id: int) -> tuple[bool, str, str | None]:
        path = Path(file_path)
        ok, msg, target = organize_file_for_track(
            path, track_id, on_redirect_url=self._handle_zip_redirect
        )
        is_redirect = isinstance(target, str) and target.startswith("REDIRECT:")
        if ok:
            with self._lock:
                self._unmatched_files = deque(
                    [item for item in self._unmatched_files if item["path"] != file_path],
                    maxlen=25,
                )
                if not is_redirect:
                    self._open_tracks.pop(track_id, None)
                self._last_notice = {
                    "ok": True,
                    "track_id": track_id,
                    "message": msg,
                    "target_path": target,
                    "timestamp": time.time(),
                }
        return ok, msg, target
