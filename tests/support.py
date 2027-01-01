"""Движок в том же процессе: для проверки паузы, остановки и смены агента."""

import os
import sys
import threading
import time
from unittest import mock

from tests.helpers import ProjectCase
from vibe_relay import engine, i18n, store


class EngineCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.events = []
        i18n.set_language("ru")
        self.addCleanup(i18n.set_language, "ru")

    def in_env(self):
        """Окружение проекта для кода, который работает в процессе теста."""
        return mock.patch.dict(os.environ, self.env())

    def make_engine(self, control=None, sink=None, **options):
        return engine.Engine(store.load_config(), self.project, engine.RunOptions(**options),
                             sink or self.events.append, control)

    def run_engine(self, control=None, **options):
        with self.in_env():
            return self.make_engine(control, **options).run()

    def start_engine(self, control, **options):
        """Запуск в фоне. Возвращает функцию, которая дожидается итога."""
        box = {}

        def work():
            try:
                box["outcome"] = self.make_engine(control, **options).run()
            except BaseException as exc:
                box["error"] = exc

        patch = self.in_env()
        patch.start()
        thread = threading.Thread(target=work, daemon=True)
        thread.start()

        def join(timeout=30):
            thread.join(timeout)
            patch.stop()
            self.assertFalse(thread.is_alive(), "движок не остановился")
            if "error" in box:
                raise box["error"]
            return box["outcome"]

        return join

    def wait_for(self, condition, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        self.fail("не дождались: %s" % [getattr(e, "code", e.__dict__.get("type")) for e in self.events][-8:])

    def codes(self):
        return [event.code for event in self.events if hasattr(event, "code")]

    def qa_events(self, status=None):
        return [event for event in self.events if getattr(event, "type", "") == "qa_status"
                and (status is None or event.data["status"] == status)]

    def write_check(self, extra=""):
        """Проверка проекта: падает, пока лежит bug.txt."""
        self.write("check.py", "import os, sys\nprint('проверяю')\n%s"
                               "sys.exit('нашёлся bug.txt') if os.path.exists('bug.txt') else print('ok')\n" % extra)
        return '"%s" check.py' % sys.executable
