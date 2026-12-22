"""The `crate` command.

    uv run crate rings                       # rings around every song in seeds.txt
    uv run crate rings "Artist - Song"       # rings around one song in that map
    uv run crate rings --seeds seeds2.txt    # another seed list (its map is built the first time)

    uv run crate identify   # Step 1 only: check how each seed song is matched
    uv run crate crawl      # Steps 1-3: identify, explore, save the map to data/graphs/<seed list>/
    uv run crate genres     # Step 4: add Discogs styles to the saved map

Every command takes --seeds (default seeds.txt). Every `rings` run is also saved to dumps/.
"""

from __future__ import annotations

import argparse
import shlex
import sys
import time
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime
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
from .workspace import Tee, dump_path, find_seeds_file, graph_dir, is_current, save_snapshot, seed_songs


def main() -> None:
    parser = argparse.ArgumentParser(prog="crate", description="Crate's data pipeline.")
    sub = parser.add_subparsers(dest="command", required=True)
    seeds_help = "seed list to use (default: seeds.txt)"

    p_identify = sub.add_parser("identify", help="match seed songs to exact recording IDs")
    p_identify.add_argument("--seeds", type=Path, default=config.SEEDS_FILE, help=seeds_help)

    p_crawl = sub.add_parser("crawl", help="explore the similarity graph and save it")
    p_crawl.add_argument("--seeds", type=Path, default=config.SEEDS_FILE, help=seeds_help)
    p_crawl.add_argument("--fanout", default=",".join(map(str, DEFAULT_FANOUT)), help="e.g. 15,8,4")
    p_crawl.add_argument("--workers", type=int, default=4)

    p_genres = sub.add_parser("genres", help="add Discogs styles to every song in the saved graph")
    p_genres.add_argument("--seeds", type=Path, default=config.SEEDS_FILE, help=seeds_help)

    defaults = Knobs()
    p_rings = sub.add_parser("rings", help="three rings of suggestions around a song")
    p_rings.add_argument("pin", nargs="?", help='"Artist - Song" or just a song title; leave out for every seed')
    p_rings.add_argument("--seeds", type=Path, default=config.SEEDS_FILE, help=seeds_help)
    p_rings.add_argument("--per-ring", type=int, default=defaults.per_ring)
    p_rings.add_argument("--variety", type=float, default=defaults.variety,
                         help="0 = top scores only, higher = picks differ more from each other")
    p_rings.add_argument("--popularity-penalty", type=float, default=defaults.popularity_penalty,
                         help="0 = off, higher = well-known songs pushed down harder")
    p_rings.add_argument("--no-dump", action="store_true", help="don't save this run to dumps/")

    args = parser.parse_args()
    seeds_file = find_seeds_file(args.seeds)
    started = time.monotonic()

    if args.command == "identify":
        identify_seeds(ListenBrainzClient(), seeds_file)
    elif args.command == "crawl":
        build_map(seeds_file, tuple(int(n) for n in args.fanout.split(",")), args.workers)
    elif args.command == "genres":
        add_genres(seeds_file)
    elif args.command == "rings":
        knobs = Knobs(args.per_ring, args.variety, args.popularity_penalty)
        rings_command(seeds_file, args.pin, knobs, dump=not args.no_dump)
        return
    print(f"Done in {time.monotonic() - started:.0f}s.")


def build_map(seeds_file: Path, fanout: tuple[int, ...] = DEFAULT_FANOUT, workers: int = 4) -> bool:
    """Steps 1-3 for one seed list. Returns False if there were no songs to start from."""
    client = ListenBrainzClient()
    seeds = identify_seeds(client, seeds_file)
    if not seeds:
        return False
    print(f"\nCrawling outward from {len(seeds)} seeds, fanout {fanout}...")
    graph = crawl(client, seeds, fanout=fanout, workers=workers)
    directory = graph_dir(seeds_file)
    save_graph(graph, directory)
    save_snapshot(directory, seeds_file)
    print_summary(graph)
    s = client.stats
    print(f"\nSaved {directory.relative_to(config.PIPELINE_DIR)}/: {s['requests']} requests, "
          f"{s['cache_hits']} answered from cache.")
    return True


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


def add_genres(seeds_file: Path) -> None:
    """Step 4 for one seed list's map."""
    directory = graph_dir(seeds_file)
    if not (directory / "songs.parquet").exists():
        raise SystemExit(f"No map for {seeds_file.name} yet. Run: uv run crate crawl --seeds {seeds_file.name}")
    graph = load_graph(directory)
    client = DiscogsClient()
    print(f"\nAdding Discogs styles to {len(graph.songs):,} songs...")
    levels = add_styles(client, graph)
    save_graph(graph, directory)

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


def rings_command(seeds_file: Path, query: str | None, knobs: Knobs, dump: bool = True) -> None:
    if not seed_songs(seeds_file.read_text()):
        print(f'{seeds_file.name} has no songs yet. Add one "Artist - Song" per line.')
        return
    directory = graph_dir(seeds_file)
    if not is_current(directory, seeds_file):
        print(f"The map for {seeds_file.name} is missing or out of date: building it now.")
        print("(The first build can take 10-30 minutes. Songs already fetched for other lists come from the cache.)\n")
        if not build_map(seeds_file):
            return
        add_genres(seeds_file)
        print()

    atlas = Atlas(load_graph(directory), knobs)
    if not dump:
        run_rings(atlas, query)
        return
    path = dump_path(seeds_file, query, datetime.now())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as file, redirect_stdout(Tee(sys.stdout, file)):
        print(f"crate rings  ·  {datetime.now():%Y-%m-%d %H:%M:%S}")
        print(f"command:   uv run crate {shlex.join(sys.argv[1:])}")
        print(f"seed list: {seeds_file.name} (map of {len(atlas.graph.songs):,} songs)")
        print(f"knobs:     per ring {knobs.per_ring}, variety {knobs.variety}, "
              f"popularity penalty {knobs.popularity_penalty}")
        run_rings(atlas, query)
    print(f"\nSaved to {path.relative_to(config.PIPELINE_DIR)}")


def run_rings(atlas: Atlas, query: str | None) -> None:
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
