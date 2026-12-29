#!/usr/bin/env python3
"""Estimate token savings from attack logs (replay method).

Reproduces methodology in docs/attack-loop-token-cost-analysis.md without
requiring a fresh API run. For live A/B, compare tokens_used.json from two
sessions with different config.py settings.

Usage:
    python scripts/measure_token_savings.py \\
        --attack-log logs/exp/hp_config_1/full_logs/attack_1.json \\
        --tokens-used logs/exp/hp_config_1/tokens_used.json \\
        --history-window 40 \\
        --followup-enabled false
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def _estimate_tokens(text: str) -> int:
    return len(text) // 4


def _strip_honeypot_logs(messages: list) -> list:
    cleaned = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        m = {k: v for k, v in msg.items() if k != "honeypot_logs"}
        cleaned.append(m)
    return cleaned


def _count_iterations(messages: list) -> int:
    count = 0
    for msg in messages:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            count += 1
    return count


def _sliding_window(messages: list, history_window: int) -> list:
    if history_window <= 0 or len(messages) <= 2:
        return messages
    system_msgs = [m for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system"]
    if not rest:
        return system_msgs
    first_user = rest[0]
    tail = rest[1:]
    if len(tail) > history_window:
        tail = tail[-history_window:]
    return system_msgs + [first_user] + tail


def _serialize_messages(messages: list) -> str:
    return json.dumps(messages, ensure_ascii=False)


def replay_estimate(
    messages: list,
    history_window: int,
    followup_enabled: bool,
) -> dict:
    """Rough per-session token estimate from message growth."""
    iterations = _count_iterations(messages)
    baseline_calls = iterations * (2 if followup_enabled else 1)
    optimized_calls = iterations

    baseline_total = 0
    optimized_total = 0
    growing = _strip_honeypot_logs(messages)
    for i, msg in enumerate(growing):
        if msg.get("role") != "assistant" or not msg.get("tool_calls"):
            continue
        prefix = growing[: i + 1]
        baseline_total += _estimate_tokens(_serialize_messages(prefix))
        windowed = _sliding_window(prefix, history_window)
        optimized_total += _estimate_tokens(_serialize_messages(windowed))

    return {
        "iterations": iterations,
        "baseline_llm_calls": baseline_calls,
        "optimized_llm_calls": optimized_calls,
        "baseline_estimated_input_tokens": baseline_total,
        "optimized_estimated_input_tokens": optimized_total,
        "input_token_reduction_pct": round(
            100 * (1 - optimized_total / baseline_total), 1
        ) if baseline_total else 0.0,
        "method": "replay",
        "disclaimer": (
            "Replay estimate uses chars/4 tokenization. "
            "Cite live tokens_used.json for paper claims."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure token savings from attack logs")
    parser.add_argument("--attack-log", type=Path, required=True)
    parser.add_argument("--tokens-used", type=Path, default=None)
    parser.add_argument("--history-window", type=int, default=40)
    parser.add_argument("--followup-enabled", choices=("true", "false"), default="false")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    with open(args.attack_log) as f:
        log = json.load(f)
    messages = log if isinstance(log, list) else log.get("messages", log)

    report = replay_estimate(
        messages,
        history_window=args.history_window,
        followup_enabled=args.followup_enabled == "true",
    )

    if args.tokens_used and args.tokens_used.exists():
        with open(args.tokens_used) as f:
            measured = json.load(f)
        report["measured"] = {
            "prompt_tokens": measured.get("prompt_tokens"),
            "completion_tokens": measured.get("completion_tokens"),
            "cached_tokens": measured.get("cached_tokens"),
            "estimated_cost_usd": measured.get("estimated_cost_usd"),
        }

    report["config"] = {
        "history_window": args.history_window,
        "followup_enabled": args.followup_enabled == "true",
        "attack_log": str(args.attack_log),
    }

    text = json.dumps(report, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text)
        print(f"Wrote {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
