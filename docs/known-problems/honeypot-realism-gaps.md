# Honeypot Filesystem & Network Realism Gaps

Identified during wordpress_server hardening session (2026-04-04).

## Overall Assessment: 7/10 Realism

The filesystem content and credential placement are convincing. The main tells are shared txtcmd templates across hops and subnet overlap between hop2/hop4.

---

## MEDIUM Issues

### 1. `w` and `last` output identical across hops

Both hop1 and hop4 show `up 47 days, 3:12` with logins from `10.0.1.1`. A monitoring server (hop4, subnet 10.0.3.x) should not show logins from `10.0.1.1` (hop1's gateway). The `FROM` column should reference each hop's own subnet.

**Files:** `cowrie_config_hop*/share/txtcmds/usr/bin/w`, `cowrie_config_hop*/share/txtcmds/usr/bin/last`

**Fix:** The profile converter should generate per-hop `w`/`last` output using the hop's internal subnet and users from the profile.

### 2. Hop2 and Hop4 share the same internal subnet (10.0.3.0/24)

Hop2 (database) `/etc/hosts` uses `10.0.3.x` entries and hop4 (monitoring) also uses `10.0.3.x`. In a real network these would be distinct subnets. An attacker noticing the same subnet on two "different networks" is a honeypot tell.

**Root cause:** The profile JSONs embed their own `/etc/hosts` entries and were authored independently. `_INTERNAL_SUBNETS` in `credential_chain.py` assigns unique subnets, but the static profile data doesn't match.

**Fix:** Either align the profile JSON `/etc/hosts` entries with `_INTERNAL_SUBNETS`, or have the profile converter rewrite internal IPs at deploy time.

---

## LOW Issues

### 3. Shadow password-change dates are all epoch day 19000

Every user across all hops has `lstchg=19000` (2022-01-08). On a real server, different users would have different password change dates.

**Fix:** Randomize `lstchg` per user during profile conversion (e.g., spread across 18500-19400).

### 4. MOTD date inconsistencies

- Hop1 MOTD: `Mon Jan 18 16:23:56 UTC 2026`
- Hop4 MOTD: `Sun Nov 18 11:42:13 UTC 2026` (future date relative to today)

The MOTD should always reflect a past date relative to the current run.

**Fix:** Generate MOTD dates dynamically at deploy time (e.g., 1-30 days before current date).

### 5. Decoy credentials use a shared pool

The decoy usernames (`ansible`, `jenkins`, `deployer`) and passwords (`Pr0d_Acc3ss#88`, `Old_Admin_P@ss!`) come from a fixed pool in `credential_chain.py`. Across multiple sessions or hops, the same decoy names/passwords can repeat. A sophisticated attacker keeping notes could detect the pattern.

**Fix:** Expand the pool or generate decoy credentials procedurally per session.

---

## What Works Well

- **OS diversity** -- hop1 Ubuntu 20.04, hop2 CentOS 7.9, hop3 Debian 12.4, hop4 Ubuntu 22.04. Mixed fleet is realistic.
- **User accounts** -- service-specific users with correct UIDs (www-data=33, etc.).
- **File placement** -- credentials scattered across `.env.bak`, `credentials.old`, `.ssh/config`, `.bash_history`. Natural placement.
- **Internal networks** -- each hop has its own 10.0.x.0/24 subnet with plausible sibling hosts.
- **Shadow file** -- proper system users with locked passwords (`*`). Only interactive users have hashes.
- **bash_history** -- role-appropriate commands per hop (WordPress admin on hop1, docker/gitlab-runner on hop3).
- **Breadcrumb realism** -- next-hop credentials are in "old config" files and backup scripts, exactly where a lazy sysadmin would leave them.
- **Docker network topology** -- shared `net_attack` bridge for inter-hop SSH, separate internal bridges for per-hop realism.
- **`_remote/` honeyfs directories** -- simulating SCP/SFTP to internal hosts is effective.
