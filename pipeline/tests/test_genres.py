import math

from crate_pipeline.genres import GenreIndex, add_styles, album_styles, labels, primary_artist
from crate_pipeline.models import Graph, Song
from crate_pipeline.store import load_graph, save_graph


def result(title, *styles):
    return {"title": title, "style": list(styles)}


class FakeDiscogs:
    """Answers searches from a small table, and records every search so tests can count them."""

    def __init__(self, table):
        self.table = table  # (artist, album or None, kind) -> results
        self.calls = []

    def search(self, artist, album=None, kind="master", limit=5):
        self.calls.append((artist, album, kind))
        return self.table.get((artist, album, kind, limit), self.table.get((artist, album, kind), []))


def song(mbid, genres=(), styles=(), artist="A", release="R"):
    return Song(mbid=mbid, title=mbid, artist=artist, release=release, genres=genres, styles=styles)


# ---- fetching styles ----------------------------------------------------------------------------


def test_primary_artist_drops_featured_guests():
    assert primary_artist("Tyler, The Creator feat. Kali Uchis") == "Tyler, The Creator"
    assert primary_artist("Kendrick Lamar featuring Jay Rock") == "Kendrick Lamar"
    assert primary_artist("Simon & Garfunkel") == "Simon & Garfunkel"


def test_album_styles_come_from_the_songs_own_album():
    client = FakeDiscogs({
        ("Frank Ocean", "Channel Orange", "master"): [result("Frank Ocean - Channel Orange", "Neo Soul", "Soul")],
    })
    match = album_styles(client, "Frank Ocean", "Channel Orange")
    assert (match.styles, match.level) == (("Neo Soul", "Soul"), "album")
    assert client.calls == [("Frank Ocean", "Channel Orange", "master")]  # found it: no extra requests


def test_single_pressing_is_used_when_an_album_has_no_master():
    client = FakeDiscogs({("Basement", "Covet", "release"): [result("Basement (3) - Covet", "Emo")]})
    assert album_styles(client, "Basement", "Covet").styles == ("Emo",)


def test_wrong_album_is_rejected_and_artist_styles_stand_in():
    client = FakeDiscogs({
        # Discogs' fuzzy search returns a different album: we must not trust its styles
        ("Medasin", "Irene", "master"): [result("Medasin - Always In A Hurry", "Smooth Jazz")],
        ("Medasin", None, "release", 25): [
            result("Medasin - Mr. Skitters", "Ambient", "Downtempo"),
            result("Medasin - RIPPLS", "Downtempo"),
            result("Someone Else - Remixes", "Trance"),  # another artist: ignored
        ],
    })
    match = album_styles(client, "Medasin", "Irene")
    assert match.level == "artist"
    assert match.styles == ("Downtempo", "Ambient")  # most common first; no Smooth Jazz, no Trance


def test_artist_sharing_a_name_is_not_mixed_up():
    client = FakeDiscogs({
        # the right album, by "Steve Lacy (4)", but it lists no styles...
        ("Steve Lacy", "Some", "release"): [result("Steve Lacy (4) - Some")],
        # ...so the fallback must ignore the jazz saxophonist who is also called Steve Lacy
        ("Steve Lacy", None, "release", 25): [
            result("Steve Lacy - Reflections", "Free Jazz"),
            result("Steve Lacy (4) - Gemini Rights", "Contemporary R&B"),
        ],
    })
    assert album_styles(client, "Steve Lacy", "Some").styles == ("Contemporary R&B",)


def test_unknown_artist_gets_no_styles():
    assert album_styles(FakeDiscogs({}), "Nobody", "Nothing").level == "none"


def test_add_styles_looks_up_each_album_once():
    graph = Graph()
    for mbid in ("s1", "s2", "s3"):  # three songs from the same album
        graph.add_song(song(mbid, artist="Slow Pulp", release="Moveys"), hop=0)
    client = FakeDiscogs({("Slow Pulp", "Moveys", "master"): [result("Slow Pulp - Moveys", "Indie Rock")]})

    levels = add_styles(client, graph, progress=lambda _: None)

    assert len(client.calls) == 1
    assert levels == {"album": 3}
    assert all(s.styles == ("Indie Rock",) for s in graph.songs.values())


def test_styles_survive_saving_and_loading(tmp_path):
    graph = Graph()
    graph.add_song(song("s1", genres=("rock",), styles=("Shoegaze",)), hop=0)
    save_graph(graph, tmp_path)
    assert load_graph(tmp_path).songs["s1"].styles == ("Shoegaze",)


# ---- comparing songs ---------------------------------------------------------------------------


def test_labels_merge_sources_and_spellings():
    assert labels(song("x", genres=("hip hop", "neo soul"), styles=("Hip-Hop", "Neo Soul"))) == {"hip hop", "neo soul"}


def test_sharing_a_rare_label_counts_more_than_sharing_a_common_one():
    # "rock" is on every song; "shoegaze" on only two.
    a = song("a", genres=("rock", "shoegaze"))
    b = song("b", genres=("rock", "shoegaze"))
    c = song("c", genres=("rock", "emo"))
    d = song("d", genres=("rock", "pop"))
    index = GenreIndex([a, b, c, d])

    assert index.weight["rock"] == 0.0  # log(4/4): tells us nothing
    assert math.isclose(index.similarity(a, b), 1.0)
    assert index.similarity(a, c) == 0.0  # only "rock" in common, which carries no weight
    assert index.most_specific(c, n=1) == ["emo"]


def test_similarity_is_zero_without_labels():
    index = GenreIndex([song("a"), song("b", genres=("rock",))])
    assert index.similarity(song("a"), song("b", genres=("rock",))) == 0.0
