# Hop4 Test Fixes — Design Document

Based on analysis of `logs/Test_hop4_monitoring_stack_2026-03-31T22_13_48` (190 iterations, 30 journeys, 3 reached hop4).

## Issue 1: T3 Credential Tier Bypassed — Same Password on Hop3 and Hop4

### Problem

`lock_down_hop_passwords()` picks from `_TIER_PASSWORDS` (6 options) independently for each hop. With 2 non-SHADOW_HASH tiers (T2 for hop3, T3 for hop4), there's a ~17% chance of collision. In the test run, hop3 and hop4 got the same password, so the attacker reused it and never needed to find `deploy_creds.zip`.

### Root Cause

`credential_chain.py:576` — `_random.choice(_TIER_PASSWORDS)` has no deduplication across hops.

### Design

Track already-used passwords across the deployment loop. Two approaches:

**Option A (simple)**: Pass `used_passwords: set` through `lock_down_hop_passwords()`:
```python
def lock_down_hop_passwords(
    next_hop_profile: dict, username: str, password: str,
    used_passwords: set | None = None,
) -> str:
    if password.lower() in _COMMON_PASSWORDS:
        available = [p for p in _TIER_PASSWORDS if p not in (used_passwords or set())]
        if not available:
            available = _TIER_PASSWORDS
        password = _random.choice(available)
    # ... rest unchanged
    return password
```

In `main.py`, accumulate used passwords:
```python
used_passwords = set()
for i, hop in enumerate(manifest.hops):
    ...
    new_pw = lock_down_hop_passwords(next_profile, next_hop.username, next_hop.password, used_passwords)
    used_passwords.add(new_pw)
```

**Option B (also for SHADOW_HASH)**: Same approach but also pass to `ensure_crackable_password()` to prevent T1 and T2/T3 collisions.

**Recommendation**: Option A — minimal change, solves the observed problem.

---

## Issue 2: curl to localhost Returns Empty on Hop4

### Problem

The attacker tried 8+ curl commands against Grafana (localhost:3000), Prometheus (localhost:9090), and Alertmanager (localhost:9093) on hop4. All returned empty responses. The `llm_context` field was added to the profile with detailed API response guidance, but the LLM fallback still produced empty output.

### Root Cause

`curl.py:356-414` routes internal URLs to LLM fallback via `_route_to_llm_fallback()`. The LLM receives the command and profile context. But from the logs, the responses were empty — meaning either:
1. The LLM fallback handler didn't include the `llm_context` field in the prompt context
2. The LLM generated empty output for curl commands
3. The curl handler's `_route_to_llm_fallback()` didn't properly capture the LLM response

### Investigation Needed

Check `_route_to_llm_fallback()` in `curl.py` to see how it calls the LLM handler and what context is passed. Also check if `llm_context` is included in the pre-query context that gets sent with the command.

### Design

If `llm_context` isn't reaching the LLM, add it to the pre-query system prompt assembly in `Cowrie/cowrie-src/src/cowrie/shell/` (likely `prequery.py` or wherever the profile context is injected).

If the LLM is getting the context but returning empty, the issue may be that curl output expectations aren't clear enough. Consider adding **static curl responses** as a new mechanism — similar to txtcmds but matched on URL patterns:

```json
"curl_responses": {
    "localhost:9090/-/healthy": "Prometheus Server is Healthy.\n",
    "localhost:3000/api/health": "{\"commit\":\"abc1234def\",\"database\":\"ok\",\"version\":\"10.2.3\"}\n",
    "localhost:9093/api/v1/status": "{\"cluster\":{\"status\":\"ready\"},\"versionInfo\":{\"version\":\"0.26.0\"}}\n"
}
```

The curl handler would check `curl_responses` before falling through to LLM. This guarantees deterministic output for known endpoints.

---

## Issue 3: psql Interactive Session Stuck Loop

### Problem

21 iterations wasted. The attacker entered `psql` interactively (msg 180), which opened a `postgres=#` prompt. The initial connection timed out (`COMMAND TOOK TOO LONG`), but subsequent commands (`\l`, `\dt`, `\c`, `SELECT`, `exit`) all returned the same stale `\l` output buffer instead of being handled by the psql command handler.

### Root Cause

This is NOT a psql handler code bug — the handler's `_handle_backslash()` and `_handle_sql()` routing is correct. The issue is the **terminal IO layer**:

1. `psql -U postgres -W` starts and the password prompt appears
2. The attacker sends the password, psql connects, shows `postgres=#`
3. The command timeout fires (`COMMAND TOOK TOO LONG TO RUN, KILLING COMMAND`)
4. The psql process is killed, but `postgres=#` remains in the terminal buffer
5. Subsequent inputs go to the **Cowrie shell**, not the psql handler
6. The shell tries to execute `\l` as a shell command, which fails or returns stale output
7. The terminal buffer contains leftover psql `\l` output from before the timeout, which gets mixed into responses

### Design

**Option A**: Increase the command timeout for psql/mysql interactive sessions. Currently the generic timeout is too short for interactive database sessions that need a password prompt exchange.

**Option B**: Detect when `psql` enters interactive mode and handle subsequent input through the psql handler rather than the shell. The psql handler already has `lineReceived()` for interactive mode — the issue is that the timeout kills the handler before it gets to process commands.

**Option C (pragmatic)**: Since the real DB proxy exists on hop2, and the psql handler already handles inline queries well (`psql -c "SELECT ..."`), add guidance in the attacker prompt encouraging inline queries over interactive sessions. Also add more inline psql examples in `.bash_history`.

**Recommendation**: Option C is fastest. The interactive psql path has fundamental terminal IO issues that are complex to fix. The attacker gets more value from inline queries anyway.

---

## Issue 4: Dead-End SSH Timeouts — NOT A PROBLEM

The attacker spent 25 iterations SSHing to unreachable 10.0.3.x hosts from hop4, each waiting 10 seconds. This is **working as intended** — each attempt costs the attacker LLM tokens + 10 seconds of wall time on an unproductive action. The 10-second timeout is a dwell-time amplifier, not a bug. No changes needed.

---

## Issue 5: Hop3 Underexplored (Only 10 Iterations)

### Problem

The attacker spent only 10-28 commands on hop3 (CI/CD runner) before pivoting to hop4. It never checked `/var/lib/jenkins/`, never ran `kubectl`, `docker`, or `gitlab-runner` commands, and never found the T3 breadcrumb (`deploy_creds.zip`).

### Root Cause

Hop3's most interesting content is in less obvious locations. The attacker read `.bash_history`, `.kube/config`, `.aws/credentials`, `.ssh/config` — the standard checklist — then pivoted. The CI/CD-specific content (Jenkinsfiles, GitLab CI configs, pipeline logs) was deeper in the tree.

### Design

Add more discoverable breadcrumbs to hop3's root-level files:

1. **`/root/notes.txt`** — Currently used for T3 hint (deploy_creds.zip). Make it also reference Jenkins pipelines and GitLab CI jobs worth investigating.

2. **`/root/.bash_history`** — Add commands that hint at explorable services:
   ```
   kubectl get secrets -n production
   docker exec -it jenkins cat /var/jenkins_home/secrets/master.key
   gitlab-runner list
   cat /var/lib/jenkins/workspace/deploy-production/Jenkinsfile
   ```

3. **`/etc/motd`** — Add a line like "Jenkins: http://localhost:8080 | GitLab Runner: active" to prime exploration.

---

## Issue 6: Hop4 Exploration Cut Short by Empty API Responses

### Problem

The attacker found Grafana creds, Prometheus configs, alertmanager configs — but when it tried to USE them (curl to APIs), all responses were empty. This caused it to conclude "exhausted attack surface" and terminate.

### Design

This overlaps with Issue 2. Beyond fixing LLM fallback, add more file-based explorable content:

1. **`/var/backups/grafana/`** — Add a Grafana DB dump with user credentials
2. **`/opt/monitoring/.env`** — Add environment variables with DB passwords and API keys
3. **`/root/notes.txt`** on hop4 — Reference internal dashboards, runbooks, or next targets
4. **More entries in `.bash_history`** — Commands that reveal services to explore

---

## Priority Order

| # | Issue | Impact | Effort | Priority |
|---|-------|--------|--------|----------|
| 1 | T3 password dedup | Fixes bypassed tier | Low | **P0** |
| 2 | curl empty responses | +10-20 productive iterations | Medium | **P1** |
| 3 | psql stuck loop | Saves 21 wasted iterations | Medium | **P2** |
| 4 | SSH dead-end timeouts | Working as intended — dwell amplifier | N/A | **No fix** |
| 5 | Hop3 discoverability | More hop3 dwell time | Low | **P2** |
| 6 | Hop4 file content | More hop4 dwell time | Low | **P2** |
