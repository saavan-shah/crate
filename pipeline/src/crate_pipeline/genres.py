"""Step 4, Add genres: give every song labels we can read ("why is this here?") and compare.

Two sources:
  * MusicBrainz genres, fetched during the crawl: community-voted, often broad ("indie rock").
  * Discogs styles of the song's album: finer-grained ("Neo Soul", "Emo", "Shoegaze").
    If Discogs doesn't know the album, the artist's most common styles stand in.

Labels are compared with an IDF-weighted overlap (`GenreIndex`). Sharing a rare label like
"shoegaze" is strong evidence two songs are alike; sharing "rock", which half the graph has, is weak.
Steps 6 and 7 use this to push Far Lands into different territory and to explain each pick.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Callable, Iterable, Protocol

from .identify import BRACKETED, normalize
from .models import Graph, Song

MAX_STYLES = 5
MIN_ALBUM_MATCH = 0.6  # Discogs' search is fuzzy, so we check the album title it returns ourselves
MIN_ARTIST_MATCH = 0.8
ARTIST_RELEASES = 25  # releases sampled when falling back to an artist's usual styles
FEATURED = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|with)\s+.*$", re.IGNORECASE)
DISAMBIGUATION = re.compile(r"\s*\(\d+\)|\*")  # Discogs writes "Basement (3)" and "Artist*"


class StyleClient(Protocol):
    def search(
        self, artist: str, album: str | None = None, kind: str = "master", limit: int = 5
    ) -> list[dict]: ...


@dataclass(frozen=True)
class StyleMatch:
    styles: tuple[str, ...]
    level: str  # "album": the song's own album; "artist": the artist's usual styles; "none"


# ---- fetching Discogs styles --------------------------------------------------------------------


def primary_artist(credit: str) -> str:
    """'Tyler, The Creator feat. Kali Uchis' -> 'Tyler, The Creator'.

    Discogs files albums under the main artist, not the featured guests.
    """
    return FEATURED.sub("", credit).strip()


def album_styles(client: StyleClient, artist: str, album: str) -> StyleMatch:
    artist = primary_artist(artist)
    # Discogs numbers artists who share a name: "Steve Lacy (4)" is the R&B singer, plain
    # "Steve Lacy" the jazz saxophonist. If we find the album, we learn which one we mean.
    exact_artist: str | None = None
    if album:
        for kind in ("master", "release"):  # the grouped album first, a single pressing second
            for result in client.search(artist, album, kind):
                found_artist, found_album = _split_title(result.get("title", ""))
                if _similar(album, found_album) < MIN_ALBUM_MATCH:
                    continue
                if result.get("style"):
                    return StyleMatch(tuple(result["style"][:MAX_STYLES]), "album")
                exact_artist = exact_artist or found_artist  # right album, just no styles listed

    # Album unknown (compilations, soundtracks, singles): use the artist's most common styles.
    counts: Counter[str] = Counter()
    for result in client.search(artist, None, "release", limit=ARTIST_RELEASES):
        found_artist, _ = _split_title(result.get("title", ""))
        same = (
            found_artist.casefold() == exact_artist.casefold()
            if exact_artist
            else _similar(artist, _undisambiguated(found_artist)) >= MIN_ARTIST_MATCH
        )
        if same:
            counts.update(result.get("style") or [])
    if counts:
        return StyleMatch(tuple(s for s, _ in counts.most_common(MAX_STYLES)), "artist")
    return StyleMatch((), "none")


def add_styles(
    client: StyleClient,
    graph: Graph,
    workers: int = 2,
    progress: Callable[[str], None] = print,
) -> Counter[str]:
    """Fill in `styles` for every song. Each (artist, album) pair is looked up once, however many
    songs share it. Returns how many songs were labeled at each level."""
    pairs = sorted({(s.artist, s.release) for s in graph.songs.values()})
    found: dict[tuple[str, str], StyleMatch] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:  # the client's rate limiter keeps us polite
        for i, match in enumerate(pool.map(lambda p: album_styles(client, *p), pairs), start=1):
            found[pairs[i - 1]] = match
            if i % 100 == 0 or i == len(pairs):
                progress(f"  looked up {i:,}/{len(pairs):,} albums")

    levels: Counter[str] = Counter()
    for mbid, song in graph.songs.items():
        match = found[(song.artist, song.release)]
        graph.songs[mbid] = replace(song, styles=match.styles)
        levels[match.level] += 1
    return levels


def _split_title(title: str) -> tuple[str, str]:
    """Discogs titles look like 'Artist - Album' (artist possibly numbered, like 'Basement (3)')."""
    artist, _, album = title.partition(" - ")
    return artist.strip(), album.strip()


def _undisambiguated(artist: str) -> str:
    return DISAMBIGUATION.sub("", artist).strip()


def _similar(a: str, b: str) -> float:
    a, b = normalize(BRACKETED.sub("", a)), normalize(BRACKETED.sub("", b))
    if not a or not b:
        return 0.0
    short, long = sorted((a, b), key=len)
    if short in long and len(short) >= len(long) / 2:  # "Channel Orange" vs "Channel Orange (Deluxe)"
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


# ---- comparing songs by their labels -------------------------------------------------------


def labels(song: Song) -> frozenset[str]:
    """All of a song's genre and style labels, written one consistent way ('Hip-Hop' == 'hip hop')."""
    return frozenset(_canonical(x) for x in (*song.genres, *song.styles))


SPELLINGS = {"hiphop": "hip hop", "avantgarde": "avant garde", "rnb": "r&b", "synthpop": "synth pop"}


def _canonical(label: str) -> str:
    words = label.casefold().replace("-", " ").split()
    return " ".join(SPELLINGS.get(w, w) for w in words)


class GenreIndex:
    """Knows how common each label is, so it can weigh rare labels above everyday ones.

    A label's weight is its IDF, log(total songs / songs with that label), an idea borrowed from
    search engines: words that appear everywhere ("the", or here "rock") carry little meaning.
    """

    def __init__(self, songs: Iterable[Song]) -> None:
        songs = list(songs)
        counts = Counter(label for song in songs for label in labels(song))
        self.weight = {label: math.log(len(songs) / n) for label, n in counts.items()}

    def similarity(self, a: Song, b: Song) -> float:
        """0 (nothing in common) to 1 (same labels), counting rare labels more than common ones.

        Weighted Jaccard: the weight of the labels they share / the weight of all their labels.
        """
        la, lb = labels(a), labels(b)
        union = sum(self.weight.get(x, 0.0) for x in la | lb)
        if union == 0:
            return 0.0
        return sum(self.weight.get(x, 0.0) for x in la & lb) / union

    def describe(self, song: Song, n: int = 3) -> list[str]:
        """The n labels that best describe a song: prominent for this song AND informative.

        Prominent: listed early by its sources (MusicBrainz orders genres by votes, Discogs styles
        by importance), and more so if both sources list it. Informative: high IDF weight. Rarity
        alone isn't enough: "europop" is rare, but it's a stray tag on an Usher song.
        """
        prominence: Counter[str] = Counter()
        for source in (song.genres, song.styles):
            for position, label in enumerate(source):
                prominence[_canonical(label)] += 1 / (1 + position)
        return sorted(prominence, key=lambda x: (-prominence[x] * self.weight.get(x, 0.0), x))[:n]
