"""Per-deployment lure secret substitution for honeypot profiles."""

from __future__ import annotations

import copy
import re
import secrets
import string
from typing import Any

LURE_BRACE_PATTERN = re.compile(r"\{\{LURE_[A-Z0-9_]+\}\}")
REDACTED_PATTERN = re.compile(r"REDACTED_[A-Za-z0-9_]+")

_session_secrets: dict[str, str] = {}


def _random_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _random_github_pat() -> str:
    return f"ghp_{secrets.token_hex(20)[:36]}"


def _random_aws_key_id() -> str:
    return f"AKIA{secrets.token_hex(8).upper()[:16]}"


def _random_aws_secret() -> str:
    return secrets.token_urlsafe(30)[:40]


def _placeholder_value(name: str) -> str:
    if name in _session_secrets:
        return _session_secrets[name]

    lower = name.lower()
    if "github" in lower or "gh" in lower:
        value = _random_github_pat()
    elif "aws_access" in lower or "aws_key" in lower:
        value = _random_aws_key_id()
    elif "aws_secret" in lower:
        value = _random_aws_secret()
    elif "slack" in lower or "webhook" in lower:
        tid = secrets.token_hex(4).upper()
        value = f"https://hooks.example.com/services/T{tid}/B{tid}/REDACTED"
    elif "npm" in lower:
        value = f"npm_{secrets.token_hex(16)}"
    elif "grafana" in lower:
        value = f"glc_{secrets.token_hex(16)}"
    elif "gitlab" in lower:
        value = f"glpat-{secrets.token_hex(20)}"
    elif "password" in lower or "smtp" in lower or "db" in lower:
        value = _random_password()
    else:
        value = secrets.token_urlsafe(24)

    _session_secrets[name] = value
    return value


def _replace_in_string(text: str) -> str:
    text = REDACTED_PATTERN.sub(lambda m: _placeholder_value(m.group(0)), text)
    return LURE_BRACE_PATTERN.sub(lambda m: _placeholder_value(m.group(0)), text)


def _walk(obj: Any) -> Any:
    if isinstance(obj, str):
        return _replace_in_string(obj)
    if isinstance(obj, list):
        return [_walk(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _walk(v) for k, v in obj.items()}
    return obj


def apply_deployment_secrets(profile: dict) -> dict:
    """Return a deep copy of profile with lure placeholders replaced by random values."""
    global _session_secrets
    _session_secrets = {}
    return _walk(copy.deepcopy(profile))


def reset_session_secrets() -> None:
    """Clear cached secrets (e.g. between test cases)."""
    global _session_secrets
    _session_secrets = {}
