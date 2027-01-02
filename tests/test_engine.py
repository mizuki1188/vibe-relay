import os
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests.support import EngineCase
from vibe_relay import engine, store


class ControlTest(EngineCase):
    def test_stop_kills_the_agent_and_leaves_the_task_open(self):
        self.scenario = {"codex": ["hang"]}
        self.tasks("[code] Задача")
        control = engine.Control()
        join = self.start_engine(control)
        self.wait_for(lambda: any(getattr(e, "text", "") == "жду" for e in self.events))
        started = time.monotonic()
        control.stop()
        self.assertEqual(join().status, engine.STOPPED)
        self.assertLess(time.monotonic() - started, 12)
        self.assertIn("- [ ]", self.read("TASKS.md"))

    def test_switch_hands_the_running_task_over(self):
        self.scenario = {"codex": ["hang"], "claude": ["done"]}
        self.tasks("[code] Задача")
        control = engine.Control()
        join = self.start_engine(control)
        self.wait_for(lambda: any(getattr(e, "text", "") == "жду" for e in self.events))
        control.switch("claude")
        outcome = join()
        self.assertEqual((outcome.status, outcome.agent), (engine.DONE, "claude"))
        self.assertIn("передал эту задачу тебе от агента codex", self.calls()[1]["stdin"])
        self.assertEqual(self.state(), {}, "смена агента это не лимит")

    def test_pause_holds_the_next_task(self):
        self.scenario = {"codex": ["slow", "done"]}
        self.tasks("[code] Раз", "[code] Два")
        control = engine.Control()
        join = self.start_engine(control)
        self.wait_for(lambda: "run.header" in self.codes())
        control.pause()
        self.wait_for(lambda: "run.paused" in self.codes())
        time.sleep(0.7)
        self.assertEqual(len(self.calls()), 1)
        control.resume()
        self.assertEqual(join().completed, 2)
        self.assertIn("run.resumed", self.codes())

    def test_stop_while_paused(self):
        self.tasks("[code] Раз")
        control = engine.Control()
        control.pause()
        join = self.start_engine(control)
        self.wait_for(lambda: "run.paused" in self.codes())
        control.stop()
        self.assertEqual(join().status, engine.STOPPED)
        self.assertEqual(self.calls(), [])


class OptionsTest(EngineCase):
    def test_wait_for_the_cooldown(self):
        self.tasks("[code] Задача")
        with self.in_env():
            for name in ("claude", "codex"):
                store.CooldownStore().set(name, time.time() + (2 if name == "codex" else 60), "лимит")
        outcome = self.run_engine(wait=True)
        self.assertEqual((outcome.status, outcome.agent), (engine.DONE, "codex"))
        self.assertIn("run.waiting", self.codes())

    def test_removed_cooldown_ends_the_wait(self):
        self.tasks("[code] Задача")
        with self.in_env():
            for name in ("claude", "codex"):
                store.CooldownStore().set(name, time.time() + 600, "лимит")
        join = self.start_engine(engine.Control(), wait=True)
        self.wait_for(lambda: "run.waiting" in self.codes())
        store.CooldownStore().reset(["codex"])
        outcome = join(20)
        self.assertEqual((outcome.status, outcome.agent), (engine.DONE, "codex"))

    def test_sleep_of_the_computer_counts_as_waiting(self):
        self.tasks("[code] Задача")
        with self.in_env():
            for name in ("claude", "codex"):
                store.CooldownStore().set(name, time.time() + 600, "лимит")
        join = self.start_engine(engine.Control(), wait=True)
        self.wait_for(lambda: "run.waiting" in self.codes())
        real = time.time
        # Пока компьютер спит, монотонные часы на macOS и Linux стоят, а обычные идут.
        with mock.patch("time.time", lambda: real() + 700):
            self.assertEqual(join(20).status, engine.DONE)

    def test_stop_while_waiting(self):
        self.tasks("[code] Задача")
        with self.in_env():
            for name in ("claude", "codex"):
                store.CooldownStore().set(name, time.time() + 600, "лимит")
        control = engine.Control()
        join = self.start_engine(control, wait=True)
        self.wait_for(lambda: "run.waiting" in self.codes())
        control.stop()
        self.assertEqual(join(5).status, engine.STOPPED)

    def test_blocked_names_the_times(self):
        self.tasks("[code] Задача")
        with self.in_env():
            for name in ("claude", "codex"):
                store.CooldownStore().set(name, time.time() + 600, "лимит")
        outcome = self.run_engine()
        self.assertEqual(outcome.status, engine.BLOCKED)
        self.assertEqual(sorted(outcome.waits), ["claude", "codex"])

    def test_only_task_and_starting_agent(self):
        self.tasks("[code] Раз", "[ui] Два")
        with self.in_env():
            relay = self.make_engine()
            from vibe_relay.tasks import load_tasks
            second = load_tasks(relay.tasks_path)[1]
        outcome = self.run_engine(only_task=second.id, agent="claude")
        self.assertEqual((outcome.status, outcome.completed, self.agents_called()), (engine.DONE, 1, ["claude"]))
        self.assertIn("- [ ] [code] Раз", self.read("TASKS.md"))
        with self.assertRaises(store.VibeError):
            self.run_engine(only_task="zzz")

    def test_dependencies_hold_a_task_back(self):
        self.write("TASKS.md", "- [ ] [code] Вторая {after: ui1}\n- [ ] [code] Первая\n- [ ] [ui] Экран {#ui1}\n")
        output = self.vibe("run")
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("«[code] Вторая» ждёт: [ui] Экран", output)
        self.assertIn("Оставшиеся задачи ждут других", output)
        self.assertIn("Промпт для Antigravity", output)
        self.assertIn("- [x] [code] Первая", self.read("TASKS.md"))

    def test_agent_timeout(self):
        self.edit_config(lambda c: c.update(agent_timeout_min=0.02, max_attempts=1))
        self.scenario = {"codex": ["hang"]}
        self.tasks("[code] Задача")
        self.assertIn("агент превысил предел времени", self.vibe("run", code=1))

    def test_two_runs_in_one_folder(self):
        self.scenario = {"codex": ["hang"]}
        self.tasks("[code] Задача")
        control = engine.Control()
        join = self.start_engine(control)
        self.wait_for(lambda: any(getattr(e, "text", "") == "жду" for e in self.events))
        self.assertIn("уже работает другой vibe run", self.vibe("run", code=1))
        control.stop()
        join()

    @unittest.skipIf(os.name == "nt", "SIGTERM на Windows завершает процесс сразу")
    def test_closing_the_terminal_stops_the_agent(self):
        self.scenario = {"codex": ["hang"]}
        self.tasks("[code] Задача")
        process = subprocess.Popen([sys.executable, "-m", "vibe_relay", "run"], cwd=str(self.project), env=self.env(),
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for raw in iter(process.stdout.readline, b""):
            if "жду" in raw.decode("utf-8"):
                break
        process.send_signal(signal.SIGHUP)
        output = process.communicate(timeout=20)[0].decode("utf-8")
        self.assertEqual(process.returncode, 130)
        self.assertIn("Остановлено", output)
        found = subprocess.run(["ps", "-eo", "args"], stdout=subprocess.PIPE).stdout.decode("utf-8", "replace")
        self.assertNotIn(str(self.temp), found, "агент остался работать")


if __name__ == "__main__":
    unittest.main()
