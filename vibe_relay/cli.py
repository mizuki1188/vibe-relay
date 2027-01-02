"""Команды vibe."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import (
    __version__,
    agents,
    engine,
    gitops,
    handoff,
    i18n,
    project_init,
    runner,
    server,
    telemetry,
    terminal,
    ui,
    worktree_manager,
)
from .adapters import PRESETS
from .events import Event, Notice
from .i18n import t
from .limits import LimitDetector, LimitHit
from .project_config import load_qa_plan
from .store import (
    CooldownStore,
    VibeError,
    clock_time,
    config_path,
    load_config,
    read_user_config,
    split_command,
    state_path,
)
from .tasks import KNOWN_TAGS, Task, count_open_by_tag, load_tasks, open_tasks, read_text, waiting_for

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_COOLDOWN = 3
EXIT_INTERRUPTED = 130

# Настоящие сообщения CLI: на них --simulate-limit проверяет детектор.
SAMPLE_LIMIT_OUTPUT = {
    "claude": "You've hit your session limit · resets in 2h 15m",
    "codex": "ERROR: You've hit your usage limit. Upgrade to Pro or try again in 1 hour 5 minutes.",
    "antigravity": "Individual quota reached. Resets in 2h39m52s.",
}


# ---------------------------------------------------------------- init


def cmd_init(args: argparse.Namespace) -> int:
    project = Path.cwd()
    for line in project_init.create_files(project, args.force, i18n.language()):
        ui.say(line.text, line.style)
    load_config()
    ui.say(t("init.next"))
    ui.say(t("init.config", path=config_path()), "dim")
    return EXIT_OK


# ---------------------------------------------------------------- run


def show_event(event: Event) -> None:
    if isinstance(event, Notice) and event.code == "run.header":
        ui.say()
        ui.rule(event.text)
        return
    terminal.show(event)


def cmd_run(args: argparse.Namespace) -> int:
    config = load_config(create=not args.dry_run)
    project = Path.cwd()
    simulate: List[str] = []
    if args.simulate_limit:
        if not args.dry_run:
            raise VibeError(t("plan.need_dry_run"))
        simulate = _agent_names(args.simulate_limit, config)
    options = engine.RunOptions(cooldown_min=args.cooldown_min, max_tasks=args.max_tasks, qa=not args.no_qa,
                                wait=args.wait)
    if args.auto_merge and not args.parallel:
        raise VibeError(t("cli.auto_merge_alone"))
    if args.parallel:
        if args.dry_run:
            raise VibeError(t("cli.parallel_dry"))
        return _run_parallel(config, project, args.parallel, options, args.auto_merge)
    relay = engine.Engine(config, project, options, show_event)
    if args.dry_run:
        return Plan(relay, simulate).show()
    restore = _raise_on_terminate()
    try:
        outcome = relay.run()
    except KeyboardInterrupt:
        ui.say(t("run.interrupted"), "yellow")
        return EXIT_INTERRUPTED
    finally:
        restore()
    return report(relay, outcome)


def show_branch_event(event: Event) -> None:
    """Параллельный вывод: каждая строка подписана задачей."""
    name = event.branch.rpartition("/")[2]
    for text, style in terminal.lines(event):
        for line in text.strip("\n").split("\n"):
            ui.say("[%s] %s" % (name, line) if name else line, style)


def _run_parallel(config: Dict[str, Any], project: Path, workers: int, options: engine.RunOptions,
                  auto_merge: bool) -> int:
    manager = worktree_manager.WorktreeManager(config, project, show_branch_event)
    restore = _raise_on_terminate()
    try:
        outcome = worktree_manager.run_parallel(manager, workers, options, auto_merge)
    except KeyboardInterrupt:
        ui.say(t("run.interrupted"), "yellow")
        return EXIT_INTERRUPTED
    finally:
        restore()
    ui.say(t("tree.summary", merged=len(outcome.merged), ready=len(outcome.finished), failed=len(outcome.failed)), "bold")
    if outcome.finished or outcome.failed:
        ui.say(t("tree.next"))
    for task in outcome.waiting:
        ui.say(t("run.waits_for", task=task.label,
                 what=", ".join(waiting_for(task, load_tasks(project / "TASKS.md")))), "dim")
    if outcome.status == engine.BLOCKED:
        relay = engine.Engine(config, project)
        auto, _ = relay.split(load_tasks(relay.tasks_path))
        return all_blocked(relay, auto[0], outcome.waits) if auto else EXIT_COOLDOWN
    if outcome.manual:
        finish(relay=engine.Engine(config, project), tasks=outcome.manual, manual=outcome.manual)
    return EXIT_ERROR if outcome.failed else EXIT_OK


def _raise_on_terminate() -> Callable[[], None]:
    """Закрытие терминала и kill останавливают агента так же, как Ctrl+C."""
    previous: Dict[int, Any] = {}

    def interrupt(_number: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        number = getattr(signal, name, None)
        if number is not None:
            previous[number] = signal.signal(number, interrupt)

    def restore() -> None:
        for number, handler in previous.items():
            signal.signal(number, handler)

    return restore


def report(relay: engine.Engine, outcome: engine.Outcome) -> int:
    """Итог запуска словами и кодом выхода."""
    if outcome.status in (engine.DONE, engine.WAITING):
        if outcome.status == engine.WAITING:
            ui.say(t("end.waiting_deps", n=len(relay.split(outcome.tasks)[0])), "yellow")
        return finish(relay, outcome.tasks, outcome.manual, quiet=outcome.status == engine.WAITING)
    if outcome.status == engine.LIMIT:
        return EXIT_OK
    if outcome.status in (engine.BLOCKED, engine.UNAVAILABLE) and outcome.task:
        return all_blocked(relay, outcome.task, outcome.waits)
    if outcome.status == engine.STOPPED:
        return EXIT_INTERRUPTED
    return EXIT_ERROR


def finish(relay: engine.Engine, tasks: Sequence[Task], manual: Sequence[Task], dry: bool = False,
           quiet: bool = False) -> int:
    if not manual:
        if not tasks:
            ui.say(t("end.no_tasks"), "yellow")
        elif not quiet:
            ui.say(t("end.all_done"), "green")
        return EXIT_OK
    if not quiet:
        ui.say(t("end.manual", n=len(manual)), "cyan")
    for task in manual:
        ui.say(t("end.manual_item", task=task.label))
    show_antigravity_prompt(relay.project, manual[0], dry)
    return EXIT_OK


def all_blocked(relay: engine.Engine, task: Task, waits: Dict[str, float], now: Optional[float] = None,
                dry: bool = False) -> int:
    now = now or time.time()
    ui.bell()
    ui.say()
    ui.say(t("end.paused"), "alert")
    for name in relay.order_for(task):
        if name in waits:
            until = waits[name]
            ui.say(t("end.unlocks", agent=name, until=clock_time(until, now), left=ui.human_duration(until - now)),
                   "yellow")
        else:
            reason = relay.unavailable.get(name, t("end.unavailable_default"))
            ui.say(t("end.unavailable", agent=name, reason=reason), "red")
    if waits:
        # У CLI и IDE один аккаунт Google: совет уйти в IDE может привести в тот же лимит.
        code = "end.run_later_same_account" if "antigravity" in waits else "end.run_later"
        ui.say(t(code, until=clock_time(min(waits.values()), now)), "bold")
    show_antigravity_prompt(relay.project, task, dry)
    return EXIT_COOLDOWN if waits else EXIT_ERROR


def show_antigravity_prompt(project: Path, task: Task, dry: bool = False) -> None:
    prompt = handoff.build_prompt(task, project)
    ui.say(t("end.prompt_title"), "bold")
    ui.rule()
    ui.say(prompt.rstrip())
    ui.rule()
    if not dry:
        path = runner.make_log_dir(project) / "antigravity_prompt.md"
        path.write_text(prompt, encoding="utf-8")
        ui.say(t("end.prompt_file", path=path.relative_to(project).as_posix()), "dim")


class Plan:
    """dry-run: показывает весь ход эстафеты, ничего не запуская и не записывая."""

    def __init__(self, relay: engine.Engine, simulate: Sequence[str] = ()) -> None:
        self.relay = relay
        self.simulate = set(simulate)

    def show(self) -> int:
        relay = self.relay
        if not relay.tasks_path.exists():
            raise VibeError(t("run.no_tasks_file"))
        relay.find_agents()
        ui.say(t("plan.intro"), "cyan")
        missing, relay.unavailable = relay.unavailable, {}
        for text in missing.values():
            ui.say(t("plan.missing", reason=text), "yellow")
        now = time.time()
        cooldowns = relay.store.active(now)
        for name, item in cooldowns.items():
            ui.say(t("plan.cooldown", agent=name, until=clock_time(item["until"], now)), "yellow")
        tasks = load_tasks(relay.tasks_path)
        auto, manual = relay.split(tasks)
        if auto and gitops.is_repo(relay.project):
            skip = gitops.new_secrets(relay.project)
            if gitops.changed_files(relay.project, skip):
                ui.say(t("plan.snapshot"), "dim")
        gate = load_qa_plan(relay.project, relay.config["qa"])
        if auto and relay.options.qa and gate.enabled and gate.checks:
            ui.say(t("plan.checks", commands=", ".join(gate.commands())), "dim")
        limit = relay.options.max_tasks or len(auto)
        shown_prompt = False
        for number, task in enumerate(auto[:limit], 1):
            ui.say("\n%d. %s" % (number, task.label), "bold")
            while True:
                agent = relay.choose(task, cooldowns)
                if not agent:
                    waits = {name: item["until"] for name, item in cooldowns.items()}
                    return all_blocked(relay, task, waits, now, dry=True)
                command = " ".join(split_command(relay.agents[agent]["command"]))
                ui.say(t("plan.step", agent=agent, why=relay.explain(task, agent, cooldowns), command=command))
                if not shown_prompt:
                    shown_prompt = True
                    ui.rule(t("plan.prompt"))
                    ui.say(handoff.build_prompt(task, relay.project, agent).rstrip(), "dim")
                    ui.rule()
                if agent not in self.simulate:
                    break
                hit = self.simulated_hit(agent, now)
                until = hit.cooldown_until(now, relay.cooldown_min)
                cooldowns[agent] = {"until": until, "reason": hit.line}
                ui.say(t("plan.simulated", agent=agent, line=hit.line), "yellow")
                ui.say(t("plan.until", until=clock_time(until, now)), "yellow")
        if len(auto) > limit:
            return EXIT_OK
        return finish(relay, tasks, manual, dry=True)

    def simulated_hit(self, agent: str, now: float) -> LimitHit:
        config = self.relay.config
        detector = LimitDetector(config["limit_patterns"], config["limit_patterns_strict"])
        detector.feed(SAMPLE_LIMIT_OUTPUT.get(agent, "Error 429: too many requests"))
        hit = detector.finish(1, False, now)
        if not hit:
            raise VibeError(t("plan.bad_detector", agent=agent, path=config_path()))
        return hit


# ---------------------------------------------------------------- status и прочее


def cmd_status(_args: argparse.Namespace) -> int:
    config = load_config()
    project = Path.cwd()
    now = time.time()
    cooldowns = CooldownStore().active(now)
    ui.say(t("status.agents"), "bold")
    for name, agent in config["agents"].items():
        if name in cooldowns:
            item = cooldowns[name]
            ui.say(t("status.cooldown", agent=name, until=clock_time(item["until"], now),
                     left=ui.human_duration(item["until"] - now)), "yellow")
            ui.say("           %s" % item.get("reason", ""), "dim")
        elif not runner.agent_executable(agent):
            ui.say(t("status.missing", agent=name), "red")
        else:
            ui.say(t("status.ready", agent=name), "green")

    ui.say(t("status.tasks"), "bold")
    tasks_path = project / "TASKS.md"
    if tasks_path.exists():
        tasks = load_tasks(tasks_path)
        counts = count_open_by_tag(tasks)
        total = sum(counts.values())
        ui.say(t("status.counts", open=total, closed=len(tasks) - total))
        tags: List[Optional[str]] = [*KNOWN_TAGS, None]
        for tag in tags:
            if counts[tag]:
                order = config["routing"].get(tag or "default", [])
                who = "Antigravity IDE" if tag in config["manual_tags"] else " → ".join(order)
                ui.say("  %-9s %d  %s" % ("[%s]" % tag if tag else t("status.no_tag"), counts[tag], who))
        if total:
            ui.say(t("status.next", task=open_tasks(tasks)[0].label), "cyan")
    else:
        ui.say(t("status.no_tasks"), "yellow")

    ui.say(t("status.qa"), "bold")
    plan = load_qa_plan(project, config["qa"])
    if not plan.checks:
        ui.say(t("status.qa_none"), "dim")
    for check in plan.checks:
        ui.say(t("status.qa_check", name=check.name, command=check.command))

    ui.say(t("status.handoff"), "bold")
    handoff_path = project / "HANDOFF.md"
    if handoff_path.exists():
        for line in handoff.latest_entry(read_text(handoff_path)):
            ui.say("  " + line.replace("**", "").lstrip("# "))
    else:
        ui.say(t("status.no_handoff"), "yellow")
    return EXIT_OK


def _agent_names(value: str, config: Dict[str, Any]) -> List[str]:
    if value == "all":
        return list(config["agents"])
    if value not in config["agents"]:
        raise VibeError(t("agent.unknown", name=value, names=", ".join(config["agents"])))
    return [value]


def cmd_reset(args: argparse.Namespace) -> int:
    names = _agent_names(args.agent, load_config())
    removed = CooldownStore().reset(names)
    if removed:
        ui.say(t("reset.done", names=", ".join(removed)), "green")
    else:
        ui.say(t("reset.none"))
    return EXIT_OK


_AGENT_STATES = {"enabled": "agents.enabled", "disabled": "agents.disabled", "available": "agents.available"}


def _manager() -> worktree_manager.WorktreeManager:
    return worktree_manager.WorktreeManager(load_config(), Path.cwd(), show_branch_event)


def cmd_worktrees(_args: argparse.Namespace) -> int:
    manager = _manager()
    items = manager.items()
    if not items:
        ui.say(t("tree.none"))
    for item in items:
        files = manager.diff(item.id)["files"] if item.active else []
        ui.say(t("tree.row", id=item.id, status=item.status, files=len(files), task=item.task["label"],
                 added=sum(file["additions"] or 0 for file in files),
                 deleted=sum(file["deletions"] or 0 for file in files)), "dim" if not item.active else None)
        if item.error:
            ui.say("      " + item.error, "yellow")
        if item.left_out:
            ui.say("      " + t("tree.left_out", names=item.left_out_names()), "yellow")
    return EXIT_OK


_DIFF_COLORS = {"+": "green", "-": "red", "@": "cyan"}


def cmd_diff(args: argparse.Namespace) -> int:
    manager = _manager()
    for line in manager.diff(args.id)["diff"].splitlines():
        heading = line.startswith(("+++", "---", "diff "))
        ui.say(line, "bold" if heading else _DIFF_COLORS.get(line[:1]))
    item = manager.get(args.id)
    if item.left_out:
        ui.say(t("tree.left_out", names=item.left_out_names()), "yellow")
    return EXIT_OK


def cmd_merge(args: argparse.Namespace) -> int:
    manager = _manager()
    strategy = "merge" if args.keep_history else "squash"
    result = manager.merge(args.id, strategy, args.yes, drop_files=args.drop_files)
    while result.status == "needs_confirmation" and sys.stdin.isatty():
        ui.say(t("tree.confirm"), "bold")
        if sys.stdin.readline().strip().lower() not in ("y", "yes", "д", "да"):
            ui.say(t("tree.kept"))
            return EXIT_OK
        result = manager.merge(args.id, strategy, drop_files=args.drop_files)  # main may have moved meanwhile: then it asks again
    return EXIT_OK if result.status in ("merged", "needs_confirmation") else EXIT_ERROR


def cmd_send_back(args: argparse.Namespace) -> int:
    restore = _raise_on_terminate()
    try:
        outcome = _manager().send_back(args.id, args.comment)
    finally:
        restore()
    return EXIT_OK if outcome.status == engine.DONE else EXIT_ERROR


def cmd_discard(args: argparse.Namespace) -> int:
    _manager().discard(args.id)
    return EXIT_OK


def cmd_rollback(args: argparse.Namespace) -> int:
    _manager().rollback(args.id)
    return EXIT_OK


def cmd_agents(args: argparse.Namespace) -> int:
    load_config()
    if args.action == "list":
        for item in agents.overview():
            where = (t("agents.found", path=item["executable"]) if item["executable"]
                     else t("agents.not_installed", command=item["install"] or split_command(item["config"]["command"])[0]))
            style = {"enabled": "green" if item["executable"] else "yellow"}.get(item["state"], "dim")
            ui.say(t("agents.row", name=item["name"], state=t(_AGENT_STATES[item["state"]]), where=where), style)
        ui.say(t("agents.hint"), "dim")
        return EXIT_OK
    if not args.name:
        raise VibeError(t("cli.agents_need_name", action=args.action, names="|".join(PRESETS)))
    if args.action == "enable":
        agents.enable(args.name)
        ui.say(t("agents.enable_done", name=args.name, path=config_path()), "green")
    else:
        agents.disable(args.name)
        ui.say(t("agents.disable_done", name=args.name), "yellow")
    return EXIT_OK


def cmd_daemon(args: argparse.Namespace) -> int:
    found = server.running_daemon()
    if found:
        raise VibeError(t("daemon.already", port=found["port"]))
    try:
        server.run_daemon(args.port, args.allow_origin, args.any_port, args.exit_with_stdin)
    except OSError as exc:
        raise VibeError(t("daemon.port_busy", port=args.port, error=exc)) from exc
    return EXIT_OK


def cmd_stats(args: argparse.Namespace) -> int:
    project = str(Path(args.project).expanduser().resolve()) if args.project else None
    data = telemetry.Telemetry().summary(project, args.days)
    if args.json:
        ui.say(json.dumps(data, ensure_ascii=False, indent=2))
        return EXIT_OK
    ui.say(t("stats.title", start=data["from"], end=data["to"]), "bold")
    totals = data["totals"]
    if not totals["attempts"]:
        ui.say(t("stats.empty"))
        return EXIT_OK
    ui.say(t("stats.by_project"), "bold")
    names = _short_paths([row["project"] for row in data["by_project"]])
    rows = [_project_row(names[row["project"]], row) for row in data["by_project"]]
    if len(rows) > 1:
        rows.append(_project_row(t("stats.total"), totals))
    _show_table([t("stats.project"), t("stats.closed"), t("stats.runs"), t("stats.input"), t("stats.output"),
                 t("stats.cache"), t("stats.cost"), t("stats.time")], rows)
    ui.say(t("stats.by_agent"), "bold")
    _show_table([t("stats.agent"), t("stats.success"), t("stats.closed"), t("stats.qa_failed"), t("stats.limits"),
                 t("stats.runs"), t("stats.input"), t("stats.output"), t("stats.cost")],
                [_agent_row(row) for row in data["by_agent"]])
    if totals["qa_first"]:
        ui.say(t("stats.first_pass", rate=telemetry.percent(totals["first_pass_rate"]),
                 passed=totals["qa_first_passed"], n=totals["qa_first"]))
    if totals["estimated_cost"]:
        ui.say(t("stats.legend_estimated"), "dim")
    if totals["cost_usd"] is not None and totals["without_cost"]:
        ui.say(t("stats.legend_partial"), "dim")
    return EXIT_OK


def _show_table(header: List[str], rows: List[List[str]]) -> None:
    for line in telemetry.table(header, rows):
        ui.say("  " + line)


def _project_row(name: str, row: Dict[str, Any]) -> List[str]:
    number = telemetry.short_number
    cached = [row[key] for key in ("cache_read_tokens", "cache_write_tokens") if row[key] is not None]
    return [name, str(row["closed"]), str(row["attempts"]), number(row["input_tokens"]), number(row["output_tokens"]),
            number(sum(cached) if cached else None), telemetry.money(row), ui.human_duration(row["duration_ms"] / 1000)]


def _agent_row(row: Dict[str, Any]) -> List[str]:
    number = telemetry.short_number
    return [row["agent"], telemetry.percent(row["success_rate"]), str(row["closed"]), str(row["qa_failed"]),
            str(row["limits"]), str(row["attempts"]), number(row["input_tokens"]), number(row["output_tokens"]),
            telemetry.money(row)]


def _short_paths(paths: Sequence[str]) -> Dict[str, str]:
    """Имя папки, а у тёзок полный путь."""
    names = [Path(path).name or path for path in paths]
    return {path: name if names.count(name) == 1 else path for path, name in zip(paths, names)}


def cmd_worktree(args: argparse.Namespace) -> int:
    project = Path.cwd()
    target, created = gitops.add_worktree(project, args.branch_name)
    ui.say(t("worktree.done_new" if created else "worktree.done_old", branch=args.branch_name), "green")
    ui.say(t("worktree.open"))
    ui.say(str(target), "bold")
    missing = [name for name in ("AGENTS.md", "TASKS.md", "HANDOFF.md")
               if (project / name).exists() and not (target / name).exists()]
    if missing:
        ui.say(t("worktree.uncommitted", names=", ".join(missing)), "yellow")
    return EXIT_OK


# ---------------------------------------------------------------- разбор аргументов


def _positive(kind: Callable[[str], Any]) -> Callable[[str], Any]:
    def convert(value: str) -> Any:
        try:
            number = kind(value)
        except ValueError:
            raise argparse.ArgumentTypeError(t("cli.need_number", value=value)) from None
        if not 0 < number < float("inf"):
            raise argparse.ArgumentTypeError(t("cli.need_positive"))
        return number

    return convert


def _port(value: str) -> int:
    """0 значит любой свободный порт."""
    if not value.isdigit() or int(value) > 65535:
        raise argparse.ArgumentTypeError(t("cli.need_port"))
    return int(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vibe",
        description=t("cli.about"),
        epilog=t("cli.epilog", config=config_path(), state=state_path()),
    )
    parser.add_argument("--version", action="version", version="vibe-relay " + __version__)
    commands = parser.add_subparsers(dest="command", metavar=t("cli.command"), required=True)

    sub = commands.add_parser("init", help=t("cli.init"))
    sub.add_argument("--force", action="store_true", help=t("cli.init_force"))
    sub.set_defaults(func=cmd_init)

    sub = commands.add_parser("run", help=t("cli.run"))
    sub.add_argument("--cooldown-min", type=_positive(float), metavar=t("cli.minutes"), help=t("cli.cooldown_min"))
    sub.add_argument("--max-tasks", type=_positive(int), metavar="N", help=t("cli.max_tasks"))
    sub.add_argument("--no-qa", action="store_true", help=t("cli.no_qa"))
    sub.add_argument("--wait", action="store_true", help=t("cli.wait"))
    sub.add_argument("--parallel", type=_positive(int), metavar="N", help=t("cli.parallel"))
    sub.add_argument("--auto-merge", action="store_true", help=t("cli.auto_merge"))
    sub.add_argument("--dry-run", action="store_true", help=t("cli.dry_run"))
    sub.add_argument("--simulate-limit", metavar=t("cli.agent"), help=t("cli.simulate"))
    sub.set_defaults(func=cmd_run)

    sub = commands.add_parser("status", help=t("cli.status"))
    sub.set_defaults(func=cmd_status)

    sub = commands.add_parser("reset-cooldown", help=t("cli.reset"))
    sub.add_argument("agent", nargs="?", default="all", metavar="claude|codex|all")
    sub.set_defaults(func=cmd_reset)

    sub = commands.add_parser("worktrees", help=t("cli.worktrees"))
    sub.set_defaults(func=cmd_worktrees)

    sub = commands.add_parser("diff", help=t("cli.diff"))
    sub.add_argument("id", metavar="ID")
    sub.set_defaults(func=cmd_diff)

    sub = commands.add_parser("merge", help=t("cli.merge"))
    sub.add_argument("id", metavar="ID")
    sub.add_argument("--yes", action="store_true", help=t("cli.merge_yes"))
    sub.add_argument("--keep-history", action="store_true", help=t("cli.merge_history"))
    sub.add_argument("--drop-files", action="store_true", help=t("cli.merge_drop"))
    sub.set_defaults(func=cmd_merge)

    sub = commands.add_parser("send-back", help=t("cli.send_back"))
    sub.add_argument("id", metavar="ID")
    sub.add_argument("comment", metavar=t("cli.comment"))
    sub.set_defaults(func=cmd_send_back)

    sub = commands.add_parser("discard", help=t("cli.discard"))
    sub.add_argument("id", metavar="ID")
    sub.set_defaults(func=cmd_discard)

    sub = commands.add_parser("rollback", help=t("cli.rollback"))
    sub.add_argument("id", metavar="ID")
    sub.set_defaults(func=cmd_rollback)

    sub = commands.add_parser("agents", help=t("cli.agents"))
    sub.add_argument("action", nargs="?", default="list", choices=("list", "enable", "disable"), metavar="list|enable|disable",
                     help=t("cli.agents_action"))
    sub.add_argument("name", nargs="?", metavar=t("cli.agent"))
    sub.set_defaults(func=cmd_agents)

    sub = commands.add_parser("daemon", help=t("cli.daemon"))
    sub.add_argument("--port", type=_port, default=server.DEFAULT_PORT, metavar="PORT", help=t("cli.daemon_port"))
    sub.add_argument("--any-port", action="store_true", help=t("cli.daemon_any_port"))
    sub.add_argument("--allow-origin", action="append", default=[], metavar="URL", help=t("cli.daemon_origin"))
    sub.add_argument("--exit-with-stdin", action="store_true", help=t("cli.daemon_stdin"))
    sub.set_defaults(func=cmd_daemon)

    sub = commands.add_parser("stats", help=t("cli.stats"))
    sub.add_argument("--project", metavar=t("cli.path"), help=t("cli.stats_project"))
    sub.add_argument("--days", type=_positive(int), default=30, metavar="N", help=t("cli.stats_days"))
    sub.add_argument("--json", action="store_true", help=t("cli.json"))
    sub.set_defaults(func=cmd_stats)

    sub = commands.add_parser("worktree", help=t("cli.worktree"))
    sub.add_argument("branch_name", metavar=t("cli.branch"))
    sub.set_defaults(func=cmd_worktree)
    return parser


def _choose_language() -> None:
    try:
        configured = read_user_config().get("language")
    except (VibeError, OSError):
        configured = None  # о повреждённом конфиге расскажет сама команда
    i18n.set_language(i18n.from_environment(configured))


def main(argv: Optional[Sequence[str]] = None) -> int:
    ui.setup()
    _choose_language()
    try:
        args = build_parser().parse_args(argv)
        return int(args.func(args))
    except VibeError as exc:
        ui.error(t("cli.error", error=exc))
        return EXIT_ERROR
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
