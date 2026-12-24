from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import APP_NAME, APP_VERSION

ASSETS_DIR = ROOT / "assets"


def create_app_icon() -> Path:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    ico_path = ASSETS_DIR / "app.ico"
    png_path = ASSETS_DIR / "app.png"

    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded dark-orange gradient-style badge
    draw.rounded_rectangle(
        [(12, 12), (size - 12, size - 12)],
        radius=54,
        fill=(255, 85, 0, 255),
    )
    draw.rounded_rectangle(
        [(24, 24), (size - 24, size - 24)],
        radius=44,
        fill=(23, 26, 35, 255),
    )

    # Stylized SoundCloud-inspired orange audio waveform bars + download bar
    bars = [
        (56, 134, 72, 176),
        (82, 108, 98, 176),
        (108, 86, 124, 176),
        (134, 68, 150, 176),
        (160, 96, 176, 176),
        (186, 122, 202, 176),
    ]
    for box in bars:
        draw.rounded_rectangle(box, radius=8, fill=(255, 98, 20, 255))

    draw.rounded_rectangle([(56, 192), (202, 206)], radius=7, fill=(238, 241, 247, 255))

    img.save(png_path, format="PNG")
    img.save(
        ico_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    return ico_path


def create_version_info() -> Path:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    ver_parts = [int(x) for x in APP_VERSION.split(".")]
    while len(ver_parts) < 4:
        ver_parts.append(0)
    ver_tuple = tuple(ver_parts[:4])

    content = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={ver_tuple},
    prodvers={ver_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          u'040904B0',
          [
            StringStruct(u'CompanyName', u'ARVEmedia'),
            StringStruct(u'FileDescription', u'{APP_NAME}'),
            StringStruct(u'FileVersion', u'{APP_VERSION}'),
            StringStruct(u'InternalName', u'SCMusicManager'),
            StringStruct(u'OriginalFilename', u'SCMusicManager.exe'),
            StringStruct(u'ProductName', u'{APP_NAME}'),
            StringStruct(u'ProductVersion', u'{APP_VERSION}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct(u'Translation', [1033, 1200])])
  ]
)
"""
    ver_path = ASSETS_DIR / "version_info.txt"
    ver_path.write_text(content, encoding="utf-8")
    return ver_path


if __name__ == "__main__":
    ico = create_app_icon()
    ver = create_version_info()
    print(f"Created icon: {ico}")
    print(f"Created version info: {ver}")
