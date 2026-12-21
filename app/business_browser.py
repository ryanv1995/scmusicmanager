from __future__ import annotations

import json
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

from app import db

SOUNDCLOUD_HOME_URL = "https://soundcloud.com"


def _clear_stale_extension_sw_cache(profile_dir: Path) -> bool:
    """
    If Chrome's Secure Preferences still has an older cached Service Worker version
    than chrome_extension_autofill/manifest.json on disk, clear ONLY Default/Service Worker
    (never cookies, logins, or preferences) so Chrome loads the fresh background.js.
    """
    manifest_file = db.BASE_DIR / "chrome_extension_autofill" / "manifest.json"
    sec_prefs = profile_dir / "Default" / "Secure Preferences"
    sw_dir = profile_dir / "Default" / "Service Worker"
    if not manifest_file.is_file() or not sec_prefs.is_file() or not sw_dir.exists():
        return False

    try:
        disk_ver = str(json.loads(manifest_file.read_text(encoding="utf-8")).get("version") or "").strip()
        if not disk_ver:
            return False
        data = json.loads(sec_prefs.read_text(encoding="utf-8", errors="ignore"))
        exts = data.get("extensions", {}).get("settings", {})
        stale = False
        for info in exts.values():
            if not isinstance(info, dict):
                continue
            ext_path = str(info.get("path") or "").lower()
            if "chrome_extension_autofill" in ext_path:
                sw_ver = str(
                    (info.get("service_worker_registration_info") or {}).get("version") or ""
                ).strip()
                if sw_ver and sw_ver != disk_ver:
                    stale = True
                    break
        if stale:
            shutil.rmtree(sw_dir, ignore_errors=True)
            return True
    except Exception:
        return False
    return False


class BusinessBrowserManager:
    """
    Launches a genuine, unmodified Chrome/Edge browser instance using a
    completely isolated profile folder (data/chrome_profile_zakelijk).

    Because this is a real Chrome/Edge process (not Playwright-automated),
    SoundCloud, Google, Facebook, and Apple sign-in work natively, and all
    cookies/sessions stay strictly separated from the private SoundCloud account.
    Downloads go directly to the user's Downloads folder where the watcher
    automatically organizes them.
    """

    def __init__(self, on_download_saved: Callable[[Path], None] | None = None) -> None:
        self._on_download_saved = on_download_saved
        self._lock = threading.Lock()
        self._procs: list[subprocess.Popen[Any]] = []
        self._state: dict[str, Any] = {
            "browser_open": False,
            "profile_dir": str(db.PROFILE_ZAKELIJK_DIR),
            "last_url": None,
            "message": "Download-browser niet geopend.",
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            self._procs = [p for p in self._procs if p.poll() is None]
            self._state["browser_open"] = len(self._procs) > 0
            return dict(self._state)

    def _launch_url(self, url: str) -> tuple[bool, str]:
        exe, channel = db.find_system_browser()
        if not exe:
            return (
                False,
                "Geen Google Chrome of Microsoft Edge gevonden. Installeer Chrome of Edge.",
            )

        db.PROFILE_ZAKELIJK_DIR.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._procs = [p for p in self._procs if p.poll() is None]
            already_running = len(self._procs) > 0
        if not already_running:
            db.apply_quiet_chrome_prefs(db.PROFILE_ZAKELIJK_DIR)
            _clear_stale_extension_sw_cache(db.PROFILE_ZAKELIJK_DIR)

        settings = db.get_settings()
        mute_audio = settings.get("mute_business_browser", "true").lower() == "true"

        args = [
            exe,
            f"--user-data-dir={db.PROFILE_ZAKELIJK_DIR}",
            *db.QUIET_CHROME_FLAGS,
        ]
        if mute_audio:
            args.append("--mute-audio")
        args.append(url)
        try:
            proc = subprocess.Popen(args)
        except Exception as exc:
            return False, f"Kon Download-browser ({channel}) niet starten: {exc}"

        with self._lock:
            self._procs = [p for p in self._procs if p.poll() is None]
            self._procs.append(proc)
            self._state["browser_open"] = True
            self._state["last_url"] = url
            self._state["message"] = f"Geopend in echte Download {channel}-browser: {url}"

        return True, f"Geopend in Download-browser ({channel}): {url}"

    def open_login(self) -> tuple[bool, str]:
        return self._launch_url(SOUNDCLOUD_HOME_URL)

    def open_link(self, url: str) -> tuple[bool, str]:
        return self._launch_url(url)

    def close_browser(self) -> None:
        with self._lock:
            for p in self._procs:
                if p.poll() is None:
                    try:
                        p.terminate()
                    except Exception:
                        pass
            self._procs.clear()
            self._state["browser_open"] = False
            self._state["message"] = "Download-browser gesloten."
