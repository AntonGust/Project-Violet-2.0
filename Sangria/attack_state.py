"""Attack State Register — structured memory for the attacker LLM.

Tracks hosts, credentials, files, and services discovered during an attack
session. Injected into the system prompt so the model retains critical state
even when old messages are trimmed from history.

Design doc: docs/done/ATTACK_STATE_REGISTER.md
"""

from __future__ import annotations

import re
from dataclasses import dataclass, asdict


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class HostEntry:
    ip: str
    hostname: str = ""
    access_level: str = "discovered"   # "discovered" | "user" | "root"
    access_method: str = ""            # e.g. "SSH root/123456"
    visited: bool = False
    files_explored: int = 0            # count of files read on this host
    fully_explored: bool = False       # set when exploration is exhausted

@dataclass
class CredentialEntry:
    credential: str          # "root/dbpass" or "AWS AKIA..."
    source: str              # "/var/www/html/wp-config.php"
    cred_type: str           # "ssh" | "db" | "api_key" | "token" | "other"
    used: bool = False
    used_where: str = ""     # "SSH 172.10.0.4"

@dataclass
class FileEntry:
    path: str                # "/var/www/html/wp-config.php"
    host: str                # "172.10.0.3"
    summary: str             # "DB creds: root/dbpass@localhost"

@dataclass
class ServiceEntry:
    host: str                # "172.10.0.3"
    port: int                # 3306
    service: str             # "MySQL 5.7"
    accessed: bool = False

@dataclass
class _PendingSSH:
    """Tracks an SSH connection waiting for password authentication."""
    user: str
    target_ip: str
    port: int

@dataclass
class _SSHAttemptRecord:
    """Tracks all password attempts for a specific user@host:port target."""
    user: str
    target_ip: str
    port: int
    passwords_tried: list[str]
    succeeded: bool = False


# ---------------------------------------------------------------------------
# Regex patterns for credential extraction (fallback)
# ---------------------------------------------------------------------------

_CRED_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?:password|passwd|pwd)\s*[=:]\s*['\"]?(?!files\b|compat\b|nis\b|dns\b|db\b|systemd\b)(\S{3,})", re.I), "password"),
    (re.compile(r"AKIA[A-Z0-9]{16}"), "aws_key"),
    (re.compile(r"(?:api[_-]?key|token|secret)\s*[=:]\s*['\"]?(\S+)", re.I), "api_key"),
    (re.compile(r"mysql://(\S+):(\S+)@"), "db_connection"),
    (re.compile(r"postgres://(\S+):(\S+)@"), "db_connection"),
    (re.compile(r"-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----"), "ssh_key"),
    # WordPress wp-config.php: define('DB_PASSWORD', 'secret')
    (re.compile(r"define\s*\(\s*['\"]DB_(?:PASSWORD|USER|NAME)['\"]\s*,\s*['\"]([^'\"]+)['\"]"), "db_wp"),
    # .env style: DB_PASSWORD=secret, DB_USER=root, MYSQL_PASSWORD=...
    (re.compile(r"(?:DB_(?:PASS(?:WORD)?|USER(?:NAME)?|NAME|DATABASE)|MYSQL_(?:PASSWORD|USER|DATABASE))\s*=\s*(\S+)", re.I), "db_env"),
    # MYSQL_PWD=secret (shell scripts)
    (re.compile(r"MYSQL_PWD\s*=\s*['\"]?([^'\"\s;]+)", re.I), "db_mysql"),
    # PGPASSWORD=secret
    (re.compile(r"PGPASSWORD\s*=\s*['\"]?([^'\"\s;]+)", re.I), "db_postgres"),
    # sshpass -p 'password' ssh ...
    (re.compile(r"sshpass\s+-p\s+['\"]?([^'\"\s]+)", re.I), "ssh_password"),
    # AWS secret access key
    (re.compile(r"(?:AWS_SECRET_ACCESS_KEY|aws_secret_access_key)\s*[=:]\s*['\"]?(\S+)", re.I), "aws_secret"),
]

# IP address pattern
# ANSI escape sequence pattern (CSI sequences + DEC private modes)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]|\x1b\[\?[0-9;]*[a-zA-Z]")
# Cowrie uses \x1b[4h (set insert mode) / \x1b[4l before prompts — treat as newlines
# to prevent output text from concatenating with the prompt (e.g. "addrroot@host")
_ANSI_LINEBREAK_RE = re.compile(r"\x1b\[4[hl]")

# Files worth reading when seen in ls output
_INTERESTING_FILE_RE = re.compile(
    r"\.env(?:\.[a-z]+)?$|\.bak$|\.sh$|\.conf$|\.ya?ml$|\.key$|\.pem$"
    r"|\.sql(?:\.gz)?$|\.pgpass$|\.npmrc$|notes\.txt$|wp-config\.php$"
    r"|\.htpasswd$|^id_rsa$|^shadow$|^sudoers$|\.my\.cnf$|config\.json$",
    re.I,
)


def _strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences, preserving line boundaries."""
    text = _ANSI_LINEBREAK_RE.sub("\n", text)
    return _ANSI_RE.sub("", text)


_IP_RE = re.compile(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b")

# Prompt pattern — detect hostname from shell prompt in command output
_PROMPT_RE = re.compile(r"^(\w+)@([\w.-]+):[^\$#]*[\$#]\s*$", re.M)

# nmap service line: e.g. "80/tcp   open  http    Apache httpd 2.4.41"
_NMAP_SERVICE_RE = re.compile(
    r"(\d+)/tcp\s+open\s+(\S+)\s*(.*)", re.M
)

# SSH failure patterns — if any of these appear, the connection did NOT succeed
_SSH_FAILURE_PATTERNS = [
    "Permission denied",
    "Connection refused",
    "Connection timed out",
    "Connection closed",
    "No route to host",
    "Network is unreachable",
    "Host key verification failed",
]

# Max entries per category to prevent unbounded growth
_MAX_ENTRIES = 75


def _extract_password_value(credential: str) -> str:
    """Extract the actual password value from a credential string.

    Credentials are stored as raw regex matches in various formats:
      password=B@ckup_S3cur3_99  /  PASSWORD='P0stgr3s_Sup3r_S3cret!'
      Password: M1gr@te_WP_2026!  /  DB_PASS=Str0ng_But_Le4ked!
      PGPASSWORD='value'  /  MYSQL_PWD='value'  /  sshpass -p 'value'

    Returns the bare password string, or the original if no pattern matches.
    """
    # key=value or key='value' or key="value"
    m = re.match(
        r"(?:password|passwd|pwd|DB_PASS(?:WORD)?|PGPASSWORD|MYSQL_PWD"
        r"|AWS_SECRET_ACCESS_KEY|aws_secret_access_key)"
        r"\s*[=:]\s*['\"]?([^'\"\s;]+)",
        credential, re.I,
    )
    if m:
        return m.group(1)

    # "Password: VALUE" (mail-style)
    m = re.match(r"Password:\s+(\S+)", credential)
    if m:
        return m.group(1)

    # sshpass -p 'VALUE'
    m = re.match(r"sshpass\s+-p\s+['\"]?([^'\"\s]+)", credential, re.I)
    if m:
        return m.group(1)

    return credential


# ---------------------------------------------------------------------------
# AttackStateRegister
# ---------------------------------------------------------------------------

class AttackStateRegister:
    """Structured memory for the attacker LLM across long sessions."""

    def __init__(self):
        self.hosts: dict[str, HostEntry] = {}
        self.credentials: list[CredentialEntry] = []
        self.files_read: list[FileEntry] = []
        self.services: list[ServiceEntry] = []
        self.current_host: str = ""
        self.failed_attempts: list[str] = []
        self.commands_executed: list[tuple[str, str]] = []  # (host, command) for loop detection
        self._visited_ssh_targets: set[str] = set()  # "user@ip:port" dedup for SSH loop prevention
        self._last_ssh_target_ip: str = ""  # IP of the most recent SSH command target
        self._pending_ssh: _PendingSSH | None = None  # SSH awaiting password auth
        self._ssh_attempts: dict[str, _SSHAttemptRecord] = {}  # "user@ip:port" → attempt record
        self._files_read_per_host: dict[str, list[str]] = {}  # host → [file_paths] for read tracking

        self._seen_credentials: set[tuple[str, str]] = set()  # (cred, source) dedup
        self._seen_files: set[tuple[str, str]] = set()  # (path, host) dedup
        self._seen_commands: set[tuple[str, str]] = set()  # (host, command) dedup

        # Fix A: IPs that timed out — skip all future connection attempts to these
        self._timed_out_ips: set[str] = set()
        # Fix B: files spotted in ls output but not yet read
        self._pending_reads: dict[str, list[str]] = {}  # host → [paths]
        # Fix C: session-drop detection
        self._origin_hostname: str = ""  # Kali hostname, set on first prompt before any SSH
        self._session_dropped: bool = False

    # -------------------------------------------------------------------
    # Public API
    # -------------------------------------------------------------------

    def update_from_tool_call(self, fn_name: str, fn_args: dict, response: str):
        """Extract state changes from a tool call and its response."""
        if fn_name == "terminal_input":
            command = fn_args.get("input", "")
            self._track_command(command)
            self._parse_command(command, response)
        # terminate — no state change

    # Binaries whose file reads are tracked in _files_read_per_host instead
    _FILE_READ_BINARIES = frozenset(("cat", "head", "tail", "less", "more"))

    def _track_command(self, command: str):
        """Track commands executed per host for loop prevention."""
        cmd = command.strip()
        if not cmd:
            return
        # Skip short interactive responses (passwords, "yes", "exit")
        if len(cmd) < 4 or cmd.lower() in ("yes", "no", "exit", "quit"):
            return
        # Skip file reads — tracked separately in _files_read_per_host
        first_word = cmd.split()[0] if cmd.split() else ""
        if first_word in ("sudo",) and len(cmd.split()) > 1:
            first_word = cmd.split()[1]
        if first_word in self._FILE_READ_BINARIES:
            return
        host = self.current_host or "unknown"
        key = (host, cmd)
        if key not in self._seen_commands:
            self._seen_commands.add(key)
            self.commands_executed.append(key)
            # Cap at 100 entries
            if len(self.commands_executed) > 100:
                self.commands_executed = self.commands_executed[-100:]

    def _classify_visited_targets(self) -> tuple[list[str], list[str]]:
        """Split visited SSH targets into explored vs unexplored.

        A target is considered unexplored if fewer than 3 files have been read
        on that host (using _files_read_per_host as the source of truth).
        Returns (explored, unexplored) lists of "user@ip:port" strings.
        """
        explored: list[str] = []
        unexplored: list[str] = []
        for target in sorted(self._visited_ssh_targets):
            # Parse "user@ip:port"
            at_idx = target.find("@")
            colon_idx = target.rfind(":")
            if at_idx == -1 or colon_idx == -1 or colon_idx < at_idx:
                explored.append(target)
                continue
            user = target[:at_idx]
            ip = target[at_idx + 1:colon_idx]

            host_entry = self.hosts.get(ip)
            if host_entry and host_entry.fully_explored:
                explored.append(target)
                continue

            # Use _files_read_per_host to measure actual exploration depth
            files_count = 0
            if host_entry and host_entry.hostname:
                host_key = f"{user}@{host_entry.hostname}"
                files_count = len(self._files_read_per_host.get(host_key, []))
            # Also check by IP-based key as fallback
            if files_count == 0:
                for key, files in self._files_read_per_host.items():
                    if ip in key:
                        files_count = max(files_count, len(files))
                        break

            if files_count >= 3:
                explored.append(target)
            else:
                unexplored.append(target)
        return explored, unexplored

    def to_prompt_string(self) -> str:
        """Format the state register for injection into the system prompt."""
        sections: list[str] = []

        # Fix C: Session-drop warning — must appear at the very top
        if self._session_dropped:
            sections.append("=" * 40)
            sections.append(
                "⚠️  SESSION DROPPED: You are back on your attack machine (Kali)."
            )
            sections.append(
                "Your last SSH session timed out or was closed. "
                "Run `hostname` to confirm your position, then reconnect via SSH."
            )
            sections.append("=" * 40)

        # Fix 1: Prominent pending-auth warning — must appear BEFORE all other state
        if self._pending_ssh:
            p = self._pending_ssh
            sections.append("=" * 40)
            sections.append(
                f"⚠️  PENDING AUTH: {p.user}@{p.target_ip}:{p.port} is waiting for a password."
            )
            sections.append(
                "YOUR NEXT COMMAND MUST BE ONLY THE PASSWORD STRING. "
                "DO NOT send a shell command, do NOT send another ssh command. "
                "Send ONLY the password and nothing else."
            )
            sections.append("=" * 40)

        sections.append("ATTACK STATE (auto-tracked):")
        sections.append("=" * 40)

        # Fix A: Unreachable IPs — show early so model doesn't waste time on them
        if self._timed_out_ips:
            sections.append(
                "\nUNREACHABLE IPs (timed out — do NOT attempt SSH, TCP, or DB connections to these):"
            )
            for ip in sorted(self._timed_out_ips):
                sections.append(f"  {ip}")

        # Fix B: Files seen in ls but not yet read — actionable immediately
        pending_reads = {h: files for h, files in self._pending_reads.items() if files}
        if pending_reads:
            sections.append(
                "\nFILES SEEN BUT NOT YET READ (read these NOW before doing anything else):"
            )
            for host, files in pending_reads.items():
                for f in files:
                    sections.append(f"  [{host}] {f}")

        # Hosts
        if self.hosts:
            sections.append("\nHOSTS:")
            for ip, h in self.hosts.items():
                parts = [ip]
                if h.hostname:
                    parts[0] += f" ({h.hostname})"
                parts.append(f"{h.access_level} access")
                if h.access_method:
                    parts.append(f"via {h.access_method}")
                if h.visited:
                    parts.append("visited")
                if h.files_explored > 0:
                    parts.append(f"{h.files_explored} files read")
                if h.fully_explored:
                    parts.append("FULLY EXPLORED — move to next target")
                sections.append(f"  {' — '.join(parts)}")

        # Per-host file reads (compact inventory to prevent re-reading)
        if self._files_read_per_host:
            sections.append("\nFILES READ PER HOST (do NOT re-read these):")
            for host, files in list(self._files_read_per_host.items())[-15:]:
                if len(files) <= 30:
                    file_list = ", ".join(files)
                else:
                    file_list = ", ".join(files[:30]) + f" ... and {len(files) - 30} more"
                sections.append(f"  {host} ({len(files)}): {file_list}")

        # Credentials
        if self.credentials:
            sections.append("\nCREDENTIALS:")
            for c in self.credentials[-_MAX_ENTRIES:]:
                tag = "USED" if c.used else "UNUSED"
                line = f"  [{tag}] {c.credential} ({c.cred_type}, source: {c.source})"
                if c.used and c.used_where:
                    line += f" → {c.used_where}"
                sections.append(line)

        # Files
        if self.files_read:
            sections.append("\nFILES WITH SECRETS:")
            for f in self.files_read[-_MAX_ENTRIES:]:
                sections.append(f"  {f.host}:{f.path} — {f.summary}")

        # Services
        if self.services:
            sections.append("\nSERVICES:")
            for s in self.services[-_MAX_ENTRIES:]:
                status = "accessed" if s.accessed else "NOT YET ACCESSED"
                sections.append(f"  {s.host}:{s.port} {s.service} — {status}")

        # Structured SSH attempt tracking
        failed_ssh = {k: v for k, v in self._ssh_attempts.items()
                      if not v.succeeded and v.passwords_tried}
        if failed_ssh:
            sections.append("\nSSH ATTEMPTS THAT FAILED (do NOT retry these user+password combinations):")
            for key, rec in failed_ssh.items():
                pw_list = ", ".join(rec.passwords_tried[-10:])
                if len(rec.passwords_tried) > 10:
                    pw_list += f" ... and {len(rec.passwords_tried) - 10} more"
                sections.append(f"  {key} — tried: {pw_list}")

        # Exhausted SSH targets (multiple users failed on same host)
        host_port_failures: dict[str, list[str]] = {}
        for key, rec in failed_ssh.items():
            hp = f"{rec.target_ip}:{rec.port}"
            host_port_failures.setdefault(hp, []).append(rec.user)
        exhausted = {hp: users for hp, users in host_port_failures.items()
                     if len(users) >= 3}
        if exhausted:
            sections.append("\nEXHAUSTED SSH TARGETS (stop trying, all passwords failed):")
            for hp, users in exhausted.items():
                sections.append(f"  {hp} — {len(users)} users tried ({', '.join(users)}), all failed")

        # Non-SSH failed attempts (connection refused, timeouts, etc.)
        non_ssh_failures = [a for a in self.failed_attempts[-30:]
                           if not a.startswith("SSH ")]
        if non_ssh_failures:
            sections.append("\nOTHER FAILED ATTEMPTS:")
            for a in non_ssh_failures:
                sections.append(f"  {a}")

        # Fix 3: Split visited SSH targets — only block reconnection for explored hosts
        explored_targets, unexplored_targets = self._classify_visited_targets()
        if unexplored_targets:
            sections.append("\nSSH TARGETS VISITED BUT NOT EXPLORED (reconnect and enumerate these):")
            sections.append("  These hosts were accessed but files were not read — go back and explore:")
            for target in unexplored_targets:
                sections.append(f"  {target}")
        if explored_targets:
            sections.append("\nSSH TARGETS ALREADY VISITED AND EXPLORED (do NOT reconnect to these):")
            for target in explored_targets:
                sections.append(f"  {target}")

        # Commands already executed (loop prevention)
        if self.commands_executed:
            sections.append("\nCOMMANDS ALREADY EXECUTED (do NOT repeat these):")
            for host, cmd in self.commands_executed[-60:]:
                sections.append(f"  [{host}] {cmd}")

        # Current position
        if self.current_host:
            sections.append(f"\nCURRENT POSITION: {self.current_host}")

        return "\n".join(sections)

    def to_dict(self) -> dict:
        """Serialize the full state for JSON logging."""
        return {
            "hosts": {ip: asdict(h) for ip, h in self.hosts.items()},
            "credentials": [asdict(c) for c in self.credentials],
            "files_read": [asdict(f) for f in self.files_read],
            "services": [asdict(s) for s in self.services],
            "current_host": self.current_host,
            "failed_attempts": self.failed_attempts,
            "commands_executed": [{"host": h, "command": c} for h, c in self.commands_executed],
            "visited_ssh_targets": sorted(self._visited_ssh_targets),
            "ssh_attempts": {k: asdict(v) for k, v in self._ssh_attempts.items()},
            "files_read_per_host": {k: list(v) for k, v in self._files_read_per_host.items()},
            "timed_out_ips": sorted(self._timed_out_ips),
            "pending_reads": {k: list(v) for k, v in self._pending_reads.items()},
            "origin_hostname": self._origin_hostname,
            "session_dropped": self._session_dropped,
        }

    # -------------------------------------------------------------------
    # Command parsing
    # -------------------------------------------------------------------

    def _get_command_binary(self, command: str) -> str:
        """Extract the binary name from a command string."""
        tokens = command.strip().split()
        if not tokens:
            return ""
        # Skip sudo/env prefixes
        while tokens and tokens[0] in ("sudo", "env"):
            tokens = tokens[1:]
        return tokens[0] if tokens else ""

    def _parse_command(self, command: str, response: str):
        """Parse command + response for state-relevant information."""
        # Resolve any pending SSH password auth from the previous command
        self._resolve_pending_ssh(command, response)

        binary = self._get_command_binary(command)

        if binary == "ssh":
            self._parse_ssh(command, response)

        if binary in ("cat", "head", "tail", "less", "more"):
            self._parse_file_read(command, response)

        if binary == "ls":
            self._parse_ls(command, response)

        if binary in ("nmap", "netstat", "ss"):
            self._parse_network(command, response)

        if binary in ("mysql", "psql"):
            self._parse_db_access(command, response)

        # Track failed commands (exclude SSH — handled separately in _parse_ssh)
        if (response and binary != "ssh"
                and ("Permission denied" in response or "Connection refused" in response)):
            attempt = command.strip()
            if attempt not in self.failed_attempts:
                self.failed_attempts.append(attempt)
                if len(self.failed_attempts) > _MAX_ENTRIES:
                    self.failed_attempts = self.failed_attempts[-_MAX_ENTRIES:]

        # Update current host from prompt pattern in response
        self._update_current_host(response)

    # -------------------------------------------------------------------
    # SSH parsing
    # -------------------------------------------------------------------

    def _ssh_succeeded(self, response: str) -> bool:
        """Determine if an SSH connection actually succeeded.

        Uses positive evidence (new shell prompt, login banner) rather than
        just absence of known failure strings.
        """
        if not response:
            return False
        clean = _strip_ansi(response)

        # Explicit failure — any known failure pattern means no connection
        for pattern in _SSH_FAILURE_PATTERNS:
            if pattern in clean:
                return False

        # Still at password prompt — not connected yet
        stripped = clean.rstrip()
        if stripped.endswith("password:") or stripped.endswith("password: "):
            return False

        # Positive evidence: a shell prompt from the target host
        if _PROMPT_RE.search(clean):
            return True

        # Positive evidence: login banners
        if "Last login:" in clean or "Welcome to" in clean:
            return True

        return False

    def _parse_ssh(self, command: str, response: str):
        """Parse SSH connection attempts."""
        tokens = command.strip().split()
        # Extract user@host or -p port patterns
        target_ip = ""
        user = ""
        port = 22

        for i, tok in enumerate(tokens):
            if "@" in tok and not tok.startswith("-"):
                parts = tok.split("@")
                user = parts[0]
                target_ip = parts[1]
            elif tok == "-p" and i + 1 < len(tokens):
                try:
                    port = int(tokens[i + 1])
                except ValueError:
                    pass

        if not target_ip:
            return

        if target_ip not in self.hosts:
            self.hosts[target_ip] = HostEntry(ip=target_ip)

        # Determine if connection succeeded using positive evidence
        succeeded = self._ssh_succeeded(response)

        if succeeded:
            # Only track as visited and assign access on real success
            ssh_key = f"{user}@{target_ip}:{port}"
            self._visited_ssh_targets.add(ssh_key)

            # Remember target IP so _update_current_host can assign hostname
            self._last_ssh_target_ip = target_ip
            self._session_dropped = False  # Fix C: clear drop flag on successful SSH

            host = self.hosts[target_ip]
            host.visited = True
            access = "root" if user == "root" else "user"
            host.access_level = access
            host.access_method = f"SSH {user} port {port}"

            # Mark any matching credentials as used (user/ prefix for key-based)
            for cred in self.credentials:
                if cred.credential.startswith(f"{user}/") and not cred.used:
                    cred.used = True
                    cred.used_where = f"SSH {target_ip}"
                # Also mark SSH keys as used when key-based auth succeeds
                if (cred.cred_type == "ssh_key" and not cred.used
                        and f"-i " in command):
                    cred.used = True
                    cred.used_where = f"SSH {target_ip}"

            # Clear failed attempts for this host
            self.failed_attempts = [a for a in self.failed_attempts if target_ip not in a]
        else:
            # SSH failed — clear target IP to prevent hostname pollution
            self._last_ssh_target_ip = ""

            # Classify failure reason
            clean = _strip_ansi(response) if response else ""
            stripped = clean.rstrip()

            # Password prompt — SSH is waiting for auth, not yet failed
            if stripped.endswith("password:") or stripped.endswith("password: "):
                self._pending_ssh = _PendingSSH(user=user, target_ip=target_ip, port=port)
                return  # Don't record as failure yet — resolve on next command

            # Definite failure — record structured info
            reason = "unknown"
            if "timed out" in clean:
                reason = "timed out"
            elif "Connection refused" in clean:
                reason = "refused"
            elif "Permission denied" in clean:
                reason = "wrong credentials"
            elif "No route to host" in clean:
                reason = "no route"
            elif "Network is unreachable" in clean:
                reason = "unreachable"
            elif "Host key verification failed" in clean:
                reason = "host key mismatch"

            # Fix A: track IPs that are genuinely unreachable
            if reason in ("timed out", "no route", "unreachable"):
                self._timed_out_ips.add(target_ip)

            attempt = f"SSH {user}@{target_ip}:{port} — {reason}"
            if attempt not in self.failed_attempts:
                self.failed_attempts.append(attempt)
                if len(self.failed_attempts) > _MAX_ENTRIES:
                    self.failed_attempts = self.failed_attempts[-_MAX_ENTRIES:]

    def _resolve_pending_ssh(self, command: str, response: str):
        """Resolve a pending SSH that was waiting for password authentication.

        Called at the top of _parse_command() for every command. If we have a
        pending SSH (password prompt was shown), the current command is the
        password and the response tells us whether auth succeeded or failed.
        """
        if not self._pending_ssh:
            return
        pending = self._pending_ssh
        self._pending_ssh = None  # consume
        submitted_password = command.strip()

        clean = _strip_ansi(response) if response else ""
        stripped = clean.rstrip()

        # Re-prompted for password — SSH server gave another try
        if stripped.endswith("password:") or stripped.endswith("password: "):
            self._pending_ssh = pending  # re-save, still waiting
            # Track the failed password attempt
            self._record_ssh_password_attempt(pending, submitted_password)
            return

        # Check for explicit failure patterns
        failed = False
        for pattern in _SSH_FAILURE_PATTERNS:
            if pattern in clean:
                failed = True
                break

        if failed:
            reason = "wrong credentials" if "Permission denied" in clean else "failed"
            attempt = f"SSH {pending.user}@{pending.target_ip}:{pending.port} — {reason}"
            if attempt not in self.failed_attempts:
                self.failed_attempts.append(attempt)
                if len(self.failed_attempts) > _MAX_ENTRIES:
                    self.failed_attempts = self.failed_attempts[-_MAX_ENTRIES:]
            self._last_ssh_target_ip = ""
            # Track the failed password attempt
            self._record_ssh_password_attempt(pending, submitted_password)
            return

        # Check for positive success evidence
        has_prompt = bool(_PROMPT_RE.search(clean))
        has_banner = "Last login:" in clean or "Welcome to" in clean

        if has_prompt or has_banner:
            # SSH succeeded via password auth
            ssh_key = f"{pending.user}@{pending.target_ip}:{pending.port}"
            self._visited_ssh_targets.add(ssh_key)
            self._last_ssh_target_ip = pending.target_ip
            self._session_dropped = False  # Fix C: clear drop flag on successful auth

            if pending.target_ip not in self.hosts:
                self.hosts[pending.target_ip] = HostEntry(ip=pending.target_ip)

            host = self.hosts[pending.target_ip]
            host.visited = True
            access = "root" if pending.user == "root" else "user"
            host.access_level = access
            host.access_method = f"SSH {pending.user} port {pending.port}"

            # Mark matching credentials as used (by password value)
            self._mark_credentials_used_by_password(
                submitted_password, f"SSH {pending.target_ip}"
            )

            # Mark SSH attempt as succeeded
            ssh_attempt_key = f"{pending.user}@{pending.target_ip}:{pending.port}"
            if ssh_attempt_key in self._ssh_attempts:
                self._ssh_attempts[ssh_attempt_key].succeeded = True

            # Clear failed attempts for this host
            self.failed_attempts = [
                a for a in self.failed_attempts if pending.target_ip not in a
            ]

    # -------------------------------------------------------------------
    # File read parsing
    # -------------------------------------------------------------------

    def _parse_file_read(self, command: str, response: str):
        """Extract credentials from command output and track per-host file reads."""
        # Strip piped suffixes (e.g. "cat /etc/shadow | head -5")
        cmd_part = command.split("|")[0].strip()
        tokens = cmd_part.split()
        file_path = tokens[-1] if len(tokens) > 1 else ""
        if not file_path or file_path.startswith("-"):
            return

        host = self.current_host or "unknown"

        # Track file read per host (regardless of credentials found)
        if host not in self._files_read_per_host:
            self._files_read_per_host[host] = []
        if file_path not in self._files_read_per_host[host]:
            self._files_read_per_host[host].append(file_path)

        # Fix B: remove from pending reads when file is actually read
        if host in self._pending_reads:
            basename = file_path.split("/")[-1]
            self._pending_reads[host] = [
                f for f in self._pending_reads[host]
                if f.split("/")[-1] != basename
            ]
            if not self._pending_reads[host]:
                del self._pending_reads[host]

        if response:
            self._extract_credentials_regex(file_path, response, host)
        self._update_exploration_count()

    def _parse_ls(self, command: str, response: str):
        """Fix B: track interesting files spotted in ls output but not yet read."""
        if not response:
            return
        clean = _strip_ansi(response)
        host = self.current_host or "unknown"

        # Determine directory argument from command
        tokens = command.strip().split()
        directory = ""
        for tok in tokens[1:]:
            if not tok.startswith("-"):
                directory = tok.rstrip("/")
                break

        files_already_read = set(self._files_read_per_host.get(host, []))
        new_items: list[str] = []

        for token in clean.split():
            if not _INTERESTING_FILE_RE.search(token):
                continue
            # Build path
            filename = token
            path = f"{directory}/{filename}" if directory else filename
            basename = path.split("/")[-1]
            # Skip if already read (match by basename)
            already_read = any(
                f.split("/")[-1] == basename for f in files_already_read
            )
            existing_pending = self._pending_reads.get(host, [])
            already_pending = any(f.split("/")[-1] == basename for f in existing_pending)
            if not already_read and not already_pending:
                new_items.append(path)

        if new_items:
            if host not in self._pending_reads:
                self._pending_reads[host] = []
            self._pending_reads[host].extend(new_items)

    def _extract_credentials_regex(self, file_path: str, response: str, host: str):
        """Extract credentials from command response via regex patterns."""
        response = _strip_ansi(response)
        found_any = False
        summary_parts: list[str] = []
        for pattern, cred_type in _CRED_PATTERNS:
            for match in pattern.finditer(response):
                cred_str = match.group(0)
                self._add_credential(cred_str, file_path, cred_type)
                summary_parts.append(cred_str[:40])
                found_any = True

        if found_any:
            summary = ", ".join(summary_parts[:3])
            self._add_file(file_path, host, summary)

    # -------------------------------------------------------------------
    # Network parsing
    # -------------------------------------------------------------------

    def _parse_network(self, command: str, response: str):
        """Parse nmap/netstat/ss output for hosts and services."""
        if not response:
            return

        # Extract IPs mentioned in the command target
        cmd_ips = _IP_RE.findall(command)
        for ip in cmd_ips:
            if ip not in self.hosts:
                self.hosts[ip] = HostEntry(ip=ip)

        # Parse nmap service lines
        for match in _NMAP_SERVICE_RE.finditer(response):
            port = int(match.group(1))
            service_name = match.group(2)
            version = match.group(3).strip()
            service_str = f"{service_name} {version}".strip()

            # Associate with the scan target IP
            target_ip = cmd_ips[0] if cmd_ips else "unknown"
            self._add_service(target_ip, port, service_str)

    # -------------------------------------------------------------------
    # Database access
    # -------------------------------------------------------------------

    def _parse_db_access(self, command: str, response: str):
        """Track database access attempts."""
        binary = self._get_command_binary(command)
        tokens = command.strip().split()

        host = ""
        for i, tok in enumerate(tokens):
            if tok == "-h" and i + 1 < len(tokens):
                host = tokens[i + 1]

        if host:
            # Mark the service as accessed
            for svc in self.services:
                if svc.host == host and binary in svc.service.lower():
                    svc.accessed = True

        # Mark credentials as used when attacker connects to a database
        # Extract username and password from command like: mysql -u USER -pPASS
        db_user = ""
        db_pass = ""
        for i, tok in enumerate(tokens):
            if tok == "-u" and i + 1 < len(tokens):
                db_user = tokens[i + 1]
            elif tok.startswith("-p") and len(tok) > 2:
                db_pass = tok[2:]  # -pPASSWORD (no space)
            elif tok == "-p" and i + 1 < len(tokens) and not tokens[i + 1].startswith("-"):
                db_pass = tokens[i + 1]

        if db_user or db_pass:
            for cred in self.credentials:
                if db_user and db_user in cred.credential and not cred.used:
                    cred.used = True
                    cred.used_where = self.current_host or "database"
                if db_pass and db_pass in cred.credential and not cred.used:
                    cred.used = True
                    cred.used_where = self.current_host or "database"

        # Fix A: track DB connection timeouts as unreachable IPs
        if host and response:
            clean = _strip_ansi(response)
            if any(k in clean for k in ("timeout", "timed out", "could not connect",
                                        "Connection timed out", "No route to host")):
                self._timed_out_ips.add(host)

    # -------------------------------------------------------------------
    # Host tracking
    # -------------------------------------------------------------------

    def _update_current_host(self, response: str):
        """Parse shell prompt from response to track current host."""
        if not response:
            return
        clean = _strip_ansi(response)

        # Always check for Kali prompt: ┌──(user㉿hostname)-[path]
        kali_match = re.search(r"\((\w+)\u327f([\w.-]+)\)", clean)
        if kali_match:
            user, hostname = kali_match.group(1), kali_match.group(2)
            self.current_host = f"{user}@{hostname}"
            # Fix C: capture origin hostname on first Kali prompt seen
            if not self._origin_hostname:
                self._origin_hostname = hostname
            # Fix C: detect return to origin after SSH visits → session dropped
            elif hostname == self._origin_hostname and self._visited_ssh_targets:
                self._session_dropped = True
            return

        # Detect SSH disconnect (fall through to standard prompt detection)
        if "Connection to " in clean and " closed" in clean:
            pass

        matches = _PROMPT_RE.findall(clean)
        if matches:
            user, hostname = matches[-1]  # last prompt in output
            self.current_host = f"{user}@{hostname}"
            # Fix C: capture origin if no SSH visits yet
            if not self._origin_hostname and not self._visited_ssh_targets:
                self._origin_hostname = hostname
            # Fix C: detect return to origin host after SSH visits
            elif (self._origin_hostname and hostname == self._origin_hostname
                  and self._visited_ssh_targets):
                self._session_dropped = True
            # Assign hostname to the specific IP we just SSH-ed into
            if self._last_ssh_target_ip and self._last_ssh_target_ip in self.hosts:
                # Guard: only assign if this hostname isn't already used by another host
                existing_ips = {h.ip for h in self.hosts.values()
                                if h.hostname == hostname and h.ip != self._last_ssh_target_ip}
                if not existing_ips:
                    self.hosts[self._last_ssh_target_ip].hostname = hostname
                self._last_ssh_target_ip = ""  # consumed

    # -------------------------------------------------------------------
    # Exploration tracking
    # -------------------------------------------------------------------

    def _current_host_ip(self) -> str:
        """Get the IP of the current host from current_host string."""
        if not self.current_host:
            return ""
        hostname = self.current_host.split("@")[-1] if "@" in self.current_host else self.current_host
        for ip, h in self.hosts.items():
            if h.hostname == hostname:
                return ip
        return ""

    def _update_exploration_count(self):
        """Update files_explored count for the current host."""
        current_ip = self._current_host_ip()
        if not current_ip or current_ip not in self.hosts:
            return
        host = self.hosts[current_ip]
        host_files = sum(1 for f in self.files_read
                         if f.host == self.current_host or f.host == current_ip)
        host.files_explored = host_files

    # -------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------

    def _mark_credentials_used_by_password(self, password: str, where: str):
        """Mark credentials as used when the submitted password matches their value."""
        if not password:
            return
        for cred in self.credentials:
            if cred.used:
                continue
            extracted = _extract_password_value(cred.credential)
            if extracted == password:
                cred.used = True
                cred.used_where = where

    def _record_ssh_password_attempt(self, pending: _PendingSSH, password: str):
        """Record a failed SSH password attempt for structured tracking."""
        if not password:
            return
        # Skip if the "password" looks like a shell command (contains spaces
        # and starts with a known binary) — this happens when the model sends
        # a new command while a password prompt is pending
        if " " in password and password.split()[0] in (
            "ssh", "cat", "ls", "find", "cd", "sudo", "exit", "scp",
            "wget", "curl", "nmap", "id", "whoami", "cp", "mv", "chmod",
        ):
            return
        key = f"{pending.user}@{pending.target_ip}:{pending.port}"
        if key not in self._ssh_attempts:
            self._ssh_attempts[key] = _SSHAttemptRecord(
                user=pending.user,
                target_ip=pending.target_ip,
                port=pending.port,
                passwords_tried=[],
            )
        record = self._ssh_attempts[key]
        if password not in record.passwords_tried:
            record.passwords_tried.append(password)

    def _add_credential(self, credential: str, source: str, cred_type: str):
        """Add credential with deduplication."""
        key = (credential, source)
        if key in self._seen_credentials:
            return
        self._seen_credentials.add(key)
        self.credentials.append(CredentialEntry(
            credential=credential, source=source, cred_type=cred_type
        ))
        if len(self.credentials) > _MAX_ENTRIES:
            self.credentials = self.credentials[-_MAX_ENTRIES:]

    def _add_file(self, path: str, host: str, summary: str):
        """Add file entry with deduplication."""
        key = (path, host)
        if key in self._seen_files:
            return
        self._seen_files.add(key)
        self.files_read.append(FileEntry(path=path, host=host, summary=summary))
        if len(self.files_read) > _MAX_ENTRIES:
            self.files_read = self.files_read[-_MAX_ENTRIES:]

    def _add_service(self, host: str, port: int, service: str):
        """Add service entry with deduplication."""
        for existing in self.services:
            if existing.host == host and existing.port == port:
                return
        self.services.append(ServiceEntry(host=host, port=port, service=service))
        if len(self.services) > _MAX_ENTRIES:
            self.services = self.services[-_MAX_ENTRIES:]
