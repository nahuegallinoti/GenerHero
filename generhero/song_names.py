"""Extracción de título, artista y álbum a partir de nombres de audio."""
from __future__ import annotations

import re
from dataclasses import dataclass

_SEPARATOR = re.compile(r"\s+[-–—]\s+")
_TRACK = re.compile(r"^(?:(?P<dotted>\d{1,3}[.)]\s+)|\d{1,3}\s+[-–—]\s+)")
_MEDIA_TAG = re.compile(
    r"\s*[(\[][^)\]]*\b(?:video|vídeo|oficial|official|lyrics?|letra|audio|hd|4k|"
    r"remaster(?:ed)?|visualizer|mv|clip)\b[^)\]]*[)\]]", re.I,
)
_MEDIA_SUFFIX = re.compile(
    r"\s*(?:-\s+|[+–—|]\s*)"
    r"(?:(?:official|oficial)\s+)?(?:lyrics?(?:\s+video)?|letra|audio|video|vídeo|"
    r"visualizer)(?:\s+(?:oficial|official|hd|4k))*$", re.I,
)
_PLUS_LYRICS = re.compile(r"\+\s*lyrics?\s*$", re.I)


@dataclass
class AudioName:
    title: str
    artist: str = ""
    album: str = ""


def clean_title(title: str) -> str:
    cleaned = _MEDIA_TAG.sub("", title or "").strip()
    return _MEDIA_SUFFIX.sub("", cleaned).strip()


def parse_audio_name(stem: str) -> AudioName:
    """Interpreta el nombre sin extensión y conserva las partes dudosas del título."""
    stem = stem.strip()
    track = _TRACK.match(stem)
    name = clean_title(stem[track.end():] if track else stem)
    parts = _SEPARATOR.split(name, maxsplit=2)
    if track and track["dotted"] and len(parts) > 1 and (
        len(parts) == 3 or _PLUS_LYRICS.search(stem)
    ):
        # Exportaciones de álbum: 12. Título - Artista - Álbum +lyrics
        title, artist, *album = parts
        return AudioName(title, artist, album[0] if album else "")
    if len(parts) > 1:
        artist, title = _SEPARATOR.split(name, maxsplit=1)
        return AudioName(title, artist)
    return AudioName(name or stem)


def lyrics_identity(artist: str, title: str) -> tuple[str, str]:
    """Corrige también los campos autocompletados con el orden anterior."""
    artist, title = (artist or "").strip(), (title or "").strip()
    if _TRACK.match(artist) and title:
        name = parse_audio_name(f"{artist} - {title}")
        return name.artist, name.title
    if artist.casefold() == "unknown":
        artist = ""
    if _TRACK.match(title):
        name = parse_audio_name(title)
        if not artist or artist.casefold() == name.artist.casefold():
            return artist or name.artist, name.title
    return artist, clean_title(title)
