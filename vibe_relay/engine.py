"""Движок эстафеты: выбирает задачу и агента, запускает, проверяет, передаёт дальше.

Ничего не печатает сам. Всё происходящее уходит в sink событиями, поэтому один и
тот же движок работает и в терминале, и в демоне десктоп-приложения.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import gitops, handoff, proc, qa, runner, telemetry
from .events import AgentEvent, Notice, Sink
from .i18n import project_language, t
from .limits import LimitHit
from .project_config import QaPlan, load_qa_plan
from .store import CooldownStore, ProjectLock, VibeError, clock_time, config_path, split_command
from .tasks import Task, is_completed, load_tasks, newly_closed, open_tasks, reopen, waiting_for

# Итоги запуска
DONE = "done"  # открытых задач для CLI не осталось
LIMIT = "limit"  # выполнено --max-tasks
BLOCKED = "blocked"  # все агенты на кулдауне
UNAVAILABLE = "unavailable"  # ни один агент не запускается
FAILED = "failed"  # задача не далась за отведённые попытки
STOPPED = "stopped"  # остановил человек
WAITING = "waiting"  # оставшиеся задачи ждут ручных


class Control:
    """Пульт запущенной эстафеты: пауза, стоп, смена агента. Потокобезопасен."""

    def __init__(self, parent: Optional[Control] = None) -> None:
        self._parent = parent  # общий пульт параллельного запуска
        self._changed = threading.Condition()
        self._stop = False
        self._paused = False
        self._switch: Optional[str] = None

    def stop(self) -> None:
        with self._changed:
            self._stop = True
            self._changed.notify_all()

    def pause(self) -> None:
        with self._changed:
            self._paused = True

    def resume(self) -> None:
        with self._changed:
            self._paused = False
            self._changed.notify_all()

    def switch(self, agent: str) -> None:
        with self._changed:
            self._switch = agent
            self._paused = False
            self._changed.notify_all()

    @property
    def stopped(self) -> bool:
        return self._stop or (self._parent is not None and self._parent.stopped)

    @property
    def paused(self) -> bool:
        return self._paused or (self._parent is not None and self._parent.paused)

    def interrupt(self) -> Optional[str]:
        """Причина прервать работающего агента или None."""
        return "stop" if self.stopped else ("switch" if self._switch else None)

    def interrupt_checks(self) -> Optional[str]:
        """Проверки прерывает только остановка: смена агента подождёт их конца."""
        return "stop" if self.stopped else None

    def take_switch(self) -> Optional[str]:
        with self._changed:
            agent, self._switch = self._switch, None
            return agent

    def wait_while_paused(self) -> None:
        with self._changed:
            while self.paused and not self.stopped:
                self._changed.wait(0.5)

    def sleep(self, seconds: float) -> None:
        """Ждёт до срока, остановки или смены агента."""
        deadline = time.monotonic() + seconds
        with self._changed:
            while not self.stopped and not self._switch:
                left = deadline - time.monotonic()
                if left <= 0:
                    return
                self._changed.wait(min(left, 0.5))


@dataclass
class RunOptions:
    cooldown_min: Optional[float] = None
    max_tasks: Optional[int] = None
    qa: bool = True
    wait: bool = False  # дождаться конца кулдауна вместо остановки
    only_task: Optional[str] = None  # id единственной задачи
    agent: Optional[str] = None  # с какого агента начать
    notes: List[str] = field(default_factory=list)  # добавить в первый промпт
    branch: str = ""  # ветка рабочей копии при параллельном запуске
    main_project: Optional[Path] = None  # к какому проекту отнести расход рабочей копии


@dataclass
class Outcome:
    status: str
    completed: int = 0
    task: Optional[Task] = None
    tasks: List[Task] = field(default_factory=list)
    manual: List[Task] = field(default_factory=list)
    waits: Dict[str, float] = field(default_factory=dict)  # агент -> конец кулдауна
    reason: str = ""
    agent: str = ""  # кто закрыл последнюю задачу
    qa: Optional[qa.QaReport] = None


@dataclass
class _Attempts:
    """Счётчики текущей задачи. Обнуляются, когда она закрыта."""

    task_id: str = ""
    failures: int = 0
    qa_failures: int = 0
    failed_agents: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    plan: Optional[QaPlan] = None  # проверки, действовавшие до начала задачи
    checked: bool = False  # проверки этой задачи уже запускались


class Engine:
    def __init__(self, config: Dict[str, Any], project: Path, options: Optional[RunOptions] = None,
                 sink: Optional[Sink] = None, control: Optional[Control] = None) -> None:
        self.config = config
        self.project = Path(project)
        self.options = options or RunOptions()
        self.control = control or Control()
        self.store = CooldownStore()
        self.tasks_path = self.project / "TASKS.md"
        self.handoff_path = self.project / "HANDOFF.md"
        self.agents: Dict[str, Dict[str, Any]] = config["agents"]
        self.manual_tags = set(config["manual_tags"])
        self.cooldown_min: float = self.options.cooldown_min or config["cooldown_min"]
        self.unavailable: Dict[str, str] = {}  # агент -> почему его нельзя запустить
        self._sink = sink or (lambda event: None)
        self._task: Optional[Task] = None
        self._run_id = ""
        self._last_agent = ""
        self._last_qa: Optional[qa.QaReport] = None
        self.telemetry = telemetry.Telemetry()
        self._telemetry_failed = False

    # --- события

    def emit(self, event: Any) -> None:
        if self._task:
            event.task = event.task or self._task.label
            event.task_id = event.task_id or self._task.id
        event.branch = event.branch or self.options.branch
        if isinstance(event, AgentEvent):
            event.run_id = event.run_id or self._run_id
        self._sink(event)

    def note(self, code: str, level: str = "info", /, **params: Any) -> None:
        safe = {name: value if isinstance(value, (int, float, str)) else str(value) for name, value in params.items()}
        self.emit(Notice(code, t(code, **params), level, safe))

    # --- выбор агента

    def order_for(self, task: Task) -> List[str]:
        routing = self.config["routing"]
        return list(routing.get(task.tag) or routing.get("default") or list(self.agents))

    def choose(self, task: Task, cooldowns: Dict[str, Any], avoid: Sequence[str] = ()) -> Optional[str]:
        """Первый доступный агент по приоритету тега. avoid: уже не справились."""
        ready = [name for name in self.order_for(task) if name not in cooldowns and name not in self.unavailable]
        fresh = [name for name in ready if name not in avoid]
        return (fresh or ready or [None])[0]  # type: ignore[list-item]

    def explain(self, task: Task, agent: str, cooldowns: Dict[str, Any], avoid: Sequence[str] = ()) -> str:
        order = self.order_for(task)
        reasons = []
        for name in order[: order.index(agent)] if agent in order else []:
            if name in cooldowns:
                reasons.append(t("why.cooldown", agent=name))
            elif name in self.unavailable:
                reasons.append(t("why.unavailable", agent=name, reason=self.unavailable[name]))
            elif name in avoid:
                reasons.append(t("why.failed", agent=name))
        return " (%s)" % "; ".join(reasons) if reasons else ""

    def find_agents(self) -> None:
        self.unavailable = {
            name: t("agent.not_found", name=split_command(agent["command"])[0])
            for name, agent in self.agents.items()
            if not runner.agent_executable(agent)
        }

    def split(self, tasks: Sequence[Task]) -> Tuple[List[Task], List[Task]]:
        """(для CLI-агентов, для человека)."""
        pending = open_tasks(tasks)
        manual = [task for task in pending if task.tag in self.manual_tags]
        return [task for task in pending if task.tag not in self.manual_tags], manual

    # --- основной цикл

    def run(self) -> Outcome:
        if not self.tasks_path.exists():
            raise VibeError(t("run.no_tasks_file"))
        lock = ProjectLock(runner.make_log_dir(self.project) / "run.lock")
        if not lock.acquire():
            raise VibeError(t("run.locked"))
        try:
            return self._run()
        except proc.Interrupted:
            return self._stopped()
        finally:
            lock.release()
            self._task = None

    def _stopped(self) -> Outcome:
        self.note("run.interrupted", "warn")
        return Outcome(STOPPED, task=self._task)

    def _run(self) -> Outcome:
        self.find_agents()
        if len(self.unavailable) == len(self.agents):
            raise VibeError(t("agent.none_found", reasons="; ".join(self.unavailable.values()), path=config_path()))
        completed = 0
        state = _Attempts(notes=list(self.options.notes))
        forced = self.options.agent
        while True:
            self._task = None
            self._pause_if_asked()
            if self.control.stopped:
                return self._stopped()
            tasks = load_tasks(self.tasks_path)
            auto, manual = self.split(tasks)
            if self.options.only_task:
                auto = [task for task in open_tasks(tasks) if task.id == self.options.only_task]
                if not auto and not completed:
                    raise VibeError(t("run.task_missing", id=self.options.only_task))
            if not auto:
                return Outcome(DONE, completed, tasks=tasks, manual=[] if self.options.only_task else manual,
                               agent=self._last_agent, qa=self._last_qa)
            ready = [task for task in auto if self.options.only_task or not waiting_for(task, tasks)]
            if not ready:
                for task in auto:
                    self.note("run.waits_for", "dim", task=task.label, what=", ".join(waiting_for(task, tasks)))
                return Outcome(WAITING, completed, auto[0], tasks, manual)
            if self.options.max_tasks and completed >= self.options.max_tasks:
                self.note("run.max_tasks", "good", done=completed, left=len(auto))
                return Outcome(LIMIT, completed, tasks=tasks, manual=manual, agent=self._last_agent, qa=self._last_qa)
            task = ready[0]
            self._task = task
            if state.task_id != task.id:
                state = _Attempts(task.id, notes=state.notes, failures=state.failures,
                                  failed_agents=state.failed_agents)
            cooldowns = self.store.active()
            forced = self.control.take_switch() or forced
            agent = self._forced(forced, cooldowns) or self.choose(task, cooldowns, state.failed_agents)
            forced = None
            if not agent:
                blocked = self._blocked(task, cooldowns, completed)
                if blocked:
                    return blocked
                continue
            finished = self._attempt(task, tasks, agent, cooldowns, state)
            if finished is None:
                continue
            if finished:
                completed += 1
                state = _Attempts()
                continue
            if self.control.stopped:
                return self._stopped()
            return Outcome(FAILED if len(self.unavailable) < len(self.agents) else UNAVAILABLE,
                           completed, task, tasks, manual, reason=state.notes[-1] if state.notes else "")

    def _pause_if_asked(self) -> None:
        if self.control.paused and not self.control.stopped:
            self.note("run.paused", "warn")
            self.control.wait_while_paused()
            if not self.control.stopped:
                self.note("run.resumed", "dim")

    def _forced(self, agent: Optional[str], cooldowns: Dict[str, Any]) -> Optional[str]:
        """Агент, которого назвал человек: если он не может работать, решает обычный порядок."""
        if agent in self.agents and agent not in self.unavailable and agent not in cooldowns:
            return agent
        return None

    def _blocked(self, task: Task, cooldowns: Dict[str, Any], completed: int) -> Optional[Outcome]:
        """Работать некому. None, если дождались и можно продолжать."""
        waits = {name: float(cooldowns[name]["until"]) for name in self.order_for(task) if name in cooldowns}
        if self.options.wait and waits:
            until = min(waits.values())
            self.note("run.waiting", "warn", until=clock_time(until))
            self._wait_until(until + 1, set(waits))
            return None
        return Outcome(BLOCKED if waits else UNAVAILABLE, completed, task, waits=waits)

    def _wait_until(self, moment: float, agents: Set[str]) -> None:
        """Waits for a cooldown to end. Goes on at once if the cooldown of one of the agents is removed by hand.

        It watches the clock on the wall: the monotonic one stands still while a laptop sleeps.
        """
        while time.time() < moment and not self.control.interrupt() and agents <= set(self.store.active()):
            self.control.sleep(min(1.0, moment - time.time()))

    # --- одна попытка

    def _attempt(self, task: Task, tasks: List[Task], agent: str, cooldowns: Dict[str, Any],
                 state: _Attempts) -> Optional[bool]:
        """True: задача закрыта. False: пора остановиться. None: продолжать цикл."""
        self._run_id = uuid.uuid4().hex[:12]
        self.note("run.header", "title", task=task.label, agent=agent,
                  why=self.explain(task, agent, cooldowns, state.failed_agents))
        self.take_snapshot()
        memory = qa.QaMemory(runner.make_log_dir(self.project))
        gate = self.options.qa and self.config["qa"]["enabled"]
        if gate and state.plan is None:
            state.plan = load_qa_plan(self.project, self.config["qa"])
            state.checked = memory.get(task) is not None
        before_handoff = self.handoff_bytes()
        prompt = handoff.build_prompt(task, self.project, agent, self._notes(task, state, memory if gate else None))
        patterns = (self.config["limit_patterns"], self.config["limit_patterns_strict"])
        timeout = self.config["agent_timeout_min"] * 60 or None
        idle = (self.agents[agent].get("idle_timeout_min") or 0) * 60 or None
        try:
            result = runner.run_agent(
                agent, self.agents[agent], task, prompt, self.project, patterns,
                lambda: self.is_done(task, tasks), self.emit, self.control.interrupt, timeout, idle)
        except runner.AgentLaunchError as exc:
            self.unavailable[agent] = str(exc)
            self.note("why.unavailable", "bad", agent=agent, reason=str(exc))
            return False if len(self.unavailable) == len(self.agents) else None

        log_name = result.log_path.relative_to(self.project).as_posix()
        if result.interrupted == "stop":
            self.record(task, agent, result, telemetry.STOPPED)
            return False
        if result.interrupted == "switch":
            self.record(task, agent, result, telemetry.STOPPED)
            return self._switched(task, agent, state, before_handoff, log_name)
        if result.hit:
            self._cool_down(agent, result.hit)
        if self.is_done(task, tasks):
            return self._closed(task, tasks, agent, state, result, memory if gate else None, before_handoff, log_name)
        self.record(task, agent, result, telemetry.LIMIT if result.hit else telemetry.ERROR)
        if result.hit:
            # Лимит не вина агента: попытка не засчитывается.
            if self.handoff_bytes() == before_handoff:
                self.auto_entry(agent, task, "entry.limit", "entry.limit_next", log_name)
            state.notes = [self._project_text("note.limit", agent=agent)]
            return None
        return self._not_closed(task, agent, state, result, before_handoff, log_name)

    def _notes(self, task: Task, state: _Attempts, memory: Optional[qa.QaMemory]) -> List[str]:
        """Что агент должен знать о прошлых попытках. Лог проверок идёт последним."""
        notes = list(state.notes)
        failure = memory.get(task) if memory else None
        if failure:
            notes.append("%s\n\n%s" % (self._project_text("note.qa", agent=failure.get("agent", "?")),
                                       handoff.fenced(str(failure.get("text", "")))))
        return notes

    def _project_text(self, code: str, /, **params: Any) -> str:
        return t(code, project_language(self.project), **params)

    def _cool_down(self, agent: str, hit: LimitHit) -> None:
        until = hit.cooldown_until(time.time(), self.cooldown_min)
        self.store.set(agent, until, hit.line)
        self.emit(AgentEvent("rate_limit", agent, hit.line, {"until": until, "exact": hit.until is not None}))
        self.note("run.limit", "warn", agent=agent, line=hit.line)
        self.note("run.cooldown_exact" if hit.until else "run.cooldown_default", "warn", until=clock_time(until))

    def _switched(self, task: Task, agent: str, state: _Attempts, before_handoff: Optional[bytes],
                  log_name: str) -> Optional[bool]:
        target = self.control.take_switch() or ""
        self.note("run.switch", "warn", old=agent, new=target)
        self.options.agent = None
        if self.handoff_bytes() == before_handoff:
            self.auto_entry(agent, task, "entry.failed", "entry.limit_next", log_name,
                            reason=self._project_text("note.switched", agent=agent))
        state.notes = [self._project_text("note.switched", agent=agent)]
        state.failed_agents = [name for name in state.failed_agents if name != target]
        self.control.switch(target)  # следующий круг цикла начнёт именно с него
        return None

    def _closed(self, task: Task, tasks: List[Task], agent: str, state: _Attempts, result: runner.RunResult,
                memory: Optional[qa.QaMemory], before_handoff: Optional[bytes], log_name: str) -> Optional[bool]:
        """Агент отметил [x]. Последнее слово за проверками."""
        report = None
        first_check = not state.checked
        if memory and state.plan:
            try:
                report = self._gate(agent, state.plan, log_name)
            except BaseException:
                # Остановили посреди проверок: непроверенная отметка не должна остаться.
                reopen(self.tasks_path, newly_closed(tasks, load_tasks(self.tasks_path)))
                self.record(task, agent, result, telemetry.STOPPED)
                raise
            state.checked = state.checked or report.status != "skipped"
            if report.status == "failed":
                self.record(task, agent, result, telemetry.QA_FAILED, report, first_check)
                return self._rejected(task, tasks, agent, state, memory, report, log_name)
            memory.forget(task)
        self.record(task, agent, result, telemetry.SUCCESS, report, first_check)
        self._last_agent, self._last_qa = agent, report
        self.note("run.closed", "good", task=task.label)
        if self.handoff_bytes() == before_handoff:
            self.note("run.auto_entry", "warn", agent=agent)
            checks = None
            if report and report.status == "passed":
                checks = self._project_text("entry.qa_passed", checks=report.names())
            self.auto_entry(agent, task, "entry.closed", "entry.closed_next", log_name, checks=checks)
        return True

    def _gate(self, agent: str, plan: QaPlan, log_name: str) -> qa.QaReport:
        current = load_qa_plan(self.project, self.config["qa"])
        if plan.checks and current.commands() != plan.commands():
            self.note("qa.changed", "warn")
        elif not plan.checks:
            plan = current  # агент только что описал проверки: ими и проверяем
        log_path = self.project / (log_name[: -len(".log")] + ".qa.log")
        report = qa.run_checks(plan, self.project, agent, self.emit, log_path, self.control.interrupt_checks)
        if report.status == "passed":
            self.emit(AgentEvent("qa_status", agent, t("qa.verdict_passed", n=len(report.results)),
                                 {"status": "passed", "verdict": True}))
        return report

    def _rejected(self, task: Task, tasks: List[Task], agent: str, state: _Attempts, memory: qa.QaMemory,
                  report: qa.QaReport, log_name: str) -> Optional[bool]:
        """Проверки упали: отметка снимается, лог уходит в журнал и следующему агенту."""
        reopen(self.tasks_path, newly_closed(tasks, load_tasks(self.tasks_path)))
        memory.remember(task, agent, report)
        lang = project_language(self.project)
        handoff.add_entry(
            self.handoff_path, t("entry.qa_author", lang), task.label,
            [(t("entry.done", lang), t("entry.qa_failed", lang, agent=agent)),
             (t("entry.checks", lang), t("run.reason_qa", lang, checks=report.names(only_failed=True))),
             (t("entry.next", lang), t("entry.qa_next", lang)),
             (t("entry.log", lang), log_name[: -len(".log")] + ".qa.log")],
            report.failure_text())
        self.emit(AgentEvent("qa_status", agent, t("qa.verdict_failed"), {
            "status": "failed", "verdict": True, "failed": [item.name for item in report.failed]}))
        state.qa_failures += 1
        state.notes = []
        if agent not in state.failed_agents:
            state.failed_agents.append(agent)
        if state.qa_failures > self.config["qa"]["max_fix_attempts"]:
            self.note("qa.gave_up", "bad", n=state.qa_failures)
            self.note("run.gave_up_hint")
            state.notes = [t("run.reason_qa", checks=report.names(only_failed=True))]
            return False
        return None

    def _not_closed(self, task: Task, agent: str, state: _Attempts, result: runner.RunResult,
                    before_handoff: Optional[bytes], log_name: str) -> Optional[bool]:
        state.failures += 1
        state.failed_agents.append(agent)
        params: Dict[str, Any]
        if result.interrupted == "timeout":
            code, params = "run.reason_timeout", {}
        elif result.interrupted == "idle":
            code, params = "run.reason_idle", {}
        elif result.exit_code:
            code, params = "run.reason_exit", {"code": result.exit_code}
        else:
            code, params = "run.reason_unmarked", {}
        reason = self._project_text(code, **params)
        self.note("run.not_closed", "warn", reason=t(code, **params), log=log_name)
        if self.handoff_bytes() == before_handoff:
            self.auto_entry(agent, task, "entry.failed", "entry.failed_next", log_name, reason=reason)
        if state.failures >= self.config["max_attempts"]:
            self.note("run.gave_up", "bad", n=state.failures)
            self.note("run.gave_up_hint")
            state.notes = [t(code, **params)]
            return False
        state.notes = [self._project_text("note.failed", agent=agent, reason=reason)]
        return None

    def record(self, task: Task, agent: str, result: runner.RunResult, status: str,
               report: Optional[qa.QaReport] = None, first_check: bool = False) -> None:
        """Пишет расход в базу. Сбой базы не должен останавливать работу."""
        telemetry.estimate_cost(result.usage, self.agents[agent].get("prices"))
        checked = report if report and report.status != "skipped" else None
        checks = [{"name": item.name, "command": item.command, "exit_code": item.exit_code,
                   "duration_ms": item.duration_ms, "status": "passed" if item.ok else "failed"}
                  for item in checked.results] if checked else []
        try:
            self.telemetry.record(telemetry.Attempt(
                id=self._run_id, project=str((self.options.main_project or self.project).resolve()),
                branch=self.options.branch, task_key=task.key, task_label=task.label, tag=task.tag or "", agent=agent,
                started_at=result.started_at, duration_ms=result.duration_ms, status=status,
                exit_code=result.exit_code, usage=result.usage, qa_status=checked.status if checked else "",
                qa_first=bool(checked and first_check), checks=checks))
        except (sqlite3.Error, OSError) as exc:
            if not self._telemetry_failed:
                self._telemetry_failed = True
                self.note("stats.write_failed", "warn", path=self.telemetry.path, error=exc)

    # --- файлы проекта

    def is_done(self, task: Task, before: Sequence[Task]) -> bool:
        try:
            return is_completed(task, before, load_tasks(self.tasks_path))
        except OSError:
            return False

    def handoff_bytes(self) -> Optional[bytes]:
        try:
            return self.handoff_path.read_bytes()
        except OSError:
            return None

    def take_snapshot(self) -> None:
        if not gitops.is_repo(self.project):
            return
        commit, secrets = gitops.snapshot(self.project)
        if commit:
            self.note("git.snapshot", "dim", commit=commit)
        if secrets:
            self.note("git.secrets", "warn", names=", ".join(secrets[:5]))

    def auto_entry(self, agent: str, task: Task, status: str, next_step: str, log_name: str,
                   reason: str = "", checks: Optional[str] = None) -> None:
        lang = project_language(self.project)
        files = t("entry.no_git", lang)
        if gitops.is_repo(self.project):
            names = gitops.changed_files(self.project)
            files = ", ".join(names[:20]) + (t("entry.more_files", lang, n=len(names) - 20) if len(names) > 20 else "")
            files = files or t("entry.no_changes", lang)
        handoff.add_entry(
            self.handoff_path, t("entry.author", lang, agent=agent), task.label,
            [(t("entry.done", lang), t(status, lang, reason=reason)),
             (t("entry.files", lang), files),
             (t("entry.checks", lang), checks or t("entry.unknown", lang)),
             (t("entry.next", lang), t(next_step, lang, agent=agent)),
             (t("entry.log", lang), log_name)])
