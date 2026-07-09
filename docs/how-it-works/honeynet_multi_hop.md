# HoneyNet Multi-Hop System

## Overview

The HoneyNet extends Project Violet from a single honeypot to a **chain of 2–4 interconnected Cowrie SSH honeypots** (default: 4) that enable staged lateral movement attacks. The system uses Docker bridge networks, credential breadcrumb injection, and real SSH proxying between containers.

> **Topology note (2026):** Deployed code uses **star topology** on `net_attack`. Original requirements FR-7 (`docs/done/HONEYNET_REQUIREMENTS.md`) specified linear isolation (Kali → hop1 only). That linear network layout is **not** what `Blue_Lagoon/compose_generator.py` generates today. Confirm intended behavior before citing in papers.

## Architecture

```
Attacker (Kali) ── net_attack (172.{RUNID}.0.0/24) ──┬── Hop 1 (wordpress_server) — entry, port 22{RUNID}
                                                      ├── Hop 2 (database_server)
                                                      ├── Hop 3 (cicd_runner)
                                                      └── Hop 4 (monitoring_stack)
```

**Behavioral design (attacker-facing):**
- Sangria receives **only hop 1 credentials** (`provide_honeypot_credentials`)
- Inner hops are meant to be discovered via breadcrumbs (`.bash_history`, `/opt/.env`, etc.)
- Real `ssh` from inside a hop uses `SSHProxySession` to reach the next Cowrie

**Network reality (code):**
- All hops share `net_attack` with Kali — direct reachability if credentials are known
- Each hop also has `net_internal_{N}` for database containers and profile realism

## Configuration

```python
# config.py
honeynet_enabled = True
chain_profiles = [
    "Reconfigurator/profiles/wordpress_server.json",    # Hop 1
    "Reconfigurator/profiles/database_server.json",     # Hop 2
    "Reconfigurator/profiles/cicd_runner.json",         # Hop 3
    "Reconfigurator/profiles/monitoring_stack.json",    # Hop 4
]
chain_db_enabled = [True, True, False, False]
```

## Network layout (deployed)

```
net_attack:     172.{RUNID}.0.0/24  — Kali (.2) + all Cowrie hops (.10, .11, .12, .13)
net_internal_1: per-hop DB / internal services (hop 1)
net_internal_2: per-hop DB / internal services (hop 2)
...
```

| Hop | attack_ip (net_attack) | Role |
|-----|--------------------------|------|
| 1 | 172.{RID}.0.10 | Entry (host port 22{RID}) |
| 2 | 172.{RID}.0.11 | Database |
| 3 | 172.{RID}.0.12 | CI/CD |
| 4 | 172.{RID}.0.13 | Monitoring |

## Credential breadcrumb injection

For each hop except the last, credentials to the next hop are injected into vectors including `/etc/hosts`, `~/.bash_history`, `~/.ssh/config`, `/opt/.env`, and `lures.lateral_movement_targets`. See `Blue_Lagoon/credential_chain.py`.

## Real SSH proxying

When `HONEYNET_MODE=true`, Cowrie's SSH handler opens a real paramiko connection to the next hop's Cowrie on port 2222 and relays I/O.

## Session correlation across hops

Post-hoc chaining uses source IP on each hop's Cowrie logs. See `Purple/session_correlator.py`.

## Orchestration flow

```
1. build_chain_manifest()
2. Per hop: enrich lures, inject breadcrumbs, deploy_cowrie_config()
3. generate_honeynet_compose() → docker-compose.honeynet.yml
4. Start containers, run Sangria sessions
5. Optional per-hop reconfiguration (credentials stable in manifest)
6. Purple session correlation
```

## Limitations

- Star `net_attack` may not match FR-7 linear isolation — pending product decision
- Breadcrumb locations are somewhat predictable
- Session logs are per-hop until correlation runs
