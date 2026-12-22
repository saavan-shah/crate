"""The `crate` command.

    uv run crate identify          # Step 1 only: check how each seed song is matched
    uv run crate crawl             # Steps 1-3: identify, explore, save the graph to data/
    uv run crate genres            # Step 4: add Discogs styles to the saved graph
    uv run crate rings "Artist - Song"   # Steps 5-8: three rings of suggestions around a pin
    uv run crate rings             # ...around every seed
"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from pathlib import Path

from . import config
from .atlas import Atlas, Ring
from .choose import Knobs
from .crawl import DEFAULT_FANOUT, crawl
from .discogs import DiscogsClient
from .genres import GenreIndex, add_styles, labels
from .identify import Resolution, parse_seed, resolve
from .listenbrainz import ListenBrainzClient
from .models import Graph, Song
from .store import load_graph, save_graph


def main() -> None:
    parser = argparse.ArgumentParser(prog="crate", description="Crate's data pipeline.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_identify = sub.add_parser("identify", help="match seed songs to exact recording IDs")
    p_identify.add_argument("--seeds", type=Path, default=config.SEEDS_FILE)

    p_crawl = sub.add_parser("crawl", help="explore the similarity graph and save it")
    p_crawl.add_argument("--seeds", type=Path, default=config.SEEDS_FILE)
    p_crawl.add_argument("--fanout", default=",".join(map(str, DEFAULT_FANOUT)), help="e.g. 15,8,4")
    p_crawl.add_argument("--workers", type=int, default=4)

    sub.add_parser("genres", help="add Discogs styles to every song in the saved graph")

    defaults = Knobs()
    p_rings = sub.add_parser("rings", help="three rings of suggestions around a song")
    p_rings.add_argument("pin", nargs="?", help='"Artist - Song" or just a song title; leave out for every seed')
    p_rings.add_argument("--per-ring", type=int, default=defaults.per_ring)
    p_rings.add_argument("--variety", type=float, default=defaults.variety,
                         help="0 = top scores only, higher = picks differ more from each other")
    p_rings.add_argument("--popularity-penalty", type=float, default=defaults.popularity_penalty,
                         help="0 = off, higher = songs linked from everywhere pushed down harder")

    args = parser.parse_args()
    started = time.monotonic()
    if args.command == "rings":
        knobs = Knobs(args.per_ring, args.variety, args.popularity_penalty)
        run_rings(args.pin, knobs)
        return
    if args.command == "genres":
        run_genres()
        print(f"Done in {time.monotonic() - started:.0f}s.")
        return

    client = ListenBrainzClient()
    seeds = identify_seeds(client, args.seeds)
    if args.command == "crawl":
        fanout = tuple(int(n) for n in args.fanout.split(","))
        print(f"\nCrawling outward from {len(seeds)} seeds, fanout {fanout}...")
        graph = crawl(client, seeds, fanout=fanout, workers=args.workers)
        songs_path, links_path = save_graph(graph, config.DATA_DIR)
        print_summary(graph)
        print(f"\nSaved {songs_path.relative_to(config.PIPELINE_DIR)} and {links_path.relative_to(config.PIPELINE_DIR)}")

    s = client.stats
    print(f"Done in {time.monotonic() - started:.0f}s: {s['requests']} requests, {s['cache_hits']} answered from cache.")


def identify_seeds(client: ListenBrainzClient, seeds_file: Path) -> list[Song]:
    print(f"Identifying seeds from {seeds_file.name}:")
    found: list[Song] = []
    for line in seeds_file.read_text().splitlines():
        parsed = parse_seed(line)
        if parsed is None:
            continue
        result = resolve(client, *parsed)
        print_resolution(result)
        if result.song:
            found.append(result.song)
    print(f"{len(found)} seeds identified.")
    return found


def print_resolution(r: Resolution) -> None:
    if r.song is None:
        print(f"  ✗ {r.query}\n      {r.note}")
        return
    listens = f"{r.song.listens:,} listens" if r.song.listens else "listens unknown"
    print(f"  ✓ {r.query}\n      -> {r.song.artist} - {r.song.title} [{r.song.release}] ({listens}; {r.note})")


def print_summary(graph) -> None:
    by_hop = Counter(graph.hops.values())
    by_source = Counter(link.source for link in graph.links)
    genres = Counter(g for s in graph.songs.values() for g in s.genres)
    no_genre = sum(1 for s in graph.songs.values() if not s.genres)
    print(f"\nGraph: {len(graph.songs):,} songs, {len(graph.links):,} links")
    print("  songs per hop:   " + ", ".join(f"hop {h}: {n:,}" for h, n in sorted(by_hop.items())))
    print("  links by source: " + ", ".join(f"{k}: {v:,}" for k, v in by_source.most_common()))
    print(f"  songs without genres: {no_genre:,}")
    print("  top genres:      " + ", ".join(f"{g} ({n})" for g, n in genres.most_common(12)))


def run_genres() -> None:
    graph = load_graph(config.DATA_DIR)
    client = DiscogsClient()
    print(f"Adding Discogs styles to {len(graph.songs):,} songs...")
    levels = add_styles(client, graph)
    save_graph(graph, config.DATA_DIR)

    n = len(graph.songs)
    unlabeled = sum(1 for s in graph.songs.values() if not labels(s))
    print(f"\nStyles found for {n - levels['none']:,} of {n:,} songs:")
    print(f"  from the song's own album:      {levels['album']:,}")
    print(f"  from the artist's other albums: {levels['artist']:,}")
    print(f"  not found on Discogs:           {levels['none']:,}")
    print(f"Songs with no labels at all (no genre and no style): {unlabeled:,}")
    styles = Counter(x for s in graph.songs.values() for x in s.styles)
    print("Top styles: " + ", ".join(f"{x} ({c})" for x, c in styles.most_common(12)))
    print_seed_labels(graph)
    s = client.stats
    print(f"\n{s['requests']} Discogs requests, {s['cache_hits']} answered from cache.")


def print_seed_labels(graph: Graph) -> None:
    """For each seed: its most specific labels, plus its most and least genre-alike direct neighbor."""
    index = GenreIndex(graph.songs.values())
    neighbors: dict[str, set[str]] = {}
    for link in graph.links:
        neighbors.setdefault(link.src, set()).add(link.dst)
    print("\nYour seeds, described by their top labels:")
    for mbid in graph.seeds:
        seed = graph.songs[mbid]
        print(f"  {seed.artist} - {seed.title}: {', '.join(index.describe(seed)) or '(no labels)'}")
        near = sorted(
            (graph.songs[m] for m in neighbors.get(mbid, ())),
            key=lambda s: index.similarity(seed, s),
            reverse=True,
        )
        if len(near) >= 2:
            for tag, s in (("most alike ", near[0]), ("least alike", near[-1])):
                print(f"      {tag} {index.similarity(seed, s):.2f}  {s.artist} - {s.title}")


def run_rings(query: str | None, knobs: Knobs) -> None:
    atlas = Atlas(load_graph(config.DATA_DIR), knobs)
    if query is None:
        pins = [atlas.graph.songs[m] for m in atlas.graph.seeds]
    else:
        matches = atlas.find(query)
        if not matches:
            print(f'No song matching "{query}" in the saved graph. Try "Artist - Song", or a title.')
            return
        pins = matches[:1]
        if len(matches) > 1:
            others = ", ".join(f"{s.artist} - {s.title}" for s in matches[1:4])
            print(f"(Also matched: {others})")
    for pin in pins:
        print_rings(atlas, pin, atlas.rings(pin.mbid))


def print_rings(atlas: Atlas, pin: Song, rings: list[Ring]) -> None:
    print(f"\n◉ {pin.artist} - {pin.title}")
    if described := atlas.describe(pin):
        print(f"  {', '.join(described)}")
    for ring in rings:
        low, high = ring.hops
        steps = f"{low} step" if low == high == 1 else (f"{low} steps" if low == high else f"{low}-{high} steps")
        print(f"\n  {ring.name.upper()}  ·  {steps} away  ·  {ring.candidates:,} to choose from")
        if not ring.suggestions:
            why = "every artist here was already suggested above" if ring.candidates else "the graph is thin here"
            print(f"     (nothing new: {why})")
        for i, s in enumerate(ring.suggestions, start=1):
            genre = f"  [{', '.join(s.labels)}]" if s.labels else ""
            print(f"   {i}. {s.song.artist} - {s.song.title}{genre}")
            print(f"      {s.reason}")
