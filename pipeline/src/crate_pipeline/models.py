"""The two building blocks of Crate's graph: songs (dots) and links (lines between them)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Song:
    mbid: str  # MusicBrainz recording ID: the song's exact "passport number"
    title: str
    artist: str
    artist_mbids: tuple[str, ...] = ()
    release: str = ""
    listens: int | None = None
    listeners: int | None = None  # how many different people have played it: how well-known it is
    genres: tuple[str, ...] = ()  # MusicBrainz genres: broad, community-voted ("indie rock")
    styles: tuple[str, ...] = ()  # Discogs styles of the album: finer ("Neo Soul", "Shoegaze")


@dataclass(frozen=True)
class Link:
    src: str  # song we expanded
    dst: str  # song it led to
    weight: float  # 0–1 strength, comparable across link types
    score: int  # ListenBrainz's raw score, kept for reference
    source: str  # "song": songs played together; "artist": fallback via similar artists


@dataclass
class Graph:
    songs: dict[str, Song] = field(default_factory=dict)
    hops: dict[str, int] = field(default_factory=dict)  # fewest steps from any seed
    seeds: list[str] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)

    def add_song(self, song: Song, hop: int) -> bool:
        """Add a song if it's new. Returns True if it was new."""
        if song.mbid in self.songs:
            return False
        self.songs[song.mbid] = song
        self.hops[song.mbid] = hop
        return True
