#!/usr/bin/env python3
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sentinel import (
    calculate_cost,
    context_tokens,
    parse_transcript_tokens,
    parse_transcript_usage,
    get_status_info,
    render_meter,
    get_metrics_payload,
    DEFAULT_WARN_THRESHOLD,
    DEFAULT_DANGER_THRESHOLD
)

class TestClaudeTokenSentinel(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmppath = Path(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_parse_transcript_jsonl(self):
        log_file = self.tmppath / "session.jsonl"
        lines = [
            json.dumps({"type": "turn", "usage": {"input_tokens": 1200, "output_tokens": 300}}),
            json.dumps({"type": "turn", "message": {"usage": {"input_tokens": 800, "output_tokens": 150}}}),
            "corrupted line",
            ""
        ]
        log_file.write_text("\n".join(lines), encoding="utf-8")

        inp, out, turns = parse_transcript_tokens(str(log_file))
        self.assertEqual(inp, 2000)
        self.assertEqual(out, 450)
        self.assertEqual(turns, 2)

    def test_parse_transcript_formatted_json(self):
        json_file = self.tmppath / "history.json"
        data = [
            {"usage": {"input_tokens": 5000, "output_tokens": 500}},
            {"usage": {"input_tokens": 2500, "output_tokens": 250}}
        ]
        json_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

        inp, out, turns = parse_transcript_tokens(str(json_file))
        self.assertEqual(inp, 7500)
        self.assertEqual(out, 750)
        self.assertEqual(turns, 2)

    def test_parse_transcript_nonexistent(self):
        inp, out, turns = parse_transcript_tokens("/non/existent/path.jsonl")
        self.assertEqual((inp, out, turns), (0, 0, 0))

    def test_get_status_info(self):
        status, _, _ = get_status_info(50000, DEFAULT_WARN_THRESHOLD, DEFAULT_DANGER_THRESHOLD)
        self.assertEqual(status, "optimal")

        status, _, _ = get_status_info(90000, DEFAULT_WARN_THRESHOLD, DEFAULT_DANGER_THRESHOLD)
        self.assertEqual(status, "warning")

        status, _, _ = get_status_info(150000, DEFAULT_WARN_THRESHOLD, DEFAULT_DANGER_THRESHOLD)
        self.assertEqual(status, "critical")

    def test_render_meter(self):
        meter = render_meter(100000, max_tokens=200000, bar_length=20)
        self.assertIn("50.0%", meter)
        self.assertIn("█", meter)

    def test_get_metrics_payload(self):
        payload = get_metrics_payload(
            input_tokens=100000,
            output_tokens=10000,
            turns=12,
            source_label="unit-test"
        )
        self.assertEqual(payload["prompt_tokens"], 100000)
        self.assertEqual(payload["completion_tokens"], 10000)
        self.assertEqual(payload["total_tokens"], 110000)
        self.assertEqual(payload["turns"], 12)
        self.assertEqual(payload["status"], "warning")
        self.assertGreater(payload["estimated_cost_usd"], 0)



    def test_calculate_cost_models(self):
        from sentinel import calculate_cost, MODEL_PRICING
        # 1M prompt + 1M completion on Sonnet = $3 + $15 = $18
        self.assertAlmostEqual(calculate_cost(1_000_000, 1_000_000, model="sonnet"), 18.00)
        # Haiku: $0.80 + $4.00 = $4.80
        self.assertAlmostEqual(calculate_cost(1_000_000, 1_000_000, model="haiku"), 4.80)
        # Opus: $15.00 + $75.00 = $90.00
        self.assertAlmostEqual(calculate_cost(1_000_000, 1_000_000, model="opus"), 90.00)

    def test_get_metrics_payload_with_model(self):
        payload_haiku = get_metrics_payload(
            input_tokens=1_000_000,
            output_tokens=1_000_000,
            turns=5,
            source_label="test-haiku",
            model="haiku"
        )
        self.assertEqual(payload_haiku["model"], "haiku")
        self.assertAlmostEqual(payload_haiku["estimated_cost_usd"], 4.80)


    def test_cache_tokens_parsed(self):
        log_file = self.tmppath / "cached.jsonl"
        log_file.write_text(json.dumps({"usage": {
            "input_tokens": 100, "output_tokens": 50,
            "cache_read_input_tokens": 9000, "cache_creation_input_tokens": 1000}}), encoding="utf-8")
        totals = parse_transcript_usage(str(log_file))
        self.assertEqual(totals["cache_read_tokens"], 9000)
        self.assertEqual(totals["cache_creation_tokens"], 1000)
        self.assertEqual(context_tokens(totals), 10150)

    def test_cache_pricing_multipliers(self):
        # 1M cache hits on Sonnet = 10% of 3.00
        self.assertAlmostEqual(calculate_cost(0, 0, model="sonnet", cache_read_tokens=1_000_000), 0.30)
        # 1M cache writes on Sonnet = 125% of 3.00
        self.assertAlmostEqual(calculate_cost(0, 0, model="sonnet", cache_creation_tokens=1_000_000), 3.75)

    def test_payload_reports_cache_savings(self):
        payload = get_metrics_payload(10000, 1000, 2, "cache-test", cache_read_tokens=90000)
        self.assertEqual(payload["cache_read_tokens"], 90000)
        self.assertAlmostEqual(payload["cache_savings_usd"], 0.243, places=4)
        self.assertGreater(payload["estimated_cost_without_cache_usd"], payload["estimated_cost_usd"])

    def test_version_flag_prints_version(self):
        script = Path(__file__).resolve().parent.parent / "sentinel.py"
        out = subprocess.run([sys.executable, str(script), "--version"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("claude-token-sentinel", out.stdout)

    def test_bad_arguments_exit_2(self):
        script = Path(__file__).resolve().parent.parent / "sentinel.py"
        cases = [["--interval", "0"], ["--interval", "-1"], ["--tokens", "-5"],
                 ["--warn-threshold", "200", "--danger-threshold", "100"]]
        for argv in cases:
            out = subprocess.run([sys.executable, str(script), *argv], capture_output=True, text=True)
            self.assertEqual(out.returncode, 2, f"{argv} -> {out.stderr}")

if __name__ == "__main__":
    unittest.main()
