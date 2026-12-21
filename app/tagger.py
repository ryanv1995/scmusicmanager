from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from mutagen.aiff import AIFF
from mutagen.flac import FLAC
from mutagen.id3 import COMM, TALB, TBPM, TCON, TDRC, TIT2, TKEY, TPE1
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE

from app.url_parser import AUDIO_EXTENSIONS

_REMIX_KEYWORDS_RE = re.compile(
    r"\b(remix|rmx|edit|mashup|bootleg|flip|rework|vip|refix|blend|version|mix)\b",
    re.IGNORECASE,
)
_MASHUP_SEP_RE = re.compile(r"\s+(?:x|vs\.?|versus)\s+", re.IGNORECASE)
_NOISE_TAG_RE = re.compile(
    r"\s*[\[(]\s*(?:free\s*download|free\s*dl|copyright|mastered|out\s*now)\s*[\])]",
    re.IGNORECASE,
)
_COLLISION_SUFFIX_RE = re.compile(r"\s+\(\d+\)$")
_PAREN_REMIX_RE = re.compile(
    r"[\[(]([^()\[\]]+?)\s+(?:remix|rmx|edit|mashup|bootleg|flip|rework|refix|blend)\b[^()\[\]]*[\])]",
    re.IGNORECASE,
)
_PAREN_REMIX_PREFIX_RE = re.compile(
    r"[\[(](?:remix|rmx|edit|mashup|bootleg|flip)\s+(?:by\s+)?([^()\[\]]+?)[\])]",
    re.IGNORECASE,
)


def _clean_stem(filename: str) -> str:
    stem = Path(filename).stem
    stem = _COLLISION_SUFFIX_RE.sub("", stem)
    stem = _NOISE_TAG_RE.sub("", stem)
    # Normalize unicode dashes surrounded by spaces into " - "
    stem = re.sub(r"\s+[–—]\s+", " - ", stem)
    stem = re.sub(r"\s+", " ", stem).strip(" -_")
    return stem


def _extract_remixer_from_parens(text: str) -> str:
    """Extract remixer name from '(EIMCO & DENOO REMIX)' or '(Remix Artist B)'."""
    # Pattern: (Remix [by] Artist B)
    m_pref = _PAREN_REMIX_PREFIX_RE.search(text)
    if m_pref:
        cand = m_pref.group(1).strip(" -_")
        if cand:
            return cand

    # Pattern: (Artist B Remix) / (Tomcio & Butterfly Effect edit)
    m = _PAREN_REMIX_RE.search(text)
    if m:
        cand = m.group(1).strip(" -_")
        # Strip quoted mashup sample titles like "'Call Me Maybe'" or '"Drop It"'
        cand = re.sub(r"\s*['\"][^'\"]+['\"].*$", "", cand).strip(" -_")
        # Strip trailing descriptive/genre words like "quick", "short", "speed garage", "halloween"
        prev = None
        while cand and cand != prev:
            prev = cand
            cand = re.sub(
                r"\s+\b(quick|short|extended|ext|club|radio|original|clean|dirty|intro|outro|"
                r"hardstyle|uptempo|mambo|jump|halloween|speed\s+garage|tech\s+house|afro\s+house|"
                r"house|techno|garage|festival|party|acoustic|vocal|instrumental|2k\d\d|20\d\d)\b$",
                "",
                cand,
                flags=re.IGNORECASE,
            ).strip(" -_")
        if cand and not re.fullmatch(
            r"(quick|short|extended|radio|club|clean|dirty|vip|original)", cand, re.IGNORECASE
        ):
            return cand
    return ""


def parse_artist_title_from_filename(
    filename: str, fallback_artist: str | None = None
) -> tuple[str, str]:
    """
    Parse (artist, title) from a DJ/SoundCloud audio filename.

    Handles:
    1. Standard: 'Artist A - Title (Remix Artist B)' -> ('Artist A', 'Title (Remix Artist B)')
    2. Reversed mashup: 'TITLE A X TITLE B - DJED' -> ('DJED', 'TITLE A X TITLE B')
    3. No dash with remixer in parens: 'DRAAIEN x SCHUDDEN (EIMCO REMIX)' -> ('EIMCO', 'DRAAIEN x SCHUDDEN (EIMCO REMIX)')
    4. Mashup chain without dash: 'Title X Title X Remix Artist' -> extracts artist or uses fallback_artist
    """
    cleaned = _clean_stem(filename)
    if not cleaned:
        return (fallback_artist or "").strip(), Path(filename).stem

    # Case 1: Standard or reversed " - " separator
    if " - " in cleaned:
        parts = [p.strip() for p in cleaned.split(" - ") if p.strip()]
        if len(parts) == 2:
            left, right = parts[0], parts[1]
            # Detect reversed mashup format: "TITLE 1 X TITLE 2 - DJNAME"
            left_is_mashup = bool(_MASHUP_SEP_RE.search(left))
            right_has_parens_or_remix = "(" in right or "[" in right or bool(_REMIX_KEYWORDS_RE.search(right))
            right_word_count = len(right.split())
            left_word_count = len(left.split())

            if (
                left_is_mashup
                and not right_has_parens_or_remix
                and right_word_count <= 4
                and len(right) <= 35
                and left_word_count > right_word_count
            ):
                return right, left

            return left, right

        if len(parts) >= 3:
            # Check if last part is a short DJ tag after a mashup: "A X B - C - DJED"
            last = parts[-1]
            prefix = " - ".join(parts[:-1])
            if (
                _MASHUP_SEP_RE.search(prefix)
                and "(" not in last
                and not _REMIX_KEYWORDS_RE.search(last)
                and len(last.split()) <= 3
                and len(last) <= 28
            ):
                return last, prefix
            return parts[0], " - ".join(parts[1:])

    # Case 2: No " - " separator -> try extracting remixer from parentheses
    remixer = _extract_remixer_from_parens(cleaned)
    if remixer:
        return remixer, cleaned

    # Case 3: Mashup chain without dash: "Title X Title X Remix Artist" or "Title X Title X DJ Name"
    x_parts = [p.strip() for p in _MASHUP_SEP_RE.split(cleaned) if p.strip()]
    if len(x_parts) >= 2:
        last_seg = x_parts[-1]
        if _REMIX_KEYWORDS_RE.search(last_seg):
            # Strip remix keyword to get the artist name from the trailing segment
            extracted = _REMIX_KEYWORDS_RE.sub("", last_seg).strip(" -_()[]")
            extracted = re.sub(r"^(?:by|ft\.?|feat\.?)\s+", "", extracted, flags=re.IGNORECASE).strip()
            if extracted:
                return extracted, cleaned
        if re.match(r"^dj\s+\S+", last_seg, re.IGNORECASE) and len(last_seg.split()) <= 4:
            return last_seg, cleaned

    # Case 4: Fallback to SoundCloud artist if known
    fb = (fallback_artist or "").strip()
    return fb, cleaned


def _first_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (list, tuple)):
        return str(val[0]).strip() if val else ""
    return str(val).strip()


def read_full_audio_tags(file_path: Path) -> dict[str, str]:
    """Read full DJ metadata tags (title, artist, album, genre, bpm, key, year, comment)."""
    empty = {
        "title": "",
        "artist": "",
        "album": "",
        "genre": "",
        "bpm": "",
        "key": "",
        "year": "",
        "comment": "",
    }
    if not file_path.is_file():
        return empty
    ext = file_path.suffix.lower()

    try:
        if ext in {".mp3", ".wav", ".aiff", ".aif"}:
            audio = MP3(file_path) if ext == ".mp3" else (WAVE(file_path) if ext == ".wav" else AIFF(file_path))
            tags = audio.tags
            if not tags:
                return empty
            comment = ""
            for k in tags.keys():
                if k.startswith("COMM"):
                    comment = _first_str(getattr(tags[k], "text", ""))
                    if comment:
                        break
            return {
                "title": _first_str(tags.get("TIT2")),
                "artist": _first_str(tags.get("TPE1")),
                "album": _first_str(tags.get("TALB")),
                "genre": _first_str(tags.get("TCON")),
                "bpm": _first_str(tags.get("TBPM")),
                "key": _first_str(tags.get("TKEY")),
                "year": _first_str(tags.get("TDRC") or tags.get("TYER")),
                "comment": comment,
            }

        if ext in {".flac", ".ogg", ".opus"}:
            audio = FLAC(file_path) if ext == ".flac" else (OggVorbis(file_path) if ext == ".ogg" else OggOpus(file_path))
            return {
                "title": _first_str(audio.get("title")),
                "artist": _first_str(audio.get("artist")),
                "album": _first_str(audio.get("album")),
                "genre": _first_str(audio.get("genre")),
                "bpm": _first_str(audio.get("bpm")),
                "key": _first_str(audio.get("initialkey") or audio.get("key")),
                "year": _first_str(audio.get("date") or audio.get("year")),
                "comment": _first_str(audio.get("comment") or audio.get("description")),
            }

        if ext in {".m4a", ".alac", ".aac"}:
            audio = MP4(file_path)
            tags = audio.tags or {}
            return {
                "title": _first_str(tags.get("\xa9nam")),
                "artist": _first_str(tags.get("\xa9ART")),
                "album": _first_str(tags.get("\xa9alb")),
                "genre": _first_str(tags.get("\xa9gen")),
                "bpm": _first_str(tags.get("tmpo")),
                "key": _first_str(tags.get("----:com.apple.iTunes:initialkey")),
                "year": _first_str(tags.get("\xa9day")),
                "comment": _first_str(tags.get("\xa9cmt")),
            }
    except Exception:
        return empty

    return empty


def write_full_audio_tags(file_path: Path, tags_in: dict[str, str]) -> dict[str, str]:
    """Write edited DJ metadata tags directly to an audio file (.mp3, .wav, .aiff, .flac, .m4a, .ogg, .opus)."""
    ext = file_path.suffix.lower()
    if ext not in AUDIO_EXTENSIONS or not file_path.is_file():
        raise ValueError("Audiobestand niet gevonden of formaat niet ondersteund.")

    clean = {k: str(tags_in.get(k) or "").strip() for k in ("title", "artist", "album", "genre", "bpm", "key", "year", "comment")}

    if ext in {".mp3", ".wav", ".aiff", ".aif"}:
        audio = MP3(file_path) if ext == ".mp3" else (WAVE(file_path) if ext == ".wav" else AIFF(file_path))
        if audio.tags is None:
            audio.add_tags()

        frame_map = [
            ("TIT2", TIT2, clean["title"]),
            ("TPE1", TPE1, clean["artist"]),
            ("TALB", TALB, clean["album"]),
            ("TCON", TCON, clean["genre"]),
            ("TBPM", TBPM, clean["bpm"]),
            ("TKEY", TKEY, clean["key"]),
            ("TDRC", TDRC, clean["year"]),
        ]
        for key_name, cls, val in frame_map:
            if val:
                audio.tags[key_name] = cls(encoding=3, text=[val])
            elif key_name in audio.tags:
                del audio.tags[key_name]

        # Replace COMM frames cleanly
        for k in [k for k in list(audio.tags.keys()) if k.startswith("COMM")]:
            del audio.tags[k]
        if clean["comment"]:
            audio.tags.add(COMM(encoding=3, lang="eng", desc="", text=[clean["comment"]]))

        audio.save(v2_version=3)

    elif ext in {".flac", ".ogg", ".opus"}:
        audio = FLAC(file_path) if ext == ".flac" else (OggVorbis(file_path) if ext == ".ogg" else OggOpus(file_path))
        vorbis_map = {
            "title": clean["title"],
            "artist": clean["artist"],
            "album": clean["album"],
            "genre": clean["genre"],
            "bpm": clean["bpm"],
            "initialkey": clean["key"],
            "date": clean["year"],
            "comment": clean["comment"],
        }
        for k, val in vorbis_map.items():
            if val:
                audio[k] = [val]
            elif k in audio:
                del audio[k]
        audio.save()

    elif ext in {".m4a", ".alac", ".aac"}:
        audio = MP4(file_path)
        if audio.tags is None:
            audio.add_tags()
        mp4_str_map = {
            "\xa9nam": clean["title"],
            "\xa9ART": clean["artist"],
            "\xa9alb": clean["album"],
            "\xa9gen": clean["genre"],
            "\xa9day": clean["year"],
            "\xa9cmt": clean["comment"],
        }
        for k, val in mp4_str_map.items():
            if val:
                audio.tags[k] = [val]
            elif k in audio.tags:
                del audio.tags[k]
        if clean["bpm"]:
            try:
                audio.tags["tmpo"] = [int(round(float(clean["bpm"])))]
            except ValueError:
                pass
        elif "tmpo" in audio.tags:
            del audio.tags["tmpo"]
        audio.save()
    else:
        raise ValueError(f"Bestandsformaat {ext} ondersteunt geen tag-bewerking.")

    return read_full_audio_tags(file_path)


def read_audio_tags(file_path: Path) -> tuple[str, str]:
    """Return current (artist, title) metadata tags from an audio file, or ('', '') if missing."""
    ext = file_path.suffix.lower()
    try:
        if ext in {".mp3", ".wav", ".aiff", ".aif"}:
            if ext == ".mp3":
                audio = MP3(file_path)
            elif ext == ".wav":
                audio = WAVE(file_path)
            else:
                audio = AIFF(file_path)
            tags = audio.tags
            if not tags:
                return "", ""
            artist = str(tags.get("TPE1", "")).strip()
            title = str(tags.get("TIT2", "")).strip()
            return artist, title

        if ext == ".flac":
            audio = FLAC(file_path)
            artist = (audio.get("artist") or [""])[0].strip()
            title = (audio.get("title") or [""])[0].strip()
            return artist, title

        if ext in {".m4a", ".alac", ".aac"}:
            audio = MP4(file_path)
            tags = audio.tags or {}
            artist = (tags.get("\xa9ART") or [""])[0].strip()
            title = (tags.get("\xa9nam") or [""])[0].strip()
            return artist, title

        if ext == ".ogg":
            audio = OggVorbis(file_path)
            artist = (audio.get("artist") or [""])[0].strip()
            title = (audio.get("title") or [""])[0].strip()
            return artist, title

        if ext == ".opus":
            audio = OggOpus(file_path)
            artist = (audio.get("artist") or [""])[0].strip()
            title = (audio.get("title") or [""])[0].strip()
            return artist, title
    except Exception:
        return "", ""

    return "", ""


def ensure_audio_tags(
    file_path: Path, *, fallback_artist: str | None = None
) -> dict[str, Any]:
    """
    Populate missing artist and/or title tags from the filename without overwriting existing tags.
    Supports .mp3, .wav (ID3v2.3 chunk), .aiff/.aif, .flac, .m4a, .ogg, .opus.
    """
    ext = file_path.suffix.lower()
    if ext not in AUDIO_EXTENSIONS or not file_path.is_file():
        return {"updated": False, "reason": "unsupported"}

    existing_artist, existing_title = read_audio_tags(file_path)
    if existing_artist and existing_title:
        return {
            "updated": False,
            "artist": existing_artist,
            "title": existing_title,
            "reason": "already_tagged",
        }

    parsed_artist, parsed_title = parse_artist_title_from_filename(
        file_path.name, fallback_artist=fallback_artist
    )
    new_artist = existing_artist or parsed_artist
    new_title = existing_title or parsed_title

    if new_artist == existing_artist and new_title == existing_title:
        return {
            "updated": False,
            "artist": existing_artist,
            "title": existing_title,
            "reason": "nothing_to_add",
        }

    try:
        if ext in {".mp3", ".wav", ".aiff", ".aif"}:
            if ext == ".mp3":
                audio = MP3(file_path)
            elif ext == ".wav":
                audio = WAVE(file_path)
            else:
                audio = AIFF(file_path)

            if audio.tags is None:
                audio.add_tags()
            if new_artist and not existing_artist:
                audio.tags["TPE1"] = TPE1(encoding=3, text=[new_artist])
            if new_title and not existing_title:
                audio.tags["TIT2"] = TIT2(encoding=3, text=[new_title])
            # Save ID3v2.3 for maximum compatibility with Windows Explorer, Rekordbox, Serato, Traktor
            if ext == ".mp3":
                audio.save(v2_version=3)
            else:
                audio.save(v2_version=3)

        elif ext == ".flac":
            audio = FLAC(file_path)
            if new_artist and not existing_artist:
                audio["artist"] = [new_artist]
            if new_title and not existing_title:
                audio["title"] = [new_title]
            audio.save()

        elif ext in {".m4a", ".alac", ".aac"}:
            audio = MP4(file_path)
            if audio.tags is None:
                audio.add_tags()
            if new_artist and not existing_artist:
                audio.tags["\xa9ART"] = [new_artist]
            if new_title and not existing_title:
                audio.tags["\xa9nam"] = [new_title]
            audio.save()

        elif ext == ".ogg":
            audio = OggVorbis(file_path)
            if new_artist and not existing_artist:
                audio["artist"] = [new_artist]
            if new_title and not existing_title:
                audio["title"] = [new_title]
            audio.save()

        elif ext == ".opus":
            audio = OggOpus(file_path)
            if new_artist and not existing_artist:
                audio["artist"] = [new_artist]
            if new_title and not existing_title:
                audio["title"] = [new_title]
            audio.save()
        else:
            return {"updated": False, "reason": "unsupported"}
    except Exception as exc:
        return {"updated": False, "error": str(exc)}

    return {
        "updated": True,
        "artist": new_artist,
        "title": new_title,
        "added_artist": bool(new_artist and not existing_artist),
        "added_title": bool(new_title and not existing_title),
    }


def tag_music_dir(music_dir: Path) -> dict[str, Any]:
    """Fill missing artist/title tags for all audio files directly inside music_dir."""
    if not music_dir.exists():
        return {"scanned": 0, "updated": 0, "already_tagged": 0, "errors": []}

    scanned = 0
    updated = 0
    already_tagged = 0
    errors: list[str] = []

    for item in sorted(music_dir.iterdir()):
        if not item.is_file() or item.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        scanned += 1
        res = ensure_audio_tags(item)
        if res.get("updated"):
            updated += 1
        elif res.get("reason") == "already_tagged":
            already_tagged += 1
        elif res.get("error"):
            errors.append(f"{item.name}: {res['error']}")

    return {
        "scanned": scanned,
        "updated": updated,
        "already_tagged": already_tagged,
        "errors": errors,
    }
