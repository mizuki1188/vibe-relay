"""Параллельная работа: задача в отдельном git worktree, просмотр, слияние, откат.

Главная ветка никогда не оказывается в состоянии конфликта. Сначала база вливается
в ветку задачи внутри рабочей копии, там же решаются конфликты и проходят проверки,
и только потом готовый результат одним коммитом попадает в основную папку.

TASKS.md и HANDOFF.md в параллельных ветках разошлись бы почти всегда, поэтому в
ветку они не попадают: новые записи и задачи vibe переносит в основную папку сам.
"""

from __future__ import annotations

import filecmp
import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import engine, gitops, handoff, proc, qa, runner
from .engine import Control, Engine, Outcome, RunOptions
from .events import AgentEvent, Notice, Sink
from .i18n import project_language, t
from .project_config import Check, load_qa_plan, load_worktree_setup
from .store import FileLock, ProjectLock, VibeError, write_atomic
from .tasks import Task, TaskFile, load_tasks, parse_tasks, read_text, reopen, waiting_for
from .templates import PROMPTS

STATE_NAME = "worktrees.json"
RELAY_FILES = ("TASKS.md", "HANDOFF.md")
MAX_FINISHED = 50  # столько слитых веток помнить ради отката

RUNNING = "running"
READY = "ready"  # проверки прошли, ждёт слияния
RESOLVED = "resolved"  # конфликт решил агент, ждёт подтверждения человека
CONFLICT = "conflict"  # конфликт решить не вышло
FAILED = "failed"
STOPPED = "stopped"
BLOCKED = "blocked"  # все агенты на кулдауне
MERGING = "merging"
MERGED = "merged"
ROLLED_BACK = "rolled_back"

# The app takes paths from "a/" and "b/", whatever the person has set in diff.noprefix or diff.mnemonicPrefix.
_DIFF_OPTIONS = ("--find-renames", "--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/")
MERGEABLE = (READY, RESOLVED, CONFLICT)
RESUMABLE = (FAILED, STOPPED, BLOCKED)
_LINK_COMMENT = "# vibe-relay: links in worktrees"


@dataclass
class Worktree:
    id: str
    branch: str
    path: str  # корень рабочей копии
    folder: str  # папка проекта внутри неё
    base_branch: str
    task: Dict[str, Any]
    status: str = RUNNING
    agent: str = ""
    error: str = ""
    qa: Optional[Dict[str, Any]] = None
    entries: List[str] = field(default_factory=list)  # записи журнала из ветки
    new_tasks: List[str] = field(default_factory=list)  # задачи, которые нашёл агент
    links: List[str] = field(default_factory=list)
    copied: Dict[str, str] = field(default_factory=dict)  # files from the project folder and their sums
    left_out: List[Dict[str, Any]] = field(default_factory=list)  # files that look like secrets: {path, clash}
    prepared: bool = False  # everything in prepare() succeeded
    restore: str = ""  # main is being merged into the branch: the commit to return to if that is cut off
    merge: Optional[Dict[str, Any]] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    @property
    def active(self) -> bool:
        return self.status not in (MERGED, ROLLED_BACK)

    def left_out_names(self, clash: bool = False) -> str:
        return ", ".join(row["path"] for row in self.left_out if row["clash"] or not clash)

    def to_task(self) -> Task:
        return Task(int(self.task.get("line_no", 1)), False, self.task.get("tag"), self.task["title"], self.task["raw"])


@dataclass
class MergeResult:
    status: str  # merged | needs_confirmation | files_differ | conflict | qa_failed | stopped
    worktree: Worktree
    detail: str = ""


class WorktreeManager:
    def __init__(self, config: Dict[str, Any], project: Path, sink: Optional[Sink] = None,
                 control: Optional[Control] = None, use_qa: bool = True) -> None:
        self.config = config
        self.project = Path(project)
        self.control = control or Control()
        self.use_qa = use_qa
        self._sink = sink or (lambda event: None)
        self._merge_lock = threading.Lock()
        self.controls: Dict[str, Control] = {}  # рабочие копии, где сейчас идёт работа
        self._merged_files: Dict[str, List[Dict[str, Any]]] = {}  # commit: what it changed

    # --- события

    def note(self, item: Optional[Worktree], code: str, level: str = "info", /, **params: Any) -> None:
        event = Notice(code, t(code, **params), level, {name: str(value) for name, value in params.items()})
        if item:
            event.branch, event.task, event.task_id = item.branch, item.task["label"], item.id
        self._sink(event)

    def _tagged(self, item: Worktree) -> Sink:
        def send(event: Any) -> None:
            event.branch = event.branch or item.branch
            event.task = event.task or item.task["label"]
            event.task_id = event.task_id or item.id
            self._sink(event)

        return send

    # --- список

    @property
    def _state_path(self) -> Path:
        return self.project / runner.LOG_DIR / STATE_NAME

    def items(self) -> List[Worktree]:
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))["worktrees"]
        except (OSError, ValueError, KeyError, TypeError):
            return []
        known = {item.name for item in fields(Worktree)}
        return [Worktree(**{name: value for name, value in row.items() if name in known}) for row in data]

    def get(self, worktree_id: str) -> Worktree:
        """По id задачи или имени ветки."""
        for item in self.items():
            if worktree_id in (item.id, item.branch):
                return item
        raise VibeError(t("tree.missing", id=worktree_id))

    def _change(self, edit: Callable[[List[Worktree]], List[Worktree]]) -> None:
        runner.make_log_dir(self.project)
        with FileLock(self._state_path.with_name(STATE_NAME + ".lock")):
            items = edit(self.items())
            finished = [item for item in items if not item.active]
            for old in finished[: max(0, len(finished) - MAX_FINISHED)]:
                items.remove(old)
            text = json.dumps({"version": 1, "worktrees": [asdict(item) for item in items]}, ensure_ascii=False, indent=2)
            write_atomic(self._state_path, text + "\n")

    def _save(self, item: Worktree, **changes: Any) -> Worktree:
        for name, value in changes.items():
            setattr(item, name, value)
        item.updated_at = time.time()
        self._change(lambda items: [item if old.id == item.id else old for old in items]
                     + ([] if any(old.id == item.id for old in items) else [item]))
        return item

    def _forget(self, item: Worktree) -> None:
        self._change(lambda items: [old for old in items if old.id != item.id])

    # --- создание

    def check_ready(self) -> str:
        """Можно ли работать параллельно. Возвращает базовую ветку."""
        if not gitops.is_repo(self.project):
            raise VibeError(t("git.not_repo"))
        if not gitops.has_commits(self.project):
            raise VibeError(t("git.no_commits"))
        branch = gitops.current_branch(self.project)
        if not branch:
            raise VibeError(t("tree.detached"))
        return branch

    def create(self, task: Task) -> Worktree:
        base = self.check_ready()
        root = gitops.top_level(self.project)
        gitops.run_git(["worktree", "prune"], root)
        branch, number = "vibe/task-" + task.id, 1
        while gitops.branch_exists(root, branch):
            number += 1
            branch = "vibe/task-%s-%d" % (task.id, number)
        home = root.parent / (root.name + ".worktrees")
        path, number = home / branch.split("/", 1)[1], 1
        while path.exists():
            number += 1
            path = home / ("%s-r%d" % (branch.split("/", 1)[1], number))
        home.mkdir(exist_ok=True)
        gitops.run_git(["worktree", "add", "-q", "-b", branch, str(path), "HEAD"], root, check=True)
        inside = self.project.resolve().relative_to(root.resolve())
        item = Worktree(
            id=task.id, branch=branch, path=str(path), folder=str(path / inside), base_branch=base,
            task={"title": task.title, "label": task.label, "tag": task.tag, "raw": task.raw, "line_no": task.line_no,
                  "details": task.details})
        self._save(item)
        return item

    def prepare(self, item: Worktree) -> None:
        """Файлы эстафеты, ссылки и зависимости: в новой копии нет ничего, чего нет в git.

        If a command fails or is stopped, the next run does it again: what is already in place is skipped.
        """
        folder = Path(item.folder)
        folder.mkdir(parents=True, exist_ok=True)
        setup = load_worktree_setup(self.project)
        for name in ["AGENTS.md", "vibe.toml", *RELAY_FILES, *setup.copy]:
            source, target = self.project / name, folder / name
            if source.is_file() and not target.exists() and self._inside(source, self.project):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                item.copied[target.relative_to(item.path).as_posix()] = _sum(target)
        for name in setup.link:
            source, target = self.project / name, folder / name
            if source.is_dir() and not os.path.lexists(target) and self._inside(source, self.project):
                self._exclude(name)
                _link_folder(source, target)
                item.links.append(str(target))
        self._save(item)
        log = runner.make_log_dir(folder) / "setup.log"
        for command in setup.commands:
            self.note(item, "tree.setup", "dim", command=command)
            result = qa.run_check(Check("setup", command, self.config["qa"]["timeout_sec"]), folder, log,
                                  self._control(item).interrupt_checks)
            if not result.ok:
                raise VibeError(t("tree.setup_failed", command=command, tail=result.tail[-1500:]))
        self._save(item, prepared=True)

    @staticmethod
    def _inside(path: Path, folder: Path) -> bool:
        try:
            path.resolve().relative_to(folder.resolve())
            return True
        except ValueError:
            return False

    def _exclude(self, name: str) -> None:
        """Правило «node_modules/» не действует на ссылку, без этого она попала бы в коммит."""
        _, out, _ = gitops.run_git(["rev-parse", "--git-path", "info/exclude"], self.project, check=True)
        path = Path(out.strip())
        path = path if path.is_absolute() else self.project / path
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        rule = "/" + (self.project.resolve().relative_to(gitops.top_level(self.project).resolve()) / name).as_posix()
        if rule in text.splitlines():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        head = "" if _LINK_COMMENT in text else _LINK_COMMENT + "\n"
        glue = "\n" if text and not text.endswith("\n") else ""
        path.write_text(text + glue + head + rule + "\n", encoding="utf-8")

    # --- работа над задачей

    def _control(self, item: Worktree) -> Control:
        return self.controls.setdefault(item.id, Control(self.control))

    def _work_lock(self, item: Worktree) -> ProjectLock:
        """Held while a task is worked on. It lies in the project and not in the worktree, which can be deleted."""
        return ProjectLock(runner.make_log_dir(self.project) / ("tree-%s.lock" % item.id))

    def working(self, item: Worktree) -> bool:
        """Is somebody working on this task right now, in this process or in another one."""
        lock = self._work_lock(item)
        if not lock.acquire():
            return True
        lock.release()
        return False

    def run_task(self, item: Worktree, options: Optional[RunOptions] = None) -> Outcome:
        """Полный цикл одной задачи в её рабочей копии: агенты, лимиты, проверки."""
        options = options or RunOptions()
        lock = self._work_lock(item)
        if not lock.acquire():
            raise VibeError(t("tree.still_running", id=item.id))
        try:
            return self._run_task(item, options)
        finally:
            lock.release()

    def _run_task(self, item: Worktree, options: RunOptions) -> Outcome:
        self._save(item, status=RUNNING, error="")
        try:
            self._undo_cut_off_merge(item)
            if not item.prepared:
                self.prepare(item)
            self._sync_relay_files(item)
            relay = Engine(self.config, Path(item.folder), RunOptions(
                cooldown_min=options.cooldown_min, qa=self.use_qa and options.qa, wait=options.wait, only_task=item.id,
                agent=options.agent, notes=options.notes, branch=item.branch, main_project=self.project),
                self._tagged(item), self._control(item))
            outcome = relay.run()
        except proc.Interrupted:
            outcome = Outcome(engine.STOPPED)
        except VibeError as exc:
            self._save(item, status=FAILED, error=str(exc))
            self.note(item, "tree.failed", "bad", error=exc)
            return Outcome(engine.FAILED, reason=str(exc))
        finally:
            self.controls.pop(item.id, None)
        if outcome.status == engine.DONE:
            report = outcome.qa.to_dict() if outcome.qa else None
            self._collect(item)
            self._save(item, status=READY, agent=outcome.agent, qa=report, left_out=self._left_out(item))
            self.note(item, "tree.ready", "good", branch=item.branch)
            if item.left_out:
                self.note(item, "tree.left_out", "warn", names=item.left_out_names())
        else:
            status = {engine.STOPPED: STOPPED, engine.BLOCKED: BLOCKED}.get(outcome.status, FAILED)
            self._save(item, status=status, error=outcome.reason)
            self.note(item, "tree.not_done", "warn", branch=item.branch)
        return outcome

    def _sync_relay_files(self, item: Worktree) -> None:
        """Задача открыта, а журнал ветки снова виден агенту."""
        folder = Path(item.folder)
        tasks_path, journal = folder / "TASKS.md", folder / "HANDOFF.md"
        tasks = load_tasks(tasks_path) if tasks_path.exists() else []
        if not any(task.id == item.id for task in tasks):
            editor = TaskFile(tasks_path)
            added = editor.add(item.task["title"], item.task.get("tag"), "\n".join(item.task.get("details") or []))
            if added.id != item.id:  # у задачи было явное имя
                editor.lines[added.line_no - 1] = "- [ ] " + item.task["raw"].split("] ", 1)[-1]
            editor.save()
        else:
            reopen(tasks_path, [task for task in tasks if task.id == item.id and task.done])
        present = set(handoff.raw_entries(read_text(journal))) if journal.exists() else set()
        for entry in reversed(item.entries):
            if entry not in present:
                handoff.insert(journal, entry + "\n")

    def _collect(self, item: Worktree) -> None:
        """Забирает из ветки записи журнала и новые задачи, коммитит код без файлов эстафеты."""
        folder = Path(item.folder)
        base = gitops.merge_base(folder, "HEAD", item.base_branch)
        journal, backlog = folder / "HANDOFF.md", folder / "TASKS.md"
        if journal.exists():
            old = set(handoff.raw_entries(gitops.file_at(folder, base, "HANDOFF.md") or ""))
            fresh = [entry for entry in handoff.raw_entries(read_text(journal)) if entry not in old]
            item.entries = fresh + [entry for entry in item.entries if entry not in fresh and entry not in old]
        if backlog.exists():
            known = {task.key for task in parse_tasks(gitops.file_at(folder, base, "TASKS.md") or "")} | {
                item.to_task().key}
            for task in load_tasks(backlog):
                block = "\n".join([task.raw] + ["      " + line for line in task.details])
                if task.key not in known and block not in item.new_tasks:
                    item.new_tasks.append(block)
        for name in RELAY_FILES:
            if gitops.file_at(folder, base, name) is not None:
                gitops.run_git(["checkout", base, "--", name], folder, check=True)
            elif (folder / name).exists():
                gitops.run_git(["rm", "-q", "--cached", "--ignore-unmatch", "--", name], folder)
                (folder / name).unlink()
        # From the top of the worktree: if the project is a subfolder, the agent may have worked outside it too.
        _unstage_secrets(item, "HEAD")
        gitops.snapshot(item.path, _commit_message(item))

    def _left_out(self, item: Worktree) -> List[Dict[str, Any]]:
        """Files of the agent that look like secrets. They are in no commit, so a merge carries them over as files.

        clash: the project folder has another file with this name, and a person has to choose between them.
        Copies that the agent did not touch are not its work.
        """
        found = []
        main = gitops.top_level(self.project)
        for name in gitops.new_secrets(item.path, ignored=True):
            source, target = Path(item.path) / name, main / name
            if source.is_symlink() or not source.is_file() or item.copied.get(name) == _sum(source):
                continue
            there = os.path.lexists(target)
            if not (there and target.is_file() and filecmp.cmp(source, target, shallow=False)):
                found.append({"path": name, "clash": there})
        return found

    def _files_differ(self, item: Worktree, drop_files: bool) -> Optional[MergeResult]:
        """Why the merge has to wait for a person, or None."""
        self._save(item, left_out=self._left_out(item))
        names = item.left_out_names(clash=True)
        if drop_files or not names:
            return None
        self.note(item, "tree.files_differ", "warn", names=names, folder=item.path, id=item.id)
        return MergeResult("files_differ", item, names)

    def _carry_over(self, item: Worktree) -> None:
        """Puts the files that are in no commit where they would be if the agent had worked in the project folder."""
        rows = [row for row in item.left_out if not row["clash"]]
        main = gitops.top_level(self.project)
        for row in rows:
            target = main / row["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(item.path) / row["path"], target)
        if rows:
            self.note(item, "tree.files_moved", "warn", names=", ".join(row["path"] for row in rows))

    # --- просмотр

    def _diff_range(self, item: Worktree) -> Optional[Tuple[Path, List[str]]]:
        """Where to run git diff and the end of its command. None: the branch changed nothing."""
        inside = Path(item.folder).relative_to(Path(item.path)).as_posix()
        prefix = "" if inside == "." else inside + "/"
        skip = [":(top,exclude,literal)" + prefix + name for name in RELAY_FILES]
        if item.status in (MERGED, ROLLED_BACK):
            commit = (item.merge or {}).get("commit")
            if not commit:
                return None
            cwd, spec = self.project, [commit + "^", commit]
        else:
            cwd = Path(item.path)
            spec = [gitops.merge_base(cwd, "HEAD", item.base_branch)]
            if item.status != RUNNING:
                spec.append("HEAD")
        return cwd, [*spec, "--", ":(top)", *skip]

    def files(self, worktree_id: str) -> List[Dict[str, Any]]:
        """What the branch changed, without the text of the diff: a list of branches needs no more.

        A merged commit does not change, so it is read once: these branches stay in the list and add up.
        """
        item = self.get(worktree_id)
        found = self._diff_range(item)
        if not found:
            return []
        cwd, spec = found
        commit = (item.merge or {}).get("commit") if item.status in (MERGED, ROLLED_BACK) else None
        if commit and commit in self._merged_files:
            return self._merged_files[commit]
        files = _numstat(gitops.run_git(["diff", "--numstat", "-z", *_DIFF_OPTIONS, *spec], cwd, check=True)[1])
        if commit:
            self._merged_files[commit] = files
        return files

    def diff(self, worktree_id: str, max_bytes: int = 2_000_000) -> Dict[str, Any]:
        """Unified diff ветки относительно базы. Файлы эстафеты в него не входят."""
        found = self._diff_range(self.get(worktree_id))
        if not found:
            return {"diff": "", "files": [], "truncated": False}
        cwd, spec = found
        _, text, _ = gitops.run_git(["diff", *_DIFF_OPTIONS, *spec], cwd, check=True)
        raw = text.encode("utf-8")
        truncated = len(raw) > max_bytes
        if truncated:
            text = raw[:max_bytes].decode("utf-8", errors="ignore").rpartition("\n")[0] + "\n"
        return {"diff": text, "files": self.files(worktree_id), "truncated": truncated}

    # --- слияние

    def merge(self, worktree_id: str, strategy: str = "squash", confirm_resolved: bool = False,
              locked: bool = False, drop_files: bool = False) -> MergeResult:
        """Merge to Main. confirm_resolved=False: конфликт, решённый агентом, сначала покажи человеку.

        A branch with the status RESOLVED has been shown already and needs no flag. But if main has moved
        since and an agent resolves something again, the person has not seen that result yet.

        locked=True, если папку уже держит запуск, из которого вызвано слияние.
        drop_files=True: of two versions of a file that looks like a secret keep the one in the project folder.
        """
        if not self._merge_lock.acquire(blocking=False):
            raise VibeError(t("tree.merge_busy"))
        lock = ProjectLock(runner.make_log_dir(self.project) / "run.lock")
        try:
            if not locked and not lock.acquire():
                raise VibeError(t("run.locked"))
            item = self.get(worktree_id)
            if item.status not in MERGEABLE:
                raise VibeError(t("tree.not_mergeable", id=item.id, status=item.status))
            before = item.status
            self._check_main(item)
            self._save(item, status=MERGING)
            try:
                result = self._merge(item, strategy, confirm_resolved, drop_files)
                if item.status == MERGING:
                    self._save(item, status=before)
                return result
            except proc.Interrupted:
                return MergeResult("stopped", self._save(self.get(item.id), status=before))
            except BaseException:
                current = self.get(item.id)
                if current.status == MERGING:
                    self._save(current, status=before)
                raise
        finally:
            lock.release()
            self._merge_lock.release()
            self.controls.pop(worktree_id, None)

    def _check_main(self, item: Worktree) -> None:
        branch = gitops.current_branch(self.project)
        if branch != item.base_branch:
            raise VibeError(t("tree.wrong_branch", current=branch or "HEAD", base=item.base_branch))

    def _merge(self, item: Worktree, strategy: str, confirmed: bool, drop_files: bool) -> MergeResult:
        self.note(item, "tree.merge_start", "cyan", branch=item.branch, base=item.base_branch)
        self._undo_cut_off_merge(item)
        gitops.snapshot(self.project, "chore(vibe): snapshot before merge")
        self._collect(item)
        differ = self._files_differ(item, drop_files)
        if differ:
            return differ
        tip = gitops.head(self.project)
        if not gitops.is_ancestor(item.path, tip, "HEAD"):
            result = self._integrate(item, tip)
            if result:
                return result
            if item.status == RESOLVED and not confirmed:
                self._save(item, left_out=self._left_out(item))  # the agent may have left files here too
                self.note(item, "tree.needs_confirmation", "warn", id=item.id)
                return MergeResult("needs_confirmation", item)
            differ = self._files_differ(item, drop_files)
            if differ:
                return differ
        self._carry_over(item)
        commit = self._land(item, tip, strategy)
        self._close_in_main(item)
        self._save(item, status=MERGED, error="", left_out=[], merge={
            "commit": commit, "previous": tip, "strategy": strategy, "at": time.time()})
        self._remove_folder(item)
        self.note(item, "tree.merged", "good", task=item.task["label"], base=item.base_branch)
        return MergeResult("merged", item)

    def _land(self, item: Worktree, tip: str, strategy: str) -> Optional[str]:
        """One commit in main with the tree of the branch. None: the branch changes nothing.

        The branch contains main already, so its tree is the result. The commit is made without the index of
        the main folder: what the person has added there with git add stays where it is.
        """
        root = gitops.top_level(self.project)
        branch = gitops.head(root, item.branch)
        if branch == tip or (strategy == "squash" and gitops.run_git(["diff", "--quiet", tip, branch], root)[0] == 0):
            return None
        parents = ["-p", tip] + ([] if strategy == "squash" else ["-p", branch])
        commit = gitops.run_git(
            gitops.commit_command(root) + ["commit-tree", branch + "^{tree}", *parents, "-m", _commit_message(item)], root,
            check=True)[1].strip()
        gitops.run_git(["merge", "--ff-only", "-q", commit], root, check=True)
        return commit

    def _undo_cut_off_merge(self, item: Worktree) -> None:
        """Returns the branch to where it was before main was merged into it.

        Without this a stopped merge would leave MERGE_HEAD behind, and git would refuse every next step.
        The commit is kept in the state file, so a merge cut off by a crash or a power failure is undone too.
        """
        if not item.restore:
            return
        if _merge_in_progress(Path(item.path)):
            gitops.run_git(["merge", "--abort"], item.path)
        gitops.run_git(["reset", "-q", "--hard", item.restore], item.path, check=True)
        self._save(item, restore="")

    def _integrate(self, item: Worktree, tip: str) -> Optional[MergeResult]:
        self._save(item, restore=gitops.head(item.path))
        try:
            result = self._integrate_into(item, tip)
            self._save(item, restore="")
            return result
        finally:
            self._undo_cut_off_merge(item)

    def _integrate_into(self, item: Worktree, tip: str) -> Optional[MergeResult]:
        """Вливает базу в ветку задачи. Конфликты и сломанные проверки чинит агент.

        None: ветка содержит базу и проверена. Иначе причина, почему слить нельзя.
        """
        folder = Path(item.folder)
        for name in gitops.new_secrets(item.path, ignored=True):
            if gitops.has_file(item.path, tip, name):  # main has its own version, and git would not write over this one
                (Path(item.path) / name).unlink()
        message = "chore(vibe): merge %s" % item.base_branch
        code, out, error = gitops.run_git(
            gitops.commit_command(folder) + ["merge", "--no-verify", "--no-edit", "-q", "-m", message, tip], folder)
        conflicts = gitops.unmerged_files(folder)
        if code != 0 and not conflicts:
            raise VibeError(t("git.failed", command="merge", error=(error or out).strip()))
        if conflicts:
            self.note(item, "tree.conflict", "warn", files=", ".join(conflicts[:10]))
        plan = load_qa_plan(folder, self.config["qa"])
        gate = self.use_qa and self.config["qa"]["enabled"]
        relay = Engine(self.config, folder, RunOptions(branch=item.branch, main_project=self.project),
                       self._tagged(item), self._control(item))
        relay.find_agents()
        failure, used = "", False
        report: Optional[qa.QaReport] = None
        avoid: List[str] = []
        for _attempt in range(int(self.config["qa"]["max_fix_attempts"]) + 1):
            if conflicts or failure:
                agent = self._run_fixer(item, relay, conflicts, failure, avoid)
                if not agent:
                    break
                used, item.agent = True, agent
                if conflicts:
                    left = _files_with_markers(Path(item.path), conflicts)
                    if left:
                        failure, avoid = t("tree.markers", files=", ".join(left)), avoid + [agent]
                        continue
            secrets = _unstage_secrets(item, tip)
            gitops.run_git(["add", "-A", "--", "."] + [":(exclude,literal)" + name for name in secrets], item.path,
                           check=True)
            if conflicts:
                gitops.run_git(["add", "--", *(":(top,literal)" + name for name in conflicts)], folder, check=True)
            conflicts = []
            if _merge_in_progress(folder) or gitops.run_git(["diff", "--cached", "--quiet"], folder)[0] != 0:
                gitops.run_git(gitops.commit_command(folder) + ["commit", "--no-verify", "-q", "-m", message], folder,
                               check=True)
            if not gate or not plan.checks:
                failure = ""
                break
            log = runner.make_log_dir(folder) / "merge.qa.log"
            report = qa.run_checks(plan, folder, item.agent, self._tagged(item), log, self._control(item).interrupt_checks)
            failure = report.failure_text() if report.failed else ""
            if not failure:
                break
            avoid = avoid + [item.agent] if used else avoid
        if report:
            item.qa = report.to_dict()
        if conflicts or failure:
            self._undo_cut_off_merge(item)
            status, reason = ("conflict", "tree.unresolved") if conflicts else ("qa_failed", "tree.merge_qa_failed")
            self._save(item, status=CONFLICT, error=t(reason))
            self.note(item, reason, "bad")
            return MergeResult(status, item, t(reason))
        self._save(item, status=RESOLVED if used else READY, error="")
        return None

    def _run_fixer(self, item: Worktree, relay: Engine, conflicts: Sequence[str], failure: str,
                   avoid: Sequence[str]) -> Optional[str]:
        """Агент решает конфликт или чинит проверки после вливания. None: работать некому."""
        folder, task = Path(item.folder), item.to_task()
        lang = project_language(folder)
        while True:
            cooldowns = relay.store.active()
            agent = relay.choose(task, cooldowns, avoid)
            if not agent:
                self.note(item, "tree.no_agent", "warn")
                return None
            self.note(item, "tree.resolving", "title", agent=agent)
            prompt = PROMPTS[lang]["merge"].format(
                intro=PROMPTS[lang]["agent"].format(agent=agent), project=folder, branch=item.branch, base=item.base_branch,
                task=task.raw, files="\n".join("- " + name for name in conflicts) or "-",
                failure="\n" + handoff.fenced(failure) + "\n" if failure else "")
            patterns = (self.config["limit_patterns"], self.config["limit_patterns_strict"])
            try:
                result = runner.run_agent(
                    agent, self.config["agents"][agent], task, prompt, folder, patterns,
                    lambda: not _files_with_markers(Path(item.path), conflicts), self._tagged(item),
                    self._control(item).interrupt_checks, self.config["agent_timeout_min"] * 60 or None)
            except runner.AgentLaunchError as exc:
                relay.unavailable[agent] = str(exc)
                continue
            if result.interrupted == "stop":
                raise proc.Interrupted("stop")
            if result.hit:
                until = result.hit.cooldown_until(time.time(), self.config["cooldown_min"])
                relay.store.set(agent, until, result.hit.line)
                self._tagged(item)(AgentEvent("rate_limit", agent, result.hit.line, {"until": until}))
                continue
            return agent

    def _close_in_main(self, item: Worktree) -> None:
        """Отмечает задачу в основной папке, переносит журнал и найденные задачи."""
        tasks_path, journal = self.project / "TASKS.md", self.project / "HANDOFF.md"
        if tasks_path.exists():
            editor = TaskFile(tasks_path)
            for task in editor.tasks:
                if task.id == item.id:
                    if not task.done:
                        editor.set_done(task, True)
                    break
            else:
                # Its text has changed since. Is it still the same task? Only a person knows.
                self.note(item, "tree.task_gone", "warn", task=item.task["label"])
            known = {task.key for task in editor.tasks}
            for block in item.new_tasks:
                found = parse_tasks(block)
                if found and found[0].key not in known:
                    editor.add(found[0].title, found[0].tag, "\n".join(found[0].details), found[0].after)
            editor.save()
        for entry in reversed(item.entries):
            handoff.insert(journal, entry + "\n")
        self._commit_relay_files("chore(vibe): close task %s" % item.id)

    def _commit_relay_files(self, message: str) -> None:
        names = [name for name in RELAY_FILES if (self.project / name).exists()
                 and gitops.run_git(["check-ignore", "-q", "--", name], self.project)[0] != 0]
        if not names:
            return
        for name in names:
            gitops.run_git(["add", "--", name], self.project)
        if gitops.run_git(["diff", "--cached", "--quiet", "--", *names], self.project)[0] != 0:
            gitops.run_git(gitops.commit_command(self.project) + [
                "commit", "--no-verify", "-q", "-m", message, "--", *names], self.project, check=True)

    # --- откат, доработка, удаление

    def rollback(self, worktree_id: str) -> Worktree:
        """Отменяет слияние обратным коммитом: история не переписывается."""
        item = self.get(worktree_id)
        if item.status != MERGED:
            raise VibeError(t("tree.not_merged", id=item.id))
        self._check_main(item)
        lock = ProjectLock(runner.make_log_dir(self.project) / "run.lock")
        if not lock.acquire():
            raise VibeError(t("run.locked"))
        try:
            gitops.snapshot(self.project, "chore(vibe): snapshot before rollback")
            merge = item.merge or {}
            if merge.get("commit"):
                parent = [] if merge.get("strategy") == "squash" else ["-m", "1"]
                code, _, error = gitops.run_git(
                    gitops.commit_command(self.project) + ["revert", "--no-edit", *parent, merge["commit"]], self.project)
                if code != 0:
                    gitops.run_git(["revert", "--abort"], self.project)
                    raise VibeError(t("tree.rollback_conflict", error=error.strip()[:500]))
            tasks_path = self.project / "TASKS.md"
            if tasks_path.exists():
                reopen(tasks_path, [task for task in load_tasks(tasks_path) if task.id == item.id and task.done])
            lang = project_language(self.project)
            handoff.add_entry(self.project / "HANDOFF.md", "vibe", item.task["label"], [
                (t("entry.done", lang), t("entry.rolled_back", lang)),
                (t("entry.next", lang), t("entry.rolled_back_next", lang))])
            self._commit_relay_files("chore(vibe): reopen task %s" % item.id)
        finally:
            lock.release()
        self.note(item, "tree.rolled_back", "warn", task=item.task["label"])
        return self._save(item, status=ROLLED_BACK)

    def send_back(self, worktree_id: str, comment: str, agent: Optional[str] = None) -> Outcome:
        """Возвращает работу агенту с замечанием человека."""
        item = self.get(worktree_id)
        if item.status not in MERGEABLE + RESUMABLE:
            raise VibeError(t("tree.not_mergeable", id=item.id, status=item.status))
        text = t("note.review", project_language(Path(item.folder)), comment=comment.strip())
        return self.run_task(item, RunOptions(agent=agent or item.agent or None, notes=[text], wait=False))

    def discard(self, worktree_id: str) -> None:
        """Удаляет ветку и папку вместе с работой. Задача в основной папке остаётся открытой."""
        item = self.get(worktree_id)
        if item.id in self.controls or self.working(item):
            raise VibeError(t("tree.still_running", id=item.id))
        if item.active:
            self._remove_folder(item)
        self._forget(item)
        self.note(item, "tree.discarded", "warn", branch=item.branch)

    def _remove_folder(self, item: Worktree) -> None:
        for name in item.links:
            _unlink_folder(Path(name))
        gitops.run_git(["worktree", "remove", "--force", item.path], self.project)
        if Path(item.path).exists():
            # Windows: файл держит антивирус или редактор. Ветка уже слита, папку уберём сами.
            shutil.rmtree(item.path, ignore_errors=True)
            gitops.run_git(["worktree", "prune"], self.project)
        gitops.run_git(["branch", "-q", "-D", item.branch], self.project)
        try:
            self._work_lock(item).path.unlink()
        except OSError:
            pass
        home = Path(item.path).parent
        try:
            home.rmdir()  # удаляется только пустая
        except OSError:
            pass


# ---------------------------------------------------------------- параллельный запуск


@dataclass
class ParallelOutcome:
    status: str
    finished: List[Worktree] = field(default_factory=list)
    failed: List[Worktree] = field(default_factory=list)
    merged: List[Worktree] = field(default_factory=list)
    manual: List[Task] = field(default_factory=list)
    waiting: List[Task] = field(default_factory=list)
    waits: Dict[str, float] = field(default_factory=dict)


def run_parallel(manager: WorktreeManager, workers: int, options: Optional[RunOptions] = None,
                 auto_merge: bool = False) -> ParallelOutcome:
    """До workers независимых задач одновременно, каждая в своей рабочей копии."""
    options = options or RunOptions()
    project = manager.project
    if not (project / "TASKS.md").exists():
        raise VibeError(t("run.no_tasks_file"))
    manager.check_ready()
    lock = ProjectLock(runner.make_log_dir(project) / "run.lock")
    if not lock.acquire():
        raise VibeError(t("run.locked"))
    try:
        parallel = _Parallel(manager, workers, options, auto_merge)
        try:
            return parallel.run()
        except BaseException:
            parallel.abandon()  # Ctrl+C или сбой: агенты не должны остаться без присмотра
            raise
    finally:
        lock.release()


class _Parallel:
    def __init__(self, manager: WorktreeManager, workers: int, options: RunOptions, auto_merge: bool) -> None:
        self.manager = manager
        self.workers = workers
        self.options = options
        self.auto_merge = auto_merge
        self.relay = Engine(manager.config, manager.project, options, manager._sink, manager.control)
        self.outcome = ParallelOutcome(engine.DONE)
        self.running: Dict[str, threading.Thread] = {}
        self.results: List[Any] = []
        self.changed = threading.Condition()
        self.seen: set[str] = set()  # за один запуск задача берётся один раз

    def run(self) -> ParallelOutcome:
        manager, control = self.manager, self.manager.control
        self.relay.find_agents()
        if len(self.relay.unavailable) == len(self.relay.agents):
            raise VibeError("; ".join(self.relay.unavailable.values()))
        for item in manager.items():
            # След прошлого сбоя. Но над веткой может идти и доработка, её не трогаем.
            if item.status in (RUNNING, MERGING) and not manager.working(item):
                manager._save(item, status=STOPPED if item.status == RUNNING else READY)
        self.relay.take_snapshot()
        while True:
            if not control.stopped and not control.paused and self.outcome.status != engine.BLOCKED:
                self._start_ready()
            if not self.running:
                if control.paused and not control.stopped:
                    control.wait_while_paused()
                    continue
                break
            self._wait_for_one()
        if control.stopped:
            self.outcome.status = engine.STOPPED
        tasks = load_tasks(manager.project / "TASKS.md")
        auto, self.outcome.manual = self.relay.split(tasks)
        held = {item.id for item in manager.items() if item.active}
        self.outcome.waiting = [task for task in auto if task.id not in held and waiting_for(task, tasks)]
        return self.outcome

    def abandon(self) -> None:
        self.manager.control.stop()
        for thread in self.running.values():
            thread.join()

    def _start_ready(self) -> None:
        tasks = load_tasks(self.manager.project / "TASKS.md")
        auto, _ = self.relay.split(tasks)
        known = {item.id: item for item in self.manager.items() if item.active}
        for task in auto:
            limit = self.options.max_tasks
            if len(self.running) >= self.workers or (limit and len(self.seen) >= limit):
                return
            old = known.get(task.id)
            if task.id in self.seen or waiting_for(task, tasks) or (
                    old and (old.status not in RESUMABLE or self.manager.working(old))):
                continue
            self.seen.add(task.id)
            item = old or self.manager.create(task)
            self.manager.note(item, "tree.start", "title", task=task.label, branch=item.branch)
            thread = threading.Thread(target=self._work, args=(item,), daemon=True)
            self.running[item.id] = thread
            thread.start()

    def _work(self, item: Worktree) -> None:
        result: Any
        try:
            result = self.manager.run_task(item, self.options)
        except VibeError as exc:  # somebody has just sent this branch back: the other tasks go on
            self.manager.note(item, "tree.failed", "bad", error=exc)
            result = Outcome(engine.FAILED, reason=str(exc))
        except BaseException as exc:
            result = exc
        with self.changed:
            self.results.append((item.id, result))
            self.changed.notify_all()

    def _wait_for_one(self) -> None:
        with self.changed:
            while not self.results:
                self.changed.wait(0.5)  # с таймаутом, чтобы Ctrl+C сработал и на Windows
            done, self.results = self.results, []
        for name, result in done:
            self.running.pop(name).join()
            if isinstance(result, BaseException):
                raise result
            self._finished(self.manager.get(name), result)

    def _finished(self, item: Worktree, result: Outcome) -> None:
        if item.status == READY and self.auto_merge and not self.manager.control.stopped:
            try:
                merged = self.manager.merge(item.id, locked=True)
            except VibeError as exc:
                self.manager.note(item, "tree.failed", "bad", error=exc)
                self.outcome.finished.append(item)
                return
            # Waiting for a person is not a failure: the branch is finished and can be merged.
            waits = merged.status in ("needs_confirmation", "files_differ", "stopped")
            group = self.outcome.merged if merged.status == "merged" else self.outcome.finished if waits else self.outcome.failed
            group.append(merged.worktree)
        elif item.status == READY:
            self.outcome.finished.append(item)
        elif result.status == engine.BLOCKED:
            self.outcome.status, self.outcome.waits = engine.BLOCKED, result.waits
        elif item.status == FAILED:
            self.outcome.failed.append(item)


# ---------------------------------------------------------------- мелочи


def _commit_message(item: Worktree) -> str:
    title = str(item.task["title"])
    subject = "vibe: " + (title if len(title) <= 66 else title[:65] + "…")
    body = ["Task: " + item.task["label"]] + (["Agent: " + item.agent] if item.agent else [])
    if item.qa and item.qa.get("status") == "passed":
        body.append("Checks: " + ", ".join(result["name"] for result in item.qa["results"]))
    return subject + "\n\n" + "\n".join(body)


def _sum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _files_with_markers(root: Path, names: Sequence[str]) -> List[str]:
    """Файлы, где остались метки конфликта."""
    left = []
    for name in names:
        try:
            lines = (root / name).read_bytes().splitlines()
        except OSError:
            continue  # файл удалили: это тоже решение
        if any(line.startswith((b"<<<<<<< ", b">>>>>>> ")) for line in lines):
            left.append(name)
    return left


def _unstage_secrets(item: Worktree, ref: str) -> List[str]:
    """New files that look like secrets and are not in ref. The agent may have run git add on them itself."""
    names = [name for name in gitops.new_secrets(item.path) if not gitops.has_file(item.path, ref, name)]
    if names:
        gitops.run_git(["reset", "-q", "--", *(":(literal)" + name for name in names)], item.path)
    return names


def _merge_in_progress(folder: Path) -> bool:
    return gitops.run_git(["rev-parse", "--verify", "-q", "MERGE_HEAD"], folder)[0] == 0


def _numstat(text: str) -> List[Dict[str, Any]]:
    """git diff --numstat -z: у переименований путь идёт двумя следующими полями."""
    parts = text.split("\0")
    files = []
    index = 0
    while index < len(parts) and parts[index]:
        added, deleted, path = parts[index].split("\t", 2)
        old = None
        if not path:
            old, path = parts[index + 1], parts[index + 2]
            index += 2
        index += 1
        files.append({"path": path, "old_path": old, "additions": None if added == "-" else int(added),
                      "deletions": None if deleted == "-" else int(deleted), "binary": added == "-"})
    return files


def _link_folder(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(source, target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        # Без прав на симлинк Windows всё равно умеет junction для папок.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(target), str(source)], check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _unlink_folder(target: Path) -> None:
    """Убирает саму ссылку. Папка, на которую она ведёт, остаётся целой."""
    if not os.path.lexists(target):
        return
    try:
        os.unlink(target)
    except OSError:
        os.rmdir(target)  # junction


__all__ = ["MergeResult", "ParallelOutcome", "Worktree", "WorktreeManager", "run_parallel"]
