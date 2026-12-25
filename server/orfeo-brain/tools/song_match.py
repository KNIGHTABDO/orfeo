"""One rule for "is this the same song?", used by the duplicate check, the YouTube search and the cover lookup."""

from __future__ import annotations

import math
import re
import unicodedata

# Words that make another recording of a song. "Remaster" is deliberately not one of them.
VERSION_WORDS = (
    "live", "concert", "reaction", "cover", "karaoke", "instrumental", "8d audio", "nightcore", "slowed", "reverb",
    "remix", "acoustic", "unplugged", "demo", "reprise", "sped up", "extended", "edit", "orchestral", "piano",
)
# "Λ. ", "Θ. " (album track letters) and "01 - ", "03. " in front of a title.
_LABEL_RE = re.compile(r"^\s*(?:(?![\x00-\x7f])[^\W\d_]\.\s+|(?:0\d|\d{2,3})\s*[-.)]\s+)")
_BRACKET_RE = re.compile(r"[\(\[]([^\(\)\[\]]*)[\)\]]")
_TAIL_RE = re.compile(r"\s+[-–—]\s+([^-–—]+?)\s*$")
_REMASTER_RE = re.compile(r"\bremaster(?:ed)?\b", re.IGNORECASE)
_PART_RE = re.compile(r"(?:,\s*)?\b(?:part|pt)\b\.?\s*(\d+|[ivx]+)\b", re.IGNORECASE)
_FEAT_RE = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s.*$", re.IGNORECASE)
_APOSTROPHES_RE = re.compile(r"['’‘`´]")
_NON_ALNUM_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10"}


def fold(value: str) -> str:
    """Lower case, no accents, no punctuation."""
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = _APOSTROPHES_RE.sub("", text).replace("&", " and ")
    return _SPACE_RE.sub(" ", _NON_ALNUM_RE.sub(" ", text)).strip()


def _parts(value: str) -> set[str]:
    return {"part " + _ROMAN.get(m.lower(), m) for m in _PART_RE.findall(value or "")}


def _versions(value: str) -> set[str]:
    text = f" {fold(value)} "
    return {w for w in VERSION_WORDS if f" {w} " in text} | _parts(value)


def song_key(title: str) -> tuple[str, frozenset[str]]:
    """(the song's name, what makes it another version). Two titles are the same song when both are equal."""
    text = _LABEL_RE.sub("", title or "")
    versions: set[str] = set()
    for inner in _BRACKET_RE.findall(text):
        versions |= _versions(inner)
    text = _BRACKET_RE.sub(" ", text)
    while True:
        m = _TAIL_RE.search(text)
        if not m:
            break
        tail = m.group(1)
        found = _versions(tail)
        if not found and not _REMASTER_RE.search(tail):
            break
        versions |= found
        text = text[: m.start()]
    text = _FEAT_RE.sub("", text)
    parts = _parts(text)
    if parts and fold(_PART_RE.sub(" ", text)):
        versions |= parts
        text = _PART_RE.sub(" ", text)
    # A title made of symbols only ("?", "+") keeps its own characters.
    base = fold(text) or _SPACE_RE.sub(" ", (title or "").casefold()).strip()
    return base, frozenset(versions)


def same_song(a: str, b: str) -> bool:
    return song_key(a) == song_key(b)


def same_artist(wanted: str, have: str) -> bool:
    """Whole words only; "Khaled" matches "Khaled, Safy Boutella" but not "Khalediv"."""
    a, h = fold(wanted), fold(have)
    if not a:
        return True
    if not h:
        return False
    return f" {a} " in f" {h} " or f" {h} " in f" {a} "


def title_in(wanted: str, found: str) -> bool:
    """True when a video title names the wanted song: most of its words, and the same part number."""
    base = song_key(wanted)[0]
    if not _parts(wanted) <= _parts(found):
        return False
    have = fold(found)
    if not fold(base):
        return base in (found or "").casefold()
    words = base.split()
    present = set(have.split())
    if sum(w in present for w in words) >= math.ceil(len(words) * 0.7):
        return True
    # Japanese, Chinese and the like are often written with no spaces around the title.
    return not base.isascii() and base.replace(" ", "") in have.replace(" ", "")


def artist_in(artist: str, found: str) -> bool:
    main = re.split(r",|&|\bfeat\b|\bft\b", artist or "")[0]
    needle = fold(main).replace(" ", "")
    return bool(needle) and needle in fold(found).replace(" ", "")
