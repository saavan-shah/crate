"""Steps 5–7 together: the Atlas knows the whole saved graph and can draw rings around any pin.

Graph-wide facts (who links to whom, how common each genre is, which songs are magnets) are
worked out once when the Atlas is built, so drawing rings for one more pin is fast.
In Phase 3 this becomes the server behind `GET /pins/{id}/rings`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from statistics import median

from .choose import Knobs, Pick, artist_ids, clean, diversify, popularity_factor, score
from .explain import explain
from .genres import GenreIndex, labels
from .identify import DASHES, core_title, normalize
from .models import Graph, Song
from .rings import RINGS, Reach, adjacency, explore

MIN_PIN_MATCH = 0.75


@dataclass(frozen=True)
class Suggestion:
    song: Song
    reach: Reach
    score: float
    reason: str
    labels: tuple[str, ...]  # the song's most specific genre labels


@dataclass(frozen=True)
class Ring:
    name: str
    hops: tuple[int, int]  # fewest and most steps from the pin
    candidates: int  # songs left in this ring after cleanup
    suggestions: list[Suggestion]


class Atlas:
    def __init__(self, graph: Graph, knobs: Knobs = Knobs()) -> None:
        self.graph = graph
        self.knobs = knobs
        self.adj = adjacency(graph)
        self.index = GenreIndex(graph.songs.values())
        # A "magnet" is a song that many different songs lead to.
        sources: dict[str, set[str]] = defaultdict(set)
        for link in graph.links:
            sources[link.dst].add(link.src)
        self.in_links = {mbid: len(srcs) for mbid, srcs in sources.items()}
        known = [s.listeners for s in graph.songs.values() if s.listeners]
        self.typical_listeners = int(median(known)) if known else 0
        # Artists you already know: for now, the artists of your seed songs.
        self.known_artists = frozenset().union(*(artist_ids(graph.songs[m]) for m in graph.seeds))

    def rings(self, pin_mbid: str) -> list[Ring]:
        pin = self.graph.songs[pin_mbid]
        reached = explore(self.adj, pin_mbid)  # Step 5
        kept = clean(self.graph, reached.values(), self.known_artists | artist_ids(pin))  # Step 6
        taken_artists: set[str] = set()
        rings: list[Ring] = []
        for name, low, high in RINGS:
            in_ring = [r for r in kept if low <= r.hops <= high]
            scored = [Pick(r, self._score(pin, r, name)) for r in in_ring]
            picks = diversify(self.graph, scored, self.index, self.knobs, taken_artists)
            rings.append(Ring(name, (low, high), len(in_ring), [self._suggest(pin, p) for p in picks]))
        return rings

    def _score(self, pin: Song, reach: Reach, ring: str) -> float:
        song = self.graph.songs[reach.mbid]
        popularity = popularity_factor(
            self.in_links.get(reach.mbid, 0), song.listeners, self.typical_listeners, self.knobs.popularity_penalty
        )
        return score(reach, song, pin, ring, self.index, popularity)

    def _suggest(self, pin: Song, pick: Pick) -> Suggestion:
        song = self.graph.songs[pick.reach.mbid]
        reason = explain(self.graph, self.index, pin, pick.reach)  # Step 7
        return Suggestion(song, pick.reach, pick.score, reason, tuple(self.index.describe(song)))

    def describe(self, song: Song) -> list[str]:
        return self.index.describe(song) if labels(song) else []

    def find(self, query: str) -> list[Song]:
        """Songs matching "Artist - Song" or just a song title, best match first (seeds win ties)."""
        parts = DASHES.split(query.strip(), maxsplit=1)
        artist, title = (parts[0], parts[1]) if len(parts) == 2 else ("", parts[0])
        seeds = set(self.graph.seeds)
        matches: list[tuple[float, bool, int, Song]] = []
        for song in self.graph.songs.values():
            match = SequenceMatcher(None, core_title(title), core_title(song.title)).ratio()
            if artist:
                wanted, actual = normalize(artist), normalize(song.artist)
                match *= 1.0 if wanted in actual else SequenceMatcher(None, wanted, actual).ratio()
            if match >= MIN_PIN_MATCH:
                matches.append((match, song.mbid in seeds, song.listens or 0, song))
        matches.sort(key=lambda m: (m[0], m[1], m[2]), reverse=True)
        return [m[3] for m in matches]
