"""Состояние демона: проекты, запущенные эстафеты, поток событий."""

from __future__ import annotations

import hashlib
import json
import queue
import threading
import time
import traceback
from collections import deque
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from . import agents, engine, gitops, handoff, project_init, qa, runner
from .events import AgentEvent, Event
from .i18n import t
from .project_config import load_qa_plan
from .store import (
    DEFAULT_CONFIG,
    CooldownStore,
    VibeError,
    config_path,
    data_dir,
    load_config,
    split_command,
    state_path,
    write_atomic,
)
from .tasks import Task, count_open_by_tag, load_tasks, open_tasks, read_text, waiting_for
from .telemetry import Telemetry
from .worktree_manager import WorktreeManager, run_parallel

HISTORY = 2000  # событий проекта в памяти
HISTORY_BYTES = 4_000_000  # больше этого events.jsonl начинается заново, прежний остаётся рядом
QUEUE = 5000
FILES = ("TASKS.md", "AGENTS.md", "HANDOFF.md")


class ApiError(Exception):
    """Отказ API: код для интерфейса, текст для человека."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class Hub:
    """Раздаёт события подписчикам. Медленный подписчик отключается, а не тормозит работу."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: List[queue.Queue[Optional[Dict[str, Any]]]] = []
        self._seq = 0

    def publish(self, kind: str, data: Any, project: str = "") -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            message = {"seq": self._seq, "kind": kind, "project": project, "ts": time.time(), "data": data}
            for subscriber in list(self._subscribers):
                try:
                    subscriber.put_nowait(message)
                except queue.Full:
                    self._subscribers.remove(subscriber)
                    while True:  # освобождаем место для сигнала «отключись»
                        try:
                            subscriber.get_nowait()
                        except queue.Empty:
                            break
                    subscriber.put_nowait(None)
        return message

    def subscribe(self) -> queue.Queue[Optional[Dict[str, Any]]]:
        subscriber: queue.Queue[Optional[Dict[str, Any]]] = queue.Queue(QUEUE)
        with self._lock:
            self._subscribers.append(subscriber)
        return subscriber

    @property
    def listeners(self) -> int:
        """Сколько окон сейчас получают события."""
        with self._lock:
            return len(self._subscribers)

    def unsubscribe(self, subscriber: queue.Queue[Optional[Dict[str, Any]]]) -> None:
        with self._lock:
            if subscriber in self._subscribers:
                self._subscribers.remove(subscriber)

    def close(self) -> None:
        with self._lock:
            for subscriber in self._subscribers:
                try:
                    subscriber.put_nowait(None)
                except queue.Full:
                    pass


class Registry:
    """Подключённые проекты: ~/.vibe_relay/projects.json."""

    def __init__(self) -> None:
        self.path = data_dir() / "projects.json"
        self._lock = threading.Lock()

    def _load(self) -> List[Dict[str, Any]]:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))["projects"]
            return [row for row in rows if isinstance(row, dict) and row.get("id") and row.get("path")]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def _save(self, rows: List[Dict[str, Any]]) -> None:
        write_atomic(self.path, json.dumps({"projects": rows}, ensure_ascii=False, indent=2) + "\n")

    def all(self) -> List[Dict[str, Any]]:
        with self._lock:
            return self._load()

    def add(self, path: Path) -> Dict[str, Any]:
        path = path.resolve()
        name = hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:10]
        with self._lock:
            rows = self._load()
            for row in rows:
                if row["id"] == name:
                    return row
            row = {"id": name, "path": str(path), "added_at": time.time()}
            self._save([*rows, row])
            return row

    def remove(self, project_id: str) -> None:
        with self._lock:
            self._save([row for row in self._load() if row["id"] != project_id])


class Session:
    """Один проект: файлы, эстафета, рабочие копии, история событий."""

    def __init__(self, row: Dict[str, Any], hub: Hub) -> None:
        self.id: str = row["id"]
        self.path = Path(row["path"])
        self.hub = hub
        self.lock = threading.RLock()
        self.history: Deque[Dict[str, Any]] = deque(maxlen=HISTORY)
        self.control: Optional[engine.Control] = None
        self.thread: Optional[threading.Thread] = None
        self._busy = False
        self.state = "idle"  # idle | running | pausing | paused | waiting | stopping
        self.parallel = False
        self.active: Dict[str, Dict[str, Any]] = {}  # ветка или "" -> что делает агент
        self.outcome: Optional[Dict[str, Any]] = None
        self.last_options: Dict[str, Any] = {}
        self.jobs: Dict[str, Dict[str, Any]] = {}  # рабочая копия -> слияние или доработка
        self._manager: Optional[WorktreeManager] = None
        self._stamps: Dict[str, Any] = {}
        self._log_lock = threading.Lock()
        self._read_history()

    # --- история

    @property
    def _history_path(self) -> Path:
        return self.path / runner.LOG_DIR / "events.jsonl"

    def _read_history(self) -> None:
        try:
            with open(self._history_path, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    try:
                        self.history.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            pass

    def publish(self, kind: str, data: Any, keep: bool = False) -> None:
        message = self.hub.publish(kind, data, self.id)
        if not keep:
            return
        with self._log_lock:
            self.history.append(message)
            try:
                path = self._history_path
                if path.exists() and path.stat().st_size > HISTORY_BYTES:
                    path.replace(path.with_name("events.1.jsonl"))
                if path.parent.is_dir():
                    with open(path, "a", encoding="utf-8", newline="\n") as handle:
                        handle.write(json.dumps(message, ensure_ascii=False) + "\n")
            except OSError:
                pass  # журнал для интерфейса: его сбой не повод останавливать агента

    def sink(self, event: Event) -> None:
        """Событие движка: обновляет «кто сейчас работает» и уходит подписчикам."""
        code = getattr(event, "code", "")
        if code == "run.header":
            params = event.params  # type: ignore[union-attr]
            with self.lock:
                self.active[event.branch] = {
                    "agent": params["agent"], "task": event.task, "task_id": event.task_id, "branch": event.branch,
                    "since": event.ts, "stage": "agent"}
        elif isinstance(event, AgentEvent) and event.type == "qa_status" and event.branch in self.active:
            self.active[event.branch]["stage"] = "qa" if event.data.get("status") == "running" else "agent"
        elif code in ("run.paused", "run.resumed", "run.waiting"):
            with self.lock:
                if self.state != "stopping":
                    self.state = {"run.paused": "paused", "run.resumed": "running", "run.waiting": "waiting"}[code]
        elif code in ("tree.ready", "tree.not_done", "tree.failed"):
            self.active.pop(event.branch, None)
        self.publish(event.to_dict()["kind"], event.to_dict(), keep=True)
        if code in ("run.header", "run.paused", "run.resumed", "run.waiting", "run.closed", "tree.ready", "tree.not_done",
                    "tree.failed") or getattr(event, "type", "") == "qa_status":
            self.publish("run", self.run_state())
        if code == "run.header" and self.state == "waiting":
            self.state = "running"
        if code.startswith("tree."):
            self.publish("worktrees", {})

    # --- сведения

    def run_state(self) -> Dict[str, Any]:
        with self.lock:
            return {"state": self.state, "parallel": self.parallel, "active": list(self.active.values()),
                    "outcome": self.outcome, "jobs": dict(self.jobs)}

    def task_rows(self) -> List[Dict[str, Any]]:
        path = self.path / "TASKS.md"
        if not path.is_file():
            return []
        tasks = load_tasks(path)
        failures = qa.QaMemory(self.path / runner.LOG_DIR).all()
        trees = {item.id: item for item in self.manager().items() if item.active}
        return [self._task_row(task, tasks, failures, trees) for task in tasks]

    def _task_row(self, task: Task, tasks: List[Task], failures: Dict[str, Any], trees: Dict[str, Any]) -> Dict[str, Any]:
        failure = failures.get(task.key)
        tree = trees.get(task.id)
        return {
            "id": task.id, "title": task.title, "tag": task.tag, "done": task.done, "details": task.details,
            "after": task.after, "waiting_for": [] if task.done else waiting_for(task, tasks), "line_no": task.line_no,
            "qa": {"status": "failed", "checks": failure.get("checks"), "text": failure.get("text"),
                   "agent": failure.get("agent")} if failure and not task.done else None,
            "worktree": {"id": tree.id, "status": tree.status, "branch": tree.branch} if tree else None,
        }

    def summary(self) -> Dict[str, Any]:
        """Карточка проекта на главном экране."""
        exists = self.path.is_dir()
        data: Dict[str, Any] = {"id": self.id, "path": str(self.path), "name": self.path.name or str(self.path),
                                "exists": exists, "initialized": False, "is_repo": False, "run": self.run_state(),
                                "open": 0, "closed": 0, "by_tag": {}, "next_task": None, "worktrees": {}, "handoff": [],
                                "error": None}
        if not exists:
            return data
        data["is_repo"] = gitops.is_repo(self.path)
        tasks_path, journal = self.path / "TASKS.md", self.path / "HANDOFF.md"
        if tasks_path.is_file():
            tasks = load_tasks(tasks_path)
            pending = open_tasks(tasks)
            data.update(initialized=True, open=len(pending), closed=len(tasks) - len(pending),
                        by_tag={tag or "none": count for tag, count in count_open_by_tag(tasks).items()},
                        next_task=pending[0].label if pending else None)
        if journal.is_file():
            data["handoff"] = handoff.latest_entry(read_text(journal), 6)
        for item in self.manager().items():
            data["worktrees"][item.status] = data["worktrees"].get(item.status, 0) + 1
        return data

    def details(self) -> Dict[str, Any]:
        data = self.summary()
        try:
            plan = load_qa_plan(self.path, load_config()["qa"])
            data["qa"] = {"enabled": plan.enabled, "source": plan.source,
                          "checks": [asdict(check) for check in plan.checks]}
        except VibeError as exc:
            data["qa"], data["error"] = None, str(exc)
        data["branch"] = gitops.current_branch(self.path) if data["is_repo"] else None
        data["tasks"] = self.task_rows()
        return data

    def check_files(self) -> None:
        """Файлы правят и агенты, и редактор пользователя: изменения замечаем по времени записи."""
        changed = []
        for name in FILES:
            try:
                info = (self.path / name).stat()
                stamp: Any = (info.st_mtime_ns, info.st_size)
            except OSError:
                stamp = None
            if name in self._stamps and self._stamps[name] != stamp:
                changed.append(name)
            self._stamps[name] = stamp
        if changed:
            self.publish("files", {"names": changed})

    # --- файлы

    def file_path(self, name: str) -> Path:
        """Только три файла эстафеты и только внутри папки проекта."""
        if name not in FILES:
            raise ApiError(404, "unknown_file", "Only %s can be opened here." % ", ".join(FILES))
        path = self.path / name
        root = self.path.resolve()
        target = path.resolve()
        if target != root / name and root not in target.parents:
            raise ApiError(403, "outside_project", "%s is a link that leads outside the project folder." % name)
        return path

    def read_file(self, name: str) -> Dict[str, Any]:
        path = self.file_path(name)
        if not path.is_file():
            return {"name": name, "exists": False, "text": "", "version": ""}
        return {"name": name, "exists": True, "text": read_text(path).replace("\r\n", "\n"), "version": _version(path)}

    def check_version(self, name: str, version: Optional[str]) -> None:
        path = self.file_path(name)
        current = _version(path) if path.is_file() else ""
        if version is not None and version != current:
            raise ApiError(409, "file_changed", "%s changed on disk since you opened it." % name)

    # --- управление

    def manager(self) -> WorktreeManager:
        """Один на проект: его замок не пускает два слияния сразу."""
        with self.lock:
            if self._manager is None:
                # Настоящий конфиг подставляют start и job: повреждённый файл не мешает смотреть проект.
                self._manager = WorktreeManager(deepcopy(DEFAULT_CONFIG), self.path, self.sink)
            return self._manager

    @property
    def busy(self) -> bool:
        # Не thread.is_alive(): поток живёт ещё мгновение после события «запуск окончен», и «Стоп»
        # в этот миг навсегда оставил бы проект в состоянии stopping.
        return self._busy

    def start(self, options: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            if self.busy:
                raise ApiError(409, "already_running", "This project is already running.")
            if not (self.path / "TASKS.md").is_file():
                raise ApiError(409, "not_initialized", t("run.no_tasks_file"))
            config = load_config()
            agent = options.get("agent")
            if agent and agent not in config["agents"]:
                raise ApiError(400, "unknown_agent", t("agent.unknown", name=agent, names=", ".join(config["agents"])))
            workers = int(options.get("parallel") or 1)
            run = engine.RunOptions(
                max_tasks=options.get("max_tasks"), qa=options.get("qa", True), wait=options.get("wait", True),
                only_task=options.get("task_id"), agent=agent)
            self.control = engine.Control()
            self.parallel = workers > 1
            if self.parallel:
                manager = self.manager()
                manager.config, manager.control, manager.use_qa = config, self.control, run.qa
                manager.check_ready()
            self.last_options = dict(options)
            self.state, self.outcome, self.active = "running", None, {}
            self._busy = True
            self.thread = threading.Thread(
                target=self._run, args=(config, run, workers, bool(options.get("auto_merge"))), daemon=True)
            self.thread.start()
        self.publish("run", self.run_state())
        return self.run_state()

    def _run(self, config: Dict[str, Any], options: engine.RunOptions, workers: int, auto_merge: bool) -> None:
        outcome: Dict[str, Any]
        try:
            if workers > 1:
                result = run_parallel(self.manager(), workers, options, auto_merge)
                outcome = {"status": result.status, "completed": len(result.merged) + len(result.finished),
                           "merged": len(result.merged), "ready": len(result.finished), "failed": len(result.failed),
                           "manual": [task.label for task in result.manual], "waits": result.waits,
                           "waiting": [task.label for task in result.waiting], "task": None, "task_id": None, "reason": ""}
                if result.status == engine.DONE and result.failed:
                    outcome.update(status=engine.FAILED, reason=result.failed[0].error)
            else:
                done = engine.Engine(config, self.path, options, self.sink, self.control).run()
                outcome = {"status": done.status, "completed": done.completed, "waits": done.waits, "reason": done.reason,
                           "manual": [task.label for task in done.manual],
                           "task": done.task.label if done.task else None, "task_id": done.task.id if done.task else None}
                manual = done.manual[0] if done.manual else (done.task if done.status == engine.BLOCKED else None)
                if manual:
                    outcome["antigravity_prompt"] = handoff.build_prompt(manual, self.path)
        except VibeError as exc:
            outcome = {"status": "error", "completed": 0, "reason": str(exc), "task": None, "task_id": None, "waits": {}}
        except Exception as exc:  # сбой одного проекта не должен ронять демон
            traceback.print_exc()
            outcome = {"status": "error", "completed": 0, "reason": "%s: %s" % (type(exc).__name__, exc), "task": None,
                       "task_id": None, "waits": {}}
        with self.lock:
            self._busy = False
            self.state, self.active = "idle", {}
            self.outcome = dict(outcome, at=time.time())
            if self._manager:
                self._manager.control = engine.Control()
        self.publish("run", self.run_state(), keep=True)

    def _running_control(self) -> engine.Control:
        if not self.busy or self.control is None:
            raise ApiError(409, "not_running", "This project is not running.")
        return self.control

    def pause(self) -> Dict[str, Any]:
        """Мягкая пауза: работающий агент заканчивает свой ход, следующий не начинается."""
        with self.lock:
            self._running_control().pause()
            self.state = "pausing" if self.active else "paused"
        self.publish("run", self.run_state())
        return self.run_state()

    def resume(self) -> Dict[str, Any]:
        with self.lock:
            self._running_control().resume()
            self.state = "running"
        self.publish("run", self.run_state())
        return self.run_state()

    def stop(self, worktree_id: Optional[str] = None) -> Dict[str, Any]:
        if worktree_id:
            control = self.manager().controls.get(worktree_id)
            if not control:
                raise ApiError(409, "not_running", "No agent is working on this task.")
            control.stop()
            return self.run_state()
        with self.lock:
            if not self.busy and not self.jobs:
                raise ApiError(409, "not_running", "This project is not running.")
            if self.control and self.busy:
                self.state = "stopping"
                self.control.stop()
            for control in list(self.manager().controls.values()):
                control.stop()
        self.publish("run", self.run_state())
        return self.run_state()

    def switch(self, agent: str, worktree_id: Optional[str] = None) -> Dict[str, Any]:
        config = load_config()
        if agent not in config["agents"]:
            raise ApiError(400, "unknown_agent", t("agent.unknown", name=agent, names=", ".join(config["agents"])))
        if not runner.agent_executable(config["agents"][agent]):
            name = split_command(config["agents"][agent]["command"])[0]
            raise ApiError(409, "agent_missing", t("agent.not_found", name=name))
        if agent in CooldownStore().active():
            raise ApiError(409, "agent_on_cooldown", t("why.cooldown", agent=agent))
        control = self._running_control()
        if self.parallel:
            found = self.manager().controls.get(worktree_id or "")
            if not found:
                raise ApiError(400, "worktree_needed", "Choose which parallel task to switch.")
            control = found
        elif self.active and next(iter(self.active.values()))["agent"] == agent:
            raise ApiError(409, "same_agent", "%s is already working on this task." % agent)
        control.switch(agent)
        return self.run_state()

    def retry(self) -> Dict[str, Any]:
        """Повторяет последний запуск: начинает с задачи, на которой он остановился."""
        if self.busy:
            raise ApiError(409, "already_running", "This project is already running.")
        options = {name: value for name, value in self.last_options.items() if name != "agent"}
        return self.start(options)

    # --- слияние и доработка

    def job(self, kind: str, worktree_id: str, work: Callable[[WorktreeManager], Dict[str, Any]],
            patience: float = 8) -> Tuple[bool, Dict[str, Any]]:
        """Долгая работа с рабочей копией. (закончилась ли, итог). Дальше итог придёт событием job."""
        manager = self.manager()
        worktree_id = manager.get(worktree_id).id
        with self.lock:
            if worktree_id in self.jobs:
                raise ApiError(409, "worktree_busy", "Work on this branch is still going on.")
            if not self.busy:
                manager.config, manager.control = load_config(), engine.Control()
            self.jobs[worktree_id] = {"kind": kind, "since": time.time()}
        done = threading.Event()
        box: Dict[str, Any] = {}

        def run() -> None:
            try:
                box.update(work(manager), ok=True)
            except VibeError as exc:
                box.update(ok=False, error=str(exc))
            except Exception as exc:
                traceback.print_exc()
                box.update(ok=False, error="%s: %s" % (type(exc).__name__, exc))
            with self.lock:
                self.jobs.pop(worktree_id, None)
                branches = {item.branch for item in manager.items() if item.id == worktree_id}
                if not self.busy:
                    for branch in branches:
                        self.active.pop(branch, None)
            done.set()
            self.publish("job", dict(box, kind=kind, worktree=worktree_id), keep=True)
            self.publish("run", self.run_state())
            self.publish("worktrees", {})

        threading.Thread(target=run, daemon=True).start()
        self.publish("run", self.run_state())
        return done.wait(patience), box

    def shut_down(self, timeout: float = 20) -> None:
        if self.busy or self.jobs:
            try:
                self.stop()
            except ApiError:
                pass  # запуск кончился сам между проверкой и остановкой
        if self.thread:
            self.thread.join(timeout)
        deadline = time.monotonic() + timeout
        while self.jobs and time.monotonic() < deadline:
            time.sleep(0.05)


class Workspace:
    """Всё состояние демона."""

    def __init__(self) -> None:
        self.hub = Hub()
        self.registry = Registry()
        self.telemetry = Telemetry()
        self.started_at = time.time()
        self._sessions: Dict[str, Session] = {}
        self._lock = threading.Lock()
        self._cooldowns = self._cooldown_key()
        self._closing = threading.Event()

    def session(self, project_id: str) -> Session:
        with self._lock:
            if project_id not in self._sessions:
                row = next((row for row in self.registry.all() if row["id"] == project_id), None)
                if not row:
                    raise ApiError(404, "unknown_project", "There is no such project.")
                self._sessions[project_id] = Session(row, self.hub)
            return self._sessions[project_id]

    def sessions(self) -> List[Session]:
        return [self.session(row["id"]) for row in self.registry.all()]

    def add_project(self, path: str, init: bool, lang: Optional[str]) -> Session:
        folder = Path(path).expanduser()
        if not folder.is_absolute():
            raise ApiError(400, "bad_path", "Give the full path of the project folder.")
        if not folder.is_dir():
            raise ApiError(404, "no_folder", "There is no such folder: %s" % folder)
        if folder.resolve() == Path.home().resolve() or folder.resolve().parent == folder.resolve():
            raise ApiError(400, "bad_path", "Choose a project folder, not the whole home folder or disk.")
        row = self.registry.add(folder)
        session = self.session(row["id"])
        if init:
            project_init.create_files(session.path, False, lang or "en")
        self.hub.publish("projects", {})
        return session

    def remove_project(self, project_id: str) -> None:
        """Убирает из списка. Файлы на диске не трогает."""
        session = self.session(project_id)
        if session.busy or session.jobs:
            raise ApiError(409, "already_running", "Stop the project first.")
        self.registry.remove(project_id)
        with self._lock:
            self._sessions.pop(project_id, None)
        self.hub.publish("projects", {})

    def agent_rows(self) -> List[Dict[str, Any]]:
        cooldowns = CooldownStore().active()
        return [dict(row, cooldown=cooldowns.get(row["name"])) for row in agents.overview()]

    def state(self) -> Dict[str, Any]:
        """Главный экран одним запросом. Сломанный конфиг не должен прятать проекты."""
        result: Dict[str, Any] = {
            "started_at": self.started_at, "projects": [session.summary() for session in self.sessions()],
            "agents": [], "usage": None, "errors": []}
        try:
            result["agents"] = self.agent_rows()
        except VibeError as exc:
            result["errors"].append(str(exc))
        try:
            result["usage"] = self.telemetry.summary(days=7)
        except VibeError as exc:
            result["errors"].append(str(exc))
        return result

    # --- фоновые наблюдения

    def watch(self) -> None:
        """Раз в секунду: правки файлов, кулдауны, изменения конфига."""
        config_stamp: Any = None
        while not self._closing.wait(1):
            try:
                for session in self.sessions():
                    session.check_files()
                self._check_cooldowns()
                stamp = _stamp(config_path())
                if config_stamp is not None and stamp != config_stamp:
                    self.hub.publish("config", {})
                config_stamp = stamp
            except Exception:
                traceback.print_exc()  # наблюдение не должно прекращаться из-за одной ошибки

    def _check_cooldowns(self) -> None:
        key = self._cooldown_key()
        if key != self._cooldowns:
            self.hub.publish("cooldowns", CooldownStore().active())
        self._cooldowns = key

    @staticmethod
    def _cooldown_key() -> Any:
        """Меняется и от записи в файл, и от того, что срок истёк сам."""
        return _stamp(state_path()), sorted(CooldownStore().active())

    def close(self) -> None:
        self._closing.set()
        with self._lock:
            sessions = list(self._sessions.values())
        workers = [threading.Thread(target=session.shut_down) for session in sessions]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.hub.close()


def _stamp(path: Path) -> Any:
    try:
        info = path.stat()
        return info.st_mtime_ns, info.st_size
    except OSError:
        return 0


def _version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
