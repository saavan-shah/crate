"""Steps 5–8 on a tiny made-up graph, where we know every right answer.

    pin ── a ── c ── d ── e ── f          (f is 5 steps away: off the map)
      \\        /
       b ─────┘                           (c is reachable through a OR b)
"""

import pytest

from crate_pipeline.atlas import Atlas
from crate_pipeline.choose import Knobs, Pick, clean, diversify, popularity_factor, score
from crate_pipeline.explain import explain
from crate_pipeline.genres import GenreIndex
from crate_pipeline.models import Graph, Link, Song
from crate_pipeline.rings import adjacency, explore, ring_name


def make_graph(links, songs=(), seeds=("pin",)):
    graph = Graph()
    given = {s.mbid: s for s in songs}
    names = {m for src, dst, *_ in links for m in (src, dst)} | set(given) | set(seeds)
    for m in sorted(names):
        graph.add_song(given.get(m, Song(mbid=m, title=m.upper(), artist=f"artist {m}", artist_mbids=(f"art-{m}",))), 0)
    graph.seeds = list(seeds)
    for src, dst, weight, *source in links:
        graph.links.append(Link(src, dst, weight, 0, source[0] if source else "song"))
    return graph


CHAIN = [("pin", "a", 1.0), ("pin", "b", 0.5), ("a", "c", 0.9), ("b", "c", 1.0),
         ("c", "d", 1.0), ("d", "e", 1.0), ("e", "f", 1.0)]


# ---- Step 5: find the rings ---------------------------------------------------------------------


def test_a_song_two_steps_away_lands_in_the_frontier():
    reached = explore(adjacency(make_graph(CHAIN)), "pin")
    assert reached["c"].hops == 2
    assert ring_name(reached["c"].hops) == "Frontier"
    assert [ring_name(n) for n in (1, 2, 3, 4, 5)] == ["Neighbors", "Frontier", "Far Lands", "Far Lands", None]


def test_each_song_lands_in_its_closest_ring():
    graph = make_graph(CHAIN + [("e", "a", 1.0)])  # a is 1 step away directly, and 4 via e
    assert explore(adjacency(graph), "pin")["a"].hops == 1


def test_the_strongest_path_is_kept():
    c = explore(adjacency(make_graph(CHAIN)), "pin")["c"]
    assert c.path == ("pin", "a", "c")  # 1.0 x 0.9 = 0.9 beats 0.5 x 1.0 = 0.5
    assert c.strength == pytest.approx(0.9)


def test_songs_more_than_four_steps_away_are_off_the_map():
    reached = explore(adjacency(make_graph(CHAIN)), "pin")
    assert reached["e"].hops == 4 and "f" not in reached


def test_links_work_in_both_directions():
    # "f" was never expanded in the crawl, but as a pin it still has neighbors
    reached = explore(adjacency(make_graph(CHAIN)), "f")
    assert reached["e"].hops == 1


# ---- Step 6: clean up and pick -----------------------------------------------------------------


def test_clean_drops_known_artists_and_extra_versions():
    songs = [
        Song("a", "Redbone", "Childish Gambino", ("cg",)),
        Song("b", "Redbone (Remastered)", "Childish Gambino", ("cg",)),
        Song("c", "Heartless", "Kanye West", ("kanye",)),
    ]
    graph = make_graph([("pin", "a", 1.0), ("pin", "b", 0.9), ("pin", "c", 0.8)], songs)
    reached = explore(adjacency(graph), "pin")
    kept = clean(graph, reached.values(), known_artists=frozenset({"kanye"}))
    assert [r.mbid for r in kept] == ["a"]  # Kanye is known; the remaster is a duplicate of "a"


def test_magnets_and_famous_songs_are_pushed_down():
    assert popularity_factor(1, None, 0, penalty=0.5) == 1.0
    assert popularity_factor(25, None, 0, penalty=0.5) < 0.5
    assert popularity_factor(1, 100, 100, penalty=0.5) == 1.0  # typical: no push
    assert popularity_factor(1, 400, 100, penalty=0.5) == pytest.approx(0.5)  # 4x typical
    assert popularity_factor(25, 10_000, 100, penalty=0.0) == 1.0  # penalty off


def test_far_lands_prefer_songs_that_sound_different_from_the_pin():
    pin = Song("pin", "P", "P", genres=("shoegaze",))
    alike = Song("x", "X", "X", genres=("shoegaze",))
    index = GenreIndex([pin, alike, Song("y", "Y", "Y", genres=("jazz",))])
    reach = explore(adjacency(make_graph(CHAIN)), "pin")["d"]
    assert score(reach, alike, pin, "Far Lands", index, 1.0) < score(reach, alike, pin, "Neighbors", index, 1.0)


def test_diversify_allows_one_song_per_artist():
    songs = [Song(m, m, "Tyler", ("tyler",)) for m in ("t1", "t2", "t3")] + [Song("k", "k", "Kendrick", ("kdot",))]
    graph = make_graph([("pin", s.mbid, 1.0) for s in songs], songs)
    reached = explore(adjacency(graph), "pin")
    scored = [Pick(reached[m], s) for m, s in (("t1", 1.0), ("t2", 0.9), ("t3", 0.8), ("k", 0.1))]
    picks = diversify(graph, scored, GenreIndex(graph.songs.values()), Knobs(per_ring=5), set())
    assert [p.reach.mbid for p in picks] == ["t1", "k"]


def test_diversify_trades_a_little_score_for_a_different_sound():
    songs = [
        Song("s1", "s1", "A", ("a",), genres=("shoegaze", "dream pop")),
        Song("s2", "s2", "B", ("b",), genres=("shoegaze", "dream pop")),  # nearly as good, same sound
        Song("j", "j", "C", ("c",), genres=("jazz", "bossa nova")),  # a bit weaker, new sound
        Song("o", "o", "D", ("d",), genres=("rock",)),
    ]
    graph = make_graph([("pin", s.mbid, 1.0) for s in songs], songs)
    reached = explore(adjacency(graph), "pin")
    scored = [Pick(reached[m], s) for m, s in (("s1", 1.0), ("s2", 0.95), ("j", 0.8), ("o", 0.1))]
    index = GenreIndex(graph.songs.values())

    no_variety = diversify(graph, scored, index, Knobs(per_ring=2, variety=0.0), set())
    some_variety = diversify(graph, scored, index, Knobs(per_ring=2, variety=0.3), set())
    assert [p.reach.mbid for p in no_variety] == ["s1", "s2"]
    assert [p.reach.mbid for p in some_variety] == ["s1", "j"]


# ---- Step 7: explain ---------------------------------------------------------------------------


def test_explanations_name_the_link_and_the_path():
    songs = [
        Song("pin", "Thinkin Bout You", "Frank Ocean", ("fo",), genres=("neo soul",)),
        Song("a", "Redbone", "Childish Gambino", ("cg",), genres=("neo soul", "funk")),
        Song("c", "Kiss of Life", "Sade", ("sade",), genres=("bossa nova",)),
        Song("x", "Other", "Someone", ("x",), genres=("rock",)),
    ]
    graph = make_graph([("pin", "a", 1.0), ("a", "c", 1.0), ("pin", "x", 1.0)], songs)
    index = GenreIndex(graph.songs.values())
    reached = explore(adjacency(graph), "pin")
    pin = graph.songs["pin"]

    assert explain(graph, index, pin, reached["a"]) == 'often played alongside "Thinkin Bout You" · shares neo soul'
    assert explain(graph, index, pin, reached["c"]) == '"Thinkin Bout You" → "Redbone" → this · a jump from neo soul'


def test_artist_links_are_explained_as_fans_of_the_artist():
    songs = [Song("pin", "Bobby James", "N*E*R*D", ("nerd",)), Song("a", "Hey Ya!", "OutKast", ("ok",))]
    graph = make_graph([("pin", "a", 0.7, "artist")], songs)
    reach = explore(adjacency(graph), "pin")["a"]
    assert explain(graph, GenreIndex(graph.songs.values()), graph.songs["pin"], reach) == (
        "fans of N*E*R*D also play OutKast"
    )


# ---- Step 8: the whole thing, plus finding a pin by name -------------------------------------------


def test_atlas_draws_three_rings_without_repeating_an_artist():
    graph = make_graph(CHAIN + [("pin", "c2", 0.4)], [Song("c2", "C2", "artist c", ("art-c",))])
    rings = Atlas(graph).rings("pin")
    assert [r.name for r in rings] == ["Neighbors", "Frontier", "Far Lands"]
    picked = [s.song.mbid for r in rings for s in r.suggestions]
    assert picked == ["a", "b", "c2", "d", "e"]  # c's artist was already used in Neighbors (c2)


def test_find_a_pin_by_artist_and_title_or_title_alone():
    songs = [
        Song("p1", "Pink + White", "Frank Ocean", ("fo",)),
        Song("p2", "Pink", "Aerosmith", ("ae",)),
    ]
    atlas = Atlas(make_graph([("p1", "p2", 1.0)], songs, seeds=("p1",)))
    assert atlas.find("Frank Ocean - Pink+White")[0].mbid == "p1"
    assert atlas.find("pink + white")[0].mbid == "p1"
    assert atlas.find("Nirvana - Lithium") == []
