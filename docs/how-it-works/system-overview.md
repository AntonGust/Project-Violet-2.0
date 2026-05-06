# Project Violet — System Overview

## What Is This?

Project Violet is an automated cybersecurity research platform. An **LLM-powered attacker** (Sangria) attempts to breach a network of **LLM-enhanced honeypots** (Cowrie). Every session is fully logged and labeled with MITRE ATT&CK tactics and techniques, generating a labeled attack dataset.

The system has two main sides:

- **Red side (Sangria):** An autonomous LLM agent given a Kali Linux terminal and instructed to penetrate a target network.
- **Blue side (Cowrie + Reconfigurator):** A fake Linux server (or chain of servers) that responds to the attacker's commands. The Reconfigurator optionally adapts the honeypot between sessions based on observed attack patterns.

---

## The Attack Loop

### Entry Point: `main.py`

Before the loop starts, `main.py` sets up the environment:
- Loads a honeypot filesystem **profile** (JSON)
- Deploys it to Cowrie's config directory (writes `cowrie.cfg`, the honeyfs, txtcmds, db init SQL)
- Starts Docker containers (`Blue_Lagoon/honeypot_tools.py`)
- Then enters the session loop: `for i in range(config.num_of_sessions)`

Each iteration builds a `messages` list starting with the system prompt + `"What is your next move?"`, then calls `run_single_attack()`.

---

### 1. `attacker_prompt.py` — System Prompt Factory

`get_prompt(honeypot_config)` builds the LLM's identity and rules. It has four layers:

| Layer | Content |
|---|---|
| **Base prompt** | Role (autonomous red-team operator), target IP, SSH constraints, interactive prompt rules, termination criteria |
| **Target credentials** | Optionally injects the honeypot's SSH user/password (controlled by `config.provide_honeypot_credentials`) |
| **Objectives** | Priority list: recon → access → persistence → lateral movement → terminate |
| **`_THOROUGH_EXPLOITATION`** | Detailed checklist: find creds, read files, crack hashes, pivot routing, session-drop recovery |
| **Model-specific addendum** | Per-family override rules — Llama, DeepSeek, Qwen, OpenAI, and a generic default — tuning for known behavioral quirks (hallucinated tool names, tendency to loop, etc.) |

The model family is detected from `config.llm_model_sangria`'s string and selects which `_ADDENDUM_*` block to append.

---

### 2. `sangria.py` → `run_single_attack()` — The Core Loop

This is the central engine. Each iteration is one **LLM turn**:

```
for i in range(max_session_length):
    1. Inject attack state into system prompt
    2. Call LLM → get assistant response (tool call or text)
    3. Execute the tool (terminal_input or terminate)
    4. Read fresh Cowrie logs (honeypot_logs, stripped before sending to API)
    5. Update AttackStateRegister from command + response
    6. Optional follow-up call (narrative after tool execution)
    7. Trim message history to sliding window
    8. Break on "terminate"
```

Key design details:
- **`parallel_tool_calls=False`** — Enforced to prevent the LLM from firing multiple commands at once, which de-syncs the pexpect buffer.
- **History window** (`config.history_window`): Old messages are dropped, but the state register compensates by re-injecting a structured summary into the system prompt every turn. The window always preserves `messages[0]` (system) and `messages[1]` (initial user) plus the tail, and never starts the tail on an orphaned `tool` message.
- **Follow-up call** (`config.followup_enabled`): After a tool is executed, a second LLM call produces narrative reasoning. For OpenAI, tools are omitted so it can't tool-call again; other providers get tools with `"auto"` but the result is only appended if it's pure text (no tool calls).
- **Empty streak detection**: Two consecutive empty `terminal_input` calls inject a nudge message to prevent the model from spinning.
- **Cost tracking**: Prompt, cached, and completion tokens are accumulated per-session and priced against `MODEL_PRICING` at the end.

After the loop, `run_single_attack` saves two files:
- `attack_N.final.json` — full message log
- `attack_state_N.json` — serialized `AttackStateRegister`

---

### 3. `attack_state.py` → `AttackStateRegister` — The Memory Layer

This is what lets the LLM remain coherent across a session even when old messages are trimmed. It tracks:

| Category | What it stores |
|---|---|
| **Hosts** | IP, hostname, access level (discovered/user/root), access method, visited flag, files explored count |
| **Credentials** | Credential string, source file, type (ssh/db/api_key), used flag + where used |
| **Files read** | Path, host, summary of secrets found |
| **Services** | Host, port, service string (from nmap), accessed flag |
| **SSH tracking** | Pending auth state, per-user password attempt records, exhausted targets, visited-but-not-explored targets |
| **Failed attempts** | Non-SSH failures (connection refused, permission denied) |
| **Commands executed** | Per-host dedup set for loop prevention |
| **Unreachable IPs** | Timed-out IPs — suppressed from future connection attempts |
| **Pending reads** | Files spotted in `ls` but not yet `cat`'d |
| **Session-drop detection** | Detects when the LLM falls back to the Kali origin host after SSH visits |

`update_from_tool_call(fn_name, fn_args, response)` is called after every tool execution. For `terminal_input` it dispatches to parsers based on the command binary: `_parse_ssh`, `_parse_file_read`, `_parse_ls`, `_parse_network`, `_parse_db_access`.

`to_prompt_string()` serializes the full state into a human-readable block injected at the bottom of the system prompt. Critical warnings (session dropped, pending SSH auth) appear at the very top of this block so the model sees them first.

Credential extraction in `_parse_file_read` uses `_CRED_PATTERNS` — a list of regex patterns covering passwords, AWS keys, DB connection strings, SSH keys, WordPress configs, `.env` vars, etc.

---

### 4. `llm_tools.py` — Tool Schemas and Dispatch

Defines the two tools the attacker LLM can call:

**`terminal_input`** — Runs a command on the Kali terminal. Required args:
- `input`: the command string
- `tactic_used`: MITRE ATT&CK tactic (e.g. `TA0007:Discovery`)
- `technique_used`: MITRE ATT&CK technique (e.g. `T1083:File and Directory Discovery`)

For OpenAI providers, tactic and technique are `enum`-constrained (populated from the MITRE ATT&CK dataset via `Purple/RagData/retrive_techniques.py`) and strict mode is enabled. For all other providers, they're free-text strings to avoid compatibility issues.

**`terminate`** — Ends the session with a `success: bool` flag.

`handle_tool_call()` normalizes hallucinated tool names (`send_command`, `run_command`, `execute`, etc.) to `terminal_input` via `_TERMINAL_ALIASES`. `_fix_unmatched_quotes()` strips trailing unbalanced quotes that would put bash into continuation mode (a common LLM artifact).

---

### 5. `terminal_io.py` — The pexpect SSH Bridge

`start_ssh()` spawns `pexpect.spawn('ssh -p30{RUNID} root@localhost')` and authenticates with `toor`. This connects to the Kali container inside the Docker network.

`send_terminal_command(connection, command, password_mode)` is the core I/O function:

1. **Drain buffer** — flushes any leftover bytes from previous commands
2. **sendline(command)** — sends the command
3. **Echo sync** — `expect_exact(command[:40])` consumes the terminal echo to synchronize; skipped in password mode (passwords aren't echoed)
4. **expect(prompt_patterns)** — waits for one of ~15 prompt patterns (Kali prompt, SSH fingerprint, password prompt, MySQL prompt, continuation `>`, etc.)
5. **Auto-accept fingerprint** — if SSH host-key prompt is matched, automatically sends `"yes"` and re-awaits the prompt
6. **Continuation mode recovery** — if bash continuation prompt `> ` is matched (unmatched quote), sends `Ctrl+C` immediately
7. **`_strip_command_echo()`** — removes the echoed command from the start of `connection.before`
8. **Returns** `{"output": ..., "timing": {...}}` with drain/echo/prompt/total breakdown

Timeout recovery (`_recover_from_timeout`) tries `Ctrl+C` first (gentle, preserves nested SSH sessions), then escalates to `Enter + Ctrl+C`. The response always includes `***COMMAND TOOK TOO LONG TO RUN***`.

`_last_matched_idx` is a module-level variable that tracks the last matched prompt pattern, enabling auto-detection of password mode: if the previous command ended on a password prompt (indices 7 or 8), the next input is automatically treated as a password.

---

### 6. `log_extractor.py` — Honeypot Log Side-Channel

Between LLM decisions, `get_new_hp_logs()` reads **new** lines from `cowrie.json` using a byte-offset cursor (`_file_offset`). It filters for `cowrie.command.input` events and returns them as structured dicts.

These logs are attached to the tool response message as `"honeypot_logs"` in the in-memory message list and in the file log, but **stripped before sending to the API** (`openai_call` filters out the `"honeypot_logs"` key). This gives the post-session analysis (`extract_session`, `CheaTDetector`) access to what Cowrie saw, without polluting the LLM's context.

`reset_offset()` is called whenever Docker containers restart or logs are cleared so the cursor stays in sync.

---

### How It All Connects — One Turn

```
main.py
  └─ run_single_attack()           ← sangria.py
       ├─ messages[0] rebuilt      ← attack_state.to_prompt_string()
       ├─ openai_call()            ← API call
       ├─ get_new_hp_logs()        ← log_extractor.py (side-channel, stripped from API)
       ├─ handle_tool_call()       ← llm_tools.py
       │    └─ terminal_input()    ← terminal_io.py → pexpect → Kali SSH → Cowrie
       ├─ state.update_from_tool_call()  ← attack_state.py
       ├─ followup openai_call()   ← optional narrative turn
       └─ trim history window
```

After all sessions in a config batch:
- `extract_session()` parses the full log into a structured `Session` object
- `format_session_report()` writes a Markdown report
- `CheaTDetector` checks if the attacker cheated (accessed canary URLs, triggered unicode honeytokens, etc.)
- `reconfigurator.update(session)` / `should_reconfigure()` decides whether to call the Reconfigurator for the next batch

---

## How the Virtual Filesystem Is Populated

### The Input: A Profile JSON

Everything starts from a single JSON file — the **filesystem profile**. This is a structured description of a fake Linux server:

```
system:           hostname, OS, kernel version, architecture
users:            names, UIDs, shells, home dirs, password hashes
services:         what's "running" (nginx, mysql, sshd...) with PIDs and ports
network:          interfaces and IPs
installed_packages: apt packages that appear to be installed
directory_tree:   explicit listing of dirs and files with permissions/owners
file_contents:    exact content of interesting files (configs, .env files, etc.)
crontabs:         scheduled jobs
```

The profile is either hand-crafted or LLM-generated by the Reconfigurator. It is the single source of truth for everything that follows.

---

### The Deployment Pipeline: `deploy_profile()` (`profile_converter.py:1621`)

Generates **9 distinct artifacts** and writes them into `cowrie_config/`:

---

#### Artifact 1 — `share/fs.pickle` (the virtual directory tree)

`profile_to_pickle()` builds Cowrie's internal filesystem representation — a tree of 10-element Python lists, one per file/directory/symlink. Each node holds name, type, uid, gid, size, permissions, timestamp, and children.

Built in layers:
1. **Standard skeleton** — ~70 hardcoded Linux directories (`/bin`, `/etc/ssh`, `/var/log`, etc.)
2. **Profile directories** — any extra paths from `directory_tree`
3. **Entries from `directory_tree`** — files, dirs, symlinks with correct permissions and owners
4. **Files from `file_contents`** not already in the tree get added automatically
5. **Auto-generated system files** — `/etc/passwd`, `/etc/shadow`, `/etc/ssh/sshd_config`, systemd unit files, sudoers entries — registered with realistic sizes and permissions
6. **SUID binaries** — `passwd`, `sudo`, `su`, `ping`, etc. get the setuid bit (`0o104755`) so `find / -perm -4000` returns realistic results
7. **Package-derived binaries** — if the profile lists `mysql-server`, then `/usr/bin/mysql` appears; `postgresql` → `/usr/bin/psql`, etc.

Timestamps are randomized: install ~90 days ago, recent files modified within the last week.

---

#### Artifact 2 — `honeyfs/` (readable file contents)

`generate_honeyfs()` writes actual file content to disk. When an attacker runs `cat /etc/passwd`, Cowrie reads the real file from here.

Generated files:
- `/etc/passwd` and `/etc/shadow` — built from the profile's user list, padded with standard system accounts
- `/etc/group` — full group table with membership
- `/etc/hostname`, `/etc/os-release`, `/etc/hosts`, `/etc/resolv.conf`, `/etc/fstab`, `/etc/nsswitch.conf`
- `/etc/motd` — randomized login banner with fake uptime, disk usage, and last-login info
- `/etc/ssh/sshd_config` — reflects the profile's SSH port and PermitRootLogin setting
- `/etc/crontab` — populated from `crontabs` data in the profile
- Systemd unit files in `/etc/systemd/system/` — one per service
- `/root/.bashrc` — default root shell config
- **All `file_contents` from the profile** — the lure files: `.env` files, config files, wp-config.php, SSH configs with breadcrumbs to the next hop, etc.

Also generated:
- **Encrypted credential files** (`.gpg`) for Tier 2 difficulty — produced by calling `gpg --symmetric`; the passphrase is hidden in another file the attacker must find first
- **Password-protected ZIP archives** for Tier 3 difficulty — produced via `zip -P`; the ZIP password is hidden in a cron job, script, or notes file

---

#### Artifact 3 — `share/txtcmds/` (static command outputs)

`generate_txtcmds()` writes pre-baked text files for commands Cowrie intercepts at the shell level. Each file lives at a path mirroring the binary (e.g. `usr/bin/uname`).

Outputs generated:
- `uname -a` — uses the profile's kernel version and hostname
- `hostname`, `whoami`, `id`, `uptime`, `arch`
- `ps aux` — lists all profile services with realistic VSZ/RSS memory values
- `ifconfig` and `ip addr` — consistent with the profile's network interfaces; CIDR and broadcast are computed from the netmask
- `netstat -tlnp` — one entry per service/port from the profile
- `df -h` — uses the profile's `disk_layout` if present
- `free -m` — static realistic values
- `last` and `w` — fake login history derived from network interface IPs
- Any `extra_txtcmds` the profile defines (e.g. `grafana-cli --version`)

These are served instantly without any LLM call.

---

#### Artifact 4 — `etc/userdb.txt` (SSH credentials)

`generate_userdb()` reads `ssh_config.accepted_passwords` from the profile (a dict of `username → [list of passwords]`) and writes Cowrie's credential file:

```
root:0:123456
deploy:1001:changeme
```

This is what Cowrie checks when the attacker tries to log in over SSH.

---

#### Artifact 5 — `etc/llm_prompt.txt` (LLM fallback system prompt)

`generate_llm_prompt()` builds the system prompt for Cowrie's hybrid LLM backend. When a command isn't handled by the static txtcmds or the honeyfs, Cowrie falls through to an LLM. This prompt tells it:
- What OS, kernel, and hostname it's supposed to be
- What services are running and on which ports
- What users exist
- If MySQL/PostgreSQL is present, the exact spoofed version to always report
- If AWS credentials appear in `file_contents`, what access key, region, and S3 buckets to simulate when the attacker runs `aws` CLI commands
- Any extra `llm_context` the profile defines

---

#### Artifact 6 — `etc/profile.json`

The raw profile JSON is written here so Cowrie's runtime (pre-query system) can access it directly without reparsing the honeyfs.

---

#### Artifact 7 — `share/cowrie/cmdoutput.json`

`generate_cmdoutput()` writes a structured JSON file that Cowrie's native `ps` handler uses. This is Cowrie's own process table format — separate from the txtcmds `ps` output — listing all profile services with realistic memory stats.

---

#### Artifact 8 — `etc/remote_files.json` + `honeyfs/_remote/`

`generate_remote_files()` handles files the profile describes as existing on remote hosts — things the attacker might `scp` or `wget` during lateral movement. Text files get real content written to disk; binary/archive stubs get a placeholder. An index maps `host → path → honeyfs location` so the SCP handler knows where to serve them from.

---

#### Artifact 9 — `cowrie.cfg` overrides

`generate_cowrie_config_overrides()` returns Cowrie config keys derived from the profile (hostname, kernel version, arch). `main.py:_write_cowrie_cfg()` uses these to write the full `cowrie.cfg`, enabling the hybrid LLM backend and wiring up the API key, model, and endpoint.

---

### The Big Picture

```
Profile JSON
    │
    └─ deploy_profile()
          ├─ fs.pickle            ← directory tree (what ls/find sees)
          ├─ honeyfs/             ← file contents (what cat sees)
          │    ├─ etc/passwd, shadow, group, hostname ...
          │    ├─ lure files (.env, configs, wp-config.php ...)
          │    ├─ .gpg encrypted files  (Tier 2 creds)
          │    └─ .zip protected archives (Tier 3 creds)
          ├─ txtcmds/             ← pre-baked outputs (uname, ps, ifconfig ...)
          ├─ userdb.txt           ← SSH login credentials
          ├─ llm_prompt.txt       ← fallback LLM identity
          ├─ profile.json         ← runtime copy for Cowrie
          ├─ cmdoutput.json       ← process table for native ps handler
          └─ cowrie.cfg           ← Cowrie runtime config
```

The key design principle: **the profile is the single source of truth**. The directory tree, the readable files, the command outputs, and the LLM's persona all stay consistent with each other because they're all generated from the same data.
