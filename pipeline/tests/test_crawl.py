from crate_pipeline.crawl import crawl, expand, genres_from_tags
from crate_pipeline.models import Song


def sim(mbid, artist, score):
    return {"recording_mbid": mbid, "recording_name": mbid.upper(), "artist_credit_name": artist, "score": score}


class FakeClient:
    """A tiny made-up music world, so tests run instantly and offline.

    a -> b, c, d, e, f  (plenty of song-level links)
    b -> g              (too few song links -> must fall back to similar artists)
    """

    SIMILAR = {
        "a": [sim("b", "B", 100), sim("c", "C", 80), sim("d", "D", 60), sim("e", "E", 40), sim("f", "F", 20)],
        "b": [sim("g", "G", 50)],
    }
    ARTISTS = {"artist-b": [{"artist_mbid": "artist-x", "name": "X", "score": 30}]}
    TOP = {"artist-x": [{"recording_mbid": "x1", "recording_name": "X1", "artist_name": "X",
                         "artist_mbids": ["artist-x"], "total_listen_count": 500}]}
    META = {"b": {"artist": {"artists": [{"artist_mbid": "artist-b"}]},
                  "tag": {"artist": [{"tag": "shoegaze", "genre_mbid": "g1", "count": 3}]}}}

    def similar_recordings(self, mbid):
        return self.SIMILAR.get(mbid, [])

    def similar_artists(self, artist_mbid):
        return self.ARTISTS.get(artist_mbid, [])

    def top_recordings(self, artist_mbid):
        return self.TOP.get(artist_mbid, [])

    def recording_metadata(self, mbids):
        return {m: self.META[m] for m in mbids if m in self.META}

    def popularity(self, mbids):
        return {m: 10 for m in mbids}


def song(mbid, **kw):
    return Song(mbid=mbid, title=mbid.upper(), artist=mbid.upper(), **kw)


def test_expand_keeps_only_the_strongest_links_scaled_to_0_1():
    found = expand(FakeClient(), song("a"), keep=3)
    assert [s.mbid for s, _ in found] == ["b", "c", "d"]
    assert [link.weight for _, link in found] == [1.0, 0.8, 0.6]
    assert all(link.source == "song" for _, link in found)


def test_expand_falls_back_to_similar_artists_when_song_links_are_scarce():
    found = expand(FakeClient(), song("b", artist_mbids=("artist-b",)), keep=3)
    assert [(s.mbid, link.source) for s, link in found] == [("x1", "artist")]
    assert found[0][1].weight < 1.0  # artist links count as weaker evidence


def test_expand_limits_songs_per_artist():
    class OneArtist(FakeClient):
        SIMILAR = {"a": [sim(f"t{i}", "Tyler", 100 - i) for i in range(10)]}

    found = expand(OneArtist(), song("a"), keep=5)
    assert len(found) == 2  # MAX_PER_ARTIST


def test_crawl_records_fewest_hops_and_uses_metadata_for_the_fallback():
    graph = crawl(FakeClient(), [song("a")], fanout=(5, 5), workers=2, progress=lambda _: None)
    assert graph.seeds == ["a"]
    assert graph.hops["a"] == 0 and graph.hops["b"] == 1
    assert graph.hops["x1"] == 2  # reached through b's artist fallback
    assert graph.songs["b"].genres == ("shoegaze",)
    assert graph.songs["b"].listeners == 10


def test_genres_prefer_song_level_tags_and_skip_unofficial_ones():
    tags = {
        "recording": [{"tag": "neo soul", "genre_mbid": "1", "count": 1}],
        "artist": [{"tag": "r&b", "genre_mbid": "2", "count": 9}, {"tag": "seen live", "count": 50}],
    }
    assert genres_from_tags(tags) == ("neo soul", "r&b")
