# Honeypot Command Handling Audit — `hop1` (wp-prod-01)

**Date:** 2026-04-12
**Container:** `11_cowrie_hop1_1` on `127.0.0.1:2211`, creds `root:root`
**Method:** Paramiko SSH client running ~50 commands through an interactive PTY shell, plus per-session retests for commands that looked broken.

## Infrastructure issue found (and patched at runtime)

Fresh shell sessions crashed at PTY allocation with:

```
initFileSystem failed for /root: [Errno 2] No such file or directory: 'share/cowrie/cmdoutput.json'
```

The file ships at `share/cowrie/cowrie/cmdoutput.json` (one directory too deep). Worked around it **inside the running container** with:

```bash
docker exec -u root 11_cowrie_hop1_1 python3 -c \
  "import os; os.symlink('cowrie/cmdoutput.json','/cowrie/cowrie-git/share/cowrie/cmdoutput.json')"
```

**This symlink is not persisted** — next `docker compose up` will regress. Fix belongs in the image build or `fs.pickle` / config `data_path`.

## Command test results

### Working (believable, in-character output)

| Command | Notes |
|---|---|
| `whoami`, `id`, `pwd`, `hostname` | Correct: root / uid=0 / /root / wp-prod-01 |
| `uname -a` | Returns `Linux wp-prod-01 5.4.0-169-generic #1 SMP Debian 3.2.68-1+deb7u1 x86_64` — **inconsistent kernel string** (Ubuntu 5.4 kernel marked as Debian 3.2.68) |
| `ls -la /`, `ls -la /root`, `ls -la /tmp`, `ls -la /var/backups` | Good, plausible FS |
| `cat /etc/passwd`, `/etc/shadow`, `/etc/hosts`, `/etc/os-release` | All plausible; shadow has real-looking sha512 hash |
| `cat /root/.bash_history` | Rich, in-character WP/Apache history |
| `cat /var/backups/credentials.old` | Serves the honeytoken cleanly |
| `free -h`, `ps aux`, `netstat -tulpn`, `ss -tulpn` | Plausible output |
| `ifconfig` | Shows eth0 172.11.0.10 — matches `/etc/hosts` |
| `w`, `who`, `last`, `uptime`, `date`, `env` | All plausible, `TMOUT=1800` visible |
| `docker ps / ps -a / images / info / version` | Detailed, but see issues below |
| `systemctl status` | Brief but in-character |
| `crontab -l` | Shows WP / certbot / backup cron |
| `sudo -l`, `sudo whoami` | Returns the canned root-sudoers block |
| `dpkg -l` | Lists apache2, mysql-server, php, docker-ce |
| `mkdir /tmp/testdir_xyz`, `touch /tmp/testfile_xyz` | Persist within the session (visible in `ls /tmp`) |
| `echo hello` | Correct |

### Partially broken / questionable

- **`docker ps` duplicates `apache2` row** (same CONTAINER ID twice) — looks like a template bug in cowrie `docker` handler / the fake JSON.
- **`docker stop fakecontainer`** silently returns nothing — should print `Error response from daemon: No such container: fakecontainer`.
- **`cat /proc/cpuinfo`** → `No such file or directory`. Should be populated.
- **`cat /root/.ssh/id_rsa`** → `No such file or directory`. A honeypot root account with *no* SSH key is suspicious to an attacker (profile shows `.ssh/` dir but no key file).
- **`apt list --installed`** → `E: Could not open lock file /var/lib/apt/lists/lock - open (13: Permission denied)` as *root*. Implausible — root can always open that lock.
- **`ping -c 1 8.8.8.8`** → `ping: bad number of packets to transmit.` — the cowrie `ping` handler mis-parses `-c 1`.
- **`mkdir /tmp/testdir_xyz`** (second run) returns `cannot create directory \`...': File exists` with Twisted-style backtick quoting instead of GNU `'...'` — minor fingerprint.

### No output at all (command silently returns empty)

These return zero bytes — attackers will notice instantly:

- `df -h`
- `ip a`, `ip route` *(note: txtcmds for `df` and `ip` exist on disk at `cowrie_config_hop1/share/txtcmds/usr/bin/` but aren't being served — likely not wired into `fs.pickle` or not on PATH in the pickle)*
- `which bash` (handler exists but returns nothing)
- `wget -qO- https://example.com` (handler exists; silently empty)
- `nslookup google.com` (no handler, no txtcmd)

### Live internet egress

- **`curl -s https://example.com`** returned the **real, live HTML** from the internet — the `curl` handler proxies outbound HTTP(S).
- **`dig google.com`** returned a **real DNS answer** (`142.250.190.14`, real RTT, real resolver IP `2001:730:3ef2::10`) — cowrie's `dig` handler hits the host's real DNS.

*Not a concern in production — outbound traffic is blocked at the network layer when running the live honeypot. Noting for awareness.*

## Recommended fixes (priority order)

1. **Fix the `cmdoutput.json` path** permanently (either correct the image build so it lands at `share/cowrie/cmdoutput.json`, or set `data_path` in `cowrie.cfg`).
2. **Wire `df` and `ip` txtcmds into `fs.pickle`** so they return output (they exist but aren't reachable).
3. **Fix `docker ps` duplicate row** in whichever JSON feeds the docker handler.
4. **Add `/root/.ssh/id_rsa`** (honeytoken key) so the directory isn't suspiciously empty.
5. **Fix `ping -c N` arg parsing** in `Cowrie/cowrie-src/src/cowrie/commands/ping.py`.
6. **Fix `apt` lock-file error as root** — root should not get EACCES on `/var/lib/apt/lists/lock`.
7. **Populate `/proc/cpuinfo`**.
8. Add handlers/txtcmds for `nslookup`, `which` output, and make `wget` return something for basic URLs.

## Artifacts

Raw test outputs captured during the audit:
- `/tmp/honeypot_cmd_test3.out` — full PTY batch run
- `/tmp/honeypot_cmd_retest.out` — per-session retests for suspect commands
