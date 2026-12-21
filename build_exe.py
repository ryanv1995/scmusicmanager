from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from app import APP_VERSION
from build_assets import create_app_icon, create_version_info

ROOT = Path(__file__).resolve().parent
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build"
APP_BUNDLE_NAME = f"SCMusicManager_v{APP_VERSION}"


def main() -> None:
    ico_path = create_app_icon()
    ver_path = create_version_info()

    # Clean previous build outputs for this version
    target_dist = DIST_DIR / APP_BUNDLE_NAME
    if target_dist.exists():
        shutil.rmtree(target_dist, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--noconsole",
        "--name",
        "SCMusicManager",
        "--icon",
        str(ico_path),
        "--version-file",
        str(ver_path),
        # Bundle frontend static assets, icon, and extension template
        "--add-data",
        f"{ROOT / 'app' / 'static'};app/static",
        "--add-data",
        f"{ROOT / 'assets'};assets",
        "--add-data",
        f"{ROOT / 'chrome_extension_autofill'};chrome_extension_autofill",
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
        "pystray._win32",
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
        str(ROOT / "run.py"),
    ]

    print("Building Windows executable with PyInstaller...")
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode != 0:
        sys.exit(result.returncode)

    built_dir = DIST_DIR / "SCMusicManager"
    if built_dir.exists():
        if target_dist.exists():
            shutil.rmtree(target_dist)
        built_dir.rename(target_dist)

    # Place chrome_extension_autofill directly next to the .exe for easy Chrome loading
    ext_dest = target_dist / "chrome_extension_autofill"
    if ext_dest.exists():
        shutil.rmtree(ext_dest)
    shutil.copytree(ROOT / "chrome_extension_autofill", ext_dest)

    # Create empty music/ folder next to the .exe as a clean starting point
    (target_dist / "music").mkdir(exist_ok=True)

    print(f"\nBuild voltooid: {target_dist / 'SCMusicManager.exe'}")


if __name__ == "__main__":
    main()
