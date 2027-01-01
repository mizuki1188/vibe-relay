import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import FAKE, install_fakes
from tests.support import EngineCase
from vibe_relay import adapters, runner, terminal
from vibe_relay.events import EVENT_TYPES, AgentEvent
from vibe_relay.limits import LimitDetector

NOW = time.time()


class Feed:
    """Прогоняет записанный вывод CLI через адаптер."""

    def __init__(self, agent, output=None, *lines, **config):
        self.detector = LimitDetector()
        self.adapter = adapters.create(agent, dict(config, output=output or "text"), self.detector)
        self.events = []
        for line in lines:
            self.events += self.adapter.feed(line if isinstance(line, str) else json.dumps(line, ensure_ascii=False))
        self.events += self.adapter.close()
        self.usage = self.adapter.usage

    def kinds(self):
        return [event.type for event in self.events]

    def texts(self, kind=None):
        return [event.text for event in self.events if kind in (None, event.type)]

    def hit(self, exit_code=1, completed=False):
        return self.detector.finish(exit_code, completed, NOW)


class ChoiceTest(unittest.TestCase):
    def test_adapter_for_a_config(self):
        for agent, config, expected in (
            ("claude", {"output": "claude-stream-json"}, "claude"),
            ("claude", {"output": "text"}, "custom"),
            ("codex", {"output": "text"}, "codex"),
            ("codex", {}, "codex"),
            ("мой", {"adapter": "opencode"}, "opencode"),
            ("antigravity", adapters.PRESETS["antigravity"]["config"], "antigravity"),
            ("мой", {}, "custom"),
        ):
            self.assertEqual(adapters.adapter_name(agent, config), expected, (agent, config))

    def test_event_type_is_checked(self):
        with self.assertRaises(ValueError):
            AgentEvent("boom", "claude")
        self.assertEqual(set(EVENT_TYPES), {"text", "tool_use", "tool_error", "retry", "rate_limit", "result", "qa_status"})

    def test_every_preset_is_complete(self):
        for name, preset in adapters.PRESETS.items():
            self.assertEqual(adapters.adapter_name(name, preset["config"]), name)
            self.assertIn(preset["config"]["output"], adapters.OUTPUT_FORMATS)
            self.assertTrue(preset["install"])


class CodexJsonTest(unittest.TestCase):
    def test_stream(self):
        feed = Feed(
            "codex", "codex-json",
            {"type": "thread.started", "thread_id": "1"}, {"type": "turn.started"},
            {"type": "item.completed", "item": {"id": "0", "type": "reasoning", "text": "**Думаю**"}},
            {"type": "item.started", "item": {"id": "1", "type": "command_execution", "command": "bash -lc 'ls -la'"}},
            {"type": "item.completed", "item": {"id": "1", "type": "command_execution", "command": "x", "exit_code": 0,
                                                "status": "completed", "aggregated_output": "ok"}},
            {"type": "item.completed", "item": {"id": "2", "type": "file_change", "status": "completed",
                                                "changes": [{"path": "a.py", "kind": "update"}, {"path": "b.py", "kind": "add"}]}},
            {"type": "item.started", "item": {"id": "3", "type": "mcp_tool_call", "server": "db", "tool": "query",
                                              "arguments": {"query": "select 1"}}},
            {"type": "item.completed", "item": {"id": "3", "type": "mcp_tool_call", "server": "db", "tool": "query",
                                                "error": {"message": "нет связи"}, "status": "failed"}},
            {"type": "item.completed", "item": {"id": "4", "type": "agent_message", "text": "Сделал rate limit 429"}},
            {"type": "turn.completed", "usage": {"input_tokens": 24763, "cached_input_tokens": 24448, "output_tokens": 122,
                                                 "reasoning_output_tokens": 0}})
        self.assertEqual(feed.kinds(), ["text", "tool_use", "tool_use", "tool_use", "tool_error", "text", "result"])
        self.assertEqual(feed.texts("tool_use"), ["Shell: bash -lc 'ls -la'", "Edit: a.py, b.py", "db.query: select 1"])
        self.assertEqual(feed.texts("tool_error"), ["нет связи"])
        self.assertEqual((feed.usage.input_tokens, feed.usage.cache_read_tokens, feed.usage.output_tokens, feed.usage.turns),
                         (315, 24448, 122, 1))
        self.assertIsNone(feed.hit(0, completed=False))

    def test_limit(self):
        message = "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro) or try again in 3 days 2 hours."
        feed = Feed("codex", "codex-json", {"type": "turn.started"}, {"type": "error", "message": message},
                    {"type": "turn.failed", "error": {"message": message}})
        self.assertEqual(feed.kinds(), ["result", "result"])
        self.assertAlmostEqual(feed.hit(1).until - NOW, 3 * 86400 + 2 * 3600, delta=1)

    def test_reconnect_is_a_retry(self):
        feed = Feed("codex", "codex-json", {"type": "error", "message": "Reconnecting... 2/5 (stream disconnected)"})
        self.assertEqual(feed.kinds(), ["retry"])
        self.assertIsNone(feed.hit(0, completed=False))

    def test_unknown_events_and_plain_lines(self):
        feed = Feed("codex", "codex-json", {"type": "новое.событие"}, {"type": "item.completed"},
                    "Error: Not logged in. Run `codex login` or set CODEX_API_KEY.", "")
        self.assertEqual(feed.kinds(), ["text", "text"])
        self.assertIsNone(feed.hit(1))


class CodexTextTest(unittest.TestCase):
    def test_total_tokens(self):
        for lines in (("tokens used", "12,429"), ("tokens used: 12429",), ("tokens used", "", "12 429")):
            feed = Feed("codex", "text", "codex", "Готово", *lines)
            self.assertEqual((feed.usage.total(), feed.usage.input_tokens), (12429, None), lines)

    def test_no_number(self):
        self.assertIsNone(Feed("codex", "text", "tokens used", "потом текст 5").usage.total())


class AntigravityTest(unittest.TestCase):
    """Поля и числа взяты из примеров в документации headless mode."""

    QUOTA = ("RESOURCE_EXHAUSTED (code 429): Individual quota reached. Please upgrade your subscription to increase your "
             "limits. Resets in 2h39m52s.")

    def feed(self, *lines):
        return Feed("antigravity", "antigravity-stream-json", *lines)

    def step(self, index, kind, state="DONE", **data):
        return {"event": "step_update", "step_update": dict({"step_index": index, "state": state, "step_type": kind}, **data)}

    def result(self, status="SUCCESS", response="готово", **data):
        usage = {"input_tokens": 10418, "output_tokens": 589, "thinking_tokens": 551, "cache_read_tokens": 8113, "total_tokens": 11007}
        return {"event": "result", "result": dict({"status": status, "response": response, "num_turns": 1,
                                                   "duration_seconds": 65.2, "usage": usage}, **data)}

    def test_stream(self):
        command = {"name": "run_command", "parameters": {"CommandLine": "echo hello"}}
        feed = self.feed(
            {"event": "init", "conversation_id": "c", "init": {"cwd": "/p", "tools": [], "permission_mode": "request-review"}},
            self.step(0, "user_input"),
            self.step(1, "agent_response", "ACTIVE", text_delta="Первая ст"),
            self.step(1, "agent_response", "ACTIVE", text_delta="рока\nВторая"),
            self.step(1, "agent_response", text_delta=" строка"),
            self.step(2, "tool", "ACTIVE", tool_name="run_command", tool_info=command),
            self.step(2, "tool", tool_name="run_command", tool_info=dict(command, output="hello\r\n")),
            self.step(3, "tool", tool_name="view_file", tool_info={"name": "view_file", "parameters": {"AbsolutePath": "/p/a.py"},
                                                                   "error": {"type": "X", "message": "нет файла"}}),
            self.step(4, "checkpoint"),
            self.result())
        self.assertEqual(feed.kinds(), ["text", "text", "tool_use", "tool_use", "tool_error", "result"])
        self.assertEqual(feed.texts(), ["Первая строка", "Вторая строка", "run_command: echo hello", "view_file: /p/a.py",
                                        "нет файла", "готово за 2 мин"])
        usage = feed.usage
        self.assertEqual((usage.input_tokens, usage.cache_read_tokens, usage.output_tokens), (10418 - 8113, 8113, 589))
        self.assertEqual(usage.total(), 11007, "столько же, сколько насчитал сам agy")
        self.assertEqual((usage.turns, usage.cost_usd, feed.hit(0)), (2, None, None))

    def test_model_is_known_only_when_it_was_chosen(self):
        self.assertEqual(self.feed({"event": "init", "init": {"model": "gemini-x"}}).usage.model, "gemini-x")

    def test_limit_in_the_result(self):
        feed = self.feed(self.result("ERROR", "", error=self.QUOTA))
        self.assertAlmostEqual(feed.hit(0).until - NOW, 2 * 3600 + 39 * 60 + 52, delta=1)
        self.assertFalse(feed.events[-1].data["ok"])

    def test_limit_while_the_cli_keeps_retrying(self):
        feed = self.feed(self.step(2, "error_message", text_delta="API error (attempt 3): " + self.QUOTA))
        self.assertTrue(feed.adapter.exhausted)
        self.assertAlmostEqual(feed.hit(-2).until - NOW, 2 * 3600 + 39 * 60 + 52, delta=1)

    def test_limit_is_known_even_with_own_phrases_in_the_config(self):
        detector = LimitDetector(["моя фраза"], ["моя фраза"])
        adapter = adapters.create("antigravity", {"output": "antigravity-stream-json"}, detector)
        adapter.feed(json.dumps(self.result("ERROR", "", error=self.QUOTA)))
        self.assertAlmostEqual(detector.finish(0, False, NOW).until - time.time(), 2 * 3600 + 39 * 60 + 52, delta=5)

    def test_limit_told_as_an_answer(self):
        """agy 1.5.14 писал о лимите обычным ответом и называл запуск успешным."""
        for text, left in (("⚠ Individual quota reached. Please upgrade your subscription. Resets in 124h22m23s.", 124 * 3600 + 22 * 60 + 23),
                           ("⚠ Third-party quota reached. Please switch to Gemini models or upgrade your subscription", None)):
            feed = self.feed(self.step(1, "agent_response", text_delta=text), self.result(response=text))
            hit = feed.hit(0)
            self.assertIn("quota reached", hit.line)
            self.assertEqual(hit.until and round(hit.until - NOW, -1), left and round(left, -1))

    def test_ordinary_failures_are_not_limits(self):
        busy = self.step(2, "error_message", text_delta="API error (attempt 1): UNAVAILABLE (code 503): overloaded")
        self.assertEqual(self.feed(busy).kinds(), ["retry"])
        self.assertFalse(self.feed(busy).adapter.exhausted)
        talk = self.step(1, "agent_response", text_delta="Сделал экран «Individual quota reached» и проверил его.")
        self.assertIsNone(self.feed(talk, self.result()).hit(0))
        self.assertIsNone(self.feed(self.result("WAITING", "")).hit(0))
        recovered = self.feed(self.step(1, "agent_response", text_delta="Individual quota reached."),
                              self.step(2, "tool", tool_name="x", tool_info={}), self.result())
        self.assertIsNone(recovered.hit(0), "после сообщения о лимите агент работал дальше")

    def test_success_without_a_single_token_is_a_failure(self):
        empty = self.result(response="", usage={"input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
        feed = self.feed(empty)
        self.assertEqual((feed.events[-1].data["ok"], feed.texts()), (False, ["CLI вернул пустой ответ"]))

    def test_cut_off_run_keeps_its_usage(self):
        usage = {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 40}
        feed = self.feed(self.step(1, "agent_response", "ACTIVE", text_delta="обр", usage=usage),
                         self.step(1, "agent_response", text_delta="ыв", usage=usage), self.step(2, "tool", tool_name="x", usage=usage))
        self.assertEqual(feed.texts("text"), ["обрыв"])
        self.assertEqual((feed.usage.input_tokens, feed.usage.output_tokens), (120, 20))

    def test_prompt_is_one_json_line(self):
        config = adapters.PRESETS["antigravity"]["config"]
        prompt = "две\nстроки \"в кавычках\" %PATH%"
        argv, stdin = runner.build_argv(config, prompt, "p.md", r"C:\agy.exe")
        line = adapters.stdin_text("antigravity", config, argv[1:], stdin)
        self.assertEqual((line.count("\n"), json.loads(line)), (1, {"event": "user", "message": {"content": prompt}}))
        self.assertTrue(line.isascii())
        self.assertEqual(adapters.stdin_text("antigravity", config, ["--output-format", "stream-json"], prompt), prompt)


class OpenCodeTest(unittest.TestCase):
    def test_stream(self):
        def step(cost, read):
            return {"type": "step_finish", "part": {"cost": cost, "tokens": {
                "input": 10, "output": 20, "reasoning": 5, "cache": {"read": read, "write": 1}}}}

        feed = Feed(
            "opencode", "opencode-json", {"type": "step_start", "part": {}},
            {"type": "tool_use", "part": {"tool": "edit", "callID": "c", "state": {"status": "completed", "input": {"filePath": "a.py"}}}},
            {"type": "tool_use", "part": {"tool": "bash", "callID": "d", "state": {
                "status": "error", "input": {"command": "make"}, "error": "нет make"}}},
            step(0.01, 100), {"type": "text", "part": {"text": " Готово "}}, step(0.02, 200))
        self.assertEqual(feed.kinds(), ["tool_use", "tool_use", "tool_error", "text"])
        self.assertEqual(feed.texts("tool_use"), ["edit: a.py", "bash: make"])
        usage = feed.usage
        self.assertEqual((usage.input_tokens, usage.output_tokens, usage.cache_read_tokens, usage.cache_write_tokens, usage.turns),
                         (20, 50, 300, 2, 2))
        self.assertAlmostEqual(usage.cost_usd, 0.03)

    def test_zero_cost_means_unknown(self):
        feed = Feed("opencode", "opencode-json", {"type": "step_finish", "part": {"cost": 0, "tokens": {"input": 1, "output": 1}}})
        self.assertIsNone(feed.usage.cost_usd)

    def test_errors(self):
        feed = Feed("opencode", "opencode-json", {"type": "error", "error": {"name": "APIError", "data": {
            "message": "Too Many Requests", "statusCode": 429, "isRetryable": True}}})
        self.assertIsNotNone(feed.hit(0))
        feed = Feed("opencode", "opencode-json", {"type": "error", "error": {"name": "ProviderAuthError", "data": {
            "message": "invalid token", "statusCode": 403}}})
        self.assertEqual(feed.texts("result"), ["invalid token (status: 403)"])
        self.assertIsNone(feed.hit(1))


class AiderTest(unittest.TestCase):
    def test_usage(self):
        feed = Feed("aider", "aider-text", "Main model: claude-x with diff edit format", "Applied edit to src/a.py",
                    "Tokens: 12k sent, 1.5k cache write, 8k cache hit, 1.2k received. Cost: $0.03 message, $0.03 session.",
                    "Tokens: 900 sent, 100 received. Cost: $0.0042 message, $0.0342 session.")
        usage = feed.usage
        self.assertEqual((usage.input_tokens, usage.cache_write_tokens, usage.cache_read_tokens, usage.output_tokens, usage.turns),
                         (3400, 1500, 8000, 1300, 2))
        self.assertAlmostEqual(usage.cost_usd, 0.0342)
        self.assertEqual(usage.model, "claude-x")
        self.assertEqual(feed.texts("tool_use"), ["Edit: src/a.py"])

    def test_limit_with_exit_code_zero(self):
        lines = ["litellm.RateLimitError: AnthropicException - rate_limit_error",
                 "The API provider has rate limited you. Try again later or check your quotas.", "Retrying in 0.2 seconds..."]
        feed = Feed("aider", "aider-text", *lines)
        self.assertEqual(feed.kinds(), ["text", "text", "retry"])
        self.assertIsNotNone(feed.hit(0, completed=False))

    def test_recovered_error_is_not_a_limit(self):
        feed = Feed("aider", "aider-text", "litellm.RateLimitError: x", "Tokens: 900 sent, 100 received.")
        self.assertIsNone(feed.hit(0, completed=False))

    def test_no_git_outside_a_repository(self):
        with tempfile.TemporaryDirectory() as folder:
            inner = Path(folder) / "a"
            inner.mkdir()
            self.assertEqual(adapters.extra_arguments("aider", {"output": "aider-text"}, inner), ["--no-git"])
            (Path(folder) / ".git").mkdir()
            self.assertEqual(adapters.extra_arguments("aider", {"output": "aider-text"}, inner), [])
            self.assertEqual(adapters.extra_arguments("codex", {}, inner), [])


class CustomTest(unittest.TestCase):
    def test_usage_patterns(self):
        feed = Feed("мой", None, "in: 1,000 out: 5", "in: 2,500 out: 7 cost $0.5", "in: —",
                    usage_patterns={"input_tokens": r"in: ([\d,—]+)", "output_tokens": r"out: (\d+)", "cost_usd": r"\$([\d.]+)"})
        self.assertEqual((feed.usage.input_tokens, feed.usage.output_tokens, feed.usage.cost_usd), (2500, 7, 0.5))
        self.assertEqual(feed.kinds(), ["text"] * 3)


class TerminalTest(unittest.TestCase):
    def test_every_event_type_can_be_shown(self):
        for kind in EVENT_TYPES:
            self.assertIsInstance(terminal.lines(AgentEvent(kind, "claude", "текст", {"status": "running"})), list)


class RealAgentsTest(EngineCase):
    """Каждая готовая настройка проходит полный круг на поддельном CLI."""

    def fake_cli(self, name):
        if os.name == "nt":
            text = '@chcp 65001 >nul\r\n@echo off\r\n"%s" "%s" %s %%*\r\n' % (sys.executable, FAKE, name)
            (self.bin / (name + ".cmd")).write_bytes(text.encode("utf-8"))
        else:
            path = self.bin / name
            path.write_text('#!/bin/sh\nexec "%s" "%s" %s "$@"\n' % (sys.executable, FAKE, name), "utf-8")
            path.chmod(0o755)

    def only(self, name, program=None):
        """Оставляет в конфиге одного агента."""
        self.fake_cli(program or name)
        self.vibe("agents", "enable", name)
        for other in ("claude", "codex"):
            if other != name:
                self.vibe("agents", "disable", other)

    def stats(self):
        return json.loads(self.vibe("stats", "--json"))["by_agent"]

    def test_antigravity(self):
        self.only("antigravity", "agy")
        self.scenario = {"agy": ["agy-done"]}
        self.tasks("[code] Задача")
        output = self.vibe("run")
        self.assertIn("▸ write_to_file: a.txt", output)
        self.assertIn("Делаю задачу", output)
        call = self.calls()[0]
        self.assertIn("ЕДИНСТВЕННАЯ ЗАДАЧА", json.loads(call["stdin"])["message"]["content"])
        self.assertEqual(call["argv"], ["--input-format", "stream-json", "--output-format", "stream-json", "--mode", "accept-edits"])
        row = self.stats()[0]
        self.assertEqual((row["agent"], row["input_tokens"], row["cache_read_tokens"], row["output_tokens"]), ("antigravity", 500, 500, 100))

    def test_antigravity_limit_does_not_hold_the_relay(self):
        """agy стоит и повторяет запрос, а эстафета сразу идёт дальше."""
        self.fake_cli("agy")
        self.vibe("agents", "enable", "antigravity")
        self.edit_routing(code=["antigravity", "codex"])
        self.scenario = {"agy": ["agy-retries-forever"]}
        self.tasks("[code] Задача")
        started = time.monotonic()
        output = self.vibe("run")
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual(self.agents_called(), ["agy", "codex"])
        self.assertAlmostEqual(self.state()["antigravity"]["until"] - time.time(), 2 * 3600 + 39 * 60 + 52, delta=60)
        self.assertNotIn("Antigravity IDE", output)

    def test_advice_when_antigravity_itself_is_out(self):
        self.only("antigravity", "agy")
        self.scenario = {"agy": ["agy-retries-forever"]}
        self.tasks("[code] Задача")
        output = self.vibe("run", code=3)
        self.assertIn("лимит может быть общим с Antigravity CLI", output)
        self.assertNotIn("продолжи сейчас", output)

    def test_antigravity_failures_are_told_apart_from_limits(self):
        for action, text in (("agy-empty", "CLI вернул пустой ответ"), ("agy-signed-out", "authentication required")):
            self.only("antigravity", "agy")
            self.scenario = {"agy": [action]}
            self.tasks("[code] Задача")
            self.assertIn(text, self.vibe("run", code=1))
            self.assertNotIn("antigravity", self.state())

    def test_opencode(self):
        self.only("opencode")
        self.scenario = {"opencode": ["opencode-json"]}
        self.tasks("[code] Задача")
        self.assertIn("▸ edit: a.py", self.vibe("run"))
        self.assertEqual(self.calls()[0]["argv"], ["run", "--format", "json"])
        self.assertAlmostEqual(self.stats()[0]["cost_usd"], 0.0125)

    def test_aider_gets_the_prompt_as_a_file(self):
        self.only("aider")
        self.scenario = {"aider": ["aider-text"]}
        self.write("HANDOFF.md", "")
        self.tasks("[code] Задача")
        self.vibe("run")
        argv = self.calls()[0]["argv"]
        self.assertRegex(argv[argv.index("--message-file") + 1], r"^\.vibe_logs/.*\.prompt\.md$")
        self.assertIn("--no-git", argv)
        self.assertEqual(self.calls()[0]["stdin"], "")
        self.assertAlmostEqual(self.stats()[0]["cost_usd"], 0.025)

    def test_aider_limit_switches_to_the_next_agent(self):
        self.fake_cli("aider")
        self.vibe("agents", "enable", "aider")
        self.vibe("agents", "disable", "codex")
        self.edit_routing(code=["aider", "claude"])
        self.scenario = {"aider": ["aider-limit"], "claude": ["done"]}
        self.tasks("[code] Задача")
        self.vibe("run")
        self.assertEqual(self.agents_called(), ["aider", "claude"])
        self.assertIn("aider", self.state())

    def test_codex_in_json_mode(self):
        config = adapters.PRESETS["codex"]["json"]
        self.edit_config(lambda c: c["agents"]["codex"].update(config))
        self.scenario = {"codex": ["codex-json"]}
        self.tasks("[code] Задача")
        output = self.vibe("run")
        self.assertIn("▸ Shell: pytest -q", output)
        self.assertIn("✗ 1 failed", output)
        row = self.stats()[0]
        self.assertEqual((row["input_tokens"], row["cache_read_tokens"], row["output_tokens"]), (100, 900, 50))
        self.assertTrue(list((self.project / ".vibe_logs").glob("*.jsonl")))

    def test_custom_cli(self):
        self.fake_cli("mycli")

        def change(config):
            config["agents"]["мой"] = {"command": ["mycli", "--go", "{prompt_file}"], "usage_patterns": {"turns": r"привет от (\d*)"}}
            config["routing"]["code"] = ["мой"]

        self.edit_config(change)
        self.tasks("[code] Задача")
        self.vibe("run")
        self.assertEqual(self.agents_called(), ["mycli"])

    def test_silent_agent_is_stopped(self):
        self.edit_config(lambda c: (c["agents"]["codex"].update(idle_timeout_min=0.03), c.update(max_attempts=1)))
        self.scenario = {"codex": ["hang"]}
        self.tasks("[code] Задача")
        self.assertIn("агент слишком долго молчал", self.vibe("run", code=1))

    def edit_routing(self, **routing):
        path = self.home / ".vibe_relay_config.json"
        config = json.loads(path.read_text("utf-8"))
        config["routing"].update(routing)
        path.write_text(json.dumps(config), "utf-8")


class AgentsCommandTest(EngineCase):
    def test_enable_disable_and_list(self):
        self.assertRegex(self.vibe("agents"), r"opencode +можно подключить +не установлен: npm install")
        self.assertIn("opencode подключён", self.vibe("agents", "enable", "opencode"))
        config = json.loads((self.home / ".vibe_relay_config.json").read_text("utf-8"))
        self.assertEqual(config["routing"]["code"], ["codex", "claude", "opencode"])
        self.vibe("agents", "enable", "opencode")
        self.assertEqual(json.loads((self.home / ".vibe_relay_config.json").read_text("utf-8"))["routing"], config["routing"])
        self.vibe("agents", "disable", "codex")
        self.assertRegex(self.vibe("agents"), r"codex +отключён")
        self.tasks("[code] Задача")
        self.assertRegex(self.vibe("status"), r"\[code\] +1 +claude → opencode")
        self.vibe("run")
        self.assertEqual(self.agents_called(), ["claude"])
        self.vibe("agents", "enable", "codex")
        self.assertRegex(self.vibe("status"), r"\[code\] +1 +codex|открыто 0")

    def test_gemini_turned_on_before_it_was_removed(self):
        """Готового Gemini больше нет, но файл настроек с ним открывается, и сам CLI продолжает работать."""
        old = {"agents": {"gemini": {"command": ["gemini", "--output-format", "stream-json", "--approval-mode", "auto_edit"],
                                     "output": "gemini-stream-json", "adapter": "gemini"}},
               "routing": {"code": ["gemini", "codex"]}}
        (self.home / ".vibe_relay_config.json").write_text(json.dumps(old), "utf-8")
        self.assertRegex(self.vibe("agents"), r"gemini +подключён")
        install_fakes(self.bin, FAKE, ["gemini"])
        self.scenario = {"gemini": ["done"]}
        self.tasks("[code] Задача")
        self.vibe("run")
        self.assertEqual(self.calls()[0]["argv"], ["--approval-mode", "auto_edit"])
        self.assertIn("gemini отключён", self.vibe("agents", "disable", "gemini"))
        self.assertNotIn("gemini", adapters.PRESETS)

    def test_new_preset_reaches_an_old_config(self):
        """Файл настроек от первой сборки 2.0: в нём нет ни Antigravity CLI, ни его очереди."""
        old = {"language": "ru", "max_attempts": 4, "agents": {"claude": {"command": ["claude", "-p"], "output": "text"}},
               "routing": {"code": ["claude", "codex"]}, "limit_patterns": ["моя фраза"]}
        (self.home / ".vibe_relay_config.json").write_text(json.dumps(old, ensure_ascii=False), "utf-8")
        self.assertRegex(self.vibe("agents"), r"antigravity +можно подключить +не установлен: .*antigravity\.google/cli/install")
        self.vibe("agents", "enable", "antigravity")
        new = json.loads((self.home / ".vibe_relay_config.json").read_text("utf-8"))
        self.assertEqual((new["max_attempts"], new["agents"]["claude"], new["limit_patterns"]), (4, old["agents"]["claude"], ["моя фраза"]))
        self.assertEqual(new["routing"]["code"], ["claude", "codex", "antigravity"])
        self.assertEqual(new["agents"]["antigravity"], adapters.PRESETS["antigravity"]["config"])

    def test_mistakes(self):
        self.assertIn("Нет готовой настройки для gpt", self.vibe("agents", "enable", "gpt", code=1))
        self.assertIn("Назови агента", self.vibe("agents", "enable", code=1))
        self.vibe("agents", "disable", "codex")
        self.assertIn("отключены все агенты", self.vibe("agents", "disable", "claude", code=1))
        self.assertRegex(self.vibe("agents"), r"claude +подключён")
        self.edit_config(lambda c: c["routing"].update(code=["opencode"]))
        self.assertIn("vibe agents enable opencode", self.vibe("status", code=1))
        self.edit_config(lambda c: c["agents"]["codex"].update(output="xml"))
        self.assertIn("неизвестный output xml", self.vibe("status", code=1))
        self.edit_config(lambda c: c["agents"]["codex"].update(usage_patterns={"turns": "("}))
        self.assertIn("usage_patterns", self.vibe("status", code=1))


class ArgumentTest(unittest.TestCase):
    def test_prompt_file_placeholder_works_for_cmd_files(self):
        argv, stdin = runner.build_argv({"command": ["aider", "--message-file", "{prompt_file}"]}, "две\nстроки", "p.md", r"C:\a.cmd")
        self.assertEqual((argv, stdin), ([r"C:\a.cmd", "--message-file", "p.md"], None))

    def test_frozen_build_restores_the_library_path(self):
        from vibe_relay import proc
        with mock.patch.dict(os.environ, {"LD_LIBRARY_PATH": "/bundle", "LD_LIBRARY_PATH_ORIG": "/usr/mine"}), \
                mock.patch.object(sys, "frozen", True, create=True):
            self.assertEqual(proc.child_env()["LD_LIBRARY_PATH"], "/usr/mine")
            self.assertNotIn("LD_LIBRARY_PATH_ORIG", proc.child_env())

    def test_python_programs_answer_in_utf8(self):
        from vibe_relay import proc
        with mock.patch.dict(os.environ):
            os.environ.pop("PYTHONIOENCODING", None)
            self.assertEqual(proc.child_env()["PYTHONIOENCODING"], "utf-8")
            os.environ["PYTHONIOENCODING"] = "cp1251"
            self.assertEqual(proc.child_env()["PYTHONIOENCODING"], "cp1251")

    def test_missing_program(self):
        self.assertIsNone(runner.agent_executable({"command": "no-such-cli-xyz --flag"}))
        self.assertTrue(subprocess.list2cmdline(["a b"]))


if __name__ == "__main__":
    unittest.main()
