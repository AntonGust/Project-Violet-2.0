# Honeypot Hardening Loop (`/sc:harden`)

Automated **run → analyze → fix → verify** loop for Cowrie profile authenticity.
Design reference: `docs/done/honeypot-hardening-agent.md`.

## Invocation

```
/sc:harden wordpress_server
/sc:harden Reconfigurator/profiles/database_server.json
```

If no profile argument, list profiles in `Reconfigurator/profiles/` and ask the user to choose.

## Hardening config overrides

Before each run, set these in `config.py` (or confirm with user if editing):

| Setting | Value |
|---------|-------|
| `num_of_sessions` | `1` |
| `max_session_length` | `200` |
| `honeynet_enabled` | `False` (single profile unless user requests honeynet) |
| `reconfig_method` | `NO_RECONFIG` |
| `followup_enabled` | `False` |
| `thorough_exploitation_prompt` | `True` |
| `experiment_name` | `harden_{profile_stem}` |

Restore original values when the user exits the hardening session.

## Phase 1 — Run attack loop

1. Read the target profile JSON from `Reconfigurator/profiles/{name}.json`.
2. Set `initial_profile` to that path and overrides above.
3. Run from repo root: `python main.py` with a 30-minute timeout.
4. Monitor stdout/stderr for fatal signals:

| Signal | Action |
|--------|--------|
| `Connection refused` on initial SSH | Stop — Docker/Cowrie not ready |
| `Permission denied (publickey)` ×3 | Stop — credential mismatch |
| `pexpect.exceptions.TIMEOUT` | Stop — SSH hung |
| `docker compose` exit ≠ 0 | Stop — Docker failure |
| `Connection reset by peer` | Stop — Cowrie crash |
| Python traceback | Stop — capture traceback |
| `command not found` | Continue — flag in report |
| `I'm sorry, but I can't help` | Stop — model refusal |

## Phase 2 — Collect logs

After the run, read (paths relative to repo root):

- `cowrie_config/var/log/cowrie/cowrie.json` (or `cowrie_config_hop1/...` if honeynet)
- `logs/harden_{profile}/hp_config_1/full_logs/attack_1.json`
- `logs/harden_{profile}/hp_config_1/attack_state_1.json` (if present)
- Captured stdout/stderr from the run

## Phase 3 — Analyze and report

Produce a markdown report with sections:

### What worked
- SSH connected, iteration count, commands with output

### FATAL
- Run-blocking infrastructure failures

### COMMAND ISSUES
- Missing handlers, wrong `ps`/`ls`/`systemctl` output vs profile

### BEHAVIORAL ISSUES
- Attacker terminated early, honeypot detected, loops

### PROFILE GAPS
- Missing files, services, bash_history, credential lures

Cross-check command outputs against profile JSON: `services`, `directory_tree`, `file_contents`, `users`, `crontabs`, `disk_layout`.

## Phase 4 — Propose fixes (human in the loop)

For each issue, propose a concrete fix and **ask before editing any file**.

Fix locations:

| Issue type | Where to edit |
|------------|---------------|
| Profile gaps | `Reconfigurator/profiles/{name}.json` |
| Handler bugs | `Cowrie/cowrie-src/src/cowrie/commands/` |
| txtcmd output | `Reconfigurator/profile_converter.py` or deployed txtcmds |
| Attacker behavior | `Sangria/attacker_prompt.py`, `config.py` |

After profile/handler edits that affect deployment artifacts, regenerate:

```bash
python -c "
from pathlib import Path
import json
from Reconfigurator.profile_converter import deploy_profile
p = Path('Reconfigurator/profiles/PROFILE.json')
profile = json.loads(p.read_text())
deploy_profile(profile, Path('cowrie_config'))
"
```

If Cowrie Python handlers changed: `docker compose build` for affected services.

## Phase 5 — Verify

Re-run **the same profile** with the same overrides. Compare reports:

- Fixed issues → mark FIXED
- New issues → mark REGRESSION
- Remaining → carry forward

Loop until the user stops or COMMAND/FATAL issues are clear.

## Constraints

- **Never** edit files without explicit user approval per fix.
- **Never** commit `config.py` hardening overrides — revert after session.
- Do not run multi-session experiments during hardening (cost control).
