import pytest

from crate_pipeline.identify import match_score, normalize, parse_seed, pick_best, resolve


def test_parse_seed_handles_dashes_comments_and_blanks():
    assert parse_seed("N.E.R.D. - Bobby James") == ("N.E.R.D.", "Bobby James")
    assert parse_seed("Slow Pulp – Falling Apart") == ("Slow Pulp", "Falling Apart")
    assert parse_seed("   ") is None
    assert parse_seed("# a comment") is None
    with pytest.raises(ValueError):
        parse_seed("no separator here")


def test_normalize_ignores_case_punctuation_and_features():
    assert normalize("Thinkin' Bout You") == "thinkin bout you"
    assert normalize("Sky Is Tumbling feat. Cise Star") == "sky is tumbling"


def test_variants_are_penalized_unless_requested():
    assert match_score("Fuck My Computer", "Fuck My Computer") == 1.0
    assert match_score("Fuck My Computer", "Fuck My Computer (Frost Children remix)") < 0.85
    assert match_score("Fuck My Computer remix", "Fuck My Computer (Frost Children remix)") >= 0.85
    assert match_score("Fuck My Computer remix", "Fuck My Computer") < 0.85  # asked for the remix


def row(name, listens, mbid):
    return {"recording_name": name, "total_listen_count": listens, "recording_mbid": mbid}


def test_pick_best_prefers_most_played_exact_copy():
    candidates = [row("Everything I Am", 45, "rare"), row("Everything I Am", 372_119, "main")]
    assert pick_best("Everything I Am", candidates)["recording_mbid"] == "main"


def test_pick_best_rejects_a_different_song_with_a_similar_name():
    # The real bug we hit: the lookup returned Kanye's "Everything" for "Everything I Am".
    assert pick_best("Everything I Am", [row("Everything", 999, "wrong")]) is None


class FakeLookup:
    def __init__(self, hit, top):
        self.hit, self.top = hit, top

    def lookup(self, artist, title):
        return self.hit

    def top_recordings(self, artist_mbid):
        return self.top


def test_resolve_switches_to_the_most_played_copy():
    hit = {"recording_mbid": "dup", "recording_name": "Bobby James", "artist_credit_name": "N*E*R*D",
           "artist_mbids": ["nerd"], "release_name": "In Search Of..."}
    top = [{**row("Bobby James", 73_001, "main"), "artist_name": "N*E*R*D", "artist_mbids": ["nerd"]}]
    result = resolve(FakeLookup(hit, top), "N.E.R.D.", "Bobby James")
    assert result.song.mbid == "main"
    assert "most-played" in result.note


def test_resolve_reports_songs_it_cannot_find():
    result = resolve(FakeLookup(None, []), "my dead girlfriend", "hades in the dead of winter")
    assert result.song is None
