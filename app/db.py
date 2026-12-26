from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.url_parser import classify_link, decode_gate_sc_url, extract_domain, sanitize_filename


def get_base_dir() -> Path:
    """
    Writable runtime directory:
    - Windows frozen (.exe): next to the .exe
    - macOS frozen (.app): ~/Library/Application Support/SCMusicManager (always writable outside .app bundle)
    - Development: project root
    """
    if getattr(sys, "frozen", False):
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "SCMusicManager"
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_resource_dir() -> Path:
    """Read-only bundled resources directory (sys._MEIPASS when frozen, project root in dev)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


BASE_DIR = get_base_dir()
RESOURCE_DIR = get_resource_dir()
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "tracks.db"
PROFILE_PREVIEW_DIR = DATA_DIR / "chrome_profile_preview"
PROFILE_DOWNLOAD_DIR = DATA_DIR / "chrome_profile_download"
BROWSER_PROFILE_DIR = PROFILE_PREVIEW_DIR
DEFAULT_MUSIC_DIR = (
    (Path.home() / "Music" / "SCMusicManager")
    if (getattr(sys, "frozen", False) and sys.platform == "darwin")
    else (BASE_DIR / "music")
)
DEFAULT_ARCHIVE_DIR = BASE_DIR / "archive"


QUIET_CHROME_FLAGS: list[str] = [
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-notifications",
    "--disable-features=Translate,TranslateUI,AutofillServerCommunication",
    "--disable-save-password-bubble",
    "--disable-session-crashed-bubble",
]


def _deep_merge(target: dict[str, Any], updates: dict[str, Any]) -> None:
    for key, val in updates.items():
        if isinstance(val, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], val)
        else:
            target[key] = val


def apply_quiet_chrome_prefs(profile_dir: Path) -> None:
    """
    Merge Chrome profile Preferences to suppress translation bars, notification prompts,
    save-password popups, and restore-pages bubbles — without touching logins or extensions.
    """
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_file = default_dir / "Preferences"

    data: dict[str, Any] = {}
    if prefs_file.is_file():
        try:
            loaded = json.loads(prefs_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            # Don't corrupt an unreadable preferences file
            return

    quiet_updates: dict[str, Any] = {
        "translate": {"enabled": False},
        "translate_whitelists": {},
        "credentials_enable_service": False,
        "autofill": {
            "profile_enabled": False,
            "credit_card_enabled": False,
        },
        "profile": {
            "exited_cleanly": True,
            "exit_type": "Normal",
            "password_manager_enabled": False,
            "password_manager_leak_detection": False,
            "default_content_setting_values": {
                "notifications": 2,        # Block site notification popups
                "geolocation": 2,          # Block location popups
                "automatic_downloads": 1,  # Allow multiple parallel downloads without prompt
            },
        },
        "browser": {
            "has_seen_welcome_page": True,
            "check_default_browser": False,
        },
    }

    _deep_merge(data, quiet_updates)
    try:
        prefs_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def find_system_browser() -> tuple[str | None, str | None]:
    """Return (executable_path, playwright_channel) for installed Chrome or Edge on Windows/macOS/Linux."""
    candidates: list[tuple[str, str]] = []
    if sys.platform == "darwin":
        candidates = [
            ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "chrome"),
            (str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"), "chrome"),
            ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "msedge"),
            (str(Path.home() / "Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"), "msedge"),
        ]
    elif sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "chrome"),
            (r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", "chrome"),
            (str(Path(local_app) / r"Google\Chrome\Application\chrome.exe"), "chrome"),
            (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "msedge"),
            (r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", "msedge"),
        ]
    else:
        for bin_name, chan in (("google-chrome", "chrome"), ("chromium", "chrome"), ("microsoft-edge", "msedge")):
            found = shutil.which(bin_name)
            if found:
                candidates.append((found, chan))

    for exe, channel in candidates:
        if exe and Path(exe).is_file():
            return exe, channel
    return None, None

VALID_STATUSES = {"nieuw", "gedownload", "betaald", "overgeslagen", "geen_link", "verwijderd"}

DEFAULT_SETTINGS: dict[str, str] = {
    "downloads_dir": str(Path.home() / "Downloads"),
    "music_dir": str(DEFAULT_MUSIC_DIR),
    "archive_deleted_files": "true",
    "archive_dir": str(DEFAULT_ARCHIVE_DIR),
    "auto_organize": "true",
    "auto_extract_zips": "true",
    "flatten_music_dir": "true",
    "preferred_audio_format": "wav",  # wav | flac | mp3 | keep_all
    "auto_tag_audio": "true",
    "sort_by_domain_folder": "false",
    "watcher_enabled": "true",
    "page_batch_size": "25",
    "scan_delay_ms": "1200",
    "scan_open_track_pages": "true",
    "autofill_name": "DJ",
    "autofill_email": "your@email.com",
    "autofill_comment": "yeah!",
    "autofill_enabled": "true",
    "auto_close_popup_tabs": "true",
    "auto_close_popup_seconds": "10",
    "auto_close_download_tab": "true",
    "minimize_browser_on_download": "true",
    "mute_business_browser": "true",
    "highlight_buttons": "true",
    "focus_auth_tab": "true",
    "block_duplicate_downloads": "true",
    "github_repo": "ryanv1995/scmusicmanager",
    "check_updates_on_start": "true",
}

_lock = threading.RLock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        conn = get_conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS playlists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL,
                    folder_name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS track_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    track_id INTEGER NOT NULL,
                    file_path TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    ext TEXT DEFAULT '',
                    size_bytes INTEGER DEFAULT 0,
                    artist TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    playlist_id INTEGER,
                    source_zip TEXT DEFAULT '',
                    is_deleted INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_track_files_track ON track_files(track_id);
                CREATE INDEX IF NOT EXISTS idx_track_files_playlist ON track_files(playlist_id);

                CREATE TABLE IF NOT EXISTS tracks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    track_url TEXT UNIQUE NOT NULL,
                    like_index INTEGER,
                    artist TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    artwork_url TEXT DEFAULT '',
                    raw_buy_url TEXT,
                    decoded_url TEXT,
                    buy_label TEXT,
                    domain TEXT,
                    link_type TEXT DEFAULT 'geen_link',
                    has_native_download INTEGER DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'nieuw',
                    playlist_id INTEGER,
                    local_file_path TEXT,
                    local_files_json TEXT,
                    notes TEXT DEFAULT '',
                    scanned_detail INTEGER DEFAULT 0,
                    downloaded_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_tracks_domain ON tracks(domain);
                CREATE INDEX IF NOT EXISTS idx_tracks_status ON tracks(status);
                CREATE INDEX IF NOT EXISTS idx_tracks_like_index ON tracks(like_index);

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS download_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    track_id INTEGER,
                    source_path TEXT NOT NULL,
                    target_path TEXT,
                    action TEXT NOT NULL,
                    message TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, value),
                )
            # Safe migrations for upgrading existing DBs
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(tracks)").fetchall()}
            if "downloaded_at" not in cols:
                conn.execute("ALTER TABLE tracks ADD COLUMN downloaded_at TEXT")
            if "playlist_id" not in cols:
                conn.execute("ALTER TABLE tracks ADD COLUMN playlist_id INTEGER")
            if "local_files_json" not in cols:
                conn.execute("ALTER TABLE tracks ADD COLUMN local_files_json TEXT")
            tf_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(track_files)").fetchall()
            }
            if "is_deleted" not in tf_cols:
                conn.execute("ALTER TABLE track_files ADD COLUMN is_deleted INTEGER DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tracks_playlist ON tracks(playlist_id)")
            conn.execute(
                "UPDATE tracks SET downloaded_at = updated_at "
                "WHERE status = 'gedownload' AND (downloaded_at IS NULL OR downloaded_at = '')"
            )
            # Backfill track_files for already-downloaded tracks that don't have subitems yet
            existing_tf_tracks = {
                r["track_id"] for r in conn.execute("SELECT DISTINCT track_id FROM track_files").fetchall()
            }
            dl_rows = conn.execute(
                "SELECT id, local_file_path, local_files_json, playlist_id, artist, title, downloaded_at, created_at "
                "FROM tracks WHERE local_file_path IS NOT NULL OR local_files_json IS NOT NULL"
            ).fetchall()
            for row in dl_rows:
                if row["id"] in existing_tf_tracks:
                    continue
                paths_to_add: list[str] = []
                if row["local_files_json"]:
                    try:
                        parsed = json.loads(row["local_files_json"])
                        if isinstance(parsed, list):
                            paths_to_add.extend(str(p) for p in parsed if p)
                    except Exception:
                        pass
                if row["local_file_path"] and row["local_file_path"] not in paths_to_add:
                    if Path(row["local_file_path"]).is_file():
                        paths_to_add.append(row["local_file_path"])
                for p_str in paths_to_add:
                    p = Path(p_str)
                    if not p.is_file():
                        continue
                    try:
                        sz = p.stat().st_size
                    except OSError:
                        sz = 0
                    conn.execute(
                        """
                        INSERT INTO track_files (
                            track_id, file_path, filename, ext, size_bytes,
                            artist, title, playlist_id, source_zip, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?)
                        """,
                        (
                            row["id"],
                            str(p),
                            p.name,
                            p.suffix.lower().lstrip("."),
                            sz,
                            row["artist"] or "",
                            row["title"] or p.stem,
                            row["playlist_id"],
                            row["downloaded_at"] or row["created_at"] or _utc_now(),
                        ),
                    )
            # Reclassify newly recognized gate domains & remove non-track SoundCloud footer links
            conn.execute(
                "UPDATE tracks SET link_type = 'gate' "
                "WHERE domain IN ('droploud.com', 'gaterush.me', 'laylo.com', 'show.co') "
                "AND link_type = 'overig'"
            )
            conn.execute(
                "DELETE FROM tracks WHERE track_url LIKE 'https://soundcloud.com/getstarted/%' "
                "OR track_url LIKE 'https://soundcloud.com/company/%'"
            )
            conn.commit()
        finally:
            conn.close()


def get_settings() -> dict[str, str]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            result = dict(DEFAULT_SETTINGS)
            for row in rows:
                result[row["key"]] = row["value"]
            return result
        finally:
            conn.close()


def update_settings(updates: dict[str, Any]) -> dict[str, str]:
    with _lock:
        conn = get_conn()
        try:
            for key, value in updates.items():
                if key in DEFAULT_SETTINGS:
                    str_val = str(value).lower() if isinstance(value, bool) else str(value)
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, str_val),
                    )
            conn.commit()
        finally:
            conn.close()
    return get_settings()


def upsert_track(
    *,
    track_url: str,
    like_index: int | None = None,
    artist: str = "",
    title: str = "",
    artwork_url: str = "",
    raw_buy_url: str | None = None,
    buy_label: str | None = None,
    has_native_download: bool = False,
    scanned_detail: bool = False,
) -> dict[str, Any]:
    now = _utc_now()
    decoded_url = decode_gate_sc_url(raw_buy_url)
    domain = extract_domain(decoded_url)
    if not domain and has_native_download:
        domain = "soundcloud.com"
    link_type = classify_link(decoded_url, has_native_sc_download=has_native_download)

    with _lock:
        conn = get_conn()
        try:
            existing = conn.execute(
                "SELECT * FROM tracks WHERE track_url = ?", (track_url,)
            ).fetchone()

            if existing:
                # Never overwrite a previously discovered link with NULL
                final_raw_buy = raw_buy_url if raw_buy_url else existing["raw_buy_url"]
                final_decoded = decoded_url if decoded_url else existing["decoded_url"]
                final_buy_label = buy_label if buy_label else existing["buy_label"]
                final_has_native = 1 if (has_native_download or existing["has_native_download"]) else 0
                final_domain = extract_domain(final_decoded)
                if not final_domain and final_has_native:
                    final_domain = "soundcloud.com"
                final_link_type = classify_link(
                    final_decoded, has_native_sc_download=bool(final_has_native)
                )

                # Preserve manual statuses (gedownload, betaald, overgeslagen)
                current_status = existing["status"]
                new_status = current_status
                if current_status in {"nieuw", "geen_link"}:
                    if final_decoded or final_has_native:
                        new_status = "nieuw"
                    elif scanned_detail:
                        new_status = "geen_link"

                conn.execute(
                    """
                    UPDATE tracks SET
                        like_index = COALESCE(?, like_index),
                        artist = CASE WHEN ? != '' THEN ? ELSE artist END,
                        title = CASE WHEN ? != '' THEN ? ELSE title END,
                        artwork_url = CASE WHEN ? != '' THEN ? ELSE artwork_url END,
                        raw_buy_url = ?,
                        decoded_url = ?,
                        buy_label = ?,
                        domain = ?,
                        link_type = ?,
                        has_native_download = ?,
                        status = ?,
                        scanned_detail = MAX(scanned_detail, ?),
                        updated_at = ?
                    WHERE track_url = ?
                    """,
                    (
                        like_index,
                        artist,
                        artist,
                        title,
                        title,
                        artwork_url,
                        artwork_url,
                        final_raw_buy,
                        final_decoded,
                        final_buy_label,
                        final_domain,
                        final_link_type,
                        final_has_native,
                        new_status,
                        1 if scanned_detail else 0,
                        now,
                        track_url,
                    ),
                )
            else:
                if scanned_detail and not decoded_url and not has_native_download:
                    initial_status = "geen_link"
                else:
                    initial_status = "nieuw"

                conn.execute(
                    """
                    INSERT INTO tracks (
                        track_url, like_index, artist, title, artwork_url,
                        raw_buy_url, decoded_url, buy_label, domain, link_type,
                        has_native_download, status, scanned_detail, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        track_url,
                        like_index,
                        artist,
                        title,
                        artwork_url,
                        raw_buy_url,
                        decoded_url,
                        buy_label,
                        domain,
                        link_type,
                        1 if has_native_download else 0,
                        initial_status,
                        1 if scanned_detail else 0,
                        now,
                        now,
                    ),
                )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM tracks WHERE track_url = ?", (track_url,)
            ).fetchone()
            return dict(row)
        finally:
            conn.close()


def get_track(track_id: int) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            row = conn.execute(
                "SELECT t.*, p.name AS playlist_name, p.folder_name AS playlist_folder "
                "FROM tracks t LEFT JOIN playlists p ON p.id = t.playlist_id "
                "WHERE t.id = ?",
                (track_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_track_by_url(track_url: str) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM tracks WHERE track_url = ?", (track_url,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def list_tracks(
    *,
    domain: str | None = None,
    playlist_id: int | None = None,
    status: str | None = None,
    link_type: str | None = None,
    search: str | None = None,
    only_with_link: bool = False,
    sort_by: str = "like_index",
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if domain:
        dom_vals = [v.strip() for v in domain.split(",") if v.strip()]
        if dom_vals:
            has_none = "__none__" in dom_vals
            real_doms = [v for v in dom_vals if v != "__none__"]
            sub_clauses: list[str] = []
            if has_none:
                sub_clauses.append("(t.domain IS NULL OR t.domain = '')")
            if real_doms:
                ph = ",".join("?" for _ in real_doms)
                sub_clauses.append(f"t.domain IN ({ph})")
                params.extend(real_doms)
            if sub_clauses:
                clauses.append(f"({' OR '.join(sub_clauses)})")

    if playlist_id is not None:
        clauses.append(
            "(t.playlist_id = ? OR EXISTS (SELECT 1 FROM track_files tf WHERE tf.track_id = t.id AND tf.playlist_id = ?))"
        )
        params.extend([playlist_id, playlist_id])

    if status and status != "all":
        st_vals = [v.strip() for v in status.split(",") if v.strip() and v.strip() != "all"]
        if st_vals:
            ph = ",".join("?" for _ in st_vals)
            clauses.append(f"t.status IN ({ph})")
            params.extend(st_vals)
        else:
            clauses.append("t.status != 'verwijderd'")
    else:
        clauses.append("t.status != 'verwijderd'")

    if link_type and link_type != "all":
        lt_vals = [v.strip() for v in link_type.split(",") if v.strip() and v.strip() != "all"]
        if lt_vals:
            ph = ",".join("?" for _ in lt_vals)
            clauses.append(f"t.link_type IN ({ph})")
            params.extend(lt_vals)

    if only_with_link:
        clauses.append("(t.decoded_url IS NOT NULL OR t.has_native_download = 1)")

    if search:
        like_pat = f"%{search.strip()}%"
        clauses.append(
            "(t.artist LIKE ? OR t.title LIKE ? OR t.domain LIKE ? OR t.decoded_url LIKE ? OR t.notes LIKE ? OR p.name LIKE ?)"
        )
        params.extend([like_pat, like_pat, like_pat, like_pat, like_pat, like_pat])

    order_map = {
        "like_index": "COALESCE(t.like_index, 999999) ASC, t.id ASC",
        "domain": "CASE WHEN t.domain IS NULL THEN 1 ELSE 0 END ASC, t.domain ASC, COALESCE(t.like_index, 999999) ASC",
        "artist": "LOWER(t.artist) ASC, LOWER(t.title) ASC",
        "status": "t.status ASC, COALESCE(t.like_index, 999999) ASC",
        "created_at": "t.created_at DESC, t.id DESC",
        "downloaded_at": "CASE WHEN t.downloaded_at IS NULL THEN 1 ELSE 0 END ASC, t.downloaded_at DESC, t.id DESC",
        "updated_at": "t.updated_at DESC",
    }
    order_sql = order_map.get(sort_by, order_map["like_index"])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        f"SELECT t.*, p.name AS playlist_name, p.folder_name AS playlist_folder "
        f"FROM tracks t LEFT JOIN playlists p ON p.id = t.playlist_id "
        f"{where_sql} ORDER BY {order_sql}"
    )

    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(sql, params).fetchall()
            tracks = [dict(r) for r in rows]
            if tracks:
                t_ids = [t["id"] for t in tracks]
                placeholders = ",".join("?" for _ in t_ids)
                file_rows = conn.execute(
                    f"""
                    SELECT tf.*, p.name AS playlist_name, p.folder_name AS playlist_folder
                    FROM track_files tf
                    LEFT JOIN playlists p ON p.id = tf.playlist_id
                    WHERE tf.track_id IN ({placeholders})
                    ORDER BY LOWER(tf.filename) ASC, tf.id ASC
                    """,
                    t_ids,
                ).fetchall()
                by_track: dict[int, list[dict[str, Any]]] = {}
                for fr in file_rows:
                    item = dict(fr)
                    item["exists_on_disk"] = Path(item["file_path"]).is_file()
                    by_track.setdefault(item["track_id"], []).append(item)
                for t in tracks:
                    t["files"] = by_track.get(t["id"], [])
            return tracks
        finally:
            conn.close()


def update_track(
    track_id: int,
    *,
    status: str | None = None,
    artist: str | None = None,
    title: str | None = None,
    notes: str | None = None,
    local_file_path: str | None = None,
    local_files: list[str] | None = None,
    playlist_id: int | None = None,
    clear_playlist: bool = False,
    download_url: str | None = None,
    update_download_url: bool = False,
) -> dict[str, Any] | None:
    updates: list[str] = []
    params: list[Any] = []

    now = _utc_now()
    if update_download_url:
        raw_in = (download_url or "").strip()
        existing = get_track(track_id)
        if not existing:
            return None
        if raw_in:
            if not raw_in.lower().startswith(("http://", "https://")):
                raw_in = f"https://{raw_in}"
            decoded = decode_gate_sc_url(raw_in) or raw_in
            dom = extract_domain(decoded)
            ltype = classify_link(decoded, bool(existing.get("has_native_download")))
            updates.extend(
                [
                    "raw_buy_url = ?",
                    "decoded_url = ?",
                    "domain = ?",
                    "link_type = ?",
                    "scanned_detail = 1",
                ]
            )
            params.extend([raw_in, decoded, dom, ltype])
            if status is None and existing.get("status") == "geen_link":
                status = "nieuw"
        else:
            has_native = bool(existing.get("has_native_download"))
            updates.extend(
                [
                    "raw_buy_url = NULL",
                    "decoded_url = NULL",
                    "domain = NULL",
                    "link_type = ?",
                ]
            )
            params.append("native_sc" if has_native else "none")
            if status is None and existing.get("status") == "nieuw" and not has_native:
                status = "geen_link"

    if status is not None:
        if status not in VALID_STATUSES:
            raise ValueError(f"Ongeldige status: {status}")
        updates.append("status = ?")
        params.append(status)
        if status == "gedownload":
            updates.append("downloaded_at = ?")
            params.append(now)
        elif status == "nieuw":
            updates.append("downloaded_at = NULL")

    if artist is not None:
        updates.append("artist = ?")
        params.append(artist.strip())

    if title is not None:
        updates.append("title = ?")
        params.append(title.strip())

    if notes is not None:
        updates.append("notes = ?")
        params.append(notes)

    if local_file_path is not None:
        updates.append("local_file_path = ?")
        params.append(local_file_path)

    if local_files is not None:
        updates.append("local_files_json = ?")
        params.append(json.dumps(local_files))

    if clear_playlist:
        updates.append("playlist_id = NULL")
    elif playlist_id is not None:
        updates.append("playlist_id = ?")
        params.append(playlist_id)

    if not updates:
        return get_track(track_id)

    updates.append("updated_at = ?")
    params.append(now)
    params.append(track_id)

    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                f"UPDATE tracks SET {', '.join(updates)} WHERE id = ?", params
            )
            conn.commit()
            row = conn.execute(
                "SELECT t.*, p.name AS playlist_name, p.folder_name AS playlist_folder "
                "FROM tracks t LEFT JOIN playlists p ON p.id = t.playlist_id "
                "WHERE t.id = ?",
                (track_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_track_local_files(track: dict[str, Any]) -> list[Path]:
    """Return all existing local file Paths stored for a track."""
    paths: list[Path] = []
    seen: set[str] = set()

    raw_json = track.get("local_files_json")
    if raw_json:
        try:
            items = json.loads(raw_json)
            if isinstance(items, list):
                for item in items:
                    p = Path(str(item))
                    if p.is_file() and str(p) not in seen:
                        seen.add(str(p))
                        paths.append(p)
        except Exception:
            pass

    single = track.get("local_file_path")
    if single:
        p = Path(str(single))
        if p.is_file() and str(p) not in seen:
            seen.add(str(p))
            paths.append(p)

    return paths


# ---------- Playlists CRUD ----------


def list_playlists() -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                """
                SELECT
                    p.id,
                    p.name,
                    p.folder_name,
                    p.created_at,
                    (
                        SELECT COUNT(DISTINCT t.id)
                        FROM tracks t
                        WHERE (t.playlist_id = p.id AND t.status != 'verwijderd')
                           OR EXISTS (
                               SELECT 1 FROM track_files tf
                               WHERE tf.track_id = t.id AND tf.playlist_id = p.id AND COALESCE(tf.is_deleted, 0) = 0
                           )
                    ) AS total,
                    (
                        SELECT COUNT(DISTINCT t.id)
                        FROM tracks t
                        WHERE t.status = 'nieuw' AND t.playlist_id = p.id
                    ) AS nieuw,
                    (
                        SELECT COUNT(DISTINCT t.id)
                        FROM tracks t
                        WHERE t.status = 'gedownload'
                          AND (t.playlist_id = p.id
                               OR EXISTS (
                                   SELECT 1 FROM track_files tf
                                   WHERE tf.track_id = t.id AND tf.playlist_id = p.id AND COALESCE(tf.is_deleted, 0) = 0
                               ))
                    ) AS gedownload
                FROM playlists p
                ORDER BY LOWER(p.name) ASC
                """
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "folder_name": r["folder_name"],
                    "created_at": r["created_at"],
                    "total": r["total"] or 0,
                    "nieuw": r["nieuw"] or 0,
                    "gedownload": r["gedownload"] or 0,
                }
                for r in rows
            ]
        finally:
            conn.close()


def get_playlist(playlist_id: int) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def create_playlist(name: str) -> dict[str, Any]:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Playlistnaam mag niet leeg zijn.")
    folder_name = sanitize_filename(clean_name, max_length=80)
    now = _utc_now()

    with _lock:
        conn = get_conn()
        try:
            existing = conn.execute(
                "SELECT id FROM playlists WHERE LOWER(name) = LOWER(?) OR LOWER(folder_name) = LOWER(?)",
                (clean_name, folder_name),
            ).fetchone()
            if existing:
                raise ValueError(f"Playlist '{clean_name}' bestaat al.")
            cur = conn.execute(
                "INSERT INTO playlists (name, folder_name, created_at) VALUES (?, ?, ?)",
                (clean_name, folder_name, now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM playlists WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)
        finally:
            conn.close()


def rename_playlist(playlist_id: int, new_name: str) -> dict[str, Any] | None:
    clean_name = new_name.strip()
    if not clean_name:
        raise ValueError("Playlistnaam mag niet leeg zijn.")
    new_folder = sanitize_filename(clean_name, max_length=80)

    with _lock:
        conn = get_conn()
        try:
            conflict = conn.execute(
                "SELECT id FROM playlists WHERE id != ? AND (LOWER(name) = LOWER(?) OR LOWER(folder_name) = LOWER(?))",
                (playlist_id, clean_name, new_folder),
            ).fetchone()
            if conflict:
                raise ValueError(f"Playlist '{clean_name}' bestaat al.")
            conn.execute(
                "UPDATE playlists SET name = ?, folder_name = ? WHERE id = ?",
                (clean_name, new_folder, playlist_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def delete_playlist(playlist_id: int) -> bool:
    with _lock:
        conn = get_conn()
        try:
            conn.execute("UPDATE tracks SET playlist_id = NULL WHERE playlist_id = ?", (playlist_id,))
            conn.execute("UPDATE track_files SET playlist_id = NULL WHERE playlist_id = ?", (playlist_id,))
            cur = conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def delete_track(track_id: int) -> bool:
    with _lock:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM track_files WHERE track_id = ?", (track_id,))
            cur = conn.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---------- Track Files (Subitems) CRUD ----------


def replace_track_files(
    track_id: int,
    files_info: list[dict[str, Any]],
    *,
    append: bool = False,
) -> list[dict[str, Any]]:
    """Store extracted/downloaded subitem files for a track."""
    now = _utc_now()
    with _lock:
        conn = get_conn()
        try:
            if not append:
                conn.execute("DELETE FROM track_files WHERE track_id = ?", (track_id,))
            existing_paths = {
                r["file_path"]
                for r in conn.execute(
                    "SELECT file_path FROM track_files WHERE track_id = ?", (track_id,)
                ).fetchall()
            }
            for f in files_info:
                fpath = str(f["file_path"])
                if fpath in existing_paths:
                    continue
                existing_paths.add(fpath)
                p = Path(fpath)
                size_bytes = f.get("size_bytes")
                if size_bytes is None:
                    try:
                        size_bytes = p.stat().st_size if p.is_file() else 0
                    except OSError:
                        size_bytes = 0
                conn.execute(
                    """
                    INSERT INTO track_files (
                        track_id, file_path, filename, ext, size_bytes,
                        artist, title, playlist_id, source_zip, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        track_id,
                        fpath,
                        f.get("filename") or p.name,
                        (f.get("ext") or p.suffix.lower().lstrip(".")),
                        int(size_bytes or 0),
                        (f.get("artist") or "").strip(),
                        (f.get("title") or p.stem).strip(),
                        f.get("playlist_id"),
                        (f.get("source_zip") or "").strip(),
                        now,
                    ),
                )
            conn.commit()
            return list_track_files(track_id)
        finally:
            conn.close()


def list_track_files(track_id: int) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                """
                SELECT tf.*, p.name AS playlist_name, p.folder_name AS playlist_folder
                FROM track_files tf
                LEFT JOIN playlists p ON p.id = tf.playlist_id
                WHERE tf.track_id = ?
                ORDER BY LOWER(tf.filename) ASC, tf.id ASC
                """,
                (track_id,),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["exists_on_disk"] = Path(d["file_path"]).is_file()
                result.append(d)
            return result
        finally:
            conn.close()


def get_track_file(file_id: int) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            row = conn.execute(
                """
                SELECT tf.*, p.name AS playlist_name, p.folder_name AS playlist_folder
                FROM track_files tf
                LEFT JOIN playlists p ON p.id = tf.playlist_id
                WHERE tf.id = ?
                """,
                (file_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def list_files_in_playlist(playlist_id: int) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM track_files WHERE playlist_id = ?", (playlist_id,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def update_track_file(
    file_id: int,
    *,
    file_path: str | None = None,
    filename: str | None = None,
    artist: str | None = None,
    title: str | None = None,
    playlist_id: int | None = None,
    clear_playlist: bool = False,
    is_deleted: bool | None = None,
) -> dict[str, Any] | None:
    updates: list[str] = []
    params: list[Any] = []
    if file_path is not None:
        updates.append("file_path = ?")
        params.append(file_path)
    if filename is not None:
        updates.append("filename = ?")
        params.append(filename)
    if artist is not None:
        updates.append("artist = ?")
        params.append(artist.strip())
    if title is not None:
        updates.append("title = ?")
        params.append(title.strip())
    if clear_playlist:
        updates.append("playlist_id = NULL")
    elif playlist_id is not None:
        updates.append("playlist_id = ?")
        params.append(playlist_id)
    if is_deleted is not None:
        updates.append("is_deleted = ?")
        params.append(1 if is_deleted else 0)
    if not updates:
        return get_track_file(file_id)

    params.append(file_id)
    with _lock:
        conn = get_conn()
        try:
            conn.execute(f"UPDATE track_files SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()
            return get_track_file(file_id)
        finally:
            conn.close()


def delete_track_file_record(file_id: int) -> bool:
    """Remove a track_files database entry without deleting any file on disk."""
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("DELETE FROM track_files WHERE id = ?", (file_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def list_all_linked_file_paths() -> dict[str, list[dict[str, Any]]]:
    """
    Return mapping of normalized lowercase file_path -> list of owner track dicts
    covering both track_files subitems and legacy tracks.local_file_path/local_files_json.
    """
    with _lock:
        conn = get_conn()
        try:
            result: dict[str, list[dict[str, Any]]] = {}

            def _record(fp: str | None, track_id: int, artist: str, title: str) -> None:
                if not fp:
                    return
                p = Path(fp)
                try:
                    norm = str(p.resolve()).lower()
                except OSError:
                    norm = str(fp).lower()
                label = f"{artist} - {title}".strip(" -") if (artist or title) else f"Track #{track_id}"
                owners = result.setdefault(norm, [])
                if not any(o["track_id"] == track_id for o in owners):
                    owners.append(
                        {
                            "track_id": track_id,
                            "artist": artist,
                            "title": title,
                            "label": label,
                        }
                    )

            rows = conn.execute(
                """
                SELECT tf.track_id, tf.file_path, COALESCE(t.artist, '') AS artist, COALESCE(t.title, '') AS title
                FROM track_files tf
                JOIN tracks t ON t.id = tf.track_id
                """
            ).fetchall()
            for r in rows:
                _record(r["file_path"], int(r["track_id"]), r["artist"], r["title"])

            # Also include any legacy tracks.local_file_path / local_files_json pointing to real files
            t_rows = conn.execute(
                "SELECT id, artist, title, local_file_path, local_files_json FROM tracks "
                "WHERE local_file_path IS NOT NULL OR local_files_json IS NOT NULL"
            ).fetchall()
            for tr in t_rows:
                tid = int(tr["id"])
                artist = tr["artist"] or ""
                title = tr["title"] or ""
                if tr["local_file_path"] and Path(tr["local_file_path"]).is_file():
                    _record(tr["local_file_path"], tid, artist, title)
                if tr["local_files_json"]:
                    try:
                        items = json.loads(tr["local_files_json"])
                        if isinstance(items, list):
                            for item in items:
                                if item and Path(str(item)).is_file():
                                    _record(str(item), tid, artist, title)
                    except Exception:
                        pass

            return result
        finally:
            conn.close()


def get_domain_summary() -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                """
                SELECT
                    COALESCE(domain, '__none__') AS domain,
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'nieuw' THEN 1 ELSE 0 END) AS nieuw,
                    SUM(CASE WHEN status = 'gedownload' THEN 1 ELSE 0 END) AS gedownload,
                    SUM(CASE WHEN status = 'betaald' THEN 1 ELSE 0 END) AS betaald,
                    SUM(CASE WHEN status = 'overgeslagen' THEN 1 ELSE 0 END) AS overgeslagen,
                    MAX(link_type) AS link_type
                FROM tracks
                GROUP BY COALESCE(domain, '__none__')
                ORDER BY
                    CASE WHEN domain IS NULL THEN 1 ELSE 0 END ASC,
                    total DESC,
                    domain ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def get_stats() -> dict[str, int]:
    with _lock:
        conn = get_conn()
        try:
            row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN status != 'verwijderd' THEN 1 ELSE 0 END) AS total,
                    SUM(CASE WHEN status != 'verwijderd' AND (decoded_url IS NOT NULL OR has_native_download = 1) THEN 1 ELSE 0 END) AS with_link,
                    SUM(CASE WHEN scanned_detail = 1 THEN 1 ELSE 0 END) AS scanned_detail,
                    SUM(CASE WHEN status = 'nieuw' THEN 1 ELSE 0 END) AS nieuw,
                    SUM(CASE WHEN status = 'gedownload' THEN 1 ELSE 0 END) AS gedownload,
                    SUM(CASE WHEN status = 'betaald' THEN 1 ELSE 0 END) AS betaald,
                    SUM(CASE WHEN status = 'overgeslagen' THEN 1 ELSE 0 END) AS overgeslagen,
                    SUM(CASE WHEN status = 'geen_link' THEN 1 ELSE 0 END) AS geen_link,
                    SUM(CASE WHEN status = 'verwijderd' THEN 1 ELSE 0 END) AS verwijderd,
                    COUNT(DISTINCT domain) AS unique_domains
                FROM tracks
                """
            ).fetchone()
            return {k: (row[k] or 0) for k in row.keys()}
        finally:
            conn.close()


def add_download_event(
    *,
    track_id: int | None,
    source_path: str,
    target_path: str | None,
    action: str,
    message: str = "",
) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO download_events (track_id, source_path, target_path, action, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (track_id, source_path, target_path, action, message, _utc_now()),
            )
            conn.commit()
        finally:
            conn.close()


def list_download_events(limit: int = 30) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                """
                SELECT e.*, t.artist, t.title
                FROM download_events e
                LEFT JOIN tracks t ON t.id = e.track_id
                ORDER BY e.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
