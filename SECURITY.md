# Security Policy

## Purpose

Project Violet is a **cybersecurity research platform**. It deploys SSH honeypots, runs autonomous LLM-driven attack sessions, and collects labeled interaction data. It is intended for **controlled lab environments** and academic research — not for deployment against systems you do not own or lack explicit authorization to test.

## Responsible use

By using this software you agree to:

1. Deploy honeypots only on infrastructure you control or have written permission to use.
2. Not expose honeynets to the public internet without network hardening, monitoring, and an incident response plan.
3. Not use Sangria (the LLM attacker) against third-party systems.
4. Comply with applicable laws, institutional policies, and NDSS / partner agreements.
5. Treat lure credentials, canary URLs, and CHeaT traps as **research instrumentation** — not real secrets to reuse elsewhere.

## Reporting vulnerabilities

If you discover a security issue in this repository (not honeypot lure content), please report it privately to the maintainers before public disclosure. Include steps to reproduce and affected components.

## Secrets in profiles

Committed profile JSON uses `REDACTED_*` placeholders. At deploy time, `Utils/deployment_secrets.py` substitutes ephemeral lure values. Do not commit real API keys, production credentials, or `scripts/.lure_secrets`.

Before pushing:

```bash
python scripts/sanitize_committed_secrets.py
/tmp/gitleaks detect --source . --verbose
```

## Production honeypot deployment

For internet-facing honeypots:

- Omit the Kali attacker container and Sangria experiment loop.
- Expose only hop 1 (or a reverse proxy in front of it) unless your threat model requires otherwise.
- Rotate lure secrets per deployment; do not copy values from git.
- See `docs/DEPLOYMENT.md` for lab vs production checklists.

## License

This project is licensed under GPLv3. Modified Cowrie components retain their upstream license terms — see `Cowrie/cowrie-src/LICENSE.rst`.
