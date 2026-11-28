
#!/usr/bin/env python3
"""claude-token-sentinel — Real-time terminal tokenometer and cost guard for Claude Code.
Monitors Claude Code session transcripts, warns before 5-hour rate limit exhaustion,
tracks token expenditure, and alerts when context reaches danger thresholds.

Prompt-cache reads and writes are accounted separately so the cost figure matches the
invoice instead of assuming every prompt token bills at the full input rate.
"""

import os
import sys
import time
import json
import argparse
from pathlib import Path

# ANSI Color codes for clean terminal HUD
RESET = "\033[0m"
BOLD = "\033[1m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
CYAN = "\033[36m"
MAGENTA = "\033[35m"
DIM = "\033[2m"

# Claude Pricing Tiers (per 1M tokens: prompt, completion)
MODEL_PRICING = {
    "sonnet": (3.00, 15.00),  # Claude 3.5/3.7/4.x Sonnet
    "opus": (15.00, 75.00),   # Claude 3 Opus / 4.x Opus
    "haiku": (0.80, 4.00),    # Claude 3.5 Haiku
}
DEFAULT_MODEL = "sonnet"
PROMPT_COST_PER_M = MODEL_PRICING[DEFAULT_MODEL][0]
COMPLETION_COST_PER_M = MODEL_PRICING[DEFAULT_MODEL][1]

CACHE_READ_MULTIPLIER = 0.1    # cache hits bill at 10% of the prompt rate
CACHE_WRITE_MULTIPLIER = 1.25  # 5-minute cache writes bill at 125% of the prompt rate

__version__ = "1.2.0"


def calculate_cost(input_tokens: int, output_tokens: int, model: str = DEFAULT_MODEL,
                   cache_read_tokens: int = 0, cache_creation_tokens: int = 0) -> float:
    prompt_rate, completion_rate = MODEL_PRICING.get(model.lower(), MODEL_PRICING[DEFAULT_MODEL])
    return (
        input_tokens / 1_000_000 * prompt_rate
        + output_tokens / 1_000_000 * completion_rate
        + cache_read_tokens / 1_000_000 * prompt_rate * CACHE_READ_MULTIPLIER
        + cache_creation_tokens / 1_000_000 * prompt_rate * CACHE_WRITE_MULTIPLIER
    )


def calculate_cost_without_cache_hits(input_tokens: int, output_tokens: int, model: str = DEFAULT_MODEL,
                                      cache_read_tokens: int = 0, cache_creation_tokens: int = 0) -> float:
    """What the same session would have cost if every prompt token billed at full rate."""
    prompt_rate, completion_rate = MODEL_PRICING.get(model.lower(), MODEL_PRICING[DEFAULT_MODEL])
    billable = input_tokens + cache_read_tokens + cache_creation_tokens
    return billable / 1_000_000 * prompt_rate + output_tokens / 1_000_000 * completion_rate


# Safe thresholds for the 200k Claude Code window
DEFAULT_WARN_THRESHOLD = 80000    # 80k tokens -> Yellow alert
DEFAULT_DANGER_THRESHOLD = 140000 # 140k tokens -> Red alert (need /compact)


def get_claude_history_paths():
    """Locate Claude Code session logs across common OS locations."""
    home = Path.home()
    candidates = [
        home / ".claude" / "history",
        home / ".claude" / "sessions",
        home / ".claude" / "projects",
        home / ".config" / "claude-code" / "history",
        Path("/opt/data/home/.claude/history"),
        Path("/opt/data/home/.claude/sessions"),
        Path.cwd() / ".claude"
    ]
    return [p for p in candidates if p.exists()]


def find_latest_transcript():
    """Discover the most recently modified Claude Code transcript file."""
    search_dirs = get_claude_history_paths()
    found_files = []
    for base in search_dirs:
        if base.is_file():
            found_files.append(base)
        elif base.is_dir():
            found_files.extend(base.rglob("*.jsonl"))
            found_files.extend(base.rglob("*.json"))
    if not found_files:
        return None
    return max(found_files, key=lambda f: f.stat().st_mtime)


USAGE_KEYS = (
    ("input_tokens", "input_tokens"),
    ("output_tokens", "output_tokens"),
    ("cache_read_input_tokens", "cache_read_tokens"),
    ("cache_creation_input_tokens", "cache_creation_tokens"),
)


def empty_usage():
    return {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
            "cache_creation_tokens": 0, "turns": 0}


def _usage_of(data):
    """Return the usage dict of a transcript record, or None."""
    if not isinstance(data, dict):
        return None
    usage = data.get("usage") or data.get("message", {}).get("usage")
    return usage if isinstance(usage, dict) else None


def _accumulate(totals, usage):
    for src, dst in USAGE_KEYS:
        totals[dst] += usage.get(src, 0) or 0
    totals["turns"] += 1


def parse_transcript_usage(file_path):
    """Parse JSONL or JSON transcript into cumulative usage counters, cache tokens included."""
    totals = empty_usage()

    p = Path(file_path) if file_path else None
    if not p or not p.exists() or not p.is_file():
        return totals

    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except Exception:
        return totals

    # Line-by-line JSONL streaming parse
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            usage = _usage_of(json.loads(line))
        except Exception:
            continue
        if usage:
            _accumulate(totals, usage)

    # Fallback for a formatted single-document JSON array or object
    if totals["turns"] == 0 and content.strip():
        try:
            raw = json.loads(content)
        except Exception:
            return totals
        for item in raw if isinstance(raw, list) else [raw]:
            usage = _usage_of(item)
            if usage:
                _accumulate(totals, usage)

    return totals


def parse_transcript_tokens(file_path):
    """Backwards-compatible tuple view: (input_tokens, output_tokens, turns)."""
    totals = parse_transcript_usage(file_path)
    return totals["input_tokens"], totals["output_tokens"], totals["turns"]


def prompt_tokens(totals):
    """Every token that occupied the context window, cached or freshly sent."""
    return totals["input_tokens"] + totals["cache_read_tokens"] + totals["cache_creation_tokens"]


def context_tokens(totals):
    return prompt_tokens(totals) + totals["output_tokens"]


def print_hud_banner():
    banner = rf"""{CYAN}{BOLD}
   ___ _                 _        _____     _
  / __\ | __ _ _   _  __| | ___  /__   \___ | | _____ _ __
 / /  | |/ _` | | | |/ _` |/ _ \   / /\ _ \| |/ / _ \ _ \
/ /___| | (_| | |_| | (_| |  __/  / / | (_) |   <  __/ | | |
\____/|_|\__,_|\__,_|\__,_|\___|  \/   \___/|_|\_\___|_| |_|
{MAGENTA}  > Live Tokenometer and Rate Limit Sentinel for Claude Code{RESET}
"""
    print(banner)


def get_status_info(total_tokens, warn_threshold=DEFAULT_WARN_THRESHOLD, danger_threshold=DEFAULT_DANGER_THRESHOLD):
    if total_tokens >= danger_threshold:
        return "critical", RED, f"{RED}{BOLD}CRITICAL (>={danger_threshold:,}) - RUN /compact NOW{RESET}"
    elif total_tokens >= warn_threshold:
        return "warning", YELLOW, f"{YELLOW}{BOLD}WARNING (>={warn_threshold:,}) - HIGH CONTEXT{RESET}"
    return "optimal", GREEN, f"{GREEN}{BOLD}OPTIMAL (LOW WASTE){RESET}"


def render_meter(current_tokens, max_tokens=200000, bar_length=32, warn_threshold=DEFAULT_WARN_THRESHOLD, danger_threshold=DEFAULT_DANGER_THRESHOLD):
    ratio = min(1.0, current_tokens / max_tokens) if max_tokens > 0 else 0.0
    filled = int(bar_length * ratio)
    bar = "█" * filled + "░" * (bar_length - filled)

    _, color, status_label = get_status_info(current_tokens, warn_threshold, danger_threshold)
    return f"[{color}{bar}{RESET}] {ratio*100:5.1f}%  |  Status: {status_label}"


def _totals(input_tokens, output_tokens, turns, cache_read_tokens=0, cache_creation_tokens=0):
    return {"input_tokens": input_tokens, "output_tokens": output_tokens,
            "cache_read_tokens": cache_read_tokens,
            "cache_creation_tokens": cache_creation_tokens, "turns": turns}


def format_hud_box(input_tokens, output_tokens, turns, source_label="Live", warn_threshold=DEFAULT_WARN_THRESHOLD, danger_threshold=DEFAULT_DANGER_THRESHOLD, model=DEFAULT_MODEL, cache_read_tokens=0, cache_creation_tokens=0):
    totals = _totals(input_tokens, output_tokens, turns, cache_read_tokens, cache_creation_tokens)
    total_tokens = context_tokens(totals)
    est_cost = calculate_cost(input_tokens, output_tokens, model=model,
                              cache_read_tokens=cache_read_tokens,
                              cache_creation_tokens=cache_creation_tokens)
    uncached_cost = calculate_cost_without_cache_hits(
        input_tokens, output_tokens, model=model,
        cache_read_tokens=cache_read_tokens, cache_creation_tokens=cache_creation_tokens)
    saved = uncached_cost - est_cost
    status_key, _, _ = get_status_info(total_tokens, warn_threshold, danger_threshold)

    meter_line = render_meter(total_tokens, warn_threshold=warn_threshold, danger_threshold=danger_threshold)

    box = f"""
┌─────────────────────────────────────────────────────────────────────────────┐
│ {BOLD}SESSION METRICS AND CONTEXT HEALTH{RESET} [{DIM}{source_label}{RESET}]
├─────────────────────────────────────────────────────────────────────────────┤
│  • Total Prompt Tokens     : {CYAN}{input_tokens:>12,}{RESET} tokens                            │
│  • Total Completion Tokens : {CYAN}{output_tokens:>12,}{RESET} tokens                            │
│  • Cache Reads / Writes    : {CYAN}{cache_read_tokens:>12,}{RESET} / {CYAN}{cache_creation_tokens:>11,}{RESET} tokens         │
│  • Combined Context Window : {BOLD}{total_tokens:>12,}{RESET} / 200,000 max                    │
│  • Conversational Turns    : {turns:>12} turns                             │
│  • Estimated Session Cost  : {GREEN}${est_cost:>11.4f}{RESET} USD  (cache saved ${saved:.4f})     │
├─────────────────────────────────────────────────────────────────────────────┤
│ {BOLD}CONTEXT WINDOW LOAD:{RESET}                                                        │
│  {meter_line}
└─────────────────────────────────────────────────────────────────────────────┘
"""
    print(box)

    if status_key == "critical":
        print(f" {RED}{BOLD}🚨 RED ALERT:{RESET} Your context window is heavily bloated.")
        print(f"    Execute {YELLOW}/compact{RESET} in Claude Code or run {YELLOW}claude-context-cleaner{RESET} to avoid 429 lockouts.\n")
    elif status_key == "warning":
        print(f" {YELLOW}⚠️  ADVISORY:{RESET} Session tokens accumulating. Consider pruning large files.\n")
    else:
        print(f" {GREEN}✓ All systems healthy.{RESET} Operating within optimal token budget.\n")


def get_metrics_payload(input_tokens, output_tokens, turns, source_label, warn_threshold=DEFAULT_WARN_THRESHOLD, danger_threshold=DEFAULT_DANGER_THRESHOLD, model=DEFAULT_MODEL, cache_read_tokens=0, cache_creation_tokens=0):
    totals = _totals(input_tokens, output_tokens, turns, cache_read_tokens, cache_creation_tokens)
    total_tokens = context_tokens(totals)
    est_cost = calculate_cost(input_tokens, output_tokens, model=model,
                              cache_read_tokens=cache_read_tokens,
                              cache_creation_tokens=cache_creation_tokens)
    uncached_cost = calculate_cost_without_cache_hits(
        input_tokens, output_tokens, model=model,
        cache_read_tokens=cache_read_tokens, cache_creation_tokens=cache_creation_tokens)
    status_key, _, _ = get_status_info(total_tokens, warn_threshold, danger_threshold)
    return {
        "prompt_tokens": input_tokens,
        "completion_tokens": output_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_creation_tokens": cache_creation_tokens,
        "total_tokens": total_tokens,
        "turns": turns,
        "model": model,
        "estimated_cost_usd": round(est_cost, 4),
        "estimated_cost_without_cache_usd": round(uncached_cost, 4),
        "cache_savings_usd": round(uncached_cost - est_cost, 4),
        "context_window_max": 200000,
        "context_load_pct": round((total_tokens / 200000) * 100, 2),
        "status": status_key,
        "source": source_label,
        "danger_threshold": danger_threshold,
        "warn_threshold": warn_threshold
    }


def _hud_kwargs(totals, model, warn_threshold, danger_threshold, label):
    return dict(input_tokens=totals["input_tokens"], output_tokens=totals["output_tokens"],
                turns=totals["turns"], source_label=label,
                warn_threshold=warn_threshold, danger_threshold=danger_threshold,
                model=model, cache_read_tokens=totals["cache_read_tokens"],
                cache_creation_tokens=totals["cache_creation_tokens"])


def run_watch_loop(watch_path=None, interval=3.0, demo=False, warn_threshold=DEFAULT_WARN_THRESHOLD, danger_threshold=DEFAULT_DANGER_THRESHOLD, model=DEFAULT_MODEL):
    print(f"[*] Starting live sentinel watch mode (refreshing every {interval}s)...")

    resolved_path = None
    if watch_path:
        p = Path(watch_path)
        if not p.exists():
            print(f"{RED}[!] Error: Specified transcript not found: {watch_path}{RESET}")
            sys.exit(1)
        resolved_path = p
    elif not demo:
        resolved_path = find_latest_transcript()
        if not resolved_path:
            print(f"{YELLOW}[!] No active Claude Code transcript detected in standard paths.{RESET}")
            print(f"    Run with {CYAN}--watch /path/to/session.jsonl{RESET} or try {MAGENTA}--demo{RESET} for HUD preview.")
            sys.exit(1)

    demo_step = 0
    try:
        while True:
            if demo:
                demo_step += 1
                totals = _totals(24000 + (demo_step * 8500), 3200 + (demo_step * 1200), demo_step * 3,
                                 cache_read_tokens=demo_step * 12000,
                                 cache_creation_tokens=demo_step * 2000)
                label = f"DEMO SIMULATION (Tick #{demo_step})"
            else:
                totals = parse_transcript_usage(resolved_path)
                label = resolved_path.name

            print("\033[2J\033[H", end="")  # Clear terminal screen
            print_hud_banner()
            format_hud_box(**_hud_kwargs(totals, model, warn_threshold, danger_threshold, label))
            print(f"{DIM}Press Ctrl+C to stop Claude Token Sentinel.{RESET}")
            time.sleep(interval)
    except KeyboardInterrupt:
        print(f"\n{CYAN}[✓] Claude Token Sentinel stopped.{RESET}")


def main():
    parser = argparse.ArgumentParser(description="Live Real-Time Tokenometer and Cost Guard for Claude Code CLI.")
    parser.add_argument("--watch", "-w", help="Path to Claude transcript or log file to monitor in real time")
    parser.add_argument("--interval", "-i", type=float, default=3.0, help="Refresh interval in seconds (default: 3.0)")
    parser.add_argument("--tokens", type=int, default=None, help="Instant diagnostic calculation for a given token count")
    parser.add_argument("--once", action="store_true", help="Inspect session once and exit without loop (useful for CI/hooks)")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON metrics")
    parser.add_argument("--demo", action="store_true", help="Simulate token consumption progression for HUD testing")
    parser.add_argument("--warn-threshold", type=int, default=DEFAULT_WARN_THRESHOLD, help=f"Custom token warning threshold (default: {DEFAULT_WARN_THRESHOLD})")
    parser.add_argument("--danger-threshold", type=int, default=DEFAULT_DANGER_THRESHOLD, help=f"Custom token danger threshold (default: {DEFAULT_DANGER_THRESHOLD})")
    parser.add_argument("--model", "-m", choices=list(MODEL_PRICING.keys()), default=DEFAULT_MODEL, help="Claude model tier for cost calculation (default: sonnet)")
    parser.add_argument("--version", action="version", version=f"claude-token-sentinel {__version__}")

    args = parser.parse_args()

    # Guard the loop maths: a non-positive interval yields a zero/negative sleep and thresholds
    # that cross each other make --once exit codes meaningless.
    if args.interval <= 0:
        parser.error("--interval must be greater than 0 seconds")
    if args.tokens is not None and args.tokens < 0:
        parser.error("--tokens must be zero or greater")
    if args.warn_threshold < 0 or args.danger_threshold <= args.warn_threshold:
        parser.error("--danger-threshold must be greater than --warn-threshold (both zero or greater)")

    # Diagnostic token calculator
    if args.tokens is not None:
        if args.json:
            payload = get_metrics_payload(args.tokens, 0, 1, "CLI --tokens", args.warn_threshold, args.danger_threshold, model=args.model)
            print(json.dumps(payload, indent=2))
        else:
            print_hud_banner()
            print(render_meter(args.tokens, warn_threshold=args.warn_threshold, danger_threshold=args.danger_threshold))
        sys.exit(0)

    # Single snapshot evaluation mode
    if args.once:
        resolved_path = Path(args.watch) if args.watch else find_latest_transcript()
        if not resolved_path or not resolved_path.exists():
            if args.demo:
                totals = _totals(65000, 7200, 12, cache_read_tokens=18000, cache_creation_tokens=4000)
                label = "DEMO SNAPSHOT"
            else:
                if args.json:
                    print(json.dumps({"error": "No active Claude Code transcript found"}))
                else:
                    print(f"{RED}[!] Error: No active Claude Code transcript found.{RESET}")
                sys.exit(1)
        else:
            totals = parse_transcript_usage(resolved_path)
            label = resolved_path.name

        if args.json:
            payload = get_metrics_payload(
                totals["input_tokens"], totals["output_tokens"], totals["turns"], label,
                args.warn_threshold, args.danger_threshold, model=args.model,
                cache_read_tokens=totals["cache_read_tokens"],
                cache_creation_tokens=totals["cache_creation_tokens"])
            print(json.dumps(payload, indent=2))
        else:
            print_hud_banner()
            format_hud_box(**_hud_kwargs(totals, args.model, args.warn_threshold, args.danger_threshold, label))

        total = context_tokens(totals)
        if total >= args.danger_threshold:
            sys.exit(2)
        elif total >= args.warn_threshold:
            sys.exit(1)
        sys.exit(0)

    run_watch_loop(args.watch, args.interval, demo=args.demo,
                   warn_threshold=args.warn_threshold, danger_threshold=args.danger_threshold,
                   model=args.model)


if __name__ == "__main__":
    main()
