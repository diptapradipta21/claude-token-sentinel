# 🛡️ Claude Token Sentinel

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Claude Code](https://img.shields.io/badge/Designed%20for-Claude%20Code%20CLI-purple.svg)](https://docs.anthropic.com/en/docs/agents-and-tools/claude-code/overview)
[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/downloads/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#)

> **Real-time terminal HUD tokenometer and rate-limit sentinel for Claude Code. Tracks cumulative token burn, calculates live session cost, and fires early warnings before hitting Anthropic's 5-hour rate limits.**

---

```text
   ___ _                 _        _____     _                  
  / __\ | __ _ _   _  __| | ___  /__   \___ | | _____ _ __    
 / /  | |/ _` | | | |/ _` |/ _ \   / /\/ _ \| |/ / _ \ '_ \   
/ /___| | (_| | |_| | (_| |  __/  / / | (_) |   <  __/ | | |  
\____/|_|\__,_|\__,_|\__,_|\___|  \/   \___/|_|\_\___|_| |_|  
  ▸ Live Tokenometer & Rate Limit Sentinel for Claude Code

┌─────────────────────────────────────────────────────────────────────────────┐
│ SESSION METRICS & CONTEXT HEALTH [Live Transcript]
├─────────────────────────────────────────────────────────────────────────────┤
│  • Total Prompt Tokens     :       68,420 tokens                            │
│  • Total Completion Tokens :        8,150 tokens                            │
│  • Cache Reads / Writes    :       18,000 /      2,400 tokens               │
│  • Combined Context Window :       76,570 / 200,000 max                     │
│  • Conversational Turns    :           14 turns                             │
│  • Estimated Session Cost  :      $0.1907 USD  (cache saved $0.1368)        │
├─────────────────────────────────────────────────────────────────────────────┤
│ CONTEXT WINDOW LOAD:                                                        │
│  [████████████░░░░░░░░░░░░░░░░░░░░]  38.3%  |  Status: OPTIMAL (LOW WASTE)  │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 💡 The Problem
When coding with **Claude Code CLI**, developers often get locked out by Anthropic's **5-hour rate limit** without warning. 
Long multi-turn coding sessions quietly accumulate tens of thousands of tokens from large file reads, test outputs, and git diffs. By the time you notice, your token budget is wiped out.

## 🚀 The Solution
`claude-token-sentinel` acts as an active heads-up display (HUD) in your terminal:
1. **Live Context Meter:** Visualizes your 200k token window as a colored progress bar in real time.
2. **Early Warning Thresholds:**
   - 🟢 **Optimal (<80k tokens):** Safe to keep running large prompts.
   - 🟡 **Warning (80k–140k tokens):** Context accumulating, consider selective file reads.
   - 🔴 **Red Alert (>140k tokens):** Imminent rate-limit risk — recommends running `/compact` or pruning.
3. **Cache-Aware Cost Counter:** Computes exact session expenditure in USD, billing `cache_read_input_tokens` at 10% of the prompt rate and `cache_creation_input_tokens` at 125%, so the number matches the invoice instead of assuming every prompt token bills at full input rate.
4. **Auto-Discovery:** Scans standard Claude Code project and history paths automatically.
5. **CI / Shell Integration:** `--once` flag exits with status code `2` on critical bloat, `1` on warning, `0` on optimal.
6. **JSON Pipe Support:** `--json` outputs machine-parseable usage stats for monitoring dashboards and status bars.
7. **Zero External Dependencies:** Built purely on the Python standard library.

---

## ⚡ Quick Start

### 1. Installation
```bash
git clone https://github.com/diptapradipta21/claude-token-sentinel.git
cd claude-token-sentinel
chmod +x sentinel.py
```

### 2. Live Watch Mode
Run in a split terminal pane alongside your Claude Code session:
```bash
python3 sentinel.py
```

### 3. Single-Shot Snapshot & CI Checks
Inspect current session without infinite watch loop:
```bash
# Human readable HUD snapshot
python3 sentinel.py --once

# Machine-readable JSON output
python3 sentinel.py --once --json
```

### 4. Quick Token Diagnostic Check
Instantly evaluate any token count against safety thresholds:
```bash
python3 sentinel.py --tokens 145000
```

### 5. Interactive Demo Mode
Preview the live HUD visualizer without needing an active Claude Code transcript:
```bash
python3 sentinel.py --demo
```

---

## ⚙️ Configuration & Customization

```bash
# Monitor a specific transcript file with 2-second refresh
python3 sentinel.py --watch /path/to/claude/session.jsonl --interval 2.0

# Customize alert thresholds (e.g., 60k warning, 100k danger)
python3 sentinel.py --warn-threshold 60000 --danger-threshold 100000

# Print the installed version
python3 sentinel.py --version
```

Invalid arguments fail fast with argparse exit code `2` instead of crashing mid-loop: `--interval` must be above zero, `--tokens` cannot be negative, and `--danger-threshold` must exceed `--warn-threshold`.

### JSON fields emitted by `--json`
- `prompt_tokens` / `completion_tokens`: uncached input and generated output.
- `cache_read_tokens` / `cache_creation_tokens`: prompt-cache hits and cache writes found in the transcript usage blocks.
- `total_tokens` and `context_load_pct`: everything that occupied the context window, cached tokens included.
- `estimated_cost_usd`: invoice-matching cost. `estimated_cost_without_cache_usd` and `cache_savings_usd` show what caching bought you.

---

## 📄 License
This project is open-source under the [MIT License](LICENSE). Pull requests, terminal theme contributions, and platform integrations are welcome!
