# Project Violet — Claude Code Instructions

## Project Overview

Automated cybersecurity research platform: LLM-powered SSH attacker (Sangria) vs. adaptive LLM-enhanced honeypots (Cowrie). Generates labeled MITRE ATT&CK datasets. Python 3.11+, Docker/Compose, OpenAI/TogetherAI/Ollama.

## Docs Workflow

Implementation plans live in `docs/` organized by status:

- `docs/upcoming/` — Ideas and plans not yet started
- `docs/doing/` — Actively being implemented
- `docs/done/` — Fully implemented

**After finishing implementation of a plan**, move its doc from `doing/` to `done/`.
**When starting work on an upcoming plan**, move it from `upcoming/` to `doing/`.

## Key Entry Points

- `main_menu.py` — interactive CLI (start here)
- `main.py` — core orchestration engine
- `config.py` — all configuration (models, sessions, CHeaT, honeynet topology)

## Directory Map

| Directory | Purpose |
|---|---|
| `Sangria/` | LLM attacker: attack loop, MITRE labeling, model-specific prompt tuning |
| `Blue_Lagoon/` | Docker orchestration, compose generation, credential chaining |
| `Cowrie/` | Modified honeypot with LLM fallback for unknown commands |
| `Reconfigurator/` | Adaptive profile generation, lure enrichment, DB seeding |
| `Purple/` | Analysis, MITRE labeling, CHeaT detection, visualizations |
| `Utils/` | Shared LLM client, JSON helpers, caching |
| `Tests/` | All tests: unit, integration, statistical |
| `docs/how-it-works/` | Architecture documentation per subsystem |

## Code Style

- `snake_case` for all files and identifiers
- Centralize config changes in `config.py` — never hardcode values in modules
- Explicit error handling — never swallow exceptions silently

## Testing

```bash
pytest                   # all tests
pytest -m unit
pytest -m integration
pytest -m statistical
pytest --cov             # with coverage
```

Test files live in `Tests/test_<module>.py`.

## Build & Run

```bash
pip install -r requirements.txt
python main_menu.py
```

## Lure Secret Management

```bash
./scripts/restore_lure_secrets.sh --sanitize   # before committing
./scripts/restore_lure_secrets.sh              # after checkout
```

Secret mappings in `scripts/.lure_secrets` (gitignored). Always sanitize before `git commit`.

## Commit Style

Imperative sentence, no conventional-commit type prefix:
- `Add pentest mode menu entry`
- `Drop inject_all_hop_hosts stub`
- `Fix credential chain hop3 fallback`
