import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from tests.helpers import ProjectCase
from vibe_relay import cli, gitops, runner, store


class InitTest(ProjectCase):
    def test_creates_everything(self):
        self.vibe("init")
        for name in ("AGENTS.md", "CLAUDE.md", "TASKS.md", "HANDOFF.md"):
            self.assertTrue((self.project / name).exists(), name)
        self.assertIn("AGENTS.md", self.read("CLAUDE.md"))
        self.assertIn(".vibe_logs/", self.read(".gitignore"))
        self.assertTrue((self.home / ".vibe_relay_config.json").exists())

    def test_keeps_existing_files(self):
        self.write("AGENTS.md", "мои правила")
        self.write(".gitignore", "node_modules")
        self.vibe("init")
        self.vibe("init")
        self.assertEqual(self.read("AGENTS.md"), "мои правила")
        self.assertEqual(self.read(".gitignore"), "node_modules\n.vibe_logs/\n")

    def test_force_overwrites_and_keeps_a_copy(self):
        self.write("TASKS.md", "- [ ] важная задача")
        self.write("CLAUDE.md", "старые правила")
        self.vibe("init", "--force")
        self.assertNotIn("важная", self.read("TASKS.md"))
        saved = {p.name: p.read_text("utf-8") for p in (self.project / ".vibe_logs").glob("backup-*/*")}
        self.assertEqual(saved, {"TASKS.md": "- [ ] важная задача", "CLAUDE.md": "старые правила"})

    def test_force_when_agents_is_a_link_to_claude(self):
        self.write("CLAUDE.md", "старые правила")
        try:
            os.symlink("CLAUDE.md", self.project / "AGENTS.md")
        except (OSError, NotImplementedError):
            pass
        if not (self.project / "AGENTS.md").is_symlink():
            self.skipTest("нет прав на симлинк")
        self.vibe("init", "--force")
        self.assertFalse((self.project / "AGENTS.md").is_symlink())
        self.assertIn("Протокол эстафеты", self.read("AGENTS.md"))
        self.assertIn("AGENTS.md", self.read("CLAUDE.md"))

    def test_claude_md_without_symlink_rights(self):
        old = os.getcwd()
        os.chdir(self.project)
        try:
            with mock.patch.dict(os.environ, {"VIBE_RELAY_HOME": str(self.home)}), \
                    mock.patch("os.symlink", side_effect=OSError(1314, "нет привилегии")), \
                    redirect_stdout(StringIO()):
                self.assertEqual(cli.main(["init"]), 0)
        finally:
            os.chdir(old)
        self.assertFalse((self.project / "CLAUDE.md").is_symlink())
        self.assertIn("Read and strictly follow AGENTS.md", self.read("CLAUDE.md"))

    def test_crlf_gitignore(self):
        (self.project / ".gitignore").write_bytes(b"dist\r\nbuild\r\n")
        self.vibe("init")
        self.assertEqual((self.project / ".gitignore").read_bytes(), b"dist\r\nbuild\r\n.vibe_logs/\r\n")


class RunTest(ProjectCase):
    def test_routing_and_completion(self):
        self.vibe("init")
        self.tasks("[arch] План", "[code] Код", "[test] Тесты", "Без тега")
        output = self.vibe("run")
        self.assertEqual(self.agents_called(), ["claude", "codex", "codex", "claude"])
        self.assertEqual(self.read("TASKS.md").count("[x]"), 4)
        self.assertIn("привет от codex", output)
        self.assertIn("Открытых задач в TASKS.md не осталось", output)
        logs = list((self.project / ".vibe_logs").glob("*_codex_*.log"))
        self.assertTrue(logs)
        self.assertIn("привет от codex", logs[0].read_text("utf-8"))

    def test_prompt_arrives_through_stdin_intact(self):
        self.tasks('[code] Кавычки "раз" & <два> | %PATH% ^ «три»')
        self.vibe("run")
        call = self.calls()[0]
        self.assertIn('Кавычки "раз" & <два> | %PATH% ^ «три»', call["stdin"])
        self.assertIn("ЕДИНСТВЕННАЯ ЗАДАЧА", call["stdin"])
        self.assertEqual(call["argv"], ["exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"])

    def test_prompt_as_argument(self):
        self.edit_config(lambda c: c["agents"]["codex"].update(command=["codex", "run", "{prompt}"]))
        self.scenario = {"codex": ["noop"]}
        self.tasks("[code] Аргумент")
        self.vibe("run")
        argv = [call for call in self.calls() if call["agent"] == "codex"][0]["argv"]
        self.assertEqual(argv[0], "run")
        if os.name == "nt":
            self.assertRegex(argv[1], r"^Read the file \.vibe_logs/\S+\.prompt\.md and follow")
        else:
            self.assertIn("ЕДИНСТВЕННАЯ ЗАДАЧА", argv[1])

    def test_limit_hands_same_task_to_the_other_agent(self):
        self.vibe("init")
        self.scenario = {"codex": ["limit"], "claude": ["done"]}
        self.tasks("[code] Первая", "[code] Вторая")
        output = self.vibe("run")
        self.assertEqual(self.agents_called(), ["codex", "claude", "claude"])
        self.assertIn("codex упёрся в лимит", output)
        self.assertIn("остановился на лимите посреди этой задачи", self.calls()[1]["stdin"])
        self.assertNotIn("остановился на лимите посреди", self.calls()[2]["stdin"])
        left = self.state()["codex"]["until"] - time.time()
        self.assertTrue(2.2 * 3600 < left < 2.3 * 3600, left)
        self.assertIn("работа прервана лимитом", self.read("HANDOFF.md"))

    def test_both_on_cooldown(self):
        self.scenario = {"codex": ["limit"], "claude": ["limit-no-time"]}
        self.tasks("[code] Задача")
        output = self.vibe("run", "--cooldown-min", "30", code=3)
        self.assertEqual(self.agents_called(), ["codex", "claude"])
        self.assertIn("\a", output)
        self.assertIn("эстафета на паузе", output)
        self.assertIn("Промпт для Antigravity", output)
        self.assertRegex(output, r"claude +разблокируется в .*через (29|30) мин")
        self.assertRegex(output, r"codex +разблокируется в .*через 2 ч 1\d мин")
        self.assertIn("- [ ] [code] Задача", self.read("TASKS.md"))
        self.assertIn("Задача", self.read(".vibe_logs/antigravity_prompt.md"))
        self.vibe("run", code=3)
        self.assertEqual(len(self.calls()), 2, "на кулдауне агентов не запускаем")

    def test_cooldowns_are_shared_between_projects(self):
        self.scenario = {"codex": ["limit"]}
        self.tasks("[code] Задача")
        self.vibe("run")
        other = self.temp / "другой"
        other.mkdir()
        self.write("TASKS.md", "- [ ] [code] Там\n", cwd=other)
        self.assertIn("codex на кулдауне", self.vibe("run", cwd=other))
        self.assertEqual(self.agents_called(), ["codex", "claude", "claude"])

    def test_limit_with_exit_code_zero(self):
        self.scenario = {"codex": ["limit-exit0"]}
        self.tasks("[code] Задача")
        self.vibe("run")
        self.assertEqual(self.agents_called(), ["codex", "claude"])
        self.assertIn("codex", self.state())

    def test_claude_events(self):
        self.scenario = {"claude": ["done-stream", "limit-stream"]}
        self.tasks("[arch] Раз", "[arch] Два")
        output = self.vibe("run")
        self.assertEqual(self.agents_called(), ["claude", "claude", "codex"])
        self.assertIn("▸ Bash: pytest -q", output)
        self.assertNotIn("rate_limit_event", output)
        left = self.state()["claude"]["until"] - time.time()
        self.assertTrue(5300 < left < 5500, left)

    def test_work_on_rate_limits_is_not_a_limit(self):
        self.scenario = {"codex": ["done-talks", "talks-about-limits"], "claude": ["done"]}
        self.tasks("[code] Сделать rate limit", "[code] Ещё")
        self.vibe("run")
        self.assertEqual(self.agents_called(), ["codex", "codex", "claude"])
        self.assertEqual(self.state(), {})

    def test_unfinished_task_does_not_loop_forever(self):
        self.vibe("init")
        self.scenario = {"codex": ["noop"], "claude": ["fail"]}
        self.tasks("[code] Невозможная", "[code] Дальше")
        output = self.vibe("run", code=1)
        self.assertEqual(self.agents_called(), ["codex", "claude"])
        self.assertIn("Попыток подряд: 2", output)
        self.assertIn("задача НЕ закончена", self.read("HANDOFF.md"))
        self.assertEqual(self.state(), {})

    def test_manual_tasks_are_left_for_antigravity(self):
        self.tasks("[ui] Экран", "[code] Код", "[review] Ревью")
        output = self.vibe("run")
        self.assertEqual(self.agents_called(), ["codex"])
        self.assertIn("Осталось для Antigravity: 2", output)
        self.assertIn("Ты агент Antigravity", output)
        self.assertIn("- [ ] [ui] Экран", self.read(".vibe_logs/antigravity_prompt.md"))

    def test_max_tasks(self):
        self.tasks("[code] А", "[code] Б")
        self.vibe("run", "--max-tasks", "1")
        self.assertEqual(len(self.calls()), 1)

    def test_agent_updates_handoff_itself(self):
        self.vibe("init")
        self.scenario = {"codex": ["done-handoff"]}
        self.tasks("[code] Код")
        self.assertNotIn("vibe добавил запись", self.vibe("run"))
        self.assertIn("2099-01-01 10:00 · codex", self.vibe("status"))

    def test_missing_agent_falls_back(self):
        self.edit_config(lambda c: c["agents"]["codex"].update(command="no-such-cli-xyz exec -"))
        self.tasks("[code] Код")
        self.assertIn("no-such-cli-xyz не найден в PATH", self.vibe("run"))
        self.assertEqual(self.agents_called(), ["claude"])

    def test_no_agents_at_all(self):
        def change(config):
            for agent in config["agents"].values():
                agent["command"] = ["no-such-cli-xyz"]

        self.edit_config(change)
        self.tasks("[code] Код")
        self.assertIn("Не найден ни один CLI-агент", self.vibe("run", code=1))

    def test_errors_are_readable(self):
        self.assertIn("vibe init", self.vibe("run", code=1))
        self.write("TASKS.md", "пусто")
        self.assertIn("нет ни одной задачи", self.vibe("run"))
        (self.home / ".vibe_relay_config.json").write_text('{"cooldown_min": 5,,}', "utf-8")
        self.assertIn("повреждён: строка 1", self.vibe("status", code=1))

    def test_partial_user_config_is_merged(self):
        (self.home / ".vibe_relay_config.json").write_text('{"cooldown_min": 5}', "utf-8")
        self.scenario = {"codex": ["limit-no-time"]}
        self.tasks("[code] Код")
        self.vibe("run")
        self.assertLess(self.state()["codex"]["until"] - time.time(), 301)

    def test_output_is_live(self):
        self.scenario = {"codex": ["slow"]}
        self.tasks("[code] Код")
        process = subprocess.Popen(
            [sys.executable, "-m", "vibe_relay", "run"], cwd=str(self.project), env=self.env(),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        times = []
        for raw in iter(process.stdout.readline, b""):
            if raw.decode("utf-8").strip() == "тик":
                times.append(time.monotonic())
        process.stdout.close()
        self.assertEqual(process.wait(), 0)
        self.assertEqual(len(times), 4)
        self.assertGreater(times[-1] - times[0], 1.0)

    def test_background_process_does_not_block(self):
        self.scenario = {"codex": ["background"]}
        self.tasks("[code] Код")
        started = time.monotonic()
        with open(self.temp / "out.txt", "wb") as sink:
            code = subprocess.call(
                [sys.executable, "-m", "vibe_relay", "run"], cwd=str(self.project), env=self.env(),
                stdin=subprocess.DEVNULL, stdout=sink, stderr=sink)
        self.assertEqual(code, 0)
        self.assertLess(time.monotonic() - started, 20)

    @unittest.skipIf(os.name == "nt", "Ctrl+C на Windows посылается иначе")
    def test_ctrl_c(self):
        import signal

        self.scenario = {"codex": ["hang"]}
        self.tasks("[code] Код")
        process = subprocess.Popen(
            [sys.executable, "-m", "vibe_relay", "run"], cwd=str(self.project), env=self.env(),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        for raw in iter(process.stdout.readline, b""):
            if "жду" in raw.decode("utf-8"):
                break
        os.killpg(process.pid, signal.SIGINT)
        output = process.communicate(timeout=20)[0].decode("utf-8")
        self.assertEqual(process.returncode, 130)
        self.assertIn("Остановлено", output)


class DryRunTest(ProjectCase):
    def snapshot(self):
        return {str(p.relative_to(self.temp)): p.read_bytes() if p.is_file() else None
                for p in self.temp.rglob("*") if ".git" not in p.parts}

    def test_plan_changes_nothing(self):
        self.vibe("init")
        self.git("init", "-q")
        self.tasks("[arch] План", "[code] Код", "[ui] Экран")
        before = self.snapshot()
        output = self.vibe("run", "--dry-run")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])
        self.assertIn("→ claude: claude -p", output)
        self.assertIn("→ codex: codex exec", output)
        self.assertIn("будет safety-коммит", output)
        self.assertIn("Осталось для Antigravity: 1", output)

    def test_simulated_limit_switches_agent(self):
        self.tasks("[arch] План", "[code] Код")
        output = self.vibe("run", "--dry-run", "--simulate-limit", "claude")
        self.assertIn("имитация лимита claude", output)
        self.assertIn("→ codex (claude на кулдауне)", output)
        self.assertEqual(self.state(), {})
        self.assertEqual(self.calls(), [])

    def test_simulated_limit_of_everyone(self):
        self.tasks("[code] Код")
        output = self.vibe("run", "--dry-run", "--simulate-limit", "all", code=3)
        self.assertIn("эстафета на паузе", output)
        self.assertIn("Промпт для Antigravity", output)
        self.assertEqual(self.state(), {})
        self.assertFalse((self.project / ".vibe_logs").exists())

    def test_simulation_needs_dry_run(self):
        self.tasks("[code] Код")
        self.assertIn("--dry-run", self.vibe("run", "--simulate-limit", "all", code=1))
        self.assertEqual(self.calls(), [])


class StatusTest(ProjectCase):
    def test_status_and_reset(self):
        self.vibe("init")
        self.write("TASKS.md", "- [ ] [arch] А\n- [ ] [code] Б\n- [ ] [code] В\n- [x] [test] Г\n- [ ] [ui] Д\n")
        with mock.patch.dict(os.environ, {"VIBE_RELAY_HOME": str(self.home)}):
            cooldowns = store.CooldownStore()
            cooldowns.set("claude", time.time() + 3000, "лимит")
            cooldowns.set("codex", time.time() + 90000, "лимит")
        output = self.vibe("status")
        self.assertRegex(output, r"claude +кулдаун до .*осталось 50 мин")
        self.assertRegex(output, r"codex +кулдаун до .*осталось 1 дн 1 ч")
        self.assertIn("открыто 4, закрыто 1", output)
        self.assertRegex(output, r"\[code\] +2")
        self.assertRegex(output, r"\[ui\] +1 +Antigravity")
        self.assertIn("старт эстафеты", output)
        self.assertIn("Кулдаун снят: claude", self.vibe("reset-cooldown", "claude"))
        self.assertEqual(list(self.state()), ["codex"])
        self.assertIn("codex", self.vibe("reset-cooldown"))
        self.assertIn("Активных кулдаунов нет", self.vibe("reset-cooldown", "all"))
        self.assertIn("Неизвестный агент", self.vibe("reset-cooldown", "gpt", code=1))

    def test_empty_folder_and_broken_state(self):
        (self.home / ".vibe_relay_state.json").write_text("{сломано", "utf-8")
        output = self.vibe("status")
        self.assertIn("claude   готов", output)
        self.assertIn("TASKS.md не найден", output)

    def test_parallel_writes_do_not_lose_cooldowns(self):
        code = ("import sys, time; from vibe_relay.store import CooldownStore; "
                "[CooldownStore().set(sys.argv[1], time.time() + 500 + i, 'x') for i in range(15)]")
        workers = [subprocess.Popen([sys.executable, "-c", code, name], env=self.env())
                   for name in ("a", "b", "c")]
        self.assertEqual([w.wait() for w in workers], [0, 0, 0])
        self.assertEqual(sorted(self.state()), ["a", "b", "c"])

    def test_windows_output_through_legacy_codepage(self):
        self.vibe("init")
        self.assertIn("Агенты", self.vibe("status", PYTHONIOENCODING="cp1251", PYTHONUTF8="0"))


class GitTest(ProjectCase):
    def setUp(self):
        super().setUp()
        self.git("init", "-q", "-b", "main")
        self.write("файл.txt", "1")
        self.git("add", "-A")
        self.git("commit", "-qm", "start")

    def test_snapshot_before_task(self):
        self.vibe("init")
        self.write("файл.txt", "2")
        self.write("новый файл.txt", "x")
        self.write(".env", "KEY=секрет")
        self.write(".env.example", "KEY=")
        self.tasks("[code] А", "[code] Б")
        output = self.vibe("run")
        log = self.git("log", "--format=%s")
        self.assertEqual(log.splitlines(), [gitops.SNAPSHOT_MESSAGE] * 2 + ["start"])
        first = self.git("show", "--name-only", "--format=", "HEAD~1").splitlines()
        self.assertIn("новый файл.txt", first)
        self.assertIn("файл.txt", first)
        self.assertIn(".env.example", first)
        self.assertNotIn(".env", first)
        self.assertFalse([name for name in first if name.startswith(".vibe_logs")])
        self.assertIn("похожие на секреты: .env", output)
        self.assertIn("work_1.txt", self.read("HANDOFF.md"))

    def test_deleted_file_is_in_snapshot(self):
        (self.project / "файл.txt").unlink()
        self.tasks("[code] А")
        self.vibe("run")
        self.assertIn("D\tфайл.txt", self.git("show", "--name-status", "--format=", "HEAD"))

    def test_clean_tree_makes_no_commit(self):
        self.tasks("[ui] А", "[code] Б")
        self.git("add", "-A")
        self.git("commit", "-qm", "tasks")
        self.vibe("run")
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "tasks")

    def test_failing_hook_does_not_block_snapshot(self):
        hook = self.project / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.tasks("[code] А")
        self.vibe("run")
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), gitops.SNAPSHOT_MESSAGE)

    def test_merge_conflict_stops_run(self):
        self.git("checkout", "-qb", "other")
        self.write("файл.txt", "другое")
        self.git("commit", "-qam", "other")
        self.git("checkout", "-q", "main")
        self.write("файл.txt", "наше")
        self.git("commit", "-qam", "main")
        self.git("merge", "other")
        self.tasks("[code] А")
        self.assertIn("неразрешённые конфликты", self.vibe("run", code=1))
        self.assertEqual(self.calls(), [])

    def test_repository_without_commits(self):
        fresh = self.temp / "fresh"
        fresh.mkdir()
        self.git("init", "-q", cwd=fresh)
        self.write("TASKS.md", "- [ ] [code] А\n", cwd=fresh)
        self.vibe("run", cwd=fresh)
        self.assertEqual(self.git("log", "--format=%s", cwd=fresh).strip(), gitops.SNAPSHOT_MESSAGE)
        self.assertIn("ещё нет коммитов", self.worktree_error())

    def worktree_error(self):
        empty = self.temp / "empty"
        empty.mkdir()
        self.git("init", "-q", cwd=empty)
        return self.vibe("worktree", "x", cwd=empty, code=1)

    def test_subfolder_of_a_repository(self):
        sub = self.project / "bot"
        sub.mkdir()
        self.write("TASKS.md", "- [ ] [code] А\n", cwd=sub)
        self.write("чужое.txt", "не трогать")
        self.vibe("run", cwd=sub)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD").split(), ["bot/TASKS.md"])

    def test_worktree(self):
        self.vibe("init")
        output = self.vibe("worktree", "feature/login")
        target = self.temp / "мой проект-feature-login"
        self.assertIn(target.name, output)
        self.assertIn("ещё не закоммичены", output)
        self.assertTrue((target / "файл.txt").exists())
        self.assertEqual(self.git("branch", "--show-current", cwd=target).strip(), "feature/login")
        self.assertIn("уже существует", self.vibe("worktree", "feature/login", code=1))
        self.assertIn("Недопустимое имя", self.vibe("worktree", "bad..name", code=1))
        self.git("branch", "ready")
        self.assertIn("Существующая ветка ready", self.vibe("worktree", "ready"))

    def test_worktree_outside_git(self):
        plain = self.temp / "plain"
        plain.mkdir()
        self.assertIn("не git-репозиторий", self.vibe("worktree", "x", cwd=plain, code=1))


class WindowsLaunchTest(unittest.TestCase):
    """Логика выбора файла и аргументов для Windows, проверяемая на любой ОС."""

    def test_cmd_gets_a_file_reference_instead_of_the_prompt(self):
        config = {"command": ["codex", "exec", "{prompt}"]}
        argv, stdin = runner.build_argv(config, "две\nстроки %PATH%", ".vibe_logs/p.md", r"C:\npm\codex.cmd")
        self.assertIsNone(stdin)
        self.assertEqual(argv, [r"C:\npm\codex.cmd", "exec",
                                "Read the file .vibe_logs/p.md and follow its instructions exactly."])
        argv, stdin = runner.build_argv(config, "две\nстроки", ".vibe_logs/p.md", r"C:\bin\codex.exe")
        self.assertEqual(argv[2], "две\nстроки")

    def test_shell_script_without_extension_is_skipped(self):
        files = {"codex": r"C:\npm\codex", "codex.cmd": r"C:\npm\codex.CMD"}
        with mock.patch("vibe_relay.runner.shutil.which", side_effect=files.get), \
                mock.patch("vibe_relay.runner.os.name", "nt"):
            self.assertEqual(runner.find_executable("codex"), r"C:\npm\codex.CMD")

    def test_string_command_keeps_backslashes(self):
        with mock.patch("vibe_relay.store.os.name", "nt"):
            self.assertEqual(store.split_command(r'"C:\Program Files\codex.exe" exec -'),
                             [r"C:\Program Files\codex.exe", "exec", "-"])


class ConfigTest(ProjectCase):
    def test_bad_routing_is_reported(self):
        self.edit_config(lambda c: c["routing"].update(code=["gemini"]))
        self.assertIn("неизвестного агента gemini", self.vibe("status", code=1))

    def test_bad_pattern_is_reported(self):
        self.edit_config(lambda c: c.update(limit_patterns=["limit ("]))
        self.assertIn("limit_patterns, выражение 'limit ('", self.vibe("status", code=1))

    def test_default_config_is_valid_json_on_disk(self):
        self.vibe("status")
        data = json.loads((self.home / ".vibe_relay_config.json").read_text("utf-8"))
        self.assertEqual(set(data["agents"]), {"claude", "codex"})


if __name__ == "__main__":
    unittest.main()
