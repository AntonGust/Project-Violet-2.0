# Spec Panel Review: `main.py` Orchestration Flow

**Date:** 2026-04-13
**Scope:** Full review of `main.py` (712 lines) + `config.py`, focusing on `main_honeynet()` (L299-536) and `main_single()` (L539-709).

---

## Overall Assessment

| Dimension | Score | Notes |
|---|---|---|
| Clarity | 6.5/10 | Two near-duplicate flows with subtle differences — hard to diff mentally |
| Completeness | 5.5/10 | Missing cleanup/error handling; reconfig path drops outputs |
| Correctness | **5.0/10** | **Several real bugs + one destructive side effect on source files** |
| Consistency | **4.5/10** | `main_single` and `main_honeynet` diverge semantically |

---

## 🔴 Critical Findings

### 1. Code is mutating source-of-truth profiles (Fowler)
**`main.py:342-343`:**
```python
with open(next_profile_path, "w") as nf:
    json.dump(next_profile, nf, indent=2)
```
Every run, when `credential_tier != PLAINTEXT`, the code **writes back to `Reconfigurator/profiles/*.json`** — the canonical profile files. `git status` confirms it: **every profile under `Reconfigurator/profiles/` shows `M`**. This is destructive state accumulation: each run progressively mutates experiment inputs, so Run N is not reproducible from Run 1's commit.

**Fix:** Write mutated profiles to the experiment folder (`base_path`), not back to `Reconfigurator/profiles/`. The canonical profile on disk should be immutable during a run.

---

### 2. Reconfig path in `main_honeynet` drops experiment outputs (Nygard)
**`main.py:515-523`** — after reconfigure:
- saves `cheat_defenses.json` ✅
- does **not** save `honeypot_config_hopN.json` ❌
- does **not** save `lure_chains_hopN.json` ❌

Compare to the initial deploy (L382-384) which saves both. So `hp_config_1/` is complete, but `hp_config_2/`, `hp_config_3/` are partial. Post-hoc analysis on reconfigured runs is broken.

**Fix:** Hoist the metadata-save block into a helper called from both the initial deploy and the reconfig branch.

---

### 3. The two main paths disagree on what "reconfigure" means (Wiegers)
**`main_single` reconfigure (L664):** calls `generate_new_profile(base_path)` — produces a *new* synthesized profile. This is what the reconfigurator is *supposed* to do.

**`main_honeynet` reconfigure (L472-476):** just re-reads the *same* hop profiles from disk and re-enriches. No new profile is generated. `reconfigurator.update(session)` still fires, `should_reconfigure()` still gates — but the "reconfigure" is a no-op other than cycling containers.

Spec contradiction. Either:
1. Honeynet reconfig is meant to regenerate profiles per hop (then it's unimplemented), or
2. Honeynet reconfig is meant to only cycle lure enrichment/CHeaT (then calling it "reconfigure" is misleading)

---

### 4. Cached-lure + CHeaT + credential-tier = non-idempotent (Adzic)
Sequence per hop (L310-345):
1. `_enrich_lures_with_mode(profile, path)` — in `cached` mode, loads enriched profile from cache.
2. `apply_cheat_defenses(profile)` — injects unicode tokens, canary URLs, prompt traps **into the profile dict**.
3. `ensure_crackable_password` / `lock_down_hop_passwords` — mutates the NEXT hop's profile file and writes back.

Problems:
- **CHeaT idempotency:** `apply_honeytokens_to_profile` modifies credential strings. If the cache was populated on a previous run that also had CHeaT on, tokens may stack. Not proven idempotent.
- **Password lockdown on pre-locked-down profile:** after run 1, the next-hop profile has already had `lock_down_hop_passwords` applied. Run 2 calls it again. Does it no-op, or rotate the password? Unclear.

**Recommendation:** Add idempotency tests — load profile, apply transformation twice, assert equality. Otherwise runs drift.

---

## 🟡 Major Findings

### 5. No cleanup path on error (Crispin)
- **No `try/finally`** around `start_dockers()` / session loop / `stop_dockers()`. If `run_single_attack` throws, containers leak.
- **No signal handler** for Ctrl+C. For `/sc:harden` usage where `config.py` is temporarily overridden, an interrupt leaves the repo in a mutated state.
- **Token log read-then-truncate** (`read_and_reset_hp_tokens` L66-82): truncation silently swallows `OSError`. If truncation fails, the next session's token counts are double-counted with no warning.

### 6. `main_single` and `main_honeynet` are copy-paste with drift (Newman)
- Session loop body (L403-462 vs L593-655): ~90% identical, but honeynet uses per-hop CHeaT dict + `flat_cheat_defenses`, single uses flat `cheat_defenses`.
- `main_single` reconfig calls `enrich_lures(profile)` directly (L671) instead of `_enrich_lures_with_mode`.

This parallel structure is where the reconfig-save bug (#2) hides.

**Recommendation:** Extract a common `run_attack_session(...)` helper. The two outer flows should only differ in setup/teardown, not in the session body.

### 7. Import-order coupling is fragile (Nygard)
`main.py:8` — `os.environ["RUNID"] = config.run_id` executes **before** several imports. Some modules read `RUNID` at import time. Adding/reordering imports can silently break log routing. Either make `RUNID` lazy in those modules, or comment-lock the import order.

### 8. Abort path doesn't restore profile mutations (Cockburn)
`confirm_before_session` abort path (L407-412, L599-604) calls `stop_dockers()`, but if CHeaT / credential-tier mutations were already written to `Reconfigurator/profiles/*.json`, they stay — leaving the repo dirty.

---

## 🟢 Minor / Code Quality

- **Hardcoded cowrie.cfg values** (L194-197: `interactive_timeout=900`, `idle_timeout=600`) aren't in `config.py`.
- **File permissions 0o777** (L145) on `var/` — fine for dev, needs a comment explaining Docker UID mapping.
- **Double JSON read of next hop profile** (L330-343): read, mutate, write. Could be factored into a context manager.
- **`profile_novelty_threshold`** in config only applies via `generate_new_profile`, which honeynet doesn't call. Dead config in honeynet mode.

---

## Consensus

1. **Do the steps make sense?** Mostly yes, but **two bugs + one destructive behavior** need fixing before they bite:
   - Writing mutated profiles back to `Reconfigurator/profiles/*.json` (L342) ← **git status already shows this hurting**
   - Honeynet reconfig drops per-hop profile/lure saves (L515-523)
   - Honeynet "reconfigure" doesn't actually reconfigure (semantic inconsistency with single path)
2. **Structural smell:** `main_single` and `main_honeynet` are 80% duplicates that have already drifted.
3. **Robustness gap:** no error path. A crashed session leaks containers + possibly corrupts source profiles mid-write.

---

## Priority Fix Roadmap

**🔴 Immediate:**
1. Stop writing to `Reconfigurator/profiles/*.json` — redirect credential-tier mutations to the experiment folder. (L329-343)
2. Fix honeynet reconfig to save `honeypot_config_hopN.json` + `lure_chains_hopN.json`. (L515-523)
3. Wrap session/docker lifecycle in `try/finally` with `stop_dockers()`.

**🟡 Short-term:**
4. Decide: should honeynet reconfigure actually generate new profiles per hop? If yes, implement. If no, rename so the code doesn't lie.
5. Add idempotency tests for `apply_cheat_defenses`, `lock_down_hop_passwords`, `ensure_crackable_password`.
6. Extract shared `run_one_session(...)` helper to merge the two duplicated session loops.

**🟢 Long-term:**
7. Move hardcoded cowrie.cfg knobs into `config.py`.
8. Add Ctrl+C handler that calls `stop_dockers()` and restores any temp config overrides.
