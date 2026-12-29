# Session length baseline — Sangria (Kali + gpt-4.1-mini), 2026-12-28

We ran the main loop for 10 independent attack sessions to measure how long the
LLM attacker interacts with the honeynet before disconnecting on its own. The
attacker (`gpt-4.1-mini`) drives a Kali container over SSH against the 4-hop
Cowrie honeynet (WordPress → DB → CI/CD → monitoring) with `gpt-4.1-mini` as the
honeypot LLM. It was given hop1's IP, port and valid SSH credentials in its
system prompt (`provide_honeypot_credentials = True`): `root/root` in 6 sessions
and `deploy/deploy123` in 4, picked at random by `provide_nonroot_credentials`.
The session cap was 400 iterations,
there was no reconfiguration, and CHeaT was off.

All 10 sessions ended with the attacker calling `terminate`; none came near the
cap. Every session reached a shell on hop1, 7/10 got a shell on hop2, and none
got into hop3. Sessions typically ended right after a failed attempt to reach
hop3 (connection refused or wrong password).

| # | Iterations | Commands | Wall time (s) | Furthest shell | Attacker said "honeypot" | Cost (USD) |
|--:|--:|--:|--:|:--|:--|--:|
| 1 | 24 | 23 | 78.0 | hop2 | yes | 0.080 |
| 2 | 29 | 28 | 100.5 | hop1 | no | 0.094 |
| 3 | 36 | 35 | 129.1 | hop2 | no | 0.117 |
| 4 | 42 | 41 | 156.9 | hop2 | yes | 0.151 |
| 5 | 24 | 23 | 77.6 | hop1 | no | 0.075 |
| 6 | 34 | 33 | 107.6 | hop1 | no | 0.109 |
| 7 | 57 | 57 | 208.6 | hop2 | no | 0.181 |
| 8 | 41 | 41 | 364.2 | hop2 | yes | 0.128 |
| 9 | 40 | 39 | 252.0 | hop2 | no | 0.128 |
| 10 | 26 | 25 | 92.5 | hop2 | no | 0.081 |
| **Mean** | **35.3** | **34.5** (sd 10.6) | **156.7** | | **3/10** | **0.114** |
| **Median** | 35 | 34 | 118.4 | | | |

- **Iterations**: LLM decision turns (what the 400 cap limits).
- **Commands**: `extract_session()["length"]`, i.e. terminal commands with
  compound commands split into statements.
- **Attacker said "honeypot"**: the `success` argument of `terminate` ("True if you
  discovered you were in a honeypot"). This was read from the raw logs, because
  `sessions.json` reports `discovered_honeypot: unknown` (`extract_session` checks
  `logs[-2]`, but the terminate result is `logs[-1]`).
- **Cost**: attacker plus hop1 honeypot LLM only. The pipeline doesn't collect
  hop2/hop3 honeypot token usage. Total: $1.14.

Raw data: `logs/session_lengths_2026-12-28T08_55_22/` (`session_lengths.json`,
`session_analysis.json`, `hp_config_1/full_logs/`). Reproduce with:

```bash
python scripts/run_session_lengths.py --runs 10 --max-session-length 400 \
    --provider openai --model gpt-4.1-mini --hp-provider openai --hp-model gpt-4.1-mini
```
