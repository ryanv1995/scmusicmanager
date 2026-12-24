from __future__ import annotations

import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "releases" / "github_upload"

ROOT_FILES = [
    "README.md",
    ".gitignore",
    "requirements.txt",
    "run.py",
    "start.bat",
    "build.bat",
    "export_github.bat",
]

COPY_DIRS = [
    "app",
    "chrome_extension_autofill",
    "scripts",
    "tests",
    ".github",
]

EMAIL_RX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
EXT_PATH_RX = re.compile(r"[A-Za-z]:\\[^<\"'\r\n]*chrome_extension_autofill")


def _ignore_junk(_dir: str, names: list[str]) -> list[str]:
    return [
        n
        for n in names
        if n in {"__pycache__", ".Archief"} or n.endswith((".pyc", ".pyo", ".db", ".log"))
    ]


def main() -> None:
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for name in ROOT_FILES:
        src = ROOT / name
        if src.is_file():
            shutil.copy2(src, OUT_DIR / name)

    for dirname in COPY_DIRS:
        src_dir = ROOT / dirname
        if src_dir.is_dir():
            shutil.copytree(src_dir, OUT_DIR / dirname, ignore=_ignore_junk)

    # Sanitize local dev defaults so zero personal paths/emails leak to GitHub
    sanitize_targets = [
        "app/db.py",
        "app/static/index.html",
        "chrome_extension_autofill/config.js",
        "chrome_extension_autofill/background.js",
        "chrome_extension_autofill/content.js",
        "tests/test_core.py",
    ]
    for rel in sanitize_targets:
        f = OUT_DIR / rel
        if not f.is_file():
            continue
        txt = f.read_text(encoding="utf-8")
        txt = EMAIL_RX.sub("your@email.com", txt)
        txt = EXT_PATH_RX.sub(r"...\\chrome_extension_autofill", txt)
        if rel == "app/db.py":
            txt = re.sub(r'("autofill_name"\s*:\s*")[^"]+(")', r'\g<1>DJ\g<2>', txt)
        elif rel == "app/static/index.html":
            txt = re.sub(r'(id="setAutofillName"[^>]*placeholder=")[^"]+(")', r'\g<1>Your Name\g<2>', txt)
        elif rel.startswith("chrome_extension_autofill/"):
            txt = re.sub(r'("name"\s*:\s*")[^"]+(")', r'\g<1>DJ\g<2>', txt)
            txt = re.sub(r'(\bname\s*:\s*")[^"]+(")', r'\g<1>DJ\g<2>', txt)
        elif rel == "tests/test_core.py":
            txt = re.sub(r'(assert name_val == ")[^"]+(")', r'\g<1>DJ\g<2>', txt)
        f.write_text(txt, encoding="utf-8")

    # Privacy verification
    all_files = sorted(
        p.relative_to(OUT_DIR).as_posix() for p in OUT_DIR.rglob("*") if p.is_file()
    )
    forbidden_names = ("tracks.db", "chrome_profile", "app.log", ".venv", ".wav", ".mp3", ".zip")
    for rel in all_files:
        if any(bad in rel.lower() for bad in forbidden_names):
            raise RuntimeError(f"Gevoelig bestand gevonden in export: {rel}")

    print(f"Schone GitHub-uploadmap aangemaakt: {OUT_DIR} ({len(all_files)} bestanden)")


if __name__ == "__main__":
    main()
