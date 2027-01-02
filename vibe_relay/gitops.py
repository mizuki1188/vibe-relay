"""Git: safety-коммиты, worktree и общие операции."""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from pathlib import Path, PurePosixPath
from typing import List, Optional, Sequence, Tuple, Union

from .i18n import t
from .store import VibeError
from .tasks import decode

SNAPSHOT_MESSAGE = "chore(vibe): snapshot before task"

# Неотслеживаемые файлы с такими именами в снапшот не попадают: иначе ключи
# молча оказались бы в истории git.
SECRET_PATTERNS = [
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.keystore",
    "*.jks",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "service-account*.json",
    ".npmrc",
    ".pypirc",
]
SECRET_EXCEPTIONS = [".env.example", ".env.sample", ".env.template", ".env.dist"]

PathLike = Union[str, Path]


def _git(args: Sequence[str], cwd: PathLike) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", "-c", "core.quotepath=off"] + list(args),
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
    except FileNotFoundError:
        raise VibeError(t("git.not_found")) from None


def run_git(args: Sequence[str], cwd: PathLike, check: bool = False) -> Tuple[int, str, str]:
    """(код, stdout, stderr). check=True превращает ошибку git в VibeError."""
    result = _git(args, cwd)
    out = result.stdout.decode("utf-8", errors="replace")
    err = result.stderr.decode("utf-8", errors="replace")
    if check and result.returncode != 0:
        name = next((arg for arg in args if not arg.startswith("-") and "=" not in arg), args[0])
        raise VibeError(t("git.failed", command=name, error=(err or out).strip()))
    return result.returncode, out, err


def is_repo(cwd: PathLike) -> bool:
    try:
        code, out, _ = run_git(["rev-parse", "--is-inside-work-tree"], cwd)
    except (VibeError, NotADirectoryError):
        return False
    return code == 0 and out.strip() == "true"


def has_commits(cwd: PathLike) -> bool:
    return run_git(["rev-parse", "--verify", "-q", "HEAD"], cwd)[0] == 0


def current_branch(cwd: PathLike) -> Optional[str]:
    """Имя ветки или None, если HEAD отсоединён."""
    code, out, _ = run_git(["symbolic-ref", "--quiet", "--short", "HEAD"], cwd)
    return out.strip() if code == 0 and out.strip() else None


def top_level(cwd: PathLike) -> Path:
    return Path(run_git(["rev-parse", "--show-toplevel"], cwd, check=True)[1].strip())


def head(cwd: PathLike, ref: str = "HEAD") -> str:
    return run_git(["rev-parse", "--verify", ref + "^{commit}"], cwd, check=True)[1].strip()


def _looks_secret(name: str) -> bool:
    name = PurePosixPath(name).name.lower()
    if name in SECRET_EXCEPTIONS:
        return False
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in SECRET_PATTERNS)


def new_secrets(cwd: PathLike, ignored: bool = False) -> List[str]:
    """New files that look like secrets, whether or not somebody has already run git add on them.

    ignored=True adds the ones that .gitignore hides, except inside folders ignored as a whole (node_modules).
    """
    others = ["ls-files", "--others", "--exclude-standard", "-z"]
    commands = [others, ["diff", "--cached", "--name-only", "--diff-filter=A", "--find-renames", "--relative", "-z"]]
    if ignored:
        commands.append([*others, "--ignored", "--directory"])
    names = [name for command in commands for name in run_git([*command, "--", "."], cwd)[1].split("\0")]
    return [name for name in dict.fromkeys(names) if name and _looks_secret(name)]


def _pathspec(skip: Sequence[str]) -> List[str]:
    # .vibe_logs здесь не нужен: папка игнорирует сама себя (runner.make_log_dir).
    return ["--", "."] + [":(exclude,literal)" + name for name in skip]


def changed_files(cwd: PathLike, skip: Sequence[str] = ()) -> List[str]:
    """Изменённые и новые файлы текущей папки (пути относительно неё)."""
    _, out, _ = run_git(["diff", "--name-only", "--relative", "-z", "HEAD"] + _pathspec(skip), cwd)
    names = [name for name in out.split("\0") if name]
    _, out, _ = run_git(["ls-files", "--others", "--exclude-standard", "-z"] + _pathspec(skip), cwd)
    return names + [name for name in out.split("\0") if name and name not in names]


def operation_in_progress(cwd: PathLike) -> Optional[str]:
    _, out, _ = run_git(["ls-files", "--unmerged"], cwd)
    if out.strip():
        return t("git.conflicts")
    names = {
        "MERGE_HEAD": "merge",
        "CHERRY_PICK_HEAD": "cherry-pick",
        "REVERT_HEAD": "revert",
        "rebase-merge": "rebase",
        "rebase-apply": "rebase",
    }
    for name, operation in names.items():
        _, out, _ = run_git(["rev-parse", "--git-path", name], cwd)
        if out.strip() and os.path.exists(os.path.join(str(cwd), out.strip())):
            return t("git.unfinished", name=operation)
    return None


def commit_command(cwd: PathLike) -> List[str]:
    """Начало команды коммита: без подписи, с запасным автором, если он не настроен."""
    command = ["-c", "commit.gpgsign=false"]
    if not run_git(["config", "user.email"], cwd)[1].strip():
        command += ["-c", "user.email=vibe-relay@localhost"]
    if not run_git(["config", "user.name"], cwd)[1].strip():
        command += ["-c", "user.name=vibe-relay"]
    return command


def snapshot(cwd: PathLike, message: str = SNAPSHOT_MESSAGE) -> Tuple[Optional[str], List[str]]:
    """Safety-коммит. Возвращает (hash или None, список пропущенных секретов)."""
    problem = operation_in_progress(cwd)
    if problem:
        raise VibeError(t("git.busy", problem=problem))
    secrets = new_secrets(cwd)
    spec = _pathspec(secrets)
    _, out, _ = run_git(["status", "--porcelain"] + spec, cwd, check=True)
    if not out.strip():
        return None, secrets
    run_git(["add", "-A"] + spec, cwd, check=True)
    if run_git(["diff", "--cached", "--quiet"] + spec, cwd)[0] == 0:
        return None, secrets
    run_git(commit_command(cwd) + ["commit", "--no-verify", "-q", "-m", message] + spec, cwd, check=True)
    return run_git(["rev-parse", "--short", "HEAD"], cwd)[1].strip(), secrets


def unmerged_files(cwd: PathLike) -> List[str]:
    """Файлы с конфликтами, пути от корня репозитория."""
    _, out, _ = run_git(["diff", "--name-only", "--diff-filter=U", "-z"], cwd)
    return [name for name in out.split("\0") if name]


def is_ancestor(cwd: PathLike, older: str, newer: str) -> bool:
    return run_git(["merge-base", "--is-ancestor", older, newer], cwd)[0] == 0


def merge_base(cwd: PathLike, first: str, second: str) -> str:
    return run_git(["merge-base", first, second], cwd, check=True)[1].strip()


def branch_exists(cwd: PathLike, name: str) -> bool:
    return run_git(["show-ref", "--verify", "-q", "refs/heads/" + name], cwd)[0] == 0


def has_file(cwd: PathLike, ref: str, name: str) -> bool:
    return run_git(["cat-file", "-e", "%s:./%s" % (ref, name)], cwd)[0] == 0


def file_at(cwd: PathLike, ref: str, name: str) -> Optional[str]:
    """Текст файла в коммите. name считается от текущей папки."""
    result = _git(["show", "%s:./%s" % (ref, name)], cwd)
    return decode(result.stdout) if result.returncode == 0 else None


def add_worktree(cwd: PathLike, branch: str) -> Tuple[Path, bool]:
    """git worktree add ../<project>-<branch> -b <branch>. Возвращает (путь, новая ли ветка)."""
    if not is_repo(cwd):
        raise VibeError(t("git.not_repo"))
    if run_git(["check-ref-format", "--branch", branch], cwd)[0] != 0 or branch.startswith("-"):
        raise VibeError(t("git.bad_branch", name=branch))
    if not has_commits(cwd):
        raise VibeError(t("git.no_commits"))
    root = top_level(cwd)
    # feature/login -> project-feature-login: папка остаётся рядом с проектом.
    folder = re.sub(r'[\\/:*?"<>|\s]+', "-", branch)
    target = root.parent / ("%s-%s" % (root.name, folder))
    if target.exists():
        raise VibeError(t("git.folder_exists", path=target))
    exists = branch_exists(cwd, branch)
    args = ["worktree", "add", str(target)] + ([branch] if exists else ["-b", branch])
    run_git(args, root, check=True)
    return target, not exists
