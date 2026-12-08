import pytest

from deck.config import ROOT
from deck.genres import Genre, discover
from deck.models import DeckPlan, FrameSpec
from deck.pipeline.audio import chunk_edges
from deck.pipeline.plan import validate_window
from deck.providers.groq import keys_from_env, seconds
from deck.store import atomic, file_hash, process_lock, read, save


def test_genres_are_data(tmp_path):
    genres, errors = discover(ROOT / "genres")
    assert not errors and set(genres) == {"cinematic-storyboard", "education", "stick-figure"}
    assert "navy" in genres["education"].grammar.lower()
    assert "navy" not in genres["cinematic-storyboard"].grammar.lower()
    source = (ROOT / "genres" / "stick-figure.md").read_text(encoding="utf-8").replace("stick-figure", "new-style")
    (tmp_path / "new-style.md").write_text(source, encoding="utf-8")
    (tmp_path / "broken.md").write_text("not a genre")
    result, errors = discover(tmp_path)
    assert list(result) == ["new-style"] and list(errors) == ["broken.md"]
    assert Genre.parse(source, "new-style").fingerprint == result["new-style"].fingerprint


def plan(*times):
    frames = [FrameSpec(index=i, start=a, end=b, spoken_text="", scene_beat="A leaf falls",
                        image_prompt="A single leaf above the ground", entity_ids=[], transition="cut")
              for i, (a, b) in enumerate(times, 1)]
    return DeckPlan(title="Autumn", entities=[], frames=frames)


def test_timing_snaps_within_tolerance_and_allows_short_tail():
    cadence = {"min_sec": 3.5, "max_sec": 6.5}
    clean = validate_window(plan((0.1, 4.5), (4.6, 9), (9.4, 10.2)), cadence, 0, 10)
    assert [(f.start, f.end) for f in clean.frames] == [(0, 4.5), (4.5, 9), (9, 10)]
    for broken in (plan((0, 2), (2, 8)), plan((0, 4), (4.8, 8)), plan((0, 8))):
        with pytest.raises(ValueError, match="cadence|previous end"):
            validate_window(broken, cadence, 0, 8)
    unknown = plan((0, 4), (4, 8))
    unknown.frames[0].entity_ids = ["unknown"]
    with pytest.raises(ValueError, match="declared"):
        validate_window(unknown, cadence, 0, 8)


def test_silence_aware_chunks():
    edges = chunk_edges(1215, [235, 483, 730, 970, 1120])
    assert edges[:4] == [0, 235, 483, 730]
    assert edges[-1] == 1215
    assert all(120 <= b-a <= 300 for a, b in zip(edges, edges[1:]))
    edges = chunk_edges(601, [])
    assert edges == [0, 240, 480, 601]


def test_atomic_replacement_preserves_the_previous_file_on_interruption(tmp_path):
    path = tmp_path / "manifest.json"
    original = save(path, {"stage": "frames"})

    def interrupted():
        yield b'{"stage":'
        raise RuntimeError("interrupted before fsync")

    with pytest.raises(RuntimeError, match="interrupted"):
        atomic(path, interrupted())
    assert read(path) == {"stage": "frames"} and original == file_hash(path)
    assert [p.name for p in tmp_path.iterdir()] == ["manifest.json"]
    lock = tmp_path / "runner.lock"
    with process_lock(lock), pytest.raises(RuntimeError, match="runner.lock"):
        with process_lock(lock):
            pytest.fail("duplicate writer acquired the lock")


def test_numbered_groq_keys_and_header_seconds(monkeypatch):
    for name in ("GROQ_API_KEY", "GROQ_API_KEY1", "GROQ_API_KEY_2", "GROQ_API_KEYS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GROQ_API_KEYS", "alpha,beta")
    monkeypatch.setenv("GROQ_API_KEY", "alpha")
    monkeypatch.setenv("GROQ_API_KEY1", "gamma")
    monkeypatch.setenv("GROQ_API_KEY_2", "delta")
    assert {"alpha", "beta", "gamma", "delta"} <= set(keys_from_env())
    assert seconds("1m3s250ms") == 63.25
    assert seconds("2.75") == 2.75
