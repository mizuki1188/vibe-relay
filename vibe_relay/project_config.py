"""Настройки проекта: vibe.toml и раздел «Команды» из AGENTS.md."""

from __future__ import annotations

import importlib
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .i18n import t
from .store import VibeError
from .tasks import read_text

TOML_NAME = "vibe.toml"


@dataclass(frozen=True)
class Check:
    name: str
    command: str
    timeout: float


@dataclass
class QaPlan:
    """Что запускать после задачи и откуда это взято."""

    checks: List[Check] = field(default_factory=list)
    source: str = ""
    enabled: bool = True

    def commands(self) -> List[str]:
        return [check.command for check in self.checks]


@dataclass
class WorktreeSetup:
    """Как подготовить новую рабочую копию: команды, ссылки и копии файлов."""

    commands: List[str] = field(default_factory=list)
    link: List[str] = field(default_factory=list)
    copy: List[str] = field(default_factory=list)


def read_toml(project: Path) -> Dict[str, Any]:
    path = Path(project) / TOML_NAME
    if not path.is_file():
        return {}
    toml: Any
    try:
        toml = importlib.import_module("tomllib" if sys.version_info >= (3, 11) else "tomli")
    except ImportError:
        raise VibeError(t("qa.no_toml")) from None
    try:
        return dict(toml.loads(read_text(path)))
    except toml.TOMLDecodeError as exc:
        raise VibeError(t("qa.bad_toml", path=path, error=exc)) from exc


def load_qa_plan(project: Path, defaults: Mapping[str, Any]) -> QaPlan:
    """vibe.toml важнее AGENTS.md. defaults: раздел qa глобального конфига."""
    timeout = float(defaults["timeout_sec"])
    section = _table(project, read_toml(project).get("qa", {}), "qa")
    enabled = _typed(project, section, "enabled", bool, bool(defaults["enabled"]))
    timeout = float(_typed(project, section, "timeout_sec", (int, float), timeout))
    checks: List[Check] = []
    for number, command in enumerate(_strings(project, section, "commands", "qa.commands"), 1):
        checks.append(Check("check %d" % number, command, timeout))
    listed = section.get("checks", [])
    if not isinstance(listed, list) or not all(isinstance(item, dict) for item in listed):
        _bad(project, "qa.checks", "[[qa.checks]]")
    for item in listed:
        command = item.get("command")
        if not isinstance(command, str) or not command.strip():
            _bad(project, "qa.checks.command", "\"...\"")
        limit = _typed(project, item, "timeout_sec", (int, float), timeout)
        checks.append(Check(str(item.get("name") or command), command.strip(), float(limit)))
    if checks:
        return QaPlan(checks, TOML_NAME, enabled)
    agents = Path(project) / "AGENTS.md"
    if agents.is_file():
        found = [(kind, command) for kind, command in _listed(agents) if kind != "install"]
        return QaPlan([Check(kind, command, timeout) for kind, command in _numbered(found)],
                      "AGENTS.md" if found else "", enabled)
    return QaPlan([], "", enabled)


def load_worktree_setup(project: Path) -> WorktreeSetup:
    """Без vibe.toml новая копия готовится командой «Установка» из AGENTS.md."""
    section = _table(project, read_toml(project).get("worktree", {}), "worktree")
    setup = WorktreeSetup(
        _strings(project, section, "setup", "worktree.setup"),
        _strings(project, section, "link", "worktree.link"),
        _strings(project, section, "copy", "worktree.copy"),
    )
    agents = Path(project) / "AGENTS.md"
    if "setup" not in section and agents.is_file():
        setup.commands = [command for kind, command in _listed(agents) if kind == "install"]
    return setup


def _listed(agents: Path) -> List[Tuple[str, str]]:
    """Commands of AGENTS.md without the folders it mentions: "Tests: `npm test` in `packages/api`"."""
    return [(kind, command) for kind, command in parse_commands(read_text(agents))
            if not (agents.parent / command).is_dir() or shutil.which(command)]


def _bad(project: Path, name: str, expected: str) -> None:
    raise VibeError(t("qa.bad_toml", path=Path(project) / TOML_NAME,
                      error=t("qa.toml_types", field=name, expected=expected)))


def _table(project: Path, value: Any, name: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        _bad(project, name, "[%s]" % name)
    return dict(value)


def _typed(project: Path, table: Mapping[str, Any], name: str, kind: Any, default: Any) -> Any:
    value = table.get(name, default)
    if not isinstance(value, kind) or (kind is not bool and (isinstance(value, bool) or value <= 0)):
        _bad(project, name, "true/false" if kind is bool else "> 0")
    return value


def _strings(project: Path, table: Mapping[str, Any], name: str, full_name: str) -> List[str]:
    value = table.get(name, [])
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        _bad(project, full_name, '["...", "..."]')
    return [item.strip() for item in value if item.strip()]


def _numbered(found: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """Две проверки одного вида получают имена tests, tests 2."""
    counts: Dict[str, int] = {}
    result = []
    for kind, command in found:
        counts[kind] = counts.get(kind, 0) + 1
        result.append((kind if counts[kind] == 1 else "%s %d" % (kind, counts[kind]), command))
    return result


# ---------------------------------------------------------------- раздел «Команды»

_SECTION_RE = re.compile(r"\b(?:команды|commands?|проверки|checks|scripts)\b", re.IGNORECASE)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_CODE_RE = re.compile(r"(`+)(.+?)\1")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")

_INSTALL_RE = re.compile(r"устано|зависимост|install|setup|bootstrap|\bdeps\b", re.IGNORECASE)
_KINDS = [
    ("tests", re.compile(r"тест|\btests?\b|\bspecs?\b|pytest|unittest|vitest|\bjest\b|phpunit|\bctest\b", re.IGNORECASE)),
    ("lint", re.compile(r"линт|\blint|формат|eslint|ruff|flake8|clippy|prettier|biome|\bvet\b|format", re.IGNORECASE)),
    ("types", re.compile(r"тип(?:ы|ов)|тайпчек|type-?check|\btypes?\b|\bmypy\b|\bpyright\b|\btsc\b", re.IGNORECASE)),
    ("build", re.compile(r"сборк|собрать|\bbuild\b|compile|компил", re.IGNORECASE)),
]
# Команды, которые не завершаются сами: проверкой они быть не могут.
_WATCH_RE = re.compile(r"(?:^|--|:|(?<!-k)\s)watch(?:-?all)?(?![\w./-])(?![=\s]+false\b)", re.IGNORECASE)
_ENDLESS_RE = re.compile(r"\b(?:dev|serve|start|preview)\b", re.IGNORECASE)
# "Tests: see `docs/testing.md`"
_DOCUMENT_RE = re.compile(r"^\S+\.(?:md|markdown|rst|adoc|txt|html?|json|ya?ml|toml|ini|cfg|xml)$", re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(r"^(?:\.{2,}|…|<[^<>]*>|-+|n/?a|todo|tbd)$", re.IGNORECASE)


def parse_commands(text: str) -> List[Tuple[str, str]]:
    """[(tests | lint | types | build | install, команда)] из раздела «Команды».

    Понимает пункты «- **Тесты:** `pytest`», таблицы, подзаголовки и блоки ```,
    в которых команда узнаётся по себе и по комментарию после неё.
    """
    found: List[Tuple[str, str]] = []
    for label, commands in _command_lines(_section(text)):
        for command, comment in commands:
            command = command.strip()
            if command.startswith("$ "):
                command = command[2:].strip()
            if not command or any(regex.search(command) for regex in (_PLACEHOLDER_RE, _DOCUMENT_RE, _WATCH_RE)):
                continue
            kind = _classify(label, comment, command)
            if kind and (kind, command) not in found:
                found.append((kind, command))
    return found


def _classify(label: str, comment: str, command: str) -> Optional[str]:
    named = label or comment
    if named:
        for kind, pattern in _KINDS:
            if pattern.search(named):
                # «Линтер и сборка: `npm run lint`, `npm run build`»: уточняем по самой команде.
                exact = next((name for name, item in _KINDS if item.search(command)), None)
                return exact if exact and dict(_KINDS)[exact].search(named) else kind
        if _INSTALL_RE.search(named):
            return "install"
        if label:
            return None  # «Запуск», «Деплой»: не проверка
    if _INSTALL_RE.search(command):
        return "install"
    if _ENDLESS_RE.search(command):
        return None
    return next((kind for kind, pattern in _KINDS if pattern.search(command)), None)


def _section(text: str) -> List[str]:
    """Строки раздела вместе с подразделами."""
    lines: List[str] = []
    level = 0
    fence = ""
    for line in text.splitlines():
        match = _FENCE_RE.match(line)
        if match:
            if not fence:
                fence = match.group(1)
            elif match.group(1).startswith(fence):
                fence = ""
        heading = _HEADING_RE.match(line) if not fence else None
        if heading:
            depth = len(heading.group(1))
            if level and depth <= level:
                level = 0
            if not level and _SECTION_RE.search(heading.group(2)):
                level = depth
                continue
        if level:
            lines.append(line)
    return lines


def _command_lines(lines: List[str]) -> List[Tuple[str, List[Tuple[str, str]]]]:
    """[(подпись, [(команда, комментарий)])]."""
    result: List[Tuple[str, List[Tuple[str, str]]]] = []
    heading = ""
    label = ""
    fence = ""
    for line in lines:
        match = _FENCE_RE.match(line)
        if match and (not fence or match.group(1).startswith(fence)):
            fence = "" if fence else match.group(1)
            if not fence:
                label = ""
            continue
        if fence:
            command, _, comment = line.partition(" #")
            if command.strip() and not command.lstrip().startswith("#"):
                result.append((label or heading, [(command, comment.strip())]))
            elif command.strip():
                label = command.strip("# \t")  # комментарий над командой подписывает её
            continue
        title = _HEADING_RE.match(line)
        if title:
            heading, label = title.group(2), ""
            continue
        codes = _CODE_RE.findall(line)
        if codes:
            before = line[: line.index("`")]
            rest = _CODE_RE.sub(" ", line)
            name = re.sub(r"[*_|:>\-\s]+", " ", before).strip() or re.sub(r"[*_|:>\-\s]+", " ", rest).strip()
            result.append((name or heading, [(code.strip(), "") for _ticks, code in codes]))
            label = ""
        elif line.strip():
            label = line.strip()
    return result
