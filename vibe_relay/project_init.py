"""vibe init: файлы эстафеты в папке проекта."""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, NamedTuple, Optional

from . import handoff, runner, templates
from .i18n import t
from .store import VibeError


class Line(NamedTuple):
    text: str
    style: Optional[str] = None


def create_files(project: Path, force: bool, lang: str) -> List[Line]:
    """Создаёт недостающие файлы. force перезаписывает, сохраняя прежние версии."""
    out: List[Line] = []
    backup = _Backup(project)
    for name, content in templates.FILES[lang].items():
        path = project / name
        if os.path.lexists(path) and not force:
            out.append(Line(t("init.skipped", name=name), "dim"))
            continue
        existed = backup.save(path)
        _write(path, content.replace("{date}", handoff.timestamp()) if name == "HANDOFF.md" else content)
        out.append(Line(t("init.overwritten" if existed else "init.created", name=name), "green"))
    out += _claude_md(project, force, backup)
    out += _gitignore(project)
    if backup.used and backup.folder:
        out.append(Line(t("init.backup", folder=backup.folder.relative_to(project)), "yellow"))
    return out


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _claude_md(project: Path, force: bool, backup: _Backup) -> List[Line]:
    path = project / "CLAUDE.md"
    if path.is_symlink() and os.readlink(path) == "AGENTS.md":
        return [Line(t("init.claude_linked"), "dim")]
    if os.path.lexists(path) and not force:
        out = [Line(t("init.skipped", name="CLAUDE.md"), "dim")]
        if "AGENTS.md" not in _read_or_empty(path):
            out.append(Line(t("init.claude_hint"), "yellow"))
        return out
    existed = backup.save(path)
    try:
        os.symlink("AGENTS.md", path)
        if not path.is_file():
            # Сетевые и экзотические диски принимают вызов, но ссылку не создают.
            if os.path.lexists(path):
                path.unlink()
            raise OSError(t("init.link_broken"))
        kind = t("init.link_kind")
    except (OSError, NotImplementedError):
        # Windows без режима разработчика и прав администратора.
        _write(path, templates.CLAUDE_MD_FALLBACK)
        kind = t("init.file_kind")
    code = "init.overwritten" if existed else "init.created"
    return [Line("%s (%s)" % (t(code, name="CLAUDE.md"), kind), "green")]


def _gitignore(project: Path) -> List[Line]:
    path = project / ".gitignore"
    entry = runner.LOG_DIR + "/"
    data = path.read_bytes() if path.exists() else b""
    lines = [line.strip().strip("/") for line in data.decode("utf-8-sig", errors="replace").splitlines()]
    if runner.LOG_DIR in lines:
        return [Line(t("init.gitignore_skip", entry=entry), "dim")]
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    glue = newline if data and not data.endswith(b"\n") else b""
    with open(path, "ab") as handle:
        handle.write(glue + entry.encode() + newline)
    return [Line(t("init.gitignore_add", entry=entry), "green")]


def _read_or_empty(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


class _Backup:
    """Копии файлов, которые перезаписывает --force."""

    def __init__(self, project: Path) -> None:
        self.project = project
        self.folder: Optional[Path] = None
        self.used = False

    def save(self, path: Path) -> bool:
        """Убирает прежний файл в копию. True, если он был."""
        if not os.path.lexists(path):
            return False
        if path.is_dir() and not path.is_symlink():
            raise VibeError(t("init.is_folder", name=path.name))
        if path.is_symlink():
            # Удаляется только ссылка: иначе запись прошла бы сквозь неё в чужой файл.
            path.unlink()
            return True
        if not self.folder:
            logs = runner.make_log_dir(self.project)
            self.folder = logs / ("backup-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
            self.folder.mkdir(exist_ok=True)
        shutil.move(str(path), str(self.folder / path.name))
        self.used = True
        return True
