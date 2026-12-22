"""Save and load the graph as two tables: songs.parquet (the dots) and links.parquet (the lines).

Parquet is a compact, typed, column-based file format: much smaller and faster than CSV, and it
keeps lists (like genres) intact. In Phase 3 these same tables move into Postgres.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

import pandas as pd

from .models import Graph, Link, Song


def save_graph(graph: Graph, directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    seeds = set(graph.seeds)
    songs = pd.DataFrame(
        [
            {
                **asdict(s),
                "artist_mbids": list(s.artist_mbids),
                "genres": list(s.genres),
                "styles": list(s.styles),
                "hop": graph.hops[s.mbid],
                "is_seed": s.mbid in seeds,
            }
            for s in graph.songs.values()
        ]
    )
    for column in ("listens", "listeners"):
        songs[column] = songs[column].astype("Int64")  # whole numbers, but allowed to be missing
    links = pd.DataFrame([asdict(link) for link in graph.links], columns=list(Link.__dataclass_fields__))

    songs_path, links_path = directory / "songs.parquet", directory / "links.parquet"
    songs.to_parquet(songs_path, index=False)
    links.to_parquet(links_path, index=False)
    return songs_path, links_path


def load_graph(directory: Path) -> Graph:
    songs = pd.read_parquet(directory / "songs.parquet")
    links = pd.read_parquet(directory / "links.parquet")
    graph = Graph()
    for row in songs.itertuples(index=False):
        graph.songs[row.mbid] = Song(
            mbid=row.mbid,
            title=row.title,
            artist=row.artist,
            artist_mbids=tuple(row.artist_mbids),
            release=row.release,
            listens=_int_or_none(row.listens),
            listeners=_int_or_none(getattr(row, "listeners", None)),
            genres=tuple(row.genres),
            styles=tuple(getattr(row, "styles", ())),  # files saved before Step 4 have no styles
        )
        graph.hops[row.mbid] = int(row.hop)
        if row.is_seed:
            graph.seeds.append(row.mbid)
    graph.links = [Link(**rec) for rec in links.to_dict("records")]
    return graph


def _int_or_none(value) -> int | None:
    return None if value is None or pd.isna(value) else int(value)
