"""Steps 2–3, Explore and Build the graph: walk outward from the seeds, recording every song and link.

The walk is breadth-first: every seed's neighbors first (hop 1), then their neighbors (hop 2), and
so on. Each song keeps only its strongest links (the "fanout"), fewer at each hop, so the graph
stays a few thousand songs instead of millions.

When ListenBrainz has too few song-to-song links for a song (common for niche tracks), we fall back
to artist similarity: "people who play this artist also play X", using X's most-played song.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Callable, Protocol

from .models import Graph, Link, Song

DEFAULT_FANOUT = (15, 8, 4)  # links kept per song when expanding hop 0, 1, 2 -> reaches hop 3
MIN_SONG_LINKS = 5  # fewer song-level links than this -> use the artist fallback
MAX_PER_ARTIST = 2  # per expansion, so one artist can't take over a song's links
ARTIST_LINK_DISCOUNT = 0.7  # artist-level links are weaker evidence than song-level ones
MAX_GENRES = 5


class CrawlClient(Protocol):
    def similar_recordings(self, recording_mbid: str) -> list[dict]: ...
    def similar_artists(self, artist_mbid: str) -> list[dict]: ...
    def top_recordings(self, artist_mbid: str) -> list[dict]: ...
    def recording_metadata(self, mbids: list[str]) -> dict[str, dict]: ...
    def popularity(self, mbids: list[str]) -> dict[str, int]: ...


def crawl(
    client: CrawlClient,
    seeds: list[Song],
    fanout: tuple[int, ...] = DEFAULT_FANOUT,
    workers: int = 4,
    progress: Callable[[str], None] = print,
) -> Graph:
    graph = Graph()
    for seed in seeds:
        if graph.add_song(seed, hop=0):
            graph.seeds.append(seed.mbid)

    frontier = list(graph.seeds)
    for hop, keep in enumerate(fanout):
        _fill_metadata(client, graph, frontier)  # artist IDs are needed for the fallback
        # Expanding songs is independent work, so do several at once (I/O-bound: threads are fine).
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda mbid: expand(client, graph.songs[mbid], keep), frontier))

        next_frontier: list[str] = []
        for found in results:
            for neighbor, link in found:
                graph.links.append(link)
                if graph.add_song(neighbor, hop + 1):
                    next_frontier.append(neighbor.mbid)
        fallbacks = sum(1 for found in results if found and found[0][1].source == "artist")
        progress(
            f"hop {hop + 1}: expanded {len(frontier)} songs ({fallbacks} via artist fallback), "
            f"found {len(next_frontier)} new -> {len(graph.songs)} total"
        )
        frontier = next_frontier

    progress("fetching genres and listener counts for every song...")
    _fill_metadata(client, graph, list(graph.songs))
    listeners = client.popularity(list(graph.songs))
    for mbid, count in listeners.items():
        if mbid in graph.songs:
            graph.songs[mbid] = replace(graph.songs[mbid], listeners=count)
    return graph


def expand(client: CrawlClient, song: Song, keep: int) -> list[tuple[Song, Link]]:
    """A song's strongest neighbors, song-level if possible, otherwise via similar artists."""
    rows = [r for r in client.similar_recordings(song.mbid) if r.get("recording_mbid") != song.mbid]
    if len(rows) >= MIN_SONG_LINKS:
        return _song_neighbors(song, rows, keep)
    return _artist_neighbors(client, song, keep) or _song_neighbors(song, rows, keep)


def _song_neighbors(song: Song, rows: list[dict], keep: int) -> list[tuple[Song, Link]]:
    if not rows:
        return []
    rows = sorted(rows, key=lambda r: r["score"], reverse=True)
    best = rows[0]["score"]
    out: list[tuple[Song, Link]] = []
    per_artist: dict[str, int] = {}
    for r in rows:
        artist = r.get("artist_credit_name") or ""
        if per_artist.get(artist, 0) >= MAX_PER_ARTIST:
            continue
        per_artist[artist] = per_artist.get(artist, 0) + 1
        neighbor = Song(
            mbid=r["recording_mbid"],
            title=r.get("recording_name") or "",
            artist=artist,
            release=r.get("release_name") or "",
        )
        out.append((neighbor, Link(song.mbid, neighbor.mbid, round(r["score"] / best, 4), r["score"], "song")))
        if len(out) == keep:
            break
    return out


def _artist_neighbors(client: CrawlClient, song: Song, keep: int) -> list[tuple[Song, Link]]:
    if not song.artist_mbids:
        return []
    similar = sorted(client.similar_artists(song.artist_mbids[0]), key=lambda a: a["score"], reverse=True)
    similar = [a for a in similar if a.get("artist_mbid") not in song.artist_mbids][:keep]
    if not similar:
        return []
    best = similar[0]["score"]
    out: list[tuple[Song, Link]] = []
    for a in similar:
        tracks = client.top_recordings(a["artist_mbid"])
        if not tracks:
            continue
        t = tracks[0]  # the artist's most-played song stands in for the artist
        neighbor = Song(
            mbid=t["recording_mbid"],
            title=t.get("recording_name") or "",
            artist=t.get("artist_name") or a.get("name") or "",
            artist_mbids=tuple(t.get("artist_mbids") or (a["artist_mbid"],)),
            release=t.get("release_name") or "",
            listens=t.get("total_listen_count"),
        )
        weight = round(ARTIST_LINK_DISCOUNT * a["score"] / best, 4)
        out.append((neighbor, Link(song.mbid, neighbor.mbid, weight, a["score"], "artist")))
    return out


def _fill_metadata(client: CrawlClient, graph: Graph, mbids: list[str]) -> None:
    """Add artist IDs and genres to songs that don't have them yet."""
    missing = [m for m in mbids if not graph.songs[m].genres or not graph.songs[m].artist_mbids]
    if not missing:
        return
    for mbid, meta in client.recording_metadata(missing).items():
        if mbid not in graph.songs:
            continue
        song = graph.songs[mbid]
        artists = (meta.get("artist") or {}).get("artists") or []
        graph.songs[mbid] = replace(
            song,
            artist_mbids=song.artist_mbids or tuple(a["artist_mbid"] for a in artists if a.get("artist_mbid")),
            genres=song.genres or genres_from_tags(meta.get("tag") or {}),
        )


def genres_from_tags(tags: dict) -> tuple[str, ...]:
    """Official MusicBrainz genres (tags with a genre ID): song-level first, then album, then artist."""
    genres: list[str] = []
    for level in ("recording", "release_group", "artist"):
        official = [t for t in tags.get(level) or [] if t.get("genre_mbid")]
        for t in sorted(official, key=lambda t: t.get("count", 0), reverse=True):
            if t["tag"] not in genres:
                genres.append(t["tag"])
    return tuple(genres[:MAX_GENRES])
