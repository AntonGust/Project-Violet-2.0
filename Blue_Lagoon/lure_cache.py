"""On-disk cache of LLM-enriched profiles for pentest mode.

Keyed by profile stem (filename without extension). One cache entry
per profile — if the source profile is edited, the user must select
"Fresh enrichment" to refresh the cache.
"""
from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = PROJECT_ROOT / "logs" / "pentest_cache"


def _profile_path(stem: str) -> Path:
    return CACHE_DIR / f"{stem}.enriched.json"


def _chains_path(stem: str) -> Path:
    return CACHE_DIR / f"{stem}.lure_chains.json"


def has_cache(stem: str) -> bool:
    """Return True iff a cached enriched profile exists for this stem."""
    return _profile_path(stem).exists()


def load_cached_lures(stem: str) -> tuple[dict, list] | None:
    """Load (enriched_profile, lure_chains) if cached; else None.

    Returns None on missing file or malformed JSON.
    """
    pp = _profile_path(stem)
    if not pp.exists():
        return None
    try:
        profile = json.loads(pp.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

    chains: list = []
    cp = _chains_path(stem)
    if cp.exists():
        try:
            loaded = json.loads(cp.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                chains = loaded
        except (json.JSONDecodeError, OSError):
            chains = []
    return profile, chains


def save_cached_lures(stem: str, profile: dict, chains: list) -> None:
    """Persist an enriched profile + its lure chains to the cache."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _profile_path(stem).write_text(json.dumps(profile, indent=2), encoding="utf-8")
    _chains_path(stem).write_text(json.dumps(chains or [], indent=2), encoding="utf-8")
