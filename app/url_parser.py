from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

AUDIO_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".flac",
    ".aiff",
    ".aif",
    ".m4a",
    ".ogg",
    ".opus",
    ".aac",
    ".alac",
}

ARCHIVE_EXTENSIONS = {".zip", ".rar", ".7z"}
WATCHED_EXTENSIONS = AUDIO_EXTENSIONS | ARCHIVE_EXTENSIONS

# Hints for categorizing domains (non-exhaustive; user can inspect all domains dynamically)
KNOWN_STORES = {
    "bandcamp.com",
    "beatport.com",
    "junodownload.com",
    "traxsource.com",
    "apple.com",
    "music.apple.com",
    "itunes.apple.com",
    "spotify.com",
    "open.spotify.com",
    "boomkat.com",
    "bleep.com",
    "hardwax.com",
    "qobuz.com",
    "amazon.com",
    "amazon.nl",
}

KNOWN_GATES = {
    "hypeddit.com",
    "droploud.com",
    "gaterush.me",
    "toneden.io",
    "theartistunion.com",
    "pumpyoursound.com",
    "hive.co",
    "fangate.fm",
    "click.dj",
    "gate.fm",
    "submithub.com",
    "feature.fm",
    "fanlink.to",
    "fanlink.tv",
    "linkfire.com",
    "lnk.to",
    "ffm.to",
    "linktr.ee",
    "smarturl.it",
    "push.fm",
    "laylo.com",
    "show.co",
}

KNOWN_FILE_HOSTS = {
    "dropbox.com",
    "drive.google.com",
    "mega.nz",
    "mediafire.com",
    "wetransfer.com",
    "we.tl",
    "box.com",
    "sendspace.com",
    "krakenfiles.com",
    "pixeldrain.com",
}


def decode_gate_sc_url(raw_url: str | None) -> str | None:
    """Decode SoundCloud gate.sc redirect URLs into their actual destination URL."""
    if not raw_url:
        return None
    url = raw_url.strip()
    if not url:
        return None

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()

    if host in {"gate.sc", "www.gate.sc"}:
        qs = parse_qs(parsed.query)
        target_list = qs.get("url")
        if target_list and target_list[0]:
            decoded = unquote(target_list[0]).strip()
            # Ensure scheme exists if missing
            if decoded and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", decoded):
                decoded = "https://" + decoded
            return decoded

    return url


def extract_domain(url: str | None) -> str | None:
    """Extract normalized domain name (without www./m.) for sorting & grouping."""
    if not url:
        return None
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower().strip()
    if not host:
        return None

    # Strip common subdomains like www. or m.
    for prefix in ("www.", "m."):
        if host.startswith(prefix) and len(host) > len(prefix):
            host = host[len(prefix) :]

    # Normalize Bandcamp artist subdomains (e.g. artist.bandcamp.com -> bandcamp.com)
    if host.endswith(".bandcamp.com"):
        return "bandcamp.com"

    return host


def is_direct_audio_url(url: str | None) -> bool:
    """Check whether a URL points directly to an audio file."""
    if not url:
        return False
    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix.lower()
    return suffix in AUDIO_EXTENSIONS


def classify_link(url: str | None, has_native_sc_download: bool = False) -> str:
    """Classify the link type to help the user filter their queue."""
    if has_native_sc_download and not url:
        return "sc_direct"
    if not url:
        return "geen_link"
    if is_direct_audio_url(url):
        return "direct_audio"

    domain = extract_domain(url) or ""
    if domain in KNOWN_STORES:
        return "winkel"
    if domain in KNOWN_GATES:
        return "gate"
    if domain in KNOWN_FILE_HOSTS:
        return "filehost"
    return "overig"


def sanitize_filename(name: str, max_length: int = 160) -> str:
    """Sanitize a string into a safe Windows/cross-platform filename stem."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "untitled_track"
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned


def build_track_filename(artist: str | None, title: str | None, ext: str) -> str:
    """Build a clean '<Artist> - <Title><ext>' filename without duplicating artist."""
    artist_clean = (artist or "").strip()
    title_clean = (title or "").strip()

    if artist_clean and title_clean:
        # Avoid "Artist - Artist - Title" if title already starts with artist name
        if title_clean.lower().startswith(artist_clean.lower() + " -"):
            base = title_clean
        else:
            base = f"{artist_clean} - {title_clean}"
    else:
        base = title_clean or artist_clean or "soundcloud_track"

    safe_ext = ext if ext.startswith(".") else f".{ext}"
    return f"{sanitize_filename(base)}{safe_ext.lower()}"
