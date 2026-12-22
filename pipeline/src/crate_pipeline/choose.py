"""Step 6, Clean up and pick 5 per ring.

A raw ring holds hundreds of songs. Three passes turn it into a handful worth listening to:

  1. Clean:     drop songs by artists you already know (the pin's and your seeds' artists, for now)
                and all but the closest copy of each song ("Redbone" vs "Redbone - Remastered").
  2. Score:     a strong path scores high. "Magnet" songs that half the graph links to are pushed
                down. In the outer rings, songs whose genres resemble the pin's are pushed down
                too, so each ring is further away in sound as well as in steps.
  3. Diversify: pick one song at a time, taking the best score minus how much it resembles songs
                already picked (MMR, "maximal marginal relevance"), with one song per artist.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from .genres import GenreIndex, primary_artist
from .identify import core_title, normalize
from .models import Graph, Song
from .rings import Reach

# How strongly each ring avoids the pin's genres: 0 = don't care, 1 = an exact genre match scores 0.
GENRE_PUSH = {"Neighbors": 0.0, "Frontier": 0.3, "Far Lands": 0.8}


@dataclass(frozen=True)
class Knobs:
    """The settings you can tune from the command line."""

    per_ring: int = 5
    variety: float = 0.3  # 0 = simply the top scores; higher = picks differ more from each other
    popularity_penalty: float = 0.5  # 0 = off; higher = magnet songs pushed down harder


@dataclass(frozen=True)
class Pick:
    reach: Reach
    score: float


def artist_ids(song: Song) -> frozenset[str]:
    """Who made the song: artist IDs if we have them, otherwise the main artist's name."""
    return frozenset(song.artist_mbids) or frozenset({normalize(primary_artist(song.artist))})


def clean(graph: Graph, reaches: Iterable[Reach], known_artists: frozenset[str]) -> list[Reach]:
    """Remove songs by known artists and duplicate versions, keeping the closest, strongest copy."""
    kept: list[Reach] = []
    seen: set[tuple[str, str]] = set()
    for reach in sorted(reaches, key=lambda r: (r.hops, -r.strength, r.mbid)):
        song = graph.songs[reach.mbid]
        if artist_ids(song) & known_artists:
            continue
        main_artist = song.artist_mbids[0] if song.artist_mbids else normalize(primary_artist(song.artist))
        version_key = (main_artist, core_title(song.title))  # "Redbone (Remastered)" -> "redbone"
        if version_key in seen:
            continue
        seen.add(version_key)
        kept.append(reach)
    return kept


def popularity_factor(in_links: int, listeners: int | None, typical_listeners: int, penalty: float) -> float:
    """How much to push a song down for being something you probably already know. 1.0 = not at all.

    Two signals, multiplied:
      * Magnet: many songs in our graph lead to it. 1 link -> 1.0; 25 links -> 0.38 (penalty 0.5).
      * Fame:   more people play it than the typical song in the graph. At penalty 0.5, a song with
                4x the typical listeners scores x0.5, and one with 100x scores x0.1.
    """
    magnet = 1.0 / (1.0 + penalty * math.log(max(in_links, 1)))
    fame = 1.0
    if listeners and typical_listeners and listeners > typical_listeners:
        fame = (typical_listeners / listeners) ** penalty
    return magnet * fame


def score(reach: Reach, song: Song, pin: Song, ring: str, index: GenreIndex, popularity: float) -> float:
    """Path strength x popularity factor, minus a share for sounding like the pin in outer rings."""
    return reach.strength * popularity * (1.0 - GENRE_PUSH[ring] * index.similarity(pin, song))


def diversify(
    graph: Graph,
    scored: list[Pick],
    index: GenreIndex,
    knobs: Knobs,
    taken_artists: set[str],
) -> list[Pick]:
    """Choose `per_ring` picks that score well but don't all sound alike. Updates taken_artists,
    so an artist used in an inner ring won't appear again further out."""
    if not scored:
        return []
    top = max(p.score for p in scored) or 1.0
    pool = list(scored)
    picks: list[Pick] = []
    while pool and len(picks) < knobs.per_ring:
        pool = [p for p in pool if not artist_ids(graph.songs[p.reach.mbid]) & taken_artists]
        if not pool:
            break

        def mmr(p: Pick) -> tuple[float, int, str]:
            song = graph.songs[p.reach.mbid]
            resemblance = max(
                (index.similarity(song, graph.songs[q.reach.mbid]) for q in picks), default=0.0
            )
            value = (1 - knobs.variety) * (p.score / top) - knobs.variety * resemblance
            # Ties go to the closer song, then the ID, so results never depend on luck.
            return -value, p.reach.hops, p.reach.mbid

        best = min(pool, key=mmr)
        pool.remove(best)
        picks.append(best)
        taken_artists |= artist_ids(graph.songs[best.reach.mbid])
    return picks
