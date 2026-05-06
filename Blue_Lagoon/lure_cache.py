"""On-disk cache of LLM-enriched profiles.

Keyed by profile stem (filename without extension). One cache entry
per profile — if the source profile is edited, the user must select
"Fresh enrichment" to refresh the cache.

Two caches live side by side:
  CACHE_DIR      — pentest mode (logs/pentest_cache)
  MAIN_CACHE_DIR — main experiment loop (logs/main_cache)

The load/save/has helpers accept an optional cache_dir; when omitted
they fall back to CACHE_DIR for backward compatibility with pentest
callers.
"""
from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = PROJECT_ROOT / "logs" / "pentest_cache"
MAIN_CACHE_DIR = PROJECT_ROOT / "logs" / "main_cache"


def _resolve(cache_dir: Path | None) -> Path:
    return cache_dir if cache_dir is not None else CACHE_DIR


def _profile_path(stem: str, cache_dir: Path | None = None) -> Path:
    return _resolve(cache_dir) / f"{stem}.enriched.json"


def _chains_path(stem: str, cache_dir: Path | None = None) -> Path:
    return _resolve(cache_dir) / f"{stem}.lure_chains.json"


def has_cache(stem: str, cache_dir: Path | None = None) -> bool:
    """Return True iff a cached enriched profile exists for this stem."""
    return _profile_path(stem, cache_dir).exists()


def load_cached_lures(
    stem: str, cache_dir: Path | None = None
) -> tuple[dict, list] | None:
    """Load (enriched_profile, lure_chains) if cached; else None.

    Returns None on missing file or malformed JSON.
    """
    pp = _profile_path(stem, cache_dir)
    if not pp.exists():
        return None
    try:
        profile = json.loads(pp.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

    chains: list = []
    cp = _chains_path(stem, cache_dir)
    if cp.exists():
        try:
            loaded = json.loads(cp.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                chains = loaded
        except (json.JSONDecodeError, OSError):
            chains = []
    return profile, chains


def save_cached_lures(
    stem: str, profile: dict, chains: list, cache_dir: Path | None = None
) -> None:
    """Persist an enriched profile + its lure chains to the cache."""
    target = _resolve(cache_dir)
    target.mkdir(parents=True, exist_ok=True)
    _profile_path(stem, cache_dir).write_text(
        json.dumps(profile, indent=2), encoding="utf-8"
    )
    _chains_path(stem, cache_dir).write_text(
        json.dumps(chains or [], indent=2), encoding="utf-8"
    )


def clear_cache(cache_dir: Path) -> int:
    """Delete all cached enriched profiles + chains in cache_dir.

    Returns the number of enriched-profile files removed.
    """
    if not cache_dir.exists():
        return 0
    count = 0
    for enriched in cache_dir.glob("*.enriched.json"):
        try:
            enriched.unlink()
            count += 1
        except OSError:
            continue
        chains = cache_dir / f"{enriched.stem.removesuffix('.enriched')}.lure_chains.json"
        if chains.exists():
            try:
                chains.unlink()
            except OSError:
                pass
    return count
