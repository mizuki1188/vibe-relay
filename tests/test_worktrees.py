import json
import os
import subprocess
import sys
import time
import unittest
import unittest.mock

from tests.helpers import FAKE_WORKER
from tests.support import EngineCase
from vibe_relay import engine, gitops, proc, templates, worktree_manager
from vibe_relay.store import CooldownStore, VibeError, load_config
from vibe_relay.tasks import load_tasks


class WorktreeCase(EngineCase):
    fake = FAKE_WORKER

    def setUp(self):
        super().setUp()
        self.git("init", "-q", "-b", "main")
        self.write("AGENTS.md", "# Правила проекта\n\n## Команды\n- **Тесты:** `%s`\n" % self.write_check())
        self.write("HANDOFF.md", templates.HANDOFF_MD)
        self.write("app.txt", "раз\nдва\nтри\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "start")
        self.trees = self.temp / "мой проект.worktrees"

    def workers(self):
        """Вызовы агентов в порядке запуска."""
        folder = self.temp / "calls"
        return [json.loads(path.read_text("utf-8")) for path in sorted(folder.glob("*.json"))] if folder.exists() else []

    def manager(self, control=None, **kwargs):
        return worktree_manager.WorktreeManager(load_config(), self.project, self.events.append, control, **kwargs)

    def parallel(self, workers=3, auto_merge=False, control=None, **options):
        with self.in_env():
            manager = self.manager(control)
            return worktree_manager.run_parallel(manager, workers, engine.RunOptions(**options), auto_merge)

    def items(self):
        with self.in_env():
            return self.manager().items()

    def ids(self):
        return {task.title.split(" <<")[0]: task.id for task in load_tasks(self.project / "TASKS.md")}

    def log(self):
        return self.git("log", "--format=%s", "main").splitlines()


class ParallelTest(WorktreeCase):
    def test_independent_tasks_run_at_the_same_time(self):
        # Каждый агент ждёт остальных: по очереди эти задачи не закрыть.
        self.tasks("[code] Раз <<meet 3>> <<write a.txt: a>>", "[arch] Два <<meet 3>> <<write b.txt: b>>",
                   "[test] Три <<meet 3>> <<write c.txt: c>>", "[ui] Экран")
        outcome = self.parallel(3)
        self.assertEqual((outcome.status, len(outcome.finished), len(outcome.manual)), (engine.DONE, 3, 1))
        self.assertEqual({item.status for item in self.items()}, {"ready"})
        self.assertEqual({item.branch for item in self.items()}, {"vibe/task-" + self.ids()[n] for n in ("Раз", "Два", "Три")})
        self.assertEqual(len({call["cwd"] for call in self.workers()}), 3)
        self.assertFalse((self.project / "a.txt").exists(), "основная папка не тронута")
        self.assertEqual(self.read("TASKS.md").count("[x]"), 0)
        with self.in_env():
            diff = self.manager().diff(self.ids()["Раз"])
        self.assertEqual([(f["path"], f["additions"], f["deletions"]) for f in diff["files"]], [("a.txt", 1, 0)])
        self.assertIn("+a", diff["diff"])
        self.assertNotIn("HANDOFF", diff["diff"])
        for item in self.items():
            self.assertEqual(item.qa["status"], "passed")

    def test_worker_limit(self):
        self.tasks(*("[code] З%d <<sleep 0.4>>" % i for i in range(4)))
        running, peak = set(), 0
        self.parallel(2)
        for event in self.events:
            if getattr(event, "code", "") == "tree.start":
                running.add(event.branch)
                peak = max(peak, len(running))
            elif getattr(event, "code", "") == "tree.ready":
                running.discard(event.branch)
        self.assertEqual(peak, 2)

    def test_max_tasks(self):
        self.tasks("[code] А", "[code] Б", "[code] В")
        self.assertEqual(len(self.parallel(3, max_tasks=2).finished), 2)

    def test_dependent_tasks_wait_for_the_merge(self):
        self.tasks("[code] База {#base} <<write base.txt: 1>>", "[code] Следом {after: base} <<append base.txt: 2>>")
        outcome = self.parallel(3)
        self.assertEqual((len(outcome.finished), [task.title for task in outcome.waiting][0][:6]), (1, "Следом"))
        self.git("worktree", "list")
        outcome = self.parallel(3, auto_merge=True)
        self.assertEqual(len(outcome.merged), 0, "готовая ветка ждёт решения человека")
        with self.in_env():
            self.manager().merge("base")
        self.assertEqual(len(self.parallel(3, auto_merge=True).merged), 1)
        self.assertEqual(self.read("base.txt"), "1\n2\n")

    def test_auto_merge_runs_the_whole_chain(self):
        self.tasks("[code] А {#a} <<write a.txt: a>> <<task [code] Новая находка>>", "[code] Б {after: a} <<append a.txt: b>>",
                   "[code] В <<write c.txt: c>>")
        outcome = self.parallel(2, auto_merge=True)
        self.assertEqual(len(outcome.merged), 4, "найденная агентом задача тоже выполнена")
        self.assertEqual(self.read("a.txt"), "a\nb\n")
        self.assertEqual(self.read("TASKS.md").count("[x]"), 4)
        self.assertFalse(self.trees.exists(), "рабочие копии убраны")
        self.assertEqual(self.git("branch", "--list", "vibe/*").strip(), "")
        self.assertEqual(self.git("status", "--porcelain").strip(), "")
        journal = self.read("HANDOFF.md")
        self.assertEqual(journal.count("QA-гейт пройден"), 4)

    def test_failed_task_keeps_its_work_and_resumes(self):
        self.tasks("[code] Трудная <<write a.txt: a>> <<fail>>", "[code] Лёгкая")
        outcome = self.parallel(2)
        self.assertEqual((len(outcome.failed), len(outcome.finished)), (1, 1))
        item = next(item for item in self.items() if item.status == "failed")
        self.assertIn("не отметил", item.error)
        self.write("TASKS.md", self.read("TASKS.md").replace(" <<fail>>", ""))
        path = self.trees / ("task-" + item.id) / "TASKS.md"
        self.assertTrue(path.exists())
        # Текст задачи изменился, значит это другая задача: старая ветка остаётся до решения человека.
        self.assertEqual(len(self.parallel(2).finished), 1)

    def test_limit_switches_inside_a_worktree(self):
        self.tasks("[code] Раз <<limit codex>> <<write a.txt: a>>")
        self.parallel(2)
        self.assertEqual([call["agent"] for call in self.workers()], ["codex", "claude"])
        self.assertIn("codex", self.state())

    def test_everyone_on_cooldown(self):
        self.tasks("[code] Раз", "[code] Два")
        with self.in_env():
            for name in ("claude", "codex"):
                CooldownStore().set(name, time.time() + 600, "лимит")
        outcome = self.parallel(2)
        self.assertEqual((outcome.status, sorted(outcome.waits)), (engine.BLOCKED, ["claude", "codex"]))
        self.assertEqual({item.status for item in self.items()}, {"blocked"})
        output = self.vibe("run", "--parallel", "2", code=3)
        self.assertIn("эстафета на паузе", output)
        with self.in_env():
            CooldownStore().reset()
        self.assertEqual(len(self.parallel(2).finished), 2, "заблокированные ветки продолжаются")

    def test_stop(self):
        self.tasks("[code] Раз <<sleep 60>>", "[code] Два <<sleep 60>>")
        control = engine.Control()
        import threading
        threading.Timer(1.5, control.stop).start()
        started = time.monotonic()
        self.assertEqual(self.parallel(2, control=control).status, engine.STOPPED)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual({item.status for item in self.items()}, {"stopped"})

    def test_needs_a_repository(self):
        plain = self.temp / "plain"
        plain.mkdir()
        self.write("TASKS.md", "- [ ] [code] А\n", cwd=plain)
        self.assertIn("не git-репозиторий", self.vibe("run", "--parallel", "2", cwd=plain, code=1))
        self.tasks("[code] А")
        self.assertIn("вместе с --parallel", self.vibe("run", "--auto-merge", code=1))
        self.git("checkout", "-q", "--detach")
        self.assertIn("HEAD не на ветке", self.vibe("run", "--parallel", "2", code=1))

    def test_setup_command_and_links(self):
        (self.project / "node_modules").mkdir()
        self.write("node_modules/lib.txt", "важное")
        self.write(".env.local", "KEY=1")
        self.write(".gitignore", "node_modules/\n.env.local\n")
        python = '"%s"' % sys.executable
        self.write("vibe.toml", "[worktree]\nsetup = '''%s -c \"open('ready.txt','w').write('1')\"'''\n"
                                "link = ['node_modules', '../нельзя']\ncopy = ['.env.local', '../home']\n"
                                "[qa]\ncommands = ['''%s -c \"open('node_modules/lib.txt'); open('ready.txt'); open('.env.local')\"''']\n"
                   % (python, python))
        self.tasks("[code] Раз <<write a.txt: a>>")
        self.assertEqual(len(self.parallel(1).finished), 1)
        with self.in_env():
            manager = self.manager()
            item = manager.items()[0]
            self.assertNotIn("node_modules", [f["path"] for f in manager.diff(item.id)["files"]])
            manager.merge(item.id)
        self.assertEqual(self.read("node_modules/lib.txt"), "важное", "удаление копии не тронуло оригинал")

    def test_broken_setup_is_reported(self):
        self.write("vibe.toml", "[worktree]\nsetup = 'exit 7'\n")
        self.tasks("[code] Раз")
        outcome = self.parallel(1)
        self.assertIn("exit 7", outcome.failed[0].error)
        self.assertEqual(self.workers(), [])

    def test_failed_setup_is_done_again(self):
        python, network = '"%s"' % sys.executable, self.temp / "network"
        self.write("vibe.toml", "[worktree]\nsetup = '''%s -c \"import os, sys; os.path.exists(r'%s') or sys.exit('no network'); "
                                "open('ready.txt', 'w').close()\"'''\n[qa]\ncommands = ['''%s -c \"open('ready.txt')\"''']\n"
                   % (python, network, python))
        self.tasks("[code] Раз <<write a.txt: a>>")
        self.assertIn("no network", self.parallel(1).failed[0].error)
        network.write_text("")
        self.assertEqual(len(self.parallel(1).finished), 1)
        self.assertEqual(len(self.workers()), 1, "агента без зависимостей не запускали")

    def test_project_in_a_subfolder(self):
        sub = self.project / "bot"
        sub.mkdir()
        self.write("TASKS.md", "- [ ] [code] Раз <<write a.txt: a>>\n", cwd=sub)
        self.git("add", "-A")
        self.git("commit", "-qm", "sub")
        self.vibe("run", "--parallel", "2", "--auto-merge", cwd=sub)
        self.assertEqual((sub / "a.txt").read_text("utf-8"), "a\n")
        self.assertIn("[x]", (sub / "TASKS.md").read_text("utf-8"))

    def test_command_output_is_labelled(self):
        self.tasks("[code] Раз <<write a.txt: a>>")
        output = self.vibe("run", "--parallel", "2")
        name = self.ids()["Раз"]
        self.assertIn("[task-%s] Работает codex" % name, output)
        self.assertIn("готово к слиянию 1", output)
        self.assertRegex(self.vibe("worktrees"), r"%s +ready +1 ф\. \+1 -0" % name)
        self.assertIn("+a", self.vibe("diff", name))
        self.assertIn("Слито в main", self.vibe("merge", name))
        self.assertIn("a", self.read("a.txt"))
        self.assertIn("нельзя", self.vibe("merge", name, code=1))
        self.assertIn("обратным коммитом", self.vibe("rollback", name))
        self.vibe("discard", name)
        self.assertIn("Рабочих копий нет", self.vibe("worktrees"))
        self.assertIn("Рабочей копии нет-такой нет", self.vibe("diff", "нет-такой", code=1))

    @unittest.skipIf(os.name == "nt", "сигналы POSIX")
    def test_ctrl_c_stops_every_agent(self):
        import signal
        self.tasks("[code] Раз <<sleep 60>>", "[code] Два <<sleep 60>>")
        process = subprocess.Popen([sys.executable, "-m", "vibe_relay", "run", "--parallel", "2"], cwd=str(self.project),
                                   env=self.env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        started = 0
        for raw in iter(process.stdout.readline, b""):
            started += "Работает codex" in raw.decode("utf-8")
            if started == 2:
                break
        process.send_signal(signal.SIGINT)
        output = process.communicate(timeout=25)[0].decode("utf-8")
        self.assertEqual(process.returncode, 130, output)
        found = subprocess.run(["ps", "-eo", "args"], stdout=subprocess.PIPE).stdout.decode("utf-8", "replace")
        self.assertNotIn(str(self.temp), found)


class MergeTest(WorktreeCase):
    def ready(self, *lines, **env):
        """Выполняет задачи параллельно и возвращает id по названию."""
        self.tasks(*lines)
        self.parallel(len(lines))
        return self.ids()

    def test_clean_squash(self):
        name = self.ready("[code] Раз <<write a.txt: a>> <<write app.txt: раз\\nдва\\nчетыре>>")["Раз"]
        with self.in_env():
            result = self.manager().merge(name)
        self.assertEqual(result.status, "merged")
        self.assertEqual(self.read("app.txt"), "раз\nдва\nчетыре\n")
        self.assertIn("[x]", self.read("TASKS.md"))
        self.assertEqual(self.log()[0], "chore(vibe): close task " + name)
        self.assertTrue(self.log()[1].startswith("vibe: Раз <<write a.txt: a>>"))
        body = self.git("log", "-1", "--skip=1", "--format=%b", "main")
        self.assertIn("Agent: codex", body)
        self.assertIn("Checks: tests", body)
        self.assertEqual(len(self.git("rev-list", "--parents", "-1", "HEAD~1").split()), 2, "squash это обычный коммит")

    def test_merge_commit_strategy(self):
        name = self.ready("[code] Раз <<write a.txt: a>>")["Раз"]
        with self.in_env():
            manager = self.manager()
            manager.merge(name, "merge")
            self.assertEqual(len(self.git("rev-list", "--parents", "-1", "HEAD~1").split()), 3)
            manager.rollback(name)
        self.assertFalse((self.project / "a.txt").exists())

    def test_main_moved_without_conflict(self):
        ids = self.ready("[code] Раз <<write a.txt: a>>", "[code] Два <<write b.txt: b>>")
        self.write("свои правки.txt", "мои")
        with self.in_env():
            manager = self.manager()
            for name in ids.values():
                self.assertEqual(manager.merge(name).status, "merged")
        self.assertEqual((self.read("a.txt"), self.read("b.txt"), self.read("свои правки.txt")), ("a\n", "b\n", "мои"))
        self.assertGreaterEqual(len(self.qa_events("running")), 2, "после вливания базы проверки идут заново")

    def test_conflict_is_resolved_by_an_agent_and_waits_for_a_person(self):
        ids = self.ready("[code] Раз <<append app.txt: четыре>>", "[code] Два <<append app.txt: пять>>")
        with self.in_env():
            manager = self.manager()
            manager.merge(ids["Раз"])
            result = manager.merge(ids["Два"])
            self.assertEqual(result.status, "needs_confirmation")
            self.assertEqual(manager.get(ids["Два"]).status, "resolved")
            self.assertEqual(self.read("app.txt"), "раз\nдва\nтри\nчетыре\n", "основная ветка ещё не тронута")
            self.assertIn("пять", manager.diff(ids["Два"])["diff"])
            self.assertEqual(manager.merge(ids["Два"]).status, "merged")
        self.assertEqual(sorted(self.read("app.txt").split()), sorted(["раз", "два", "три", "четыре", "пять"]))
        prompt = self.workers()[-1]["prompt"]
        self.assertIn("СЛИЯНИЕ ВЕТОК", prompt)
        self.assertIn("- app.txt", prompt)

    def test_auto_merge_leaves_a_resolved_conflict_to_a_person(self):
        self.tasks("[code] Раз <<meet 2>> <<append app.txt: четыре>>", "[code] Два <<meet 2>> <<append app.txt: пять>>")
        outcome = self.parallel(2, auto_merge=True)
        self.assertIn("tree.resolving", self.codes())
        self.assertEqual((len(outcome.merged), len(outcome.finished), len(outcome.failed)), (1, 1, 0))
        self.assertEqual(sorted(item.status for item in self.items()), ["merged", "resolved"])
        self.assertEqual(len(self.read("app.txt").split()), 4, "в main попала только ветка без конфликта")

    def test_a_new_conflict_needs_a_new_confirmation(self):
        ids = self.ready("[code] Раз <<append app.txt: четыре>>", "[code] Два <<append app.txt: пять>>",
                         "[code] Три <<append app.txt: шесть>>")
        with self.in_env():
            manager = self.manager()
            manager.merge(ids["Раз"])
            self.assertEqual(manager.merge(ids["Два"]).status, "needs_confirmation")
            manager.merge(ids["Три"], confirm_resolved=True)  # main ушёл вперёд, пока человек смотрел дифф
            self.assertEqual(manager.merge(ids["Два"]).status, "needs_confirmation")
            self.assertNotIn("пять", self.read("app.txt"))
            self.assertEqual(manager.merge(ids["Два"]).status, "merged")
        self.assertIn("пять", self.read("app.txt"))

    def test_unresolved_conflict_leaves_everything_as_it_was(self):
        ids = self.ready("[code] Раз <<append app.txt: четыре>>", "[code] Два <<append app.txt: пять>>")
        with self.in_env():
            manager = self.manager()
            manager.merge(ids["Раз"])
            head = self.git("rev-parse", "main")
            before = self.git("rev-parse", "vibe/task-" + ids["Два"])
            with unittest.mock.patch.dict(os.environ, {"FAKE_MERGE": "stuck"}):
                result = manager.merge(ids["Два"], confirm_resolved=True)
            self.assertEqual((result.status, result.worktree.status), ("conflict", "conflict"))
            self.assertEqual(self.git("rev-parse", "main"), head)
            self.assertEqual(self.git("rev-parse", "vibe/task-" + ids["Два"]), before)
            self.assertEqual(self.git("status", "--porcelain", cwd=result.worktree.folder).strip(), "")
            self.assertEqual(manager.merge(ids["Два"], confirm_resolved=True).status, "merged", "вторая попытка возможна")

    def stopped_merge(self):
        """Человек нажал «Стоп», пока агент решал конфликт. Возвращает id этой задачи."""
        ids = self.ready("[code] Раз <<append app.txt: четыре>>", "[code] Два <<append app.txt: пять>>")
        name, real = ids["Два"], worktree_manager.runner.run_agent
        manager = self.manager()
        manager.merge(ids["Раз"])

        def stop_first(*args, **kwargs):
            manager.controls[name].stop()
            return real(*args, **kwargs)

        with unittest.mock.patch.object(worktree_manager.runner, "run_agent", stop_first):
            self.assertEqual(manager.merge(name).status, "stopped")
        self.assertEqual(manager.get(name).status, "ready")
        return name

    def test_stop_during_a_merge_leaves_the_branch_usable(self):
        with self.in_env():
            name = self.stopped_merge()
            folder = self.trees / ("task-" + name)
            self.assertEqual(self.git("status", "--porcelain", cwd=folder).strip(), "")
            self.assertEqual(self.manager().merge(name).status, "needs_confirmation")
            self.assertEqual(self.manager().merge(name).status, "merged")

    def test_a_merge_cut_off_by_a_crash_is_undone_later(self):
        with self.in_env():
            with unittest.mock.patch.object(worktree_manager.WorktreeManager, "_undo_cut_off_merge"):
                name = self.stopped_merge()
            self.assertIn("UU app.txt", self.git("status", "--porcelain", cwd=self.trees / ("task-" + name)))
            self.assertEqual(self.manager().send_back(name, "Доделай").status, engine.DONE)
            self.assertEqual(self.manager().get(name).status, "ready")

    def test_resolution_that_breaks_the_checks_is_rejected(self):
        ids = self.ready("[code] Раз <<append app.txt: четыре>>", "[code] Два <<append app.txt: пять>>")
        with self.in_env():
            manager = self.manager()
            manager.merge(ids["Раз"])
            with unittest.mock.patch.dict(os.environ, {"FAKE_MERGE": "break"}):
                result = manager.merge(ids["Два"], confirm_resolved=True)
        self.assertEqual(result.status, "qa_failed")
        self.assertNotIn("пять", self.read("app.txt"))
        self.assertIn("нашёлся bug.txt", self.workers()[-1]["prompt"])

    def test_broken_combination_is_caught_and_fixed(self):
        """Каждая ветка по отдельности исправна, а вместе они ломают проверку."""
        code = ("import os, sys\nif os.path.exists('a.txt') and os.path.exists('b.txt') and not os.path.exists('fix.txt'):\n"
                "    sys.exit('вместе не работает')\n")
        self.write("check.py", code)
        self.git("add", "-A")
        self.git("commit", "-qm", "check")
        ids = self.ready("[code] Раз <<write a.txt: a>>", "[code] Два <<write b.txt: b>>")
        with self.in_env():
            manager = self.manager()
            manager.merge(ids["Раз"])
            self.assertEqual(manager.merge(ids["Два"]).status, "qa_failed")
        self.assertFalse((self.project / "b.txt").exists(), "сломанное сочетание не попало в main")

    def test_wrong_branch_and_running_relay(self):
        name = self.ready("[code] Раз <<write a.txt: a>>")["Раз"]
        self.git("checkout", "-qb", "other")
        with self.in_env():
            with self.assertRaises(VibeError) as caught:
                self.manager().merge(name)
        self.assertIn("other", str(caught.exception))
        self.git("checkout", "-q", "main")
        lock = worktree_manager.ProjectLock(self.project / ".vibe_logs" / "run.lock")
        self.assertTrue(lock.acquire())
        self.assertIn("уже работает", self.vibe("merge", name, code=1))
        lock.release()
        self.assertEqual(self.items()[0].status, "ready")

    def test_rollback(self):
        name = self.ready("[code] Раз <<write a.txt: a>>")["Раз"]
        with self.in_env():
            manager = self.manager()
            with self.assertRaises(VibeError):
                manager.rollback(name)
            manager.merge(name)
            diff = manager.diff(name)
            self.assertEqual([f["path"] for f in diff["files"]], ["a.txt"], "слитую работу можно посмотреть")
            manager.rollback(name)
        self.assertFalse((self.project / "a.txt").exists())
        self.assertIn("- [ ]", self.read("TASKS.md"))
        self.assertIn("слияние этой задачи отменено", self.read("HANDOFF.md"))
        self.assertIn("Revert", self.git("log", "--format=%s"))
        self.assertEqual(self.git("status", "--porcelain").strip(), "")
        self.assertEqual(len(self.parallel(1).finished), 1, "задачу можно сделать заново")

    def test_rollback_conflict_changes_nothing(self):
        name = self.ready("[code] Раз <<write app.txt: новое>>")["Раз"]
        with self.in_env():
            manager = self.manager()
            manager.merge(name)
            self.write("app.txt", "совсем другое\n")
            self.git("commit", "-qam", "позже")
            with self.assertRaises(VibeError) as caught:
                manager.rollback(name)
        self.assertIn("ничего не изменилось", str(caught.exception))
        self.assertEqual(self.read("app.txt"), "совсем другое\n")
        self.assertEqual(self.git("status", "--porcelain").strip(), "")

    def test_send_back_with_a_comment(self):
        name = self.ready("[code] Раз <<append a.txt: a>>")["Раз"]
        with self.in_env():
            manager = self.manager()
            outcome = manager.send_back(name, "Добавь вторую строку")
            self.assertEqual(outcome.status, engine.DONE)
            self.assertEqual(manager.get(name).status, "ready")
            manager.merge(name)
        prompt = self.workers()[-1]["prompt"]
        self.assertIn("Его замечание: Добавь вторую строку", prompt)
        self.assertEqual(self.read("a.txt"), "a\na\n")
        self.assertEqual(self.read("HANDOFF.md").count("QA-гейт пройден"), 2, "обе записи журнала перенесены один раз")

    def test_qa_failure_and_fix_inside_a_worktree(self):
        name = self.ready("[code] Раз <<bug>> <<write a.txt: a>>")["Раз"]
        self.assertEqual([call["agent"] for call in self.workers()], ["codex", "claude"])
        with self.in_env():
            self.manager().merge(name)
        journal = self.read("HANDOFF.md")
        self.assertIn("vibe (QA-гейт)", journal)
        self.assertIn("нашёлся bug.txt", journal)
        self.assertFalse((self.project / "bug.txt").exists())

    def test_discard(self):
        name = self.ready("[code] Раз <<write a.txt: a>>")["Раз"]
        with self.in_env():
            self.manager().discard(name)
        self.assertEqual(self.items(), [])
        self.assertFalse(self.trees.exists())
        self.assertIn("- [ ]", self.read("TASKS.md"))
        self.assertEqual(self.git("branch", "--list", "vibe/*").strip(), "")

    def test_discard_does_not_take_the_folder_from_a_working_agent(self):
        self.tasks("[code] Раз <<write a.txt: a>> <<sleep 60>>")
        process = proc.spawn([sys.executable, "-m", "vibe_relay", "run", "--parallel", "2"], str(self.project), self.env())
        name = self.ids()["Раз"]
        file = self.trees / ("task-" + name) / "a.txt"
        try:
            self.wait_for(file.exists, 30)
            self.assertIn("ещё работает агент", self.vibe("discard", name, code=1))
            self.assertTrue(file.exists())
        finally:
            proc.kill_tree(process, 10)
            process.communicate()
        self.vibe("discard", name)
        self.assertFalse(file.exists())

    def test_files_that_look_like_secrets_are_not_lost(self):
        self.write(".gitignore", ".env\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "ignore")
        name = self.ready("[code] Раз <<write a.txt: a>> <<write .npmrc: registry>> <<write certs/dev.pem: PEM>> <<write .env: KEY=1>>")["Раз"]
        item = self.items()[0]
        self.assertEqual({row["path"]: row["clash"] for row in item.left_out}, {".npmrc": False, "certs/dev.pem": False, ".env": False})
        self.assertIn("tree.left_out", self.codes())
        self.assertIn("certs/dev.pem", self.vibe("diff", name))
        self.assertIn("certs/dev.pem", self.vibe("worktrees"))
        with self.in_env():
            self.assertEqual(self.manager().merge(name).status, "merged")
        self.assertEqual((self.read(".npmrc"), self.read("certs/dev.pem"), self.read(".env")), ("registry\n", "PEM\n", "KEY=1\n"))
        self.assertNotIn("dev.pem", self.git("log", "--stat", "--format="), "в историю git они не попали")

    def test_another_version_of_a_secret_waits_for_a_person(self):
        self.write(".npmrc", "моё")
        name = self.ready("[code] Раз <<write a.txt: a>> <<write .npmrc: от агента>>")["Раз"]
        self.assertEqual(self.items()[0].left_out, [{"path": ".npmrc", "clash": True}])
        output = self.vibe("merge", name, code=1)
        self.assertIn("--drop-files", output)
        self.assertEqual(self.items()[0].status, "ready")
        self.assertEqual((self.trees / ("task-" + name) / ".npmrc").read_text("utf-8"), "от агента\n")
        self.assertFalse((self.project / "a.txt").exists())
        self.vibe("merge", name, "--drop-files")
        self.assertEqual((self.read(".npmrc"), self.read("a.txt")), ("моё", "a\n"))

    def test_base_version_is_read_in_its_own_encoding(self):
        """Иначе каждая задача ветки выглядела бы новой, и слияние дописало бы их в TASKS.md ещё раз."""
        text = "- [ ] [code] Починить вход\n"
        (self.project / "TASKS.md").write_bytes(text.encode("utf-16"))
        self.git("add", "-A")
        self.git("commit", "-qm", "utf-16")
        self.assertEqual(gitops.file_at(self.project, "HEAD", "TASKS.md"), text)

    def test_untouched_copy_of_a_secret_is_not_the_work_of_the_agent(self):
        self.write(".gitignore", ".env*\n")
        self.write(".env", "A=1")
        self.write(".env.local", "B=1")
        self.write("vibe.toml", "[worktree]\ncopy = ['.env', '.env.local']\n")
        name = self.ready("[code] Раз <<write a.txt: a>> <<append .env.local: C=1>>")["Раз"]
        self.write(".env", "A=2")  # человек поменял свой файл, пока ветка ждала
        with self.in_env():
            result = self.manager().merge(name)
        self.assertEqual((result.status, result.detail), ("files_differ", ".env.local"))

    def test_question_about_files_does_not_hide_the_one_about_a_conflict(self):
        ids = self.ready("[code] Раз <<append app.txt: четыре>>", "[code] Два <<append app.txt: пять>>")
        clash = [{"path": ".npmrc", "clash": True}]  # как будто файл создал агент, который решал конфликт
        with self.in_env():
            manager = self.manager()
            manager.merge(ids["Раз"])
            with unittest.mock.patch.object(manager, "_left_out", side_effect=[[], clash, clash]):
                self.assertEqual([manager.merge(ids["Два"]).status for _ in range(2)], ["needs_confirmation", "files_differ"])

    def test_secret_added_by_the_agent_stays_out_when_main_is_merged_in(self):
        ids = self.ready("[code] Раз <<append app.txt: четыре>>", "[code] Два <<append app.txt: пять>> <<write .npmrc: registry>>")
        self.git("add", "-f", ".npmrc", cwd=self.trees / ("task-" + ids["Два"]))
        with self.in_env():
            manager = self.manager()
            manager.merge(ids["Раз"])
            self.write("certs.pem", "этот файл человек сам положил в git")
            self.git("add", "-f", "certs.pem")
            self.git("commit", "-qm", "cert")
            self.assertEqual(manager.merge(ids["Два"], confirm_resolved=True).status, "merged")
        self.assertEqual(self.read(".npmrc"), "registry\n")
        self.assertEqual(self.git("ls-files", ".npmrc", "certs.pem").split(), ["certs.pem"])

    def test_main_got_its_own_version_of_a_secret(self):
        name = self.ready("[code] Раз <<write a.txt: a>> <<write dev.pem: от агента>>")["Раз"]
        self.write("dev.pem", "моё")
        self.git("add", "-f", "dev.pem")
        self.git("commit", "-qm", "cert")
        with self.in_env():
            manager = self.manager()
            self.assertEqual(manager.merge(name).status, "files_differ")
            self.assertEqual(manager.merge(name, drop_files=True).status, "merged")
        self.assertEqual((self.read("dev.pem"), self.read("a.txt")), ("моё", "a\n"))

    def test_work_outside_a_subfolder_project_is_merged_too(self):
        sub = self.project / "bot"
        sub.mkdir()
        self.write("TASKS.md", "- [ ] [code] Раз <<write a.txt: a>> <<append ../app.txt: четыре>> <<write ../new.txt: n>>\n", cwd=sub)
        self.git("add", "-A")
        self.git("commit", "-qm", "sub")
        self.vibe("run", "--parallel", "2", "--auto-merge", cwd=sub)
        self.assertEqual((self.read("app.txt").split()[-1], self.read("new.txt")), ("четыре", "n\n"))

    def test_merge_takes_only_the_branch(self):
        """Проект в подпапке, а рядом лежит то, что человек уже добавил через git add."""
        sub = self.project / "bot"
        sub.mkdir()
        self.write("TASKS.md", "- [ ] [code] Раз <<write a.txt: a>>\n", cwd=sub)
        self.git("add", "-A")
        self.git("commit", "-qm", "sub")
        self.vibe("run", "--parallel", "2", cwd=sub)
        self.write("своё.txt", "не готово")
        self.git("add", "своё.txt")
        name = load_tasks(sub / "TASKS.md")[0].id
        self.vibe("merge", name, cwd=sub)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD~1").split(), ["bot/a.txt"])
        self.assertEqual(self.git("status", "--porcelain").strip(), "A  своё.txt")

    def test_changed_task_is_left_to_a_person(self):
        name = self.ready("[code] Раз <<write a.txt: a>>")["Раз"]
        self.write("TASKS.md", self.read("TASKS.md").replace("Раз ", "Раз, но иначе "))
        with self.in_env():
            self.assertEqual(self.manager().merge(name).status, "merged")
        self.assertIn("tree.task_gone", self.codes())
        self.assertIn("- [ ] [code] Раз, но иначе", self.read("TASKS.md"))

    def test_list_of_branches_does_not_read_merged_ones_again(self):
        ids = self.ready("[code] Раз <<append app.txt: четыре>>", "[code] Два <<write b.txt: b>>")
        with self.in_env():
            manager = self.manager()
            manager.merge(ids["Раз"])
            for name in ids.values():
                self.assertEqual(manager.files(name), manager.diff(name)["files"])
            self.assertEqual(manager.files(ids["Раз"])[0]["path"], "app.txt")
            with unittest.mock.patch.object(gitops, "run_git", side_effect=AssertionError):
                self.assertEqual(manager.files(ids["Раз"])[0]["additions"], 1)

    def test_diff_does_not_depend_on_git_settings(self):
        name = self.ready("[code] Раз <<append app.txt: четыре>>")["Раз"]
        for setting in ("diff.noprefix", "diff.mnemonicPrefix"):
            self.git("config", setting, "true")
            with self.in_env():
                self.assertIn("--- a/app.txt\n+++ b/app.txt\n", self.manager().diff(name)["diff"], setting)

    def test_empty_change_with_history(self):
        name = self.ready("[code] Ничего не менять")["Ничего не менять"]
        with self.in_env():
            result = self.manager().merge(name, "merge")
        self.assertEqual(result.status, "merged")
        self.assertIn("[x]", self.read("TASKS.md"))

    def test_empty_change(self):
        name = self.ready("[code] Ничего не менять")["Ничего не менять"]
        with self.in_env():
            manager = self.manager()
            result = manager.merge(name)
            self.assertEqual((result.status, result.worktree.merge["commit"]), ("merged", None))
            self.assertEqual(manager.diff(name)["files"], [])
            manager.rollback(name)
        self.assertIn("- [ ]", self.read("TASKS.md"))

    def test_ignored_relay_files(self):
        self.write(".gitignore", "TASKS.md\nHANDOFF.md\n")
        self.git("rm", "-q", "--cached", "HANDOFF.md")
        self.git("add", "-A")
        self.git("commit", "-qm", "ignore")
        name = self.ready("[code] Раз <<write a.txt: a>>")["Раз"]
        with self.in_env():
            self.manager().merge(name)
        self.assertIn("[x]", self.read("TASKS.md"))
        self.assertEqual(self.log()[0][:9], "vibe: Раз")

    def test_diff_is_cut_and_knows_renames_and_binaries(self):
        self.write("big.txt", "строка\n" * 50)
        self.git("add", "-A")
        self.git("commit", "-qm", "big")
        name = self.ready("[code] Раз <<write a.txt: %s>>" % ("длинно " * 200))["Раз"]
        with self.in_env():
            manager = self.manager()
            folder = manager.get(name).folder
            self.git("mv", "big.txt", "renamed.txt", cwd=folder)
            with open(os.path.join(folder, "pic.bin"), "wb") as handle:
                handle.write(bytes(range(256)))
            self.git("add", "-A", cwd=folder)
            self.git("commit", "-qm", "ручная правка", cwd=folder)
            files = {f["path"]: f for f in manager.diff(name)["files"]}
            self.assertEqual(files["renamed.txt"]["old_path"], "big.txt")
            self.assertTrue(files["pic.bin"]["binary"])
            self.assertTrue(manager.diff(name, max_bytes=300)["truncated"])


if __name__ == "__main__":
    unittest.main()
