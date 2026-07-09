#!/usr/bin/env python3
"""CLI wrapper for deployment secret preview. See Utils/deployment_secrets.py."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from Utils.deployment_secrets import apply_deployment_secrets  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Preview deployment secret substitution")
    parser.add_argument("profile", type=Path, help="Path to profile JSON")
    args = parser.parse_args()
    with open(args.profile) as f:
        raw = json.load(f)
    result = apply_deployment_secrets(raw)
    print(json.dumps(result, indent=2)[:2000], "...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
