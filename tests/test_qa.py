import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.support import EngineCase
from vibe_relay import engine, proc, qa, templates
from vibe_relay.project_config import Check, QaPlan, load_qa_plan, load_worktree_setup, parse_commands
from vibe_relay.store import DEFAULT_CONFIG, VibeError
from vibe_relay.tasks import parse_tasks

DEFAULTS = DEFAULT_CONFIG["qa"]


class ParseCommandsTest(unittest.TestCase):
    def check(self, text, *expected):
        self.assertEqual(parse_commands(text), list(expected))

    def test_template_format(self):
        self.check(
            "# A\n\n## Команды\n\n- **Установка:** `npm ci`\n- **Запуск:** `npm start`\n- **Тесты:** `npm test`\n"
            "- **Линтер и сборка:** `npm run lint` и `npm run build`\n\n## Правила\n- **Тесты:** `rm -rf /`\n",
            ("install", "npm ci"), ("tests", "npm test"), ("lint", "npm run lint"), ("build", "npm run build"))

    def test_untouched_templates_have_no_checks(self):
        for text in (templates.AGENTS_MD, templates.AGENTS_MD_EN):
            self.check(text)

    def test_english_and_subheadings(self):
        self.check(
            "## Build & test commands\n### Tests\n```bash\n$ pytest -q\n```\n### Type check\n`mypy src`\n"
            "### Deploy\n`make deploy`\n## Other\n### Tests\n`nope`\n",
            ("tests", "pytest -q"), ("types", "mypy src"))

    def test_fenced_block_with_comments(self):
        self.check(
            "## Commands\n```sh\nnpm install        # install deps\nnpm run dev        # dev server\n"
            "npm test           # run all tests\nnpm run lint\nnpm run build\nnpx vitest --watch\n```\n",
            ("install", "npm install"), ("tests", "npm test"), ("lint", "npm run lint"), ("build", "npm run build"))

    def test_table(self):
        self.check("## Команды\n| Что | Команда |\n| --- | --- |\n| Тесты | `go test ./...` |\n| Запуск | `go run .` |\n",
                   ("tests", "go test ./..."))

    def test_placeholders_and_double_backticks(self):
        self.check("## Commands\n- Tests: `...`\n- Lint: `<your linter>`\n- Build: ``echo `date` && make build``\n",
                   ("build", "echo `date` && make build"))

    def test_comment_line_labels_the_next_command(self):
        self.check("## Commands\n```\n# run the tests\nmake verify\n```\n", ("tests", "make verify"))

    def test_watch_mode_never_ends(self):
        self.check("## Commands\n- Tests: `npm test -- --watch`, `npx vitest watch`, `jest --watchAll`, `npm run test:watch`\n"
                   "- Tests without it: `ng test --watch=false`, `karma start --no-watch`, `pytest tests/watch`\n",
                   ("tests", "ng test --watch=false"), ("tests", "karma start --no-watch"), ("tests", "pytest tests/watch"))

    def test_a_document_is_not_a_command(self):
        self.check("## Commands\n- Tests: `npm test`, see `docs/testing.md` and `vitest.config.json`\n- Setup: `INSTALL.txt`\n",
                   ("tests", "npm test"))


class PlanTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")

    def test_nothing_configured(self):
        self.assertEqual(load_qa_plan(self.folder, DEFAULTS).checks, [])

    def test_agents_md(self):
        self.write("AGENTS.md", "## Команды\n- Установка: `npm ci`\n- Тесты: `a` и `b`\n")
        plan = load_qa_plan(self.folder, DEFAULTS)
        self.assertEqual([(c.name, c.command, c.timeout) for c in plan.checks],
                         [("tests", "a", 900.0), ("tests 2", "b", 900.0)])
        self.assertEqual(plan.source, "AGENTS.md")
        self.assertEqual(load_worktree_setup(self.folder).commands, ["npm ci"])

    def test_a_folder_is_not_a_command(self):
        (self.folder / "packages" / "api").mkdir(parents=True)
        (self.folder / "git").mkdir()  # a folder may also have the name of a real command
        self.write("AGENTS.md", "## Commands\n- Tests: `npm test` in `packages/api`\n- Lint: `git`\n- Setup: `packages/api`\n")
        self.assertEqual([check.command for check in load_qa_plan(self.folder, DEFAULTS).checks], ["npm test", "git"])
        self.assertEqual(load_worktree_setup(self.folder).commands, [])

    def test_vibe_toml_wins(self):
        self.write("AGENTS.md", "## Команды\n- Установка: `npm ci`\n- Тесты: `a`\n")
        self.write("vibe.toml", '[qa]\ntimeout_sec = 30\ncommands = ["ruff check ."]\n'
                                '[[qa.checks]]\nname = "e2e"\ncommand = "npm run e2e"\ntimeout_sec = 600\n'
                                '[worktree]\nsetup = "uv sync"\nlink = ["node_modules"]\n')
        plan = load_qa_plan(self.folder, DEFAULTS)
        self.assertEqual([(c.name, c.command, c.timeout) for c in plan.checks],
                         [("check 1", "ruff check .", 30.0), ("e2e", "npm run e2e", 600.0)])
        self.assertEqual(plan.source, "vibe.toml")
        setup = load_worktree_setup(self.folder)
        self.assertEqual((setup.commands, setup.link), (["uv sync"], ["node_modules"]))

    def test_vibe_toml_can_turn_the_gate_off(self):
        self.write("vibe.toml", "[qa]\nenabled = false\ncommands = ['x']\n")
        self.assertFalse(load_qa_plan(self.folder, DEFAULTS).enabled)

    def test_errors_name_the_field(self):
        for text, expected in (("[qa\n", "vibe.toml"), ("qa = 1\n", "[qa]"), ("[qa]\ntimeout_sec = 0\n", "timeout_sec"),
                               ("[qa]\ncommands = [1]\n", "qa.commands"), ("[qa]\nenabled = 'no'\n", "enabled"),
                               ("[[qa.checks]]\nname = 'x'\n", "qa.checks.command"), ("[qa]\nchecks = 1\n", "qa.checks")):
            self.write("vibe.toml", text)
            with self.assertRaises(VibeError, msg=text) as caught:
                load_qa_plan(self.folder, DEFAULTS)
            self.assertIn(expected, str(caught.exception))


class RunChecksTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.events = []

    def script(self, code, timeout=30.0):
        (self.folder / "c.py").write_text(code, encoding="utf-8")
        return Check("tests", '"%s" c.py' % sys.executable, timeout)

    def test_pass_and_fail_are_both_reported(self):
        good = Check("good", '"%s" -c "print(1)"' % sys.executable, 30)
        bad = self.script("import sys\nprint('строка')\nprint('ошибка', file=sys.stderr)\nsys.exit(3)")
        log = self.folder / "qa.log"
        report = qa.run_checks(QaPlan([bad, good], "vibe.toml"), self.folder, "codex", self.events.append, log)
        self.assertEqual(report.status, "failed")
        self.assertEqual([(r.name, r.exit_code) for r in report.results], [("tests", 3), ("good", 0)])
        self.assertIn("строка", report.failure_text())
        self.assertIn("ошибка", report.failure_text())
        self.assertIn("exit code 3", report.failure_text())
        self.assertNotIn("good", report.names(only_failed=True))
        self.assertIn("# exit: 3", log.read_text("utf-8"))
        statuses = [(e.data["status"], e.data.get("check")) for e in self.events]
        self.assertEqual(statuses, [("running", None), ("running", "tests"), ("failed", "tests"),
                                    ("running", "good"), ("passed", "good")])

    def test_timeout_kills_the_whole_tree(self):
        marker = self.folder / "alive.txt"
        child = "import time, pathlib; time.sleep(4); pathlib.Path(%r).write_text('x')" % str(marker)
        check = self.script("import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', %r])\n"
                            "print('начал', flush=True)\ntime.sleep(60)" % child, timeout=1.0)
        started = time.monotonic()
        result = qa.run_check(check, self.folder)
        self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.ok)
        self.assertIn("начал", result.tail)
        time.sleep(4)
        self.assertFalse(marker.exists(), "дочерний процесс проверки пережил таймаут")

    def test_long_output_keeps_the_tail(self):
        result = qa.run_check(self.script("for i in range(500): print('строка', i)\nprint('x' * 5000)"), self.folder)
        lines = result.tail.splitlines()
        self.assertLessEqual(len(lines), qa.TAIL_LINES)
        self.assertLessEqual(len(result.tail), qa.TAIL_CHARS + 1)
        self.assertIn("строка 499", result.tail)

    def test_ci_mode_and_shell_syntax(self):
        python = '"%s"' % sys.executable
        command = '%s -c "import os; print(os.environ[\'CI\'])" && %s -c "raise SystemExit(5)"' % (python, python)
        result = qa.run_check(Check("x", command, 30), self.folder)
        self.assertEqual((result.exit_code, result.tail), (5, "1"))

    def test_empty_and_disabled_plans_are_skipped(self):
        for plan in (QaPlan([]), QaPlan([Check("x", "exit 1", 5)], "vibe.toml", enabled=False)):
            self.assertEqual(qa.run_checks(plan, self.folder, "a", self.events.append).status, "skipped")

    def test_interrupt(self):
        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        with self.assertRaises(proc.Interrupted):
            qa.run_check(self.script("import time; time.sleep(30)"), self.folder,
                         interrupt=lambda: "stop" if stop.is_set() else None)

    def test_secrets_do_not_reach_the_journal(self):
        key = "sk-ant-" + "a1B2" * 8
        token = "ghp_" + "Z9y8" * 9
        text = qa.redact("key=%s token %s url https://bob:hunter2pass@host/x Authorization: Bearer %s"
                         % (key, token, "q" * 30))
        for secret in (key, token, "hunter2pass", "q" * 30):
            self.assertNotIn(secret, text)
        self.assertIn("https://", text)
        self.assertEqual(qa.redact("expected task-list-item-1 to equal 5"), "expected task-list-item-1 to equal 5")


class MemoryTest(unittest.TestCase):
    def test_remember_and_forget(self):
        with tempfile.TemporaryDirectory() as folder:
            memory = qa.QaMemory(Path(folder))
            first, second = parse_tasks("- [ ] [code] Раз\n- [ ] [code] Два\n")
            report = qa.QaReport("failed", [qa.CheckResult("tests", "pytest", 1, 5, "assert 1 == 2")])
            memory.remember(first, "codex", report)
            self.assertIn("assert 1 == 2", memory.get(first)["text"])
            self.assertIsNone(memory.get(second))
            memory.forget(first)
            self.assertIsNone(memory.get(first))
            memory.path.write_text("{сломано", "utf-8")
            self.assertIsNone(memory.get(first))


class GateTest(EngineCase):
    """Полный путь: агент ставит [x], vibe проверяет сам."""

    def setUp(self):
        super().setUp()
        command = self.write_check()
        self.write("AGENTS.md", "# Правила проекта\n\n## Команды\n- **Тесты:** `%s`\n" % command)
        self.write("HANDOFF.md", templates.HANDOFF_MD)

    def test_honest_task_passes(self):
        self.tasks("[code] Задача")
        output = self.vibe("run")
        self.assertIn("QA-гейт пройден, проверок: 1", output)
        self.assertIn("- [x] [code] Задача", self.read("TASKS.md"))
        self.assertIn("QA-гейт пройден: tests", self.read("HANDOFF.md"))

    def test_failed_check_reopens_the_task_and_the_log_reaches_the_next_agent(self):
        self.scenario = {"codex": ["done-bug"], "claude": ["done-fix"]}
        self.tasks("[code] Задача", "[code] Вторая")
        output = self.vibe("run", "--max-tasks", "1")
        self.assertEqual(self.agents_called(), ["codex", "claude"])
        self.assertIn("QA-гейт не пройден", output)
        journal = self.read("HANDOFF.md")
        self.assertIn("vibe (QA-гейт)", journal)
        self.assertIn("нашёлся bug.txt", journal)
        prompt = self.calls()[1]["stdin"]
        self.assertIn("Исправь падающие проверки", prompt)
        self.assertIn("нашёлся bug.txt", prompt)
        self.assertIn("- [x] [code] Задача", self.read("TASKS.md"))
        self.assertIn("- [ ] [code] Вторая", self.read("TASKS.md"))

    def test_task_is_open_while_checks_fail(self):
        self.scenario = {"codex": ["done-bug"], "claude": ["done-bug"]}
        self.tasks("[code] Задача")
        output = self.vibe("run", code=1)
        self.assertEqual(len(self.calls()), 4, "первая попытка и три починки")
        self.assertIn("Проверки не удалось починить", output)
        self.assertIn("- [ ] [code] Задача", self.read("TASKS.md"))

    def test_log_survives_a_new_run(self):
        self.edit_config(lambda c: c["qa"].update(max_fix_attempts=1))
        self.scenario = {"codex": ["done-bug", "done-fix"], "claude": ["done-bug"]}
        self.tasks("[code] Задача")
        self.vibe("run", code=1)
        self.vibe("run")
        self.assertIn("нашёлся bug.txt", self.calls()[-1]["stdin"])
        self.assertEqual(self.read(".vibe_logs/qa_state.json").strip(), "{}")

    def test_no_qa_flag(self):
        self.scenario = {"codex": ["done-bug"]}
        self.tasks("[code] Задача")
        output = self.vibe("run", "--no-qa")
        self.assertEqual(self.agents_called(), ["codex"])
        self.assertNotIn("QA", output)
        self.assertIn("[x]", self.read("TASKS.md"))

    def test_agent_cannot_replace_the_checks(self):
        self.edit_config(lambda c: c["qa"].update(max_fix_attempts=1))
        self.scenario = {"codex": ["done-cheat"], "claude": ["done"]}
        self.tasks("[code] Задача")
        output = self.vibe("run", code=1)
        self.assertIn("Агент изменил команды проверки", output)
        self.assertIn("- [ ] [code] Задача", self.read("TASKS.md"))

    def test_checks_written_by_the_first_task_apply_at_once(self):
        command = self.write_check()
        self.write("AGENTS.md", "# Правила\n\n## Команды\n- **Тесты:** `...`\n")
        self.write("vibe.toml", "")
        self.scenario = {"claude": ["done"]}
        self.tasks("[arch] Описать проект")
        self.assertIn("QA-гейт пропущен", self.vibe("run"))
        self.write("vibe.toml", "[qa]\ncommands = ['''%s''']\n" % command)
        self.tasks("[arch] Ещё")
        self.assertIn("проверок: 1", self.vibe("run"))

    def test_every_task_closed_in_a_failed_attempt_is_reopened(self):
        self.edit_config(lambda c: c["qa"].update(max_fix_attempts=1))
        self.scenario = {"codex": ["done-all"], "claude": ["done-all"]}
        self.write("TASKS.md", "- [x] [code] Давно готова\n- [ ] [code] А\n- [ ] [code] Б\n")
        self.vibe("run", code=1)
        self.assertEqual(self.read("TASKS.md"), "- [x] [code] Давно готова\n- [ ] [code] А\n- [ ] [code] Б\n")

    def test_stop_during_checks_leaves_the_task_open(self):
        command = self.write_check("import time; time.sleep(30)\n")
        self.write("AGENTS.md", "# Правила проекта\n\n## Команды\n- **Тесты:** `%s`\n" % command)
        self.tasks("[code] Задача")
        control = engine.Control()
        join = self.start_engine(control)
        self.wait_for(lambda: any(e.data.get("check") for e in self.qa_events("running")))
        control.stop()
        self.assertEqual(join().status, engine.STOPPED)
        self.assertIn("- [ ] [code] Задача", self.read("TASKS.md"))

    def test_status_lists_the_checks(self):
        self.tasks("[code] А")
        self.assertIn("check.py", self.vibe("status"))
        self.assertIn("QA-гейт после каждой задачи", self.vibe("run", "--dry-run"))

    def test_events_have_context(self):
        self.tasks("[code] Задача")
        outcome = self.run_engine()
        self.assertEqual((outcome.status, outcome.completed, outcome.agent), (engine.DONE, 1, "codex"))
        self.assertEqual(outcome.qa.status, "passed")
        for event in self.qa_events():
            self.assertEqual((event.agent, event.task), ("codex", "[code] Задача"))
            self.assertTrue(event.run_id)
            self.assertTrue(event.task_id)

    def test_encoding_of_tasks_file_is_kept(self):
        self.edit_config(lambda c: c["qa"].update(max_fix_attempts=1))
        self.scenario = {"codex": ["done-bug"], "claude": ["done-bug"]}
        path = self.project / "TASKS.md"
        path.write_bytes(b"\xef\xbb\xbf" + "- [x] [code] А\r\n- [ ] [code] Б\r\n".encode())
        with mock.patch.object(qa, "TAIL_LINES", 5):
            self.vibe("run", code=1)
        data = path.read_bytes()
        self.assertTrue(data.startswith(b"\xef\xbb\xbf- [x]"))
        self.assertIn("- [ ] [code] Б".encode(), data)


if __name__ == "__main__":
    unittest.main()
