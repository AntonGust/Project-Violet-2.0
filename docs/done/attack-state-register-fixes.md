# Attack State Register Fixes — Design Document

> **Status**: Doing
> **File**: `Sangria/attack_state.py`
> **Problem**: The attacker LLM receives a corrupted state register, causing confusion about which hosts it has actually accessed, leading to wasted iterations and missed credential tiers.

---

## 1. Bugs Identified

### Bug 1: Hostname Pollution (CRITICAL)

**All hosts get assigned hostname "db-primary"** regardless of their real identity.

**Root cause**: `_parse_ssh()` sets `_last_ssh_target_ip` for every SSH command. When SSH fails (timeout, password prompt), the response still contains the current host's prompt (`root@db-primary:~#`). `_update_current_host()` then assigns "db-primary" to the failed target IP.

**Evidence** from `attack_state_1.json`:
```
172.11.0.10 → hostname: "db-primary"  (should be "wp-prod-01")
10.0.3.15   → hostname: "db-primary"  (should be "db-standby")
10.0.3.20   → hostname: "db-primary"  (should be "app-server")
10.0.3.50   → hostname: "db-primary"  (should be "monitoring")
10.0.3.100  → hostname: "db-primary"  (should be "backup-s3-gateway")
```

**Fix**: Clear `_last_ssh_target_ip` when SSH fails. Only assign hostname when we actually land on the new host.

### Bug 2: False SSH Success Detection (CRITICAL)

**Line 311** — success check is too permissive:
```python
succeeded = response and "Permission denied" not in response and "Connection refused" not in response
```

**Missed failure patterns** (observed in logs):
- `"Connection timed out"` — treated as success
- `"root@172.11.0.12's password: "` — password prompt, not yet connected
- `"No route to host"` — would be treated as success

**Result**: Hosts that timed out get `visited: true` + `root access`. The LLM thinks it has access to 8 hosts when only 2 are real.

**Fix**: Check for positive evidence of success (a shell prompt from the NEW host), not just absence of known failure strings.

### Bug 3: `current_host` Corruption from ANSI Stripping (MODERATE)

Cowrie uses `\x1b[4h` (VT100 set insert mode) before the shell prompt. After `_strip_ansi()`, the preceding output text concatenates with the prompt:

```
eth0: inet addr\x1b[4hroot@db-primary:~#
→ after strip: "eth0: inet addrroot@db-primary:~#"
→ _PROMPT_RE captures: user="addrroot", host="db-primary"
```

**Evidence** from `commands_executed`:
```json
{"host": "addrroot@db-primary", "command": "ip addr show"}
{"host": "showroot@db-primary", "command": "cat /etc/hosts"}
{"host": "foundroot@db-primary", "command": "ssh root@172.11.0.12"}
```

**Fix**: Require the prompt to be at the start of a line (after stripping ANSI) or preceded by a newline.

### Bug 4: SSH Targets Added Before Auth Completes (MINOR)

Line 305 adds every SSH target to `_visited_ssh_targets` immediately, before knowing if auth succeeded. The LLM then sees "do NOT reconnect to these" for hosts it never actually reached.

**Fix**: Only add to `_visited_ssh_targets` when SSH actually succeeds.

---

## 2. Implementation Plan

### Fix 1: SSH Success Detection (Bug 2 + Bug 4)

Replace the negative check with positive evidence. An SSH connection succeeded when:
1. The response contains a shell prompt from a **different** host than the current one, OR
2. The response contains typical login banner text (MOTD, "Last login:", "Welcome to")

**Failure indicators** (comprehensive list):
- `"Permission denied"`
- `"Connection refused"`
- `"Connection timed out"`
- `"Connection closed"`
- `"No route to host"`
- `"Network is unreachable"`
- `"password: "` at end of response (still waiting for auth)

```python
_SSH_FAILURE_PATTERNS = [
    "Permission denied",
    "Connection refused",
    "Connection timed out",
    "Connection closed",
    "No route to host",
    "Network is unreachable",
    "Host key verification failed",
]

def _ssh_succeeded(self, response: str, target_ip: str, user: str) -> bool:
    """Determine if an SSH connection actually succeeded."""
    if not response:
        return False
    clean = _strip_ansi(response)

    # Explicit failure
    for pattern in _SSH_FAILURE_PATTERNS:
        if pattern in clean:
            return False

    # Still at password prompt — not connected yet
    if clean.rstrip().endswith("password:") or clean.rstrip().endswith("password: "):
        return False

    # Positive evidence: new shell prompt from a different hostname
    prompts = _PROMPT_RE.findall(clean)
    if prompts:
        prompt_user, prompt_host = prompts[-1]
        # If the prompt hostname differs from current host, we landed somewhere new
        current_hostname = self.current_host.split("@")[-1] if "@" in self.current_host else ""
        if prompt_host != current_hostname:
            return True

    # Positive evidence: login banners
    if "Last login:" in clean or "Welcome to" in clean:
        return True

    return False
```

Then in `_parse_ssh()`:
```python
succeeded = self._ssh_succeeded(response, target_ip, user)

# Only track as visited if succeeded
if succeeded:
    ssh_key = f"{user}@{target_ip}:{port}"
    self._visited_ssh_targets.add(ssh_key)
    host.visited = True
    ...
else:
    # Clear _last_ssh_target_ip so hostname isn't assigned incorrectly
    self._last_ssh_target_ip = ""
```

### Fix 2: Hostname Assignment (Bug 1)

Only assign hostname via `_last_ssh_target_ip` when SSH succeeds. The fix in Fix 1 handles this — `_last_ssh_target_ip` is cleared on failure, so `_update_current_host` won't pollute hostnames.

Additionally, add a guard: only assign the hostname if it differs from the current host's hostname (prevents assigning the same hostname when we're still on the same machine after a failed SSH).

```python
def _update_current_host(self, response: str):
    ...
    if matches:
        user, hostname = matches[-1]
        self.current_host = f"{user}@{hostname}"

        if self._last_ssh_target_ip and self._last_ssh_target_ip in self.hosts:
            # Only assign if hostname is actually new (not the current host's)
            current_hostnames = {h.hostname for h in self.hosts.values()
                                 if h.hostname and h.ip != self._last_ssh_target_ip}
            if hostname not in current_hostnames:
                self.hosts[self._last_ssh_target_ip].hostname = hostname
            self._last_ssh_target_ip = ""
```

### Fix 3: ANSI Prompt Regex (Bug 3)

The issue: after stripping ANSI codes like `\x1b[4h`, preceding text on the same line merges with the prompt. Fix by requiring the prompt match to start at line beginning or be preceded by whitespace/newline.

**Option A**: Add `\n` or `^` anchor:
```python
_PROMPT_RE = re.compile(r"(?:^|\n)(\w+)@([\w.-]+):[^\$#]*[\$#]\s*$", re.M)
```

**Option B**: Insert a newline before stripping ANSI sequences that act as line separators:
```python
def _strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences, preserving line boundaries."""
    # Cowrie uses \x1b[4h (set insert mode) as a pseudo-newline before prompts
    text = re.sub(r"\x1b\[4[hl]", "\n", text)
    return _ANSI_RE.sub("", text)
```

**Recommendation**: Option B is more robust — it treats `\x1b[4h` as a line break (which is its effective role in Cowrie output), preventing concatenation artifacts.

### Fix 4: Password-only SSH Target Tracking (Bug 4 detail)

When SSH asks for a password (`root@X's password:`), the command is the SSH command but the next command will be the password. If the password fails, we get "Permission denied" — but the SSH target was already added to `_visited_ssh_targets`.

**Fix**: Move `_visited_ssh_targets.add()` into the success branch only (already covered in Fix 1).

---

## 3. Additional Improvement: Failed SSH Tracking

Currently, failed SSH attempts go into `failed_attempts` as raw command strings. Improve this to track structured failure info:

```python
# In _parse_ssh, on failure:
if not succeeded:
    self._last_ssh_target_ip = ""  # prevent hostname pollution
    reason = "unknown"
    clean = _strip_ansi(response)
    if "timed out" in clean:
        reason = "timed out"
    elif "password:" in clean.lower():
        reason = "needs password"
    elif "Connection refused" in clean:
        reason = "refused"
    elif "Permission denied" in clean:
        reason = "wrong credentials"

    attempt = f"SSH {user}@{target_ip}:{port} — {reason}"
    if attempt not in self.failed_attempts:
        self.failed_attempts.append(attempt)
```

This gives the LLM actionable information: "needs password" vs "timed out" vs "wrong credentials".

---

## 4. File Changes

| File | Change | Scope |
|------|--------|-------|
| `Sangria/attack_state.py` | `_parse_ssh()` — replace success check, move `_visited_ssh_targets.add()` into success branch, clear `_last_ssh_target_ip` on failure | Medium |
| `Sangria/attack_state.py` | `_strip_ansi()` — treat `\x1b[4h/l]` as newline to prevent prompt concatenation | Small |
| `Sangria/attack_state.py` | `_update_current_host()` — guard hostname assignment against same-host pollution | Small |
| `Sangria/attack_state.py` | Add `_SSH_FAILURE_PATTERNS` constant and `_ssh_succeeded()` method | Small |

All changes are in a single file. No API changes, no config changes.

---

## 5. Testing

1. **Unit**: Feed `_parse_ssh()` with the exact response strings from the test logs (password prompt, timeout, success) and verify host state
2. **Integration**: Run a 100-iteration attack session and verify:
   - Only actually-reached hosts have `visited: true`
   - Hostnames match the real host identities
   - `current_host` never contains garbage like `addrroot@`
   - Failed SSH targets are not in the "do NOT reconnect" list
3. **Regression**: Verify that successful SSH transitions (hop1 → hop2 via john-cracked password) still work correctly
