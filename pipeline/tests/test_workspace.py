import io
from datetime import datetime

from crate_pipeline.workspace import Tee, dump_path, graph_dir, is_current, save_snapshot, seed_songs, slug


def test_each_seed_list_gets_its_own_map_folder(tmp_path):
    assert graph_dir(tmp_path / "seeds2.txt").name == "seeds2"


def test_seed_songs_ignore_comments_and_blank_lines():
    text = "# my list\n\nFrank Ocean - Pink + White\n  \nSlow Pulp - Falling Apart\n"
    assert seed_songs(text) == [("Frank Ocean", "Pink + White"), ("Slow Pulp", "Falling Apart")]


def test_a_map_is_rebuilt_only_when_the_songs_change(tmp_path):
    seeds, directory = tmp_path / "seeds2.txt", tmp_path / "graphs" / "seeds2"
    seeds.write_text("A - One\n")
    assert not is_current(directory, seeds)  # never built

    save_snapshot(directory, seeds)
    (directory / "songs.parquet").write_text("")
    assert is_current(directory, seeds)

    seeds.write_text("# a new comment\nA - One\n")
    assert is_current(directory, seeds)  # comments don't matter

    seeds.write_text("A - One\nB - Two\n")
    assert not is_current(directory, seeds)  # a new song does


def test_dump_names_say_when_which_list_and_which_pin(tmp_path):
    now = datetime(2026, 12, 22, 15, 30, 12)
    path = dump_path(tmp_path / "seeds2.txt", "Frank Ocean - Pink + White", now, tmp_path)
    assert path.name == "2026-12-22_15-30-12_seeds2_frank-ocean-pink-white.txt"
    assert dump_path(tmp_path / "seeds.txt", None, now, tmp_path).name == "2026-12-22_15-30-12_seeds.txt"


def test_dumps_never_overwrite_each_other(tmp_path):
    now = datetime(2026, 12, 22, 15, 30, 12)
    first = dump_path(tmp_path / "seeds.txt", None, now, tmp_path)
    first.write_text("run 1")
    assert dump_path(tmp_path / "seeds.txt", None, now, tmp_path).name.endswith("_2.txt")


def test_slug_keeps_non_english_titles():
    assert slug("死んだ僕の彼女 - hades") == "死んだ僕の彼女-hades"


def test_tee_writes_everywhere():
    screen, file = io.StringIO(), io.StringIO()
    print("hello", file=Tee(screen, file))
    assert screen.getvalue() == file.getvalue() == "hello\n"
