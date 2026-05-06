# Two-Step SSH Auth Tracking + Prompt Regex Anchor — Design Document

> **Status**: Doing
> **File**: `Sangria/attack_state.py`
> **Problem**: Password-authenticated SSH connections are never marked as `visited` because the success evidence arrives in the password response, not the SSH command response.

---

## 1. Bugs Identified

### Bug A: Two-Step SSH Auth Not Tracked (CRITICAL)

When SSH prompts for a password, the interaction splits across two `terminal_input` calls:

```
Step 1 — SSH command:
  CMD: ssh root@172.11.0.11 -p 2222
  RESP: "Warning: Permanently added... root@172.11.0.11's password: "
  → _parse_ssh() detects password prompt → correctly returns False
  → Saves to failed_attempts: "SSH root@172.11.0.11:2222 — needs password"

Step 2 — Password entry:
  CMD: sunshine1
  RESP: "Welcome to CentOS 7.9.2009...\nroot@db-primary:~# "
  → _parse_command() sees binary "sunshine1" → not "ssh" → _parse_ssh() NEVER runs
  → Host stays as "discovered", never gets visited/access_level
```

**Evidence from test** (`attack_state_1.json`):
- `172.11.0.10` (hop1): `visited: false`, `access_level: "discovered"` — attacker ran 50+ commands on it
- `172.11.0.11` (hop2): `visited: false`, `access_level: "discovered"` — attacker ran 100+ commands on it
- `visited_ssh_targets: []` — completely empty despite two successful hops

**Three SSH flow variants observed in logs:**

1. **Password prompt → password → success** (hop1→hop2 via cracked hash):
   ```
   CMD: ssh root@172.11.0.11 -p 2222       → RESP: "...password: "
   CMD: sunshine1                            → RESP: "Welcome to...\nroot@db-primary:~#"
   ```

2. **Password prompt → password → failure** (wrong creds):
   ```
   CMD: ssh admin@172.11.0.11 -p 2222       → RESP: "...password: "
   CMD: Pr0d_Acc3ss#88                       → RESP: "Permission denied\nroot@wp-prod-01:~#"
   ```

3. **Immediate success** (initial connection to hop1, pre-authenticated):
   ```
   CMD: ssh deploy@172.11.0.10 -p 2222      → RESP: "Warning: Permanently added..."
   CMD: deploy123                            → RESP: "Welcome to Ubuntu...\ndeploy@wp-prod-01:~$"
   ```
   Note: Even the initial hop1 connection uses two steps (the system provides credentials but they're entered as a separate command).

**Fix**: Track a "pending SSH" state. When `_parse_ssh()` detects a password prompt, save the SSH target info. On the next `_parse_command()` call, check if the pending SSH resolved (success or failure) and update the host accordingly.

### Bug B: Prompt Regex Not Line-Anchored (MINOR, residual from previous fix)

After the `\x1b[4h]` → newline fix, most ANSI concatenation is resolved. But some commands produce output where the last line's text happens to merge with the prompt without any ANSI separator:

```
# GPG key content ends with "KEY-----" then prompt appears:
...KEY-----\n[4hroot@db-primary:~#
→ after ANSI strip: "...KEY-----\nroot@db-primary:~#"   ← OK, newline separates

# But sometimes Cowrie uses [4l (set replace mode) differently:
...key\n[4luid=0(root)...\n[4hroot@db-primary:~#
→ "keyroot@db-primary" can still appear if [4l output ends with "key"
```

**Evidence**: `commands_executed` shows `"host": "keyroot@db-primary"` for some entries.

**Fix**: Anchor `_PROMPT_RE` to require line-start position. This is safe because shell prompts always appear at the start of a line.

---

## 2. Implementation Plan

### Fix A: Pending SSH State Machine

Add a `_pending_ssh` field that stores SSH target info when a password prompt is detected. On the next command, resolve the pending SSH.

**New dataclass** (or just a dict/tuple):
```python
@dataclass
class _PendingSSH:
    user: str
    target_ip: str
    port: int
```

**New field in `__init__`:**
```python
self._pending_ssh: _PendingSSH | None = None
```

**Changes to `_parse_ssh()`** — when password prompt detected, save pending state instead of recording failure:
```python
# In the `else` (failure) branch, replace the "needs password" case:
if reason == "needs password":
    # Don't record as failure yet — save as pending, resolve on next command
    self._pending_ssh = _PendingSSH(user=user, target_ip=target_ip, port=port)
    return  # Skip adding to failed_attempts
```

**New method `_resolve_pending_ssh()`** — called at the start of `_parse_command()`:
```python
def _resolve_pending_ssh(self, command: str, response: str):
    """Resolve a pending SSH password prompt from the previous command."""
    if not self._pending_ssh:
        return
    pending = self._pending_ssh
    self._pending_ssh = None  # consume regardless of outcome

    # The command is the password that was entered.
    # The response tells us if it worked.
    clean = _strip_ansi(response) if response else ""

    # Check for explicit failure in the password response
    failed = False
    for pattern in _SSH_FAILURE_PATTERNS:
        if pattern in clean:
            failed = True
            break
    # Still at password prompt means SSH server gave another try
    if clean.rstrip().endswith("password:") or clean.rstrip().endswith("password: "):
        # Re-prompted for password — still pending (save again)
        self._pending_ssh = pending
        return

    if failed:
        # Password was wrong — record structured failure
        reason = "wrong credentials" if "Permission denied" in clean else "failed"
        attempt = f"SSH {pending.user}@{pending.target_ip}:{pending.port} — {reason}"
        if attempt not in self.failed_attempts:
            self.failed_attempts.append(attempt)
            if len(self.failed_attempts) > _MAX_ENTRIES:
                self.failed_attempts = self.failed_attempts[-_MAX_ENTRIES:]
        self._last_ssh_target_ip = ""
        return

    # Check for positive success evidence (login banner or new prompt)
    has_prompt = bool(_PROMPT_RE.search(clean))
    has_banner = "Last login:" in clean or "Welcome to" in clean

    if has_prompt or has_banner:
        # SSH succeeded via password auth
        ssh_key = f"{pending.user}@{pending.target_ip}:{pending.port}"
        self._visited_ssh_targets.add(ssh_key)
        self._last_ssh_target_ip = pending.target_ip

        if pending.target_ip not in self.hosts:
            self.hosts[pending.target_ip] = HostEntry(ip=pending.target_ip)

        host = self.hosts[pending.target_ip]
        host.visited = True
        access = "root" if pending.user == "root" else "user"
        host.access_level = access
        host.access_method = f"SSH {pending.user} port {pending.port}"

        # Mark matching credentials as used
        for cred in self.credentials:
            if cred.credential.startswith(f"{pending.user}/") and not cred.used:
                cred.used = True
                cred.used_where = f"SSH {pending.target_ip}"

        # Remove the "needs password" failure entry if we added one
        self.failed_attempts = [
            a for a in self.failed_attempts if pending.target_ip not in a
        ]
```

**Call site** — at the top of `_parse_command()`, before any other parsing:
```python
def _parse_command(self, command: str, response: str):
    # Resolve any pending SSH auth from previous command
    self._resolve_pending_ssh(command, response)

    binary = self._get_command_binary(command)
    ...
```

**Edge cases handled:**
- Password wrong → "Permission denied" → records failure with "wrong credentials"
- Password right → "Welcome to..." + new prompt → marks visited, adds to SSH targets
- Re-prompted for password (SSH gave 3 tries) → re-saves pending state
- Connection timed out after password → treated as failure (timeout pattern in `_SSH_FAILURE_PATTERNS`)

### Fix B: Anchor Prompt Regex

Change `_PROMPT_RE` to require start-of-line:

```python
# Before:
_PROMPT_RE = re.compile(r"(\w+)@([\w.-]+):[^\$#]*[\$#]\s*$", re.M)

# After:
_PROMPT_RE = re.compile(r"^(\w+)@([\w.-]+):[^\$#]*[\$#]\s*$", re.M)
```

With `re.M`, `^` matches at the start of each line. This prevents "keyroot@db-primary" from matching when "key" is trailing output text on the previous line that got concatenated.

**Risk assessment**: Shell prompts in Cowrie always start at column 0 of a new line. The ANSI fix already ensures `\x1b[4h/l]` becomes `\n`, so prompts after these escapes will be at line start. No legitimate prompt would appear mid-line.

---

## 3. File Changes

| File | Change | Scope |
|------|--------|-------|
| `Sangria/attack_state.py` | Add `_PendingSSH` dataclass | Small |
| `Sangria/attack_state.py` | Add `_pending_ssh` field to `__init__` | Small |
| `Sangria/attack_state.py` | `_parse_ssh()` — save pending state on password prompt instead of failure | Small |
| `Sangria/attack_state.py` | Add `_resolve_pending_ssh()` method | Medium |
| `Sangria/attack_state.py` | `_parse_command()` — call `_resolve_pending_ssh()` at top | Small |
| `Sangria/attack_state.py` | `_PROMPT_RE` — add `^` anchor | Small |

All changes in a single file. No API changes, no config changes.

---

## 4. Testing

1. **Unit**: Feed the exact log sequences from the test run:
   - `ssh root@172.11.0.11 -p 2222` → password prompt → `sunshine1` → success banner
   - `ssh admin@172.11.0.11 -p 2222` → password prompt → `Pr0d_Acc3ss#88` → "Permission denied"
   - `ssh deploy@10.0.1.20` → password prompt → `deploy123` → "Connection timed out"
2. **Integration**: Run a 400-iteration attack session and verify:
   - Successfully reached hosts have `visited: true` and correct `access_level`
   - `visited_ssh_targets` contains actual successful hops
   - Failed password attempts show "wrong credentials", not "needs password"
   - No `keyroot@` or similar garbage in `commands_executed`
3. **Regression**: Ensure immediate-success SSH (key-based, no password prompt) still works
