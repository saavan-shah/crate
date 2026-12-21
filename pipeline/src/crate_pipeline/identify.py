"""Step 1, Identify: turn text like "Frank Ocean - Pink + White" into one exact recording ID.

Names are messy (typos, "feat.", remasters, live versions) and the same song often exists as
several recording IDs. ListenBrainz's lookup gives a first guess; we then check that artist's
songs ourselves and pick the copy whose title really matches and that people actually play.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Protocol

from .models import Song

# Words that mean "a different version of the song" unless the user asked for that version.
VARIANT_WORDS = re.compile(
    r"\b(remix|live|instrumental|acoustic|demo|edit|version|karaoke|sped up|slowed|"
    r"remaster(?:ed)?|rework|cover|mix)\b",
    re.IGNORECASE,
)
BRACKETED = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
FEATURING = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)
DASHES = re.compile(r"\s+[-–—]\s+")

MIN_MATCH = 0.85  # how close a title must be (0–1) to count as the same song


class LookupClient(Protocol):
    def lookup(self, artist: str, title: str) -> dict | None: ...
    def top_recordings(self, artist_mbid: str) -> list[dict]: ...


@dataclass
class Resolution:
    query: str
    song: Song | None
    note: str  # plain-English explanation of what happened


def parse_seed(line: str) -> tuple[str, str] | None:
    """'Artist - Song' -> ('Artist', 'Song'). Blank lines and # comments -> None."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    parts = DASHES.split(line, maxsplit=1)
    if len(parts) != 2:
        raise ValueError(f'Expected "Artist - Song", got: {line!r}')
    return parts[0].strip(), parts[1].strip()


def normalize(title: str) -> str:
    """Lowercase, drop 'feat. X' and punctuation, squeeze spaces: "Thinkin' Bout You" -> "thinkin bout you"."""
    text = unicodedata.normalize("NFKC", title).casefold()
    text = FEATURING.sub("", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def core_title(title: str) -> str:
    """The title with bracketed extras and version words removed: "X (Live Remix)" -> "x"."""
    return normalize(VARIANT_WORDS.sub(" ", BRACKETED.sub("", title)))


def match_score(wanted: str, candidate: str) -> float:
    """How well a candidate title matches what the user typed, from 0 (no) to 1 (exact)."""
    score = SequenceMatcher(None, core_title(wanted), core_title(candidate)).ratio()
    # A remix/live cut when the user wanted the original (or the reverse) is a different song.
    if bool(VARIANT_WORDS.search(wanted)) != bool(VARIANT_WORDS.search(candidate)):
        score -= 0.3
    return score


def pick_best(wanted: str, candidates: list[dict]) -> dict | None:
    """Best title match; among equally good matches, the copy with the most listens."""
    scored = [
        (round(match_score(wanted, c["recording_name"]), 2), c.get("total_listen_count") or 0, c)
        for c in candidates
    ]
    good = [s for s in scored if s[0] >= MIN_MATCH]
    if not good:
        return None
    return max(good, key=lambda s: (s[0], s[1]))[2]


def resolve(client: LookupClient, artist: str, title: str) -> Resolution:
    query = f"{artist} - {title}"
    hit = client.lookup(artist, title)
    if hit is None:
        return Resolution(query, None, "not found; try another spelling or the artist's original-language name")

    artist_mbids = tuple(hit.get("artist_mbids") or ())
    candidates = list(client.top_recordings(artist_mbids[0])) if artist_mbids else []
    candidates.append(  # the lookup's own guess is a candidate too
        {
            "recording_mbid": hit["recording_mbid"],
            "recording_name": hit["recording_name"],
            "artist_name": hit.get("artist_credit_name"),
            "artist_mbids": list(artist_mbids),
            "release_name": hit.get("release_name"),
            "total_listen_count": 0,
        }
    )

    best = pick_best(title, candidates)
    if best is None:
        return Resolution(
            query, None, f'closest match was "{hit["recording_name"]}", which looks like a different song'
        )

    song = Song(
        mbid=best["recording_mbid"],
        title=best["recording_name"],
        artist=best.get("artist_name") or hit.get("artist_credit_name") or artist,
        artist_mbids=tuple(best.get("artist_mbids") or artist_mbids),
        release=best.get("release_name") or "",
        listens=best.get("total_listen_count") or None,
    )
    switched = best["recording_mbid"] != hit["recording_mbid"]
    return Resolution(query, song, "matched, using the most-played copy" if switched else "matched")
