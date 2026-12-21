"""The `crate` command.

    uv run crate identify          # Step 1 only: check how each seed song is matched
    uv run crate crawl             # Steps 1-3: identify, explore, save the graph to data/
"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from pathlib import Path

from . import config
from .crawl import DEFAULT_FANOUT, crawl
from .identify import Resolution, parse_seed, resolve
from .listenbrainz import ListenBrainzClient
from .models import Song
from .store import save_graph


def main() -> None:
    parser = argparse.ArgumentParser(prog="crate", description="Crate's data pipeline.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_identify = sub.add_parser("identify", help="match seed songs to exact recording IDs")
    p_identify.add_argument("--seeds", type=Path, default=config.SEEDS_FILE)

    p_crawl = sub.add_parser("crawl", help="explore the similarity graph and save it")
    p_crawl.add_argument("--seeds", type=Path, default=config.SEEDS_FILE)
    p_crawl.add_argument("--fanout", default=",".join(map(str, DEFAULT_FANOUT)), help="e.g. 15,8,4")
    p_crawl.add_argument("--workers", type=int, default=4)

    args = parser.parse_args()
    client = ListenBrainzClient()
    started = time.monotonic()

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
