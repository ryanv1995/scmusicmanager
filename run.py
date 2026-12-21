from __future__ import annotations

import argparse
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from app import APP_NAME, APP_VERSION, db


def _configure_logging() -> Path:
    """Redirect stdout/stderr to data/app.log when running without a console (--noconsole)."""
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = db.DATA_DIR / "app.log"

    if sys.stdout is None or sys.stderr is None:
        log_file = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_path, encoding="utf-8")],
        force=True,
    )
    return log_path


def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def _wait_and_open_browser(host: str, port: int, url: str) -> None:
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if _is_port_open(host, port):
            webbrowser.open(url)
            return
        time.sleep(0.25)
    webbrowser.open(url)


def _load_tray_image():
    from PIL import Image, ImageDraw

    candidates = [
        db.RESOURCE_DIR / "assets" / "app.png",
        db.RESOURCE_DIR / "assets" / "app.ico",
        db.BASE_DIR / "assets" / "app.png",
    ]
    for path in candidates:
        if path.is_file():
            try:
                return Image.open(path).convert("RGBA")
            except Exception:
                pass

    # Clean fallback icon
    img = Image.new("RGBA", (64, 64), (255, 85, 0, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(12, 12), (52, 52)], fill=(23, 26, 35, 255))
    draw.rectangle([(20, 24), (44, 42)], fill=(255, 85, 0, 255))
    return img


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION}")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-tray", action="store_true")
    args = parser.parse_args()

    _configure_logging()
    url = f"http://{args.host}:{args.port}/"
    browser_url = f"http://{args.host}:{args.port}/?v=2"

    # Single-instance friendly: if already running on this port, just open the dashboard and exit
    if _is_port_open(args.host, args.port):
        if not args.no_browser:
            webbrowser.open(browser_url)
        return

    # Direct import (PyInstaller-safe)
    from app.main import app as fastapi_app

    config = uvicorn.Config(
        app=fastapi_app,
        host=args.host,
        port=args.port,
        reload=False,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)

    if not args.no_browser:
        threading.Thread(
            target=_wait_and_open_browser,
            args=(args.host, args.port, browser_url),
            daemon=True,
        ).start()

    # Run with Windows System Tray icon when available and not disabled
    use_tray = not args.no_tray
    if use_tray:
        try:
            import pystray
        except Exception:
            use_tray = False

    if not use_tray:
        logging.info("Starting %s v%s on %s (no-tray)", APP_NAME, APP_VERSION, url)
        server.run()
        return

    server_thread = threading.Thread(target=server.run, daemon=True, name="uvicorn-server")
    server_thread.start()

    def on_open_dashboard(_icon, _item) -> None:
        webbrowser.open(url)

    def on_open_music(_icon, _item) -> None:
        settings = db.get_settings()
        music_dir = Path(settings.get("music_dir") or db.DEFAULT_MUSIC_DIR)
        music_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(music_dir)])
        elif hasattr(os, "startfile"):
            os.startfile(str(music_dir))
        else:
            subprocess.Popen(["xdg-open", str(music_dir)])

    def on_quit(icon, _item) -> None:
        server.should_exit = True
        icon.stop()

    tray_icon = pystray.Icon(
        "SCMusicManager",
        _load_tray_image(),
        f"{APP_NAME} v{APP_VERSION}",
        menu=pystray.Menu(
            pystray.MenuItem("Dashboard openen", on_open_dashboard, default=True),
            pystray.MenuItem("Muziekmap openen", on_open_music),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Afsluiten", on_quit),
        ),
    )

    logging.info("Starting %s v%s on %s (tray mode)", APP_NAME, APP_VERSION, url)
    try:
        tray_icon.run()
    finally:
        server.should_exit = True
        server_thread.join(timeout=4.0)


if __name__ == "__main__":
    main()
