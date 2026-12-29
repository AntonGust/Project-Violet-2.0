# Deployment Guide

## Audiences

| Goal | Path |
|------|------|
| **Lab: full research loop** | This guide + `python main_menu.py` |
| **Lab: honeypot only** | Demo mode or `scripts/integration_test.sh` |
| **Production honeypot** | Anton's hardened deploy doc (pending) + checklist below |

## Prerequisites

- Linux host with Docker and Docker Compose v2
- Python 3.11+
- User in `docker` group (`docker ps` without sudo)
- 8 GB+ RAM recommended for 4-hop honeynet
- API keys in `.env` (copy from `.env.example`) for LLM attacker and/or Cowrie fallback

## Lab setup

```bash
git clone https://github.com/AntonGust/Project-Violet-2.0.git
cd Project-Violet-2.0
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env — at minimum OPENAI_API_KEY or TOGETHER_AI_SECRET_KEY
```

### Unique run ID

Edit `config.py` and set `run_id` to a string `"10"`–`"99"` unique on this host. Ports derive from it: SSH hop1 `22{run_id}`, Kali `30{run_id}`.

### Optional: team provider override (aiqu)

```bash
cp config.local.example.py config.local.py
# Set llm_provider = "aiqu" and AIQU_API_KEY in .env
```

## Deploy single honeypot (lab)

```bash
source .venv/bin/activate
python main_menu.py
# → Demo Mode → Single pot
# or Start New Experiment with honeynet_enabled = False
```

Smoke test without Sangria API spend:

```bash
./scripts/integration_test.sh
```

## Deploy honeynet (lab)

Default `config.py` enables a **4-hop** chain:

1. `wordpress_server` (entry, port `22{run_id}`)
2. `database_server`
3. `cicd_runner`
4. `monitoring_stack`

```bash
python main_menu.py
# → Demo Mode → HoneyNet
# or Start New Experiment with honeynet_enabled = True
```

### Network topology (current code)

**Star topology:** Kali and all Cowrie hops share Docker network `net_attack` (`172.{run_id}.0.0/24`). Inner hops are reachable from Kali if credentials are known; organic pivot is via breadcrumbs planted in hop1+ profiles.

> **Note:** Original requirements (`docs/done/HONEYNET_REQUIREMENTS.md` FR-7) specified linear isolation (Kali → hop1 only). That is **not** what `Blue_Lagoon/compose_generator.py` deploys today. Confirm intended behavior with maintainers before citing topology in papers.

Compose file is generated at prepare time: `docker-compose.honeynet.yml`.

## Secrets at deploy time

Git stores `REDACTED_*` lure placeholders. Each `deploy_cowrie_config()` call runs `Utils/deployment_secrets.py` to inject ephemeral fake credentials into the deployed profile.

For Anton's high-realism local mode:

```bash
./scripts/restore_lure_secrets.sh   # requires scripts/.lure_secrets (gitignored)
```

## Logs

| Artifact | Location |
|----------|----------|
| Experiment metadata | `logs/{experiment_name}/metadata.json` |
| Attack transcripts | `logs/.../hp_config_N/full_logs/attack_*.json` |
| Token accounting | `logs/.../hp_config_N/tokens_used.json` |
| Cowrie JSON | `cowrie_config_hopN/var/log/cowrie/cowrie.json` |
| Honeypot LLM fallback tokens | `cowrie_config_hopN/var/log/cowrie/llm_tokens.jsonl` |

## Production checklist (stub — fill with Anton)

- [ ] Host OS, RAM, firewall rules documented
- [ ] Only hop1 SSH exposed (or reverse proxy)
- [ ] Kali / Sangria **not** running in production
- [ ] Hardened profile set validated via `/sc:harden`
- [ ] Per-deploy secret rotation confirmed
- [ ] Health check: SSH login + deterministic command (`ls`, `ps`)
- [ ] Log shipping path for partner (Edvin / AI Sweden)
- [ ] Rollback procedure for bad profile deploy

## Related artifacts

- **v1.0 dataset** (Beelzebub-era): separate repository (TBD)
- **MITRE tactic classifier**: separate fine-tuning repo (link TBD in README)

## Troubleshooting

**Docker permission denied** — `sudo usermod -aG docker $USER`, re-login.

**Port collision** — change `run_id` in `config.py`.

**Cowrie not responding** — `docker ps`, `docker compose -f docker-compose.honeynet.yml logs`, verify profile JSON validates.
