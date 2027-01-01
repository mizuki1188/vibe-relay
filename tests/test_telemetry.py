import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

from tests.support import EngineCase
from vibe_relay import adapters, telemetry
from vibe_relay.events import Usage
from vibe_relay.limits import LimitDetector

NOW = datetime(2027, 1, 10, 15, 0).timestamp()
DAY = 86400


def attempt(number, status="success", agent="claude", project="/p/a", at=NOW, usage=None, **extra):
    return telemetry.Attempt(id="a%d" % number, project=project, task_key="t", task_label="T", agent=agent,
                             started_at=at, duration_ms=1000, status=status, usage=usage or Usage(), **extra)


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = telemetry.Telemetry(Path(folder.name) / "deep" / "telemetry.db")

    def test_reading_does_not_create_the_file(self):
        data = self.base.summary(now=NOW)
        self.assertEqual((data["totals"]["attempts"], data["by_project"], data["by_day"]), (0, [], []))
        self.assertIsNone(data["totals"]["success_rate"])
        self.assertFalse(self.base.path.exists())

    def test_sums_rates_and_days(self):
        spent = Usage(input_tokens=100, output_tokens=10, cache_read_tokens=1000, cost_usd=0.5, cost_source="reported")
        self.base.record(attempt(1, usage=spent, qa_status="passed", qa_first=True))
        self.base.record(attempt(2, "qa_failed", qa_status="failed", qa_first=True, at=NOW - DAY))
        self.base.record(attempt(3, qa_status="passed", at=NOW - DAY))
        self.base.record(attempt(4, "limit", agent="codex", usage=Usage(total_tokens=700)))
        self.base.record(attempt(5, "stopped", agent="codex"))
        self.base.record(attempt(6, "error", project="/p/b"))
        self.base.record(attempt(7, at=NOW - 40 * DAY))
        data = self.base.summary(now=NOW, days=30)
        totals = data["totals"]
        self.assertEqual((totals["attempts"], totals["closed"], totals["limits"], totals["stopped"]), (6, 2, 1, 1))
        self.assertEqual((totals["input_tokens"], totals["cache_read_tokens"], totals["total_tokens"]), (100, 1000, 1810))
        self.assertEqual(totals["cost_usd"], 0.5)
        self.assertEqual(totals["success_rate"], 0.5, "лимиты и остановки не портят процент")
        self.assertEqual(totals["first_pass_rate"], 0.5)
        agents = {row["agent"]: row for row in data["by_agent"]}
        self.assertIsNone(agents["codex"]["success_rate"])
        self.assertEqual({row["project"] for row in data["by_project"]}, {"/p/a", "/p/b"})
        self.assertEqual([(row["day"], row["agent"], row["attempts"]) for row in data["by_day"]],
                         [("2027-01-09", "claude", 2), ("2027-01-10", "claude", 2), ("2027-01-10", "codex", 2)])
        self.assertEqual(self.base.summary("/p/b", now=NOW)["totals"]["attempts"], 1)
        self.assertEqual(self.base.summary(now=NOW, days=1)["totals"]["attempts"], 4)

    def test_recent_with_checks(self):
        check = {"name": "tests", "command": "pytest", "status": "failed", "exit_code": 1, "duration_ms": 5}
        self.base.record(attempt(1, "qa_failed", checks=[check]))
        self.base.record(attempt(2, at=NOW + 1))
        rows = self.base.recent(limit=10)
        self.assertEqual([row["id"] for row in rows], ["a2", "a1"])
        self.assertEqual(rows[1]["checks"], [check])

    def test_parallel_writers(self):
        code = ("import sys, time; from pathlib import Path; from tests.test_telemetry import attempt; "
                "from vibe_relay.telemetry import Telemetry\n"
                "for i in range(20): Telemetry(Path(sys.argv[1])).record(attempt(int(sys.argv[2]) * 100 + i))")
        workers = [subprocess.Popen([sys.executable, "-c", code, str(self.base.path), str(n)]) for n in range(4)]
        self.assertEqual([worker.wait() for worker in workers], [0] * 4)
        self.assertEqual(self.base.summary(now=NOW)["totals"]["attempts"], 80)

    def test_estimate_needs_prices_and_yields_to_the_cli(self):
        usage = Usage(input_tokens=1_000_000, output_tokens=100_000, cache_read_tokens=2_000_000)
        telemetry.estimate_cost(usage, None)
        self.assertIsNone(usage.cost_usd)
        telemetry.estimate_cost(usage, {"input": 2, "output": 10, "cache_read": 0.5})
        self.assertAlmostEqual(usage.cost_usd, 4.0)
        self.assertEqual(usage.cost_source, "estimated")
        reported = Usage(input_tokens=5, cost_usd=0.1, cost_source="reported")
        telemetry.estimate_cost(reported, {"input": 1e6})
        self.assertEqual(reported.cost_usd, 0.1)


class FormatTest(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual([telemetry.short_number(n) for n in (None, 0, 999, 1000, 1500, 999_950, 1_234_567, 2e9)],
                         ["—", "0", "999", "1k", "1.5k", "1M", "1.2M", "2B"])

    def test_money(self):
        self.assertEqual(telemetry.money({"cost_usd": None}), "—")
        self.assertEqual(telemetry.money({"cost_usd": 1.234}), "$1.23")
        self.assertEqual(telemetry.money({"cost_usd": 1, "estimated_cost": 1, "without_cost": 2}), "~$1.00+")


class ClaudeUsageTest(unittest.TestCase):
    def feed(self, *events):
        adapter = adapters.create("claude", {"output": "claude-stream-json"}, LimitDetector())
        for event in events:
            adapter.feed(json.dumps(event))
        adapter.close()
        return adapter.usage

    def test_result_with_model_usage(self):
        usage = self.feed(
            {"type": "system", "subtype": "init", "model": "m-1"},
            {"type": "result", "subtype": "success", "is_error": False, "result": "ok", "num_turns": 4,
             "duration_ms": 10, "total_cost_usd": 0.25, "usage": {"input_tokens": 1},
             "modelUsage": {"m-1": {"inputTokens": 10, "outputTokens": 20, "cacheReadInputTokens": 30,
                                    "cacheCreationInputTokens": 40},
                            "m-2": {"inputTokens": 1, "outputTokens": 2}}})
        self.assertEqual((usage.input_tokens, usage.output_tokens, usage.cache_read_tokens, usage.cache_write_tokens),
                         (11, 22, 30, 40))
        self.assertEqual((usage.cost_usd, usage.cost_source, usage.turns, usage.model), (0.25, "reported", 4, "m-1"))
        self.assertEqual(usage.total(), 103)

    def test_second_result_replaces_running_totals(self):
        def result(cost, tokens):
            return {"type": "result", "is_error": False, "result": "ok", "num_turns": 1, "total_cost_usd": cost,
                    "modelUsage": {"m": {"inputTokens": tokens, "outputTokens": 0}}}

        usage = self.feed(result(0.1, 100), result(0.3, 250))
        self.assertEqual((usage.cost_usd, usage.input_tokens, usage.turns), (0.3, 250, 2))

    def test_plain_usage(self):
        usage = self.feed({"type": "result", "is_error": False, "result": "ok", "num_turns": 1,
                           "usage": {"input_tokens": 5, "output_tokens": 6, "cache_read_input_tokens": 7}})
        self.assertEqual((usage.input_tokens, usage.output_tokens, usage.cache_read_tokens), (5, 6, 7))
        self.assertIsNone(usage.cost_usd)

    def test_interrupted_run_is_counted_from_messages(self):
        def message(name, output):
            return {"type": "assistant", "message": {"id": name, "content": [],
                                                     "usage": {"input_tokens": 10, "output_tokens": output}}}

        usage = self.feed(message("m1", 1), message("m1", 5), message("m2", 7))
        self.assertEqual((usage.input_tokens, usage.output_tokens), (20, 12))


class RecordingTest(EngineCase):
    def rows(self):
        path = self.home / ".vibe_relay" / "telemetry.db"
        connection = sqlite3.connect(str(path))
        connection.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in connection.execute("SELECT * FROM attempts ORDER BY started_at")]
        finally:
            connection.close()

    def test_every_kind_of_ending(self):
        self.write("AGENTS.md", "# Правила\n\n## Команды\n- **Тесты:** `%s`\n" % self.write_check())
        self.scenario = {"codex": ["limit", "noop"], "claude": ["done-bug", "done-fix", "done-stream"]}
        self.tasks("[code] Раз", "[code] Два")
        self.vibe("run")
        self.assertEqual([(row["agent"], row["status"], row["qa_status"], row["qa_first"]) for row in self.rows()],
                         [("codex", "limit", "", 0), ("claude", "qa_failed", "failed", 1),
                          ("claude", "success", "passed", 0), ("claude", "success", "passed", 1)])
        self.assertEqual({row["project"] for row in self.rows()}, {str(self.project.resolve())})
        self.assertEqual(self.rows()[-1]["turns"], 3)
        output = self.vibe("stats")
        self.assertIn("мой проект", output)
        self.assertIn("50% (1 из 2)", output)
        self.assertRegex(output, r"claude +67% +2 +1 +0 +3")
        data = json.loads(self.vibe("stats", "--json", "--project", ".", "--days", "1"))
        self.assertEqual(data["totals"]["closed"], 2)
        self.assertEqual(json.loads(self.vibe("stats", "--json", "--project", str(self.home)))["totals"]["attempts"], 0)

    def test_empty_stats_create_nothing(self):
        self.assertIn("запусков не было", self.vibe("stats"))
        self.assertFalse((self.home / ".vibe_relay").exists())

    def test_broken_database_does_not_stop_the_work(self):
        folder = self.home / ".vibe_relay"
        folder.mkdir()
        (folder / "telemetry.db").write_text("это не база" * 100, "utf-8")
        self.tasks("[code] Раз", "[code] Два")
        output = self.vibe("run")
        self.assertEqual(output.count("Статистика не записана"), 1)
        self.assertEqual(self.read("TASKS.md").count("[x]"), 2)
        self.assertNotIn("Traceback", self.vibe("stats", code=1))

    def test_prices_in_the_config(self):
        self.edit_config(lambda c: c["agents"]["claude"].update(prices={"input": 1, "boss": 2}))
        self.assertIn("prices", self.vibe("status", code=1))

    def test_time_is_local(self):
        self.tasks("[code] Раз")
        self.vibe("run")
        data = json.loads(self.vibe("stats", "--json", "--days", "1"))
        self.assertEqual(data["by_day"][0]["day"], time.strftime("%Y-%m-%d"))


if __name__ == "__main__":
    unittest.main()
