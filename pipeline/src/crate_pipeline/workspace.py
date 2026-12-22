"""Where files live: one map (graph) per seed list, and a dump of every `crate rings` run.

    seeds.txt  -> data/graphs/seeds/   songs.parquet, links.parquet, seeds.txt (a snapshot)
    seeds2.txt -> data/graphs/seeds2/
    every run  -> dumps/2026-12-22_15-30-12_seeds2_redbone.txt

The API cache (data/cache/) is shared by every map, so a song that appears in several seed lists
is only ever fetched once. The snapshot records which songs a map was built from: edit the seed
list and the next run notices and rebuilds.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import config
from .identify import parse_seed

GRAPHS_DIR = config.DATA_DIR / "graphs"
DUMPS_DIR = config.PIPELINE_DIR / "dumps"
SNAPSHOT = "seeds.txt"


def find_seeds_file(path: Path) -> Path:
    """Accept a path from wherever you are, or just a name in the pipeline folder ("seeds2.txt")."""
    for candidate in (path, config.PIPELINE_DIR / path):
        if candidate.is_file():
            return candidate.resolve()
    raise SystemExit(f"Can't find the seed list {path}. Put it in {config.PIPELINE_DIR} or give its full path.")


def graph_dir(seeds_file: Path) -> Path:
    return GRAPHS_DIR / seeds_file.stem


def seed_songs(text: str) -> list[tuple[str, str]]:
    """The (artist, song) pairs in a seed list; comments and blank lines don't count."""
    return [pair for line in text.splitlines() if (pair := parse_seed(line))]


def is_current(directory: Path, seeds_file: Path) -> bool:
    """True if this map exists and was built from the same songs the seed list has now."""
    snapshot = directory / SNAPSHOT
    if not (directory / "songs.parquet").exists() or not snapshot.exists():
        return False
    return seed_songs(snapshot.read_text()) == seed_songs(seeds_file.read_text())


def save_snapshot(directory: Path, seeds_file: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / SNAPSHOT).write_text(seeds_file.read_text())


def dump_path(seeds_file: Path, pin: str | None, now: datetime, directory: Path = DUMPS_DIR) -> Path:
    """A new, never-overwritten file name: when, which seed list, and which pin (if one was given)."""
    name = f"{now:%Y-%m-%d_%H-%M-%S}_{seeds_file.stem}" + (f"_{slug(pin)}" if pin else "")
    path, n = directory / f"{name}.txt", 2
    while path.exists():  # two runs in the same second
        path, n = directory / f"{name}_{n}.txt", n + 1
    return path


def slug(text: str, max_length: int = 40) -> str:
    """'Frank Ocean - Pink + White' -> 'frank-ocean-pink-white' (safe in a file name)."""
    return re.sub(r"[\W_]+", "-", text.casefold()).strip("-")[:max_length].rstrip("-") or "pin"


class Tee(io.TextIOBase):
    """Writes everything to several places at once, like the Unix `tee` command: the screen and a file."""

    def __init__(self, *streams: TextIO) -> None:
        self.streams = streams

    def write(self, text: str) -> int:
        for stream in self.streams:
            stream.write(text)
        return len(text)

    def flush(self) -> None:
        for stream in self.streams:
            stream.flush()
