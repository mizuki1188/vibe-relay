"""Промпты для агентов и работа с HANDOFF.md."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from .i18n import project_language, t
from .tasks import Task, read_text, write_text
from .templates import JOURNAL_MARKER, PROMPTS

_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}))?")


def timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def build_prompt(task: Task, project: Path, agent: Optional[str] = None, notes: Sequence[str] = ()) -> str:
    """Промпт для CLI-агента или (agent=None) для вставки в Antigravity IDE."""
    lang = project_language(project)
    prompt = PROMPTS[lang]
    intro = prompt["agent"].format(agent=agent) if agent else prompt["antigravity"]
    extra = "".join(t("note.prefix", lang, note=note) for note in notes)
    return prompt["body"].format(
        intro=intro,
        project=project,
        date=timestamp(),
        line_no=task.line_no,
        task=task.raw,
        extra=extra,
    )


def fenced(text: str) -> str:
    """Блок кода, который не закроется раньше времени из-за ``` внутри текста."""
    longest = max((len(run) for run in re.findall(r"`{3,}", text)), default=2)
    fence = "`" * (longest + 1)
    return "%s\n%s\n%s" % (fence, text.rstrip("\n"), fence)


def add_entry(path: Path, author: str, title: str, fields: Sequence[Tuple[str, str]], block: str = "") -> None:
    """Автозапись vibe, когда агент не успел или забыл обновить журнал."""
    lines = ["## %s · %s · %s" % (timestamp(), author, title)]
    lines += ["- **%s:** %s" % (name, value) for name, value in fields]
    if block:
        lines += ["", fenced(block)]
    insert(path, "\n".join(lines) + "\n")


def insert(path: Path, entry: str) -> None:
    """Ставит запись наверх журнала, сразу под маркером."""
    text = read_text(path) if path.exists() else "# HANDOFF.md\n\n%s\n" % JOURNAL_MARKER
    text = text.replace("\r\n", "\n")
    # Маркер упоминается и в пояснении, поэтому нужна строка, где он стоит один.
    match = re.search(r"^%s[ \t]*$" % re.escape(JOURNAL_MARKER), text, re.MULTILINE)
    if not match:
        match = re.match(r"(?:\s*# [^\n]*\n)?", text)
    assert match is not None
    head, tail = text[: match.end()], text[match.end() :]
    text = "%s\n\n%s\n%s" % (head.rstrip("\n"), entry, tail.lstrip("\n"))
    write_text(path, text.lstrip("\n"))


def entries(text: str) -> List[List[str]]:
    """Записи журнала строками, сверху вниз. Примеры в блоках ``` не считаются."""
    result: List[List[str]] = []
    current: Optional[List[str]] = None
    fence = ""
    for line in re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL).splitlines():
        match = re.match(r"\s*(`{3,}|~{3,})", line)
        if match and not fence:
            fence = match.group(1)
            continue
        if fence:
            if match and match.group(1).startswith(fence):
                fence = ""
            continue
        if line.startswith("## "):
            current = [line]
            result.append(current)
        elif current is not None and line.strip():
            current.append(line.rstrip())
    return result


def raw_entries(text: str) -> List[str]:
    """Записи журнала вместе с блоками кода: для переноса из рабочей копии."""
    result: List[List[str]] = []
    fence = ""
    text = text.replace("\r\n", "\n")
    marker = re.search(r"^%s[ \t]*$" % re.escape(JOURNAL_MARKER), text, re.MULTILINE)
    for line in (text[marker.end() :] if marker else text).split("\n"):
        match = re.match(r"\s*(`{3,}|~{3,})", line)
        if match and not fence:
            fence = match.group(1)
        elif match and match.group(1).startswith(fence):
            fence = ""
        elif not fence and line.startswith("## "):
            result.append([])
        if result:
            result[-1].append(line)
    return ["\n".join(lines).strip() for lines in result]


def latest_entry(text: str, max_lines: int = 12) -> List[str]:
    """Последняя запись журнала: по дате в заголовке, иначе верхняя."""
    found = entries(text)
    if not found:
        lines = [line.rstrip() for line in text.splitlines() if line.strip()]
        return lines[-max_lines:]

    def order(item: Tuple[int, List[str]]) -> Tuple[str, str, int]:
        index, entry = item
        match = _DATE_RE.search(entry[0])
        date, time = (match.group(1), (match.group(2) or "").zfill(5)) if match else ("", "")
        # При равной дате новее та запись, что стоит выше.
        return date, time, -index

    best = max(enumerate(found), key=order)[1]
    if len(best) > max_lines:
        best = best[:max_lines] + ["…"]
    return best
