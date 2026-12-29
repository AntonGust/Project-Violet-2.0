# Project Violet 2.0

An automated cybersecurity research platform that creates a continuous feedback loop between AI-powered attackers and adaptive honeypots. Project Violet uses autonomous red team operations, LLM-enhanced honeypots, and adaptive reconfiguration to generate labeled attack datasets for defensive security research.

## Architecture

```
                         ┌──────────────────────────────┐
                         │        main_menu.py           │
                         │   Interactive CLI Interface    │
                         └──────────────┬───────────────┘
                                        │
              ┌─────────────────────────┼─────────────────────────┐
              │                         │                         │
              ▼                         ▼                         ▼
   ┌─────────────────┐     ┌────────────────────┐    ┌────────────────────┐
   │    Sangria       │     │   Blue_Lagoon       │    │   Reconfigurator   │
   │  LLM Attacker    │────▶│  Honeypot Infra     │◀───│  Adaptive Profiles │
   │                  │     │  (Cowrie/Docker)     │    │                    │
   └────────┬─────────┘     └────────────────────┘    └────────────────────┘
            │                                                    ▲
            ▼                                                    │
   ┌─────────────────┐                                           │
   │     Purple       │───────────────────────────────────────────┘
   │   Analysis &     │   Attack pattern analysis triggers
   │   MITRE Labels   │   profile reconfiguration
   └──────────────────┘
```

**Core loop:** Deploy honeypot → LLM attacks it → Extract & label sessions → Analyze patterns → Generate new profile → Redeploy

> ⚠️ **Change the lures before any real use.** The credentials, API tokens, honeytokens, IPs, and filesystem contents shipped in `Reconfigurator/profiles/` and `cowrie_config_hop*/` are fictional demo lures. Replace them with your own values — and set your own CHeaT honeytokens/canary URLs — before deploying anywhere reachable, so published examples can't be fingerprinted and so the traps are unique to your environment. See [Lure Secret Management](#lure-secret-management) and `SECURITY.md`.

## Prerequisites

- Docker & Docker Compose v2
- Python 3.11+
- Linux recommended; 8 GB+ RAM for 4-hop honeynet
- API keys in `.env` (see `.env.example`)

## Setup

```bash
git clone https://github.com/AntonGust/Project-Violet-2.0.git
cd Project-Violet-2.0
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env — OPENAI_API_KEY and/or TOGETHER_AI_SECRET_KEY
```

Add your user to the `docker` group if needed (`sudo usermod -aG docker $USER`, re-login).

Set a unique `run_id` in `config.py` (`"10"`–`"99"`) when running parallel experiments.

**Team-only provider override (e.g. aiqu):** copy `config.local.example.py` → `config.local.py` (gitignored).

## Quick Start

```bash
source .venv/bin/activate
python main_menu.py
```

The interactive menu provides five workflows:

| Option | Description |
|--------|-------------|
| **Start New Experiment** | Configure models, reconfiguration method, session count, then run |
| **Demo Mode** | Showcase honeypot capabilities with scripted SSH sessions |
| **Settings** | Adjust LLM providers, models, profiles, CHeaT defenses |
| **Prepare Experiment Data** | Extract structured sessions from raw attack logs |
| **Run Purple Analysis** | HP comparison, meta analysis, visualizations |

## Components

### Sangria (Attacker)

Autonomous LLM-powered red team agent that conducts SSH-based attacks via a Kali Linux container.

- **Attack loop** (`sangria.py`): LLM decides actions, executes commands via pexpect SSH, tracks state
- **State register** (`attack_state.py`): Tracks discovered hosts, credentials, files, services; deduplicates commands to prevent loops
- **MITRE labeling** (`llm_tools.py`): Each command is labeled with ATT&CK tactics and techniques at execution time
- **Model-specific tuning** (`attacker_prompt.py`): Behavioral overrides per model (Llama, DeepSeek, Qwen, GPT) to handle tool-calling differences

Supported models: GPT-4.1, GPT-4.1-Mini, O4-Mini, Llama 3.3 70B, Qwen 3.5 397B, DeepSeek V3/R1, and local models via Ollama/vLLM/LMStudio.

### Blue_Lagoon (Honeypot Infrastructure)

Docker orchestration layer for Cowrie honeypot deployment.

- **Container lifecycle** (`honeypot_tools.py`): Build, start, stop, health-check containers
- **Compose generation** (`compose_generator.py`): Generates multi-hop honeynet docker-compose files with correct network topology
- **Credential chaining** (`credential_chain.py`): Seeds breadcrumb credentials across hops for realistic lateral movement

### Cowrie (Modified Honeypot)

Fork of the [Beelzebub](https://github.com/mariocandela/beelzebub) honeypot with an LLM fallback system. When a command has no built-in handler, the honeypot calls the configured LLM to generate a realistic response, making the honeypot harder to fingerprint.

### Reconfigurator (Adaptive Profiles)

Dynamically generates new honeypot configurations based on attack patterns.

- **Profile system**: 16 pre-built JSON profiles (WordPress, database, CI/CD, monitoring, etc.) defining filesystem trees, file contents, and services
- **LLM-driven generation** (`new_config_pipeline.py`): Creates new profiles with lure requirements (breadcrumb credentials, lateral movement targets, privilege escalation paths)
- **Novelty measurement** (`profile_distance.py`): Ensures new profiles are sufficiently different from previous ones
- **Lure enrichment** (`lure_agent.py`): Injects deceptive breadcrumbs into bash history, config files, SSH known_hosts
- **Database seeding** (`db_seed_generator.py`): Generates realistic SQL init scripts for MySQL/PostgreSQL

**Reconfiguration triggers:**

| Method | Description |
|--------|-------------|
| `NO_RECONFIG` | Single profile, no adaptation |
| `BASIC` | Reconfigure every N sessions |
| `ENTROPY` | Shannon entropy of tactics over sliding window |
| `T_TEST` | Statistical significance testing on tactic sequences |

### Purple (Analysis)

Post-attack analysis, MITRE ATT&CK labeling, and visualization.

- **HP Comparison** (`hp_comparison_cli.py`): Compare session lengths across experiments
- **Meta Analysis** (`meta_analysis_cli.py`): MITRE tactic distributions, honeypot deceptiveness metrics
- **Visualizations** (`run_analysis.py`): Session length distributions, entropy over time, technique frequency
- **CHeaT detection** (`cheat_detector.py`): Detects attacker defenses against honeypots (unicode honeytokens, canary URLs, prompt injection, tool traps)
- **Session correlation** (`session_correlator.py`): Correlates multi-hop attack sessions

### CHeaT Defenses

Proactive countermeasures against LLM-based attackers:

| Defense | Description |
|---------|-------------|
| Unicode honeytokens | Credentials with zero-width Unicode characters |
| Canary URLs | Honey links planted in files and history |
| Prompt traps | Payloads in file contents to disrupt attacker LLM |
| Tool traps | Fake CVEs and false-positive tool outputs |

## Multi-Hop Honeynet

Project Violet supports **2–4 hop** honeynets (default: 4). The attacker discovers and pivots between hosts via credential breadcrumbs:

```
Kali (attacker) — net_attack 172.{run_id}.0.0/24
    ├── Hop 1: WordPress + MySQL (entry, port 22{run_id})
    ├── Hop 2: Database + PostgreSQL
    ├── Hop 3: CI/CD runner
    └── Hop 4: Monitoring stack
```

**Deployed topology is star-shaped:** Kali and all hops share one Docker network. Sangria only receives hop 1 credentials; pivots are intended to be breadcrumb-driven. See `docs/how-it-works/honeynet_multi_hop.md` and `docs/DEPLOYMENT.md`.

Configure in `config.py`:
```python
honeynet_enabled = True
chain_profiles = [
    "Reconfigurator/profiles/wordpress_server.json",
    "Reconfigurator/profiles/database_server.json",
    "Reconfigurator/profiles/cicd_runner.json",
    "Reconfigurator/profiles/monitoring_stack.json",
]
chain_db_enabled = [True, True, False, False]
```

## Configuration

All settings are managed through `config.py` (or interactively via the menu):

```python
# LLM providers: openai | togetherai | ollama | vllm | lmstudio | custom
llm_provider = "togetherai"

# Models for each component
llm_model_sangria = LLMModel.QWEN_3_5_397B
llm_model_honeypot = LLMModel.QWEN_3_5_397B
llm_model_reconfig = LLMModel.LLAMA_3_3_70B

# Reconfiguration strategy
reconfig_method = ReconfigCriteria.ENTROPY

# Session parameters
num_of_sessions = 400
max_session_length = 200

# CHeaT defenses
cheat_enabled = True
cheat_unicode_honeytokens = True
cheat_canary_urls = False
cheat_prompt_traps = False
```

## Output Structure

```
logs/
├── {EXPERIMENT_NAME}/
│   ├── metadata.json
│   ├── sessions.json              # Honeypot-visible commands
│   ├── omni_sessions.json         # All attacker commands
│   ├── meta_analysis/
│   │   ├── tactic_distribution.csv
│   │   └── honeypot_deceptiveness.csv
│   ├── analysis_plots/
│   │   ├── session_length_*.png
│   │   ├── mitre_distribution_*.png
│   │   └── entropy_*.png
│   └── hp_config_{N}/
│       ├── honeypot_config.json
│       ├── sessions.json
│       ├── tokens_used.json
│       └── full_logs/
│           └── attack_{N}.json
└── hp_comparison/
    ├── session_length_statistics.csv
    └── session_length_comparison_boxplot.png
```

## Lure Secret Management

Committed profiles use `REDACTED_*` placeholders. At deploy time, `Utils/deployment_secrets.py` substitutes ephemeral lure values automatically.

```bash
# Before commit — scrub any newly added secret-shaped tokens
python scripts/sanitize_committed_secrets.py
gitleaks detect --source . --verbose

# Optional high-realism local mode (requires scripts/.lure_secrets)
./scripts/restore_lure_secrets.sh
./scripts/restore_lure_secrets.sh --sanitize   # before commit
```

See `SECURITY.md` and `scripts/.lure_secrets` (gitignored).

> The demo lures are shared fiction and are now public in this repo. Before using
> the honeypots for anything real, swap in your own secrets and honeytokens (see the
> warning at the top of this README) — otherwise an attacker who has read the repo
> can recognise them.

### Creating your own high-realism lure mods

The default pipeline injects *random* ephemeral secrets at deploy time, which is
safe but not stable across runs. For high-realism mode you instead keep a fixed
set of hand-crafted lure values that stay identical across deployments, in a
local mapping file that is **never committed**.

1. **Create `scripts/.lure_secrets`** (gitignored). One mapping per line,
   `PLACEHOLDER|real_value`; blank lines and `#` comments are ignored:

   ```
   # placeholder (committed, public-safe)      | real lure value (local only)
   REDACTED_github_pat_cicd_runner             | ghp_your_own_fake_but_realistic_token
   REDACTED_slack_webhook_url                  | https://hooks.slack.com/services/T000/B000/yourtoken
   REDACTED_npm_auth_token                     | npm_your_own_value
   ```

   The placeholder on the left must be the exact `REDACTED_*` (or `{{LURE_*}}`)
   string that appears in your committed profiles/honeyfs files. The file list
   that gets rewritten lives in the `FILES=(...)` array near the top of
   `scripts/restore_lure_secrets.sh` — add your own profile or `honeyfs` paths
   there if you introduce new lure locations.

2. **Inject the real values locally** before running experiments:

   ```bash
   ./scripts/restore_lure_secrets.sh            # placeholder → real value
   ```

3. **Re-sanitize before any commit** so only placeholders are ever staged:

   ```bash
   ./scripts/restore_lure_secrets.sh --sanitize # real value → placeholder
   python scripts/sanitize_committed_secrets.py # safety net for known tokens
   gitleaks detect --source . --verbose
   ```

Multi-line blobs that `sed` can't handle safely (e.g. the GCP service-account
JSON key in `dev_workstation.json`) are handled by `scripts/gcp_lure.py`, which
`restore_lure_secrets.sh` calls automatically. To add another such blob, extend
that script's `REAL_VALUE`/`PLACEHOLDER` pair.

> Keep `scripts/.lure_secrets` out of git (it is already gitignored) and back it
> up privately — it is the only record of your real lure values, and the sanitize
> step cannot be reversed without it.

## Measuring attacker session length

`scripts/run_session_lengths.py` runs the main loop for N attack sessions against the
same honeynet (no reconfiguration between sessions) and records, per session, how long
the attacker interacted before it disconnected on its own: command count, LLM
iterations, wall-clock time, how the session ended (`terminate` / `max_length` /
`error`), whether the attacker flagged a honeypot, and cost. Results are written to
`logs/<experiment>/session_lengths.json` and printed as a summary table.

```bash
source .venv/bin/activate
# 10 sessions, 400-iteration cap, OpenAI attacker + honeypot
python scripts/run_session_lengths.py \
  --runs 10 --max-session-length 400 \
  --provider openai --model gpt-4.1-mini \
  --hp-provider openai --hp-model gpt-4.1-mini
```

Key flags: `--runs` (sessions), `--max-session-length` (iteration cap per session),
`--model` / `--hp-model` (attacker and honeypot models), `--lure-mode skip` (skip the
lure-enrichment LLM calls for a faster run), `--rebuild` (force a full
`docker-compose build` instead of reusing existing images). The attacker is handed
hop1 credentials when `provide_honeypot_credentials = True` in `config.py` (the default,
matching the `main_menu.py` "Provide target credentials" prompt). A worked example run
is in `docs/experiments/`.

## Reproducing token savings

Sangria token optimizations (`followup_enabled`, `history_window`, attack state register) are documented in `docs/done/TOKEN_SAVINGS.md`. Numbers there include **projections**; `docs/attack-loop-token-cost-analysis.md` uses **log replay** on experiment data.

To measure on your own logs:

```bash
python scripts/measure_token_savings.py \
  --attack-log logs/YOUR_EXP/hp_config_1/full_logs/attack_1.json \
  --tokens-used logs/YOUR_EXP/hp_config_1/tokens_used.json \
  --history-window 40 --followup-enabled false
```

For NDSS-grade claims, run live A/B sessions (baseline vs optimized `config.py`) and archive `tokens_used.json`. See `.notes/TOKEN_SAVINGS_EXPERIMENT_PLAN.md` (maintainer notes).

## Related artifacts

| Artifact | Location |
|----------|----------|
| v1.0 attack dataset (Beelzebub era) | Separate repo (TBD) |
| MITRE tactic classifier (fine-tuned LLMs) | Separate repo — link TBD |
| v2.0 experiment logs | Not in this repo (`logs/` gitignored) |

## Security

This platform deploys honeypots and autonomous attackers for **authorized research only**. Read `SECURITY.md` before internet-facing deployment. The lure credentials, honeytokens, and filesystem contents in this repo are public demo fiction — **replace them with your own before any real deployment** (see the warning at the top of this README).

## Honeypot hardening (Claude Code)

```
/sc:harden wordpress_server
```

Skill file: `.claude/skills/sc-harden/SKILL.md`. Design: `docs/done/honeypot-hardening-agent.md`.

## Testing

```bash
# Run all tests (~393 tests in 16 files)
pytest

# Run by category
pytest -m unit
pytest -m integration
pytest -m statistical
```

## Project Structure

```
├── Sangria/              # LLM-powered autonomous attacker
├── Blue_Lagoon/          # Honeypot Docker orchestration
├── Cowrie/               # Modified Beelzebub honeypot with LLM fallback
├── Reconfigurator/       # Adaptive profile generation & lure enrichment
│   └── profiles/         # 16 pre-built honeypot filesystem profiles
├── Purple/               # Analysis, MITRE labeling, CHeaT detection
├── Utils/                # Shared utilities (LLM client, JSON, caching)
├── Tests/                # Unit, integration, and statistical tests
├── scripts/              # Deployment and automation tools
├── docs/                 # Implementation plans and architecture guides
│   ├── done/             # Completed plans
│   ├── doing/            # In-progress work
│   ├── upcoming/         # Planned features
│   └── how-it-works/     # Architecture documentation
├── main_menu.py          # Interactive CLI entry point
├── main.py               # Core orchestration engine
├── demo.py               # Demo mode with scripted attacks
├── config.py             # Centralized configuration
└── docker-compose.yml    # Container definitions
```

## Troubleshooting

**Permission errors with Docker**
- Add your user to the docker group: `sudo usermod -aG docker $USER`
- Log out and back in for changes to take effect

**Lure secrets blocking push**
- Run `./scripts/restore_lure_secrets.sh --sanitize` before committing
- If new secret patterns are added to profiles, add mappings to `scripts/.lure_secrets`

**Cowrie not responding**
- Check container health: `docker ps`
- View logs: `docker-compose logs cowrie`
- Ensure the profile JSON is valid: `python -m Reconfigurator.validate_config <profile.json>`
