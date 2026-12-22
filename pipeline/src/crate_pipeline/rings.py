"""Step 5, Find the rings: walk outward from a pin and sort every song by how many steps away it is.

    1 step     -> Neighbors
    2 steps    -> Frontier
    3-4 steps  -> Far Lands

The walk is breadth-first (one ring at a time), so each song lands in the closest ring it can be
reached from. Among all the ways to reach a song in that many steps, we keep the strongest path:
the one whose link weights multiply to the biggest number. That path is the "why" in Step 7.

Links are followed in both directions. "Fans of A also play B" works both ways, and it lets any
pin, even a song at the edge of the crawl, have neighbors.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Graph

RINGS = (("Neighbors", 1, 1), ("Frontier", 2, 2), ("Far Lands", 3, 4))  # name, fewest, most steps
MAX_HOPS = RINGS[-1][2]


@dataclass(frozen=True)
class Edge:
    weight: float  # 0–1
    source: str  # "song" or "artist"


Adjacency = dict[str, dict[str, Edge]]


@dataclass(frozen=True)
class Reach:
    """How a song was reached from the pin."""

    mbid: str
    hops: int
    strength: float  # product of the link weights along the path: weaker with every step
    path: tuple[str, ...]  # pin, ..., this song
    via: tuple[str, ...]  # link source for each step ("song" or "artist")


def adjacency(graph: Graph) -> Adjacency:
    """Every song's neighbors, in both directions. If two songs are linked twice, keep the stronger link."""
    adj: Adjacency = {}
    for link in graph.links:
        for a, b in ((link.src, link.dst), (link.dst, link.src)):
            current = adj.setdefault(a, {}).get(b)
            if current is None or link.weight > current.weight:
                adj[a][b] = Edge(link.weight, link.source)
    return adj


def ring_name(hops: int) -> str | None:
    for name, low, high in RINGS:
        if low <= hops <= high:
            return name
    return None


def explore(adj: Adjacency, pin: str, max_hops: int = MAX_HOPS) -> dict[str, Reach]:
    """Every song within max_hops of the pin, each with its fewest steps and strongest path."""
    reached = {pin: Reach(pin, 0, 1.0, (pin,), ())}
    level = [pin]
    for hops in range(1, max_hops + 1):
        best: dict[str, Reach] = {}  # songs first reached at this level -> strongest way in
        for u in level:
            here = reached[u]
            for v, edge in adj.get(u, {}).items():
                if v in reached:
                    continue  # already in a closer ring
                strength = here.strength * edge.weight
                if v not in best or strength > best[v].strength:
                    best[v] = Reach(v, hops, strength, here.path + (v,), here.via + (edge.source,))
        if not best:
            break
        reached.update(best)
        level = sorted(best)  # sorted: same input, same output, every run
    del reached[pin]
    return reached
