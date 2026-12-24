from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import APP_VERSION
from scripts.build_assets import create_app_icon, create_version_info

RELEASES_DIST_DIR = ROOT / "releases" / "dist"
WORK_DIR = ROOT / "build"
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
APP_BUNDLE_NAME = f"SCMusicManager_v{APP_VERSION}" + ("_macOS" if IS_MAC else "")


def _sanitize_release_defaults(target_dist: Path) -> None:
    """Replace local dev defaults with clean placeholders inside the distributable build."""
    candidates = [
        target_dist / "chrome_extension_autofill" / "config.js",
        target_dist / "chrome_extension_autofill" / "background.js",
        target_dist / "chrome_extension_autofill" / "content.js",
        target_dist / "_internal" / "chrome_extension_autofill" / "config.js",
        target_dist / "_internal" / "chrome_extension_autofill" / "background.js",
        target_dist / "_internal" / "chrome_extension_autofill" / "content.js",
        target_dist / "_internal" / "app" / "static" / "index.html",
    ]
    email_rx = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
    path_rx = re.compile(r"[A-Za-z]:\\[^<\"'\r\n]*chrome_extension_autofill")
    for f in candidates:
        if not f.is_file():
            continue
        txt = f.read_text(encoding="utf-8")
        txt = email_rx.sub("your@email.com", txt)
        txt = path_rx.sub(r"...\\chrome_extension_autofill", txt)
        txt = re.sub(r'("name"\s*:\s*")[^"]+(")', r'\g<1>DJ\g<2>', txt)
        txt = re.sub(r'(\bname\s*:\s*")[^"]+(")', r'\g<1>DJ\g<2>', txt)
        txt = re.sub(r'(id="setAutofillName"[^>]*placeholder=")[^"]+(")', r'\g<1>Your Name\g<2>', txt)
        f.write_text(txt, encoding="utf-8")


def main() -> None:
    ico_path = create_app_icon()
    png_path = ROOT / "assets" / "app.png"
    ver_path = create_version_info() if IS_WIN else None
    data_sep = ";" if IS_WIN else ":"

    RELEASES_DIST_DIR.mkdir(parents=True, exist_ok=True)
    target_dist = RELEASES_DIST_DIR / APP_BUNDLE_NAME
    if target_dist.exists():
        shutil.rmtree(target_dist, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--distpath",
        str(RELEASES_DIST_DIR),
        "--workpath",
        str(WORK_DIR),
        "--specpath",
        str(WORK_DIR),
        "--windowed" if IS_MAC else "--noconsole",
        "--name",
        "SCMusicManager",
        "--icon",
        str(ico_path if IS_WIN else png_path),
        # Bundle frontend static assets, icon, and extension template
        "--add-data",
        f"{ROOT / 'app' / 'static'}{data_sep}app/static",
        "--add-data",
        f"{ROOT / 'assets'}{data_sep}assets",
        "--add-data",
        f"{ROOT / 'chrome_extension_autofill'}{data_sep}chrome_extension_autofill",
        # Hidden imports commonly missed in frozen Uvicorn/FastAPI/Playwright/Mutagen apps
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.http.h11_impl",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "pystray._win32" if IS_WIN else "pystray._darwin",
        "--hidden-import",
        "playwright.sync_api",
        "--hidden-import",
        "tkinter",
        "--hidden-import",
        "tkinter.filedialog",
        "--collect-all",
        "playwright",
        "--collect-submodules",
        "mutagen",
        "--collect-submodules",
        "watchdog",
    ]
    if IS_WIN and ver_path is not None:
        cmd.extend(["--version-file", str(ver_path)])
    if IS_MAC:
        cmd.extend(["--osx-bundle-identifier", "com.arvemedia.scmusicmanager"])
    cmd.append(str(ROOT / "run.py"))

    platform_label = "macOS (.app)" if IS_MAC else "Windows (.exe)"
    print(f"Building {platform_label} with PyInstaller...")
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode != 0:
        sys.exit(result.returncode)

    if IS_MAC:
        target_dist.mkdir(parents=True, exist_ok=True)
        built_app = RELEASES_DIST_DIR / "SCMusicManager.app"
        if built_app.exists():
            shutil.move(str(built_app), str(target_dist / "SCMusicManager.app"))
        built_dir = RELEASES_DIST_DIR / "SCMusicManager"
        if built_dir.exists():
            shutil.rmtree(built_dir, ignore_errors=True)
    else:
        built_dir = RELEASES_DIST_DIR / "SCMusicManager"
        if built_dir.exists():
            if target_dist.exists():
                shutil.rmtree(target_dist)
            built_dir.rename(target_dist)

    # Place chrome_extension_autofill directly next to the executable/.app for easy Chrome loading
    ext_dest = target_dist / "chrome_extension_autofill"
    if ext_dest.exists():
        shutil.rmtree(ext_dest)
    shutil.copytree(ROOT / "chrome_extension_autofill", ext_dest)

    # Sanitize personal defaults inside the release bundle
    _sanitize_release_defaults(target_dist)

    # Create empty music/ folder next to the Windows .exe as a clean starting point
    if not IS_MAC:
        (target_dist / "music").mkdir(exist_ok=True)

    # Clean up temporary PyInstaller work directory so workspace stays clean
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR, ignore_errors=True)

    output_item = target_dist / ("SCMusicManager.app" if IS_MAC else "SCMusicManager.exe")
    print(f"\nBuild voltooid: {output_item}")


if __name__ == "__main__":
    main()
