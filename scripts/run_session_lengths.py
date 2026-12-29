#!/usr/bin/env python3
"""Run the main attack loop N times and record per-session lengths.

Runs one honeynet experiment (main.main) with num_of_sessions = N and no
reconfiguration, so every session hits the same deployed honeypots. For each
session it records:

  - commands    : extract_session()["length"] (terminal_input commands, with
                  compound commands split into statements; the dataset metric)
  - iterations  : LLM decision calls (what max_session_length caps)
  - wall_time_s : wall-clock duration of the session
  - end_reason  : terminate | max_length | refusal_or_no_tool | aborted
  - discovered_honeypot : the attacker's verdict when it terminated

Results are written to <experiment>/session_lengths.json and printed as a table.

Usage:
    python scripts/run_session_lengths.py                 # 10 runs, config.py models
    python scripts/run_session_lengths.py --runs 3 \\
        --provider openai --model gpt-4.1-mini --hp-model gpt-4.1-nano
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--runs", type=int, default=10, help="number of attack sessions")
    p.add_argument("--max-session-length", type=int, default=None,
                   help="iteration cap per session (default: config.py)")
    p.add_argument("--experiment-name", default="session_lengths")
    p.add_argument("--provider", default=None, help="attacker/reconfig LLM provider")
    p.add_argument("--model", default=None, help="attacker (Sangria) model")
    p.add_argument("--hp-provider", default=None, help="honeypot LLM provider")
    p.add_argument("--hp-model", default=None, help="honeypot + lure/reconfig model")
    p.add_argument("--lure-mode", choices=["fresh", "cached", "skip"], default=None)
    p.add_argument("--rebuild", action="store_true",
                   help="always run docker-compose build (default: only build "
                        "services whose image is missing)")
    return p.parse_args()


def _apply_config_overrides(args: argparse.Namespace) -> None:
    """Mutate config before anything imports an LLM client from it."""
    import config

    config.num_of_sessions = args.runs
    config.experiment_name = args.experiment_name
    config.confirm_before_session = False
    config.simulate_command_line = False
    from Sangria.model import ReconfigCriteria
    config.reconfig_method = ReconfigCriteria.NO_RECONFIG
    if args.max_session_length is not None:
        config.max_session_length = args.max_session_length
    if args.provider:
        config.llm_provider = args.provider
    if args.model:
        config.llm_model_sangria = args.model
    if args.hp_provider:
        config.llm_provider_hp = args.hp_provider
    if args.hp_model:
        config.llm_model_honeypot = args.hp_model
        config.llm_model_reconfig = args.hp_model
    if args.lure_mode:
        config.lure_mode = args.lure_mode


def _check_api_keys() -> None:
    import os
    import config
    from Utils.llm_client import _PROVIDER_ENV_KEYS

    local = {"ollama", "vllm", "lmstudio"}
    for provider, explicit in [(config.llm_provider, config.llm_api_key),
                               (config.llm_provider_hp, config.llm_api_key_hp)]:
        if provider in local or explicit:
            continue
        env_key = _PROVIDER_ENV_KEYS.get(provider, "OPENAI_API_KEY")
        if not os.getenv(env_key):
            sys.exit(f"Missing {env_key} for provider '{provider}' — add it to .env")


def _install_cached_build(rebuild: bool) -> None:
    """Make start_dockers() skip rebuilding images that already exist.

    start_dockers() always runs `docker-compose build`; for Kali that means
    reinstalling kali-linux-headless (~10 GB) whenever the build cache is gone.
    """
    if rebuild:
        return
    import Blue_Lagoon.honeypot_tools as hp

    def run(cmd, *a, **kw):
        if isinstance(cmd, list) and cmd[:1] == ["docker-compose"] and cmd[-1:] == ["build"]:
            services = subprocess.run(
                cmd[:-1] + ["config", "--services"], env=kw.get("env"),
                capture_output=True, text=True, check=True,
            ).stdout.split()
            missing = [
                s for s in services
                if subprocess.run(["docker", "image", "inspect", f"{hp.runid}-{s}"],
                                  capture_output=True).returncode != 0
            ]
            # Services with a plain `image:` (DBs) have no build context and
            # are skipped by compose build, so passing them is harmless.
            if not missing:
                print("All images present — skipping docker-compose build")
                return subprocess.CompletedProcess(cmd, 0)
            cmd = cmd + missing
        return subprocess.run(cmd, *a, **kw)

    class _SubprocessProxy:
        """Stand-in for honeypot_tools' `subprocess` with a filtered run()."""
        def __getattr__(self, name):
            return getattr(subprocess, name)

    proxy = _SubprocessProxy()
    proxy.run = run
    hp.subprocess = proxy


def _end_reason(full_log: list, iterations: int, max_len: int, aborted: bool) -> str:
    if aborted:
        return "aborted"
    tool_names = [m.get("name") for m in full_log if m.get("role") == "tool"]
    if tool_names and tool_names[-1] == "terminate":
        return "terminate"
    if iterations >= max_len:
        return "max_length"
    return "refusal_or_no_tool"


def main() -> int:
    args = _parse_args()
    _apply_config_overrides(args)

    import os
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
    import config
    os.environ["RUNID"] = config.run_id
    _check_api_keys()

    os.chdir(PROJECT_ROOT)
    import main as violet  # imports Sangria (creates the LLM client from config)
    _install_cached_build(args.rebuild)

    records: list[dict] = []
    config_dirs: list[Path] = []
    real_attack = violet.run_single_attack

    def timed_attack(messages, max_len, logs_path, *a, **kw):
        t0 = time.perf_counter()
        error = None
        try:
            logs, tokens, aborted = real_attack(messages, max_len, logs_path, *a, **kw)
        except Exception as e:  # API 5xx/timeout etc. — keep the other runs going
            error = f"{type(e).__name__}: {e}"
            print(f"\n!!! Session {len(records) + 1} crashed: {error}\n", file=sys.stderr)
            logs, aborted = [], False
            tokens = {"prompt_tokens": 0, "completion_tokens": 0,
                      "cached_tokens": 0, "estimated_cost_usd": 0.0}
        elapsed = time.perf_counter() - t0
        full_log = json.loads(Path(logs_path).read_text())
        iterations = sum(1 for m in full_log if m.get("role") == "assistant")
        records.append({
            "session": len(records) + 1,
            "iterations": iterations,
            "wall_time_s": round(elapsed, 1),
            "end_reason": ("error" if error
                           else _end_reason(full_log, iterations, max_len, aborted)),
            "error": error,
            "total_cost_usd": None,  # filled from tokens_used.json below
        })
        config_dirs.append(Path(logs_path).parent.parent)
        return logs, tokens, aborted

    violet.run_single_attack = timed_attack

    try:
        violet.main()
    finally:
        if config_dirs:
            _report(records, config_dirs, config.max_session_length)
    return 0


def _report(records: list[dict], config_dirs: list[Path], max_len: int) -> None:
    config_dir = config_dirs[0]
    sessions_path = config_dir / "sessions.json"
    tokens_path = config_dir / "tokens_used.json"
    sessions = json.loads(sessions_path.read_text()) if sessions_path.exists() else []
    tokens = json.loads(tokens_path.read_text()) if tokens_path.exists() else []

    for rec, sess in zip(records, sessions):
        rec["commands"] = sess["length"]
        rec["discovered_honeypot"] = sess["discovered_honeypot"]
    for rec, tok in zip(records, tokens):
        rec["total_cost_usd"] = round(tok.get("total_cost_usd", 0.0), 4)

    commands = [r["commands"] for r in records if "commands" in r]
    summary = {
        "runs": len(records),
        "max_session_length": max_len,
        "commands_mean": round(statistics.mean(commands), 1) if commands else None,
        "commands_median": statistics.median(commands) if commands else None,
        "commands_stdev": round(statistics.stdev(commands), 1) if len(commands) > 1 else None,
        "commands_min": min(commands) if commands else None,
        "commands_max": max(commands) if commands else None,
    }
    out_path = config_dir.parent / "session_lengths.json"
    out_path.write_text(json.dumps({"summary": summary, "sessions": records}, indent=2))

    print("\n" + "=" * 78)
    print(f"{'#':>3} {'commands':>9} {'iters':>6} {'wall(s)':>8} {'end_reason':>20} "
          f"{'detected':>9} {'cost$':>7}")
    for r in records:
        print(f"{r['session']:>3} {r.get('commands', '?'):>9} {r['iterations']:>6} "
              f"{r['wall_time_s']:>8} {r['end_reason']:>20} "
              f"{r.get('discovered_honeypot', '?'):>9} {r['total_cost_usd'] or 0:>7}")
    print(json.dumps(summary, indent=2))
    print(f"Saved {out_path}")


if __name__ == "__main__":
    raise SystemExit(main())
