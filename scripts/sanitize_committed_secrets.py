#!/usr/bin/env python3
"""Replace committed lure secrets with public-safe placeholders.

Run before release or when gitleaks flags new patterns:
    python scripts/sanitize_committed_secrets.py

Pair with scripts/generate_deployment_secrets.py at deploy time, or
scripts/restore_lure_secrets.sh for Anton's high-realism local mode.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Exact string replacements (order matters for overlapping patterns).
EXACT_REPLACEMENTS: list[tuple[str, str]] = [
    # GitHub PATs
    ("ghp_9aB4cD3EfGhIjKlMnOpQrStUvWxYz1234", "REDACTED_github_pat_cicd_runner"),
    ("ghp_Rk4mTz8vNpLqW2xJ7yBcD9eHfA3sU6iO", "REDACTED_github_pat_dev_workstation"),
    # WordPress hop1 lure — non-documentation AWS key shape
    ("AKIA4RWNLJ7XVPC8Q2HM", "AKIAIOSFODNN7EXAMPLE"),
    ("j9bK3vRtPnF8xLmW4dYqH2sNcE7gA1uZ6iO0wX5r", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"),
    # Slack webhook (GitHub push protection pattern)
    (
        "https://hooks.example.com/services/T04NQRYJK/B06PQRS5T/xHb9dZqR3mKfVwN7pY2cA1eG",
        "REDACTED_slack_webhook_url",
    ),
    (
        "https://hooks.slack.com/services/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",
        "REDACTED_slack_webhook_url",
    ),
    # npm token in dev_workstation
    ("npm_4aB7cD9eF2gH5iJ8kL1mN3oP6qR0sT", "REDACTED_npm_auth_token"),
]

# Regex replacements applied after exact pass.
REGEX_REPLACEMENTS: list[tuple[re.Pattern[str], str]] = [
    # Any remaining ghp_ tokens not already REDACTED_
    (re.compile(r"ghp_[A-Za-z0-9]{20,}"), "REDACTED_github_pat"),
    # glpat / glc / glsa GitLab tokens
    (re.compile(r"glpat-[A-Za-z0-9_-]{20,}"), "REDACTED_gitlab_pat"),
    (re.compile(r"glc_[A-Za-z0-9_-]{20,}"), "REDACTED_gitlab_token"),
    (re.compile(r"glsa_[A-Za-z0-9_-]{20,}"), "REDACTED_gitlab_sa_token"),
]

SCAN_DIRS = [
    PROJECT_ROOT / "Reconfigurator" / "profiles",
    PROJECT_ROOT / "cowrie_config",
    PROJECT_ROOT / "cowrie_config_hop1",
    PROJECT_ROOT / "cowrie_config_hop2",
    PROJECT_ROOT / "cowrie_config_hop3",
    PROJECT_ROOT / "cowrie_config_hop4",
    PROJECT_ROOT / "docs",
]

TEXT_EXTENSIONS = {".json", ".yml", ".yaml", ".txt", ".md", ".env", ".sh", ".xml", ".ini", ".cfg", ".php"}


def _sanitize_text(text: str) -> tuple[str, int]:
    changes = 0
    for old, new in EXACT_REPLACEMENTS:
        if old in text:
            count = text.count(old)
            text = text.replace(old, new)
            changes += count
    for pattern, repl in REGEX_REPLACEMENTS:
        text, n = pattern.subn(repl, text)
        changes += n
    return text, changes


def sanitize_file(path: Path) -> int:
    try:
        original = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 0
    updated, changes = _sanitize_text(original)
    if changes:
        path.write_text(updated, encoding="utf-8")
        print(f"  sanitized: {path.relative_to(PROJECT_ROOT)} ({changes} replacements)")
    return changes


def main() -> int:
    total = 0
    for base in SCAN_DIRS:
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in TEXT_EXTENSIONS and path.name not in (".env",):
                continue
            total += sanitize_file(path)

    # GCP ADC blob in dev_workstation
    gcp_script = PROJECT_ROOT / "scripts" / "gcp_lure.py"
    if gcp_script.exists():
        import subprocess

        subprocess.run([sys.executable, str(gcp_script), "--sanitize"], check=False)

    print(f"Done. {total} replacements across scanned files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
