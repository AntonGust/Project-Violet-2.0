import json
from pathlib import Path
from Blue_Lagoon.lure_cache import load_cached_lures, save_cached_lures, has_cache


def test_save_and_load_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr("Blue_Lagoon.lure_cache.CACHE_DIR", tmp_path)
    profile = {"hostname": "x", "files": []}
    chains = [{"chain_id": "c1", "steps": []}]

    assert not has_cache("wordpress_server")
    assert load_cached_lures("wordpress_server") is None

    save_cached_lures("wordpress_server", profile, chains)

    assert has_cache("wordpress_server")
    loaded = load_cached_lures("wordpress_server")
    assert loaded is not None
    loaded_profile, loaded_chains = loaded
    assert loaded_profile == profile
    assert loaded_chains == chains


def test_load_missing_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr("Blue_Lagoon.lure_cache.CACHE_DIR", tmp_path)
    assert load_cached_lures("nonexistent") is None
    assert not has_cache("nonexistent")


def test_load_corrupted_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr("Blue_Lagoon.lure_cache.CACHE_DIR", tmp_path)
    (tmp_path / "broken.enriched.json").write_text("not json")
    assert load_cached_lures("broken") is None
