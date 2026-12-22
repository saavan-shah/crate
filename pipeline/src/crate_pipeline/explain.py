"""Step 7, Explain each pick: a one-line "why" built from the path and the genre labels.

    Neighbors:  often played alongside "Thinkin Bout You" · shares neo soul
    Far Lands:  "Thinkin Bout You" → "Redbone" → "Kiss of Life" → this · a jump from neo soul

A suggestion you understand is one you're more willing to try, and the Far Lands only make sense
if you can see the chain of steps that led there.
"""

from __future__ import annotations

from .genres import GenreIndex, labels, primary_artist
from .models import Graph, Song
from .rings import Reach

MAX_TITLE = 28


def explain(graph: Graph, index: GenreIndex, pin: Song, reach: Reach) -> str:
    song = graph.songs[reach.mbid]
    parts = (_path_reason(graph, pin, song, reach), _genre_reason(index, pin, song))
    return " · ".join(part for part in parts if part)


def _path_reason(graph: Graph, pin: Song, song: Song, reach: Reach) -> str:
    if reach.hops == 1:
        if reach.via[0] == "artist":
            return f"fans of {primary_artist(pin.artist)} also play {primary_artist(song.artist)}"
        return f'often played alongside "{_short(pin.title)}"'
    steps = [graph.songs[m] for m in reach.path[:-1]]  # the pin and every song in between
    return " → ".join([*(f'"{_short(s.title)}"' for s in steps), "this"])


def _genre_reason(index: GenreIndex, pin: Song, song: Song) -> str:
    pin_labels, song_labels = labels(pin), labels(song)
    if not pin_labels or not song_labels:
        return ""
    shared = [x for x in index.describe(song, n=len(song_labels)) if x in pin_labels]
    shared = [x for x in shared if index.weight.get(x, 0) > 0][:2]  # skip labels everything has
    if shared:
        return "shares " + ", ".join(shared)
    return "a jump from " + index.describe(pin, n=1)[0]


def _short(title: str) -> str:
    return title if len(title) <= MAX_TITLE else title[: MAX_TITLE - 1].rstrip() + "…"
