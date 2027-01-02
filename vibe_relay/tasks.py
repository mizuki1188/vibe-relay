"""Разбор и правка TASKS.md."""

from __future__ import annotations

import hashlib
import os
import re
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

KNOWN_TAGS = ("arch", "code", "test", "ui", "review")

_TASK_RE = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.*\S)\s*$")
_BOX_RE = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+\[)([ xX])(\]\s+)(.*\S)(\s*)$")
_TAG_RE = re.compile(r"[*_`]*\[([A-Za-z][\w-]*)\][*_`]*(?!\()")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
# {#login}, {after: db, api} или вместе: {#login after: db}
_META_RE = re.compile(r"\s*\{\s*(?:#([A-Za-z0-9][\w-]{0,39}))?\s*(?:after:\s*([^{}]*?))?\s*\}", re.ASCII)
_SYSTEM_ENCODING: Tuple[str, ...] = ("mbcs",) if os.name == "nt" else ()
AFTER_PREVIOUS = "prev"
AFTER_ALL = "all"


class Task:
    """Одна строка-чекбокс из TASKS.md."""

    def __init__(self, line_no: int, done: bool, tag: Optional[str], title: str, raw: str,
                 explicit_id: Optional[str] = None, after: Sequence[str] = ()) -> None:
        self.line_no = line_no
        self.done = done
        self.tag = tag  # один из KNOWN_TAGS или None
        self.title = title  # текст без тега и служебных пометок
        self.raw = raw  # строка файла без отступа
        self.explicit_id = explicit_id
        self.after = list(after)  # от каких задач зависит: id, prev или all
        self.id = explicit_id or ""  # уникален в файле, назначается в parse_tasks
        self.indent = 0
        self.details: List[str] = []  # строки с отступом под задачей

    @property
    def key(self) -> str:
        """Ключ, по которому задача узнаётся после правок файла агентом."""
        return re.sub(r"[\W_]+", " ", self.title).strip().lower()

    @property
    def label(self) -> str:
        return "[%s] %s" % (self.tag, self.title) if self.tag else self.title

    def __repr__(self) -> str:
        return "Task(%d, done=%s, tag=%s, %r)" % (self.line_no, self.done, self.tag, self.title)


def _encoding(data: bytes) -> str:
    """The encoding of a file. Without a BOM and not UTF-8 it is a guess, but writing it back restores every byte."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if _survives(data, "utf-8"):
        return "utf-8"
    text = data.decode("utf-8", errors="replace")
    if len(re.findall(r"[^\x00-\x7f\ufffd]", text)) > text.count("\ufffd"):
        return "utf-8"  # a few broken bytes do not make it something else
    # Three letters in a row from the upper half of the table: that is how Cyrillic looks in the Windows encoding.
    guesses = (*_SYSTEM_ENCODING, "cp1251" if re.search(rb"[\xa8\xb8\xc0-\xff]{3}", data) else "cp1252", "latin-1")
    return next(name for name in guesses if _survives(data, name))


def _survives(data: bytes, encoding: str) -> bool:
    try:
        return data.decode(encoding).encode(encoding) == data
    except UnicodeError:
        return False


def decode(data: bytes) -> str:
    """Терпимо к BOM, UTF-16 из Блокнота, кодировке Windows и битым байтам."""
    return data.decode(_encoding(data), errors="replace")


def read_text(path: Path) -> str:
    return decode(path.read_bytes())


def write_text(path: Path, text: str) -> None:
    """Пишет в кодировке и с переводами строк, которые у файла уже есть."""
    data = path.read_bytes() if path.exists() else b""
    encoding = _encoding(data)
    text = text.replace("\r\n", "\n")
    if (b"\r\n" if encoding != "utf-16" else "\r\n".encode("utf-16-le")) in data:
        text = text.replace("\n", "\r\n")
    temp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    try:
        temp.write_bytes(text.encode(encoding))
    except UnicodeEncodeError:  # an old encoding has no such character, UTF-8 has them all
        temp.write_bytes(text.encode("utf-8"))
    if path.is_symlink():
        # Замена файла превратила бы ссылку в обычный файл.
        path.write_bytes(temp.read_bytes())
        temp.unlink()
        return
    try:
        os.replace(temp, path)
    except PermissionError:
        # Windows: файл открыт в редакторе, который запрещает замену, но не запись.
        path.write_bytes(temp.read_bytes())
        temp.unlink()


def parse_tasks(text: str) -> List[Task]:
    """Возвращает список Task. Блоки ``` и HTML-комментарии пропускаются."""
    tasks: List[Task] = []
    fence: Optional[str] = None
    in_comment = False
    current: Optional[Task] = None
    # TaskFile edits by these line numbers. splitlines() would also break at U+2028, form feed and the like.
    for line_no, source in enumerate(re.split(r"\r?\n", text), 1):
        if fence:
            stripped = source.strip()
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                fence = None
            continue
        line, in_comment = _strip_comments(source, in_comment)
        match = _FENCE_RE.match(line)
        if match:
            fence = match.group(1)
            continue
        match = _TASK_RE.match(line)
        if not match:
            width = len(source) - len(source.lstrip())
            if current is not None and source.strip() and width > current.indent:
                current.details.append(source.strip())
            elif source.strip():
                current = None
            continue
        tag, title = _split_tag(match.group(3))
        title, explicit_id, after = _split_meta(title)
        if title:
            current = Task(line_no, match.group(2) in "xX", tag, title, line.strip(), explicit_id, after)
            current.indent = len(match.group(1))
            tasks.append(current)
    _assign_ids(tasks)
    return tasks


def _assign_ids(tasks: Sequence[Task]) -> None:
    """Явный {#id} или хэш текста: он не меняется, когда задачу переставляют."""
    explicit = {task.explicit_id for task in tasks if task.explicit_id}
    taken = set()
    for task in tasks:
        base = task.explicit_id or hashlib.sha1((task.key or task.title).encode("utf-8")).hexdigest()[:8]
        name, number = base, 1
        while name in taken or (name in explicit and name != task.explicit_id):
            number += 1
            name = "%s-%d" % (base, number)
        taken.add(name)
        task.id = name


def _strip_comments(line: str, in_comment: bool) -> Tuple[str, bool]:
    out: List[str] = []
    while line:
        if in_comment:
            end = line.find("-->")
            if end < 0:
                return "".join(out), True
            line = line[end + 3 :]
            in_comment = False
        else:
            start = line.find("<!--")
            if start < 0:
                out.append(line)
                break
            out.append(line[:start])
            line = line[start + 4 :]
            in_comment = True
    return "".join(out), in_comment


def _split_tag(body: str) -> Tuple[Optional[str], str]:
    """Первый известный тег задаёт роль; неизвестные теги остаются в тексте."""
    for match in _TAG_RE.finditer(body):
        tag = match.group(1).lower()
        if tag in KNOWN_TAGS:
            title = (body[: match.start()] + " " + body[match.end() :]).strip()
            title = re.sub(r"\s{2,}", " ", title).lstrip(":-– ").strip()
            return tag, title
    return None, body.strip()


def _split_meta(title: str) -> Tuple[str, Optional[str], List[str]]:
    explicit_id: Optional[str] = None
    after: List[str] = []
    for match in _META_RE.finditer(title):
        if match.group(1) is None and match.group(2) is None:
            continue  # просто фигурные скобки в тексте
        explicit_id = explicit_id or match.group(1)
        after += [name.strip().lstrip("#") for name in (match.group(2) or "").split(",") if name.strip()]
        title = title.replace(match.group(0), " ", 1)
    return re.sub(r"\s{2,}", " ", title).strip(), explicit_id, after


def load_tasks(path: Path) -> List[Task]:
    return parse_tasks(read_text(path))


def open_tasks(tasks: Iterable[Task]) -> List[Task]:
    return [task for task in tasks if not task.done]


def count_open_by_tag(tasks: Iterable[Task]) -> Counter[Optional[str]]:
    """{'arch': 2, 'code': 5, None: 1}: только незакрытые."""
    return Counter(task.tag for task in tasks if not task.done)


def is_completed(task: Task, before: Iterable[Task], after: Iterable[Task]) -> bool:
    """Is the task closed: fewer open tasks have its text, and it was not just reworded.

    An agent may also delete the line of a finished task. But if the line is gone, nothing new is ticked and
    there are as many open tasks as before, then it is the same open task in other words.
    """
    was, now = list(before), list(after)

    def open_count(tasks: Iterable[Task]) -> int:
        return sum(1 for item in tasks if not item.done and item.key == task.key)

    def done(tasks: Sequence[Task]) -> int:
        return sum(1 for item in tasks if item.done)

    if open_count(now) >= open_count(was):
        return False
    return done(now) > done(was) or len(open_tasks(now)) < len(open_tasks(was))


# ---------------------------------------------------------------- зависимости


def dependencies(task: Task, tasks: Sequence[Task]) -> Tuple[List[Task], List[str]]:
    """(задачи, от которых зависит эта; имена, которых в файле нет)."""
    index = next((i for i, item in enumerate(tasks) if item.id == task.id), 0)
    found: List[Task] = []
    unknown: List[str] = []
    by_id = {item.id: item for item in tasks}
    for name in task.after:
        if name == AFTER_ALL:
            found += tasks[:index]
        elif name == AFTER_PREVIOUS:
            found += tasks[max(0, index - 1) : index]
        elif name in by_id and by_id[name] is not task:
            found.append(by_id[name])
        else:
            unknown.append(name)
    return found, unknown


def waiting_for(task: Task, tasks: Sequence[Task]) -> List[str]:
    """Что ещё не закрыто из того, от чего зависит задача."""
    found, unknown = dependencies(task, tasks)
    return [item.label for item in found if not item.done] + unknown


# ---------------------------------------------------------------- правка файла


class TaskEditError(Exception):
    """Правка невозможна: code годится для сообщения пользователю."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class TaskFile:
    """Правит строки задач, не трогая остальной текст файла."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.text = read_text(path) if path.exists() else ""
        self.lines = self.text.replace("\r\n", "\n").split("\n")
        self.tasks = parse_tasks("\n".join(self.lines))

    def _reparse(self) -> None:
        self.tasks = parse_tasks("\n".join(self.lines))

    def get(self, task_id: str) -> Task:
        for task in self.tasks:
            if task.id == task_id:
                return task
        raise TaskEditError("task_missing", task_id)

    def save(self) -> None:
        text = "\n".join(self.lines)
        if text != self.text.replace("\r\n", "\n"):
            write_text(self.path, text)
            self.text = text

    def _block_end(self, task: Task) -> int:
        """Индекс строки сразу после задачи и её подробностей."""
        end = task.line_no
        for index in range(task.line_no, len(self.lines)):
            line = self.lines[index]
            if not line.strip():
                continue
            width = len(line) - len(line.lstrip())
            if width <= task.indent or _TASK_RE.match(line):
                break
            end = index + 1
        return end

    def set_done(self, task: Task, done: bool) -> None:
        index = task.line_no - 1
        match = _BOX_RE.match(self.lines[index])
        if not match:
            raise TaskEditError("task_missing", task.id)
        self.lines[index] = "".join(
            [match.group(1), "x" if done else " ", match.group(3), match.group(4), match.group(5)])
        self._reparse()

    def _pin(self, names: Sequence[str]) -> None:
        """Записывает id в строки задач, на которые ссылаются: иначе правка заголовка оборвала бы связь."""
        for task in self.tasks:
            match = _BOX_RE.match(self.lines[task.line_no - 1])
            if task.id in names and not task.explicit_id and match:
                self.lines[task.line_no - 1] = match.group(1) + match.group(2) + match.group(3) + compose(
                    task.title, task.tag, task.id, task.after)
        self._reparse()

    def update(self, task_id: str, title: Optional[str] = None, tag: Optional[str] = None,
               after: Optional[Sequence[str]] = None, details: Optional[str] = None) -> Task:
        """tag="" снимает тег. Незаданные поля не меняются."""
        self._pin(after or [])
        task = self.get(task_id)
        index = task.line_no - 1
        match = _BOX_RE.match(self.lines[index])
        if not match:
            raise TaskEditError("task_missing", task_id)
        new_title = task.title if title is None else clean_title(title)
        new_tag = task.tag if tag is None else (check_tag(tag) or None)
        new_after = task.after if after is None else list(after)
        self.lines[index] = match.group(1) + match.group(2) + match.group(3) + compose(
            new_title, new_tag, task.explicit_id, new_after)
        if details is not None:
            end = self._block_end(task)
            self.lines[index + 1 : end] = _detail_lines(details, task.indent)
        self._reparse()
        return next(item for item in self.tasks if item.line_no == index + 1)

    def add(self, title: str, tag: Optional[str] = None, details: str = "", after: Sequence[str] = (),
            before_id: Optional[str] = None) -> Task:
        body = compose(clean_title(title), check_tag(tag or "") or None, None, after)
        self._pin(after)
        block = ["- [ ] " + body] + _detail_lines(details, 0)
        if before_id:
            index = self.get(before_id).line_no - 1
        elif self.tasks:
            index = self._block_end(self.tasks[-1])
        else:
            while self.lines and not self.lines[-1].strip():
                self.lines.pop()
            if self.lines:
                self.lines.append("")
            index = len(self.lines)
            block.append("")
        self.lines[index:index] = block
        self._reparse()
        return next(item for item in self.tasks if item.line_no == index + 1)

    def delete(self, task_id: str) -> None:
        task = self.get(task_id)
        del self.lines[task.line_no - 1 : self._block_end(task)]
        self._reparse()

    def reorder(self, order: Sequence[str]) -> None:
        """Переставляет блоки задач. Заголовки и прочий текст остаются на местах."""
        ids = [task.id for task in self.tasks]
        if sorted(order) != sorted(ids):
            raise TaskEditError("order_mismatch")
        spans = {task.id: (task.line_no - 1, self._block_end(task)) for task in self.tasks}
        blocks = {name: self.lines[start:end] for name, (start, end) in spans.items()}
        for slot, name in reversed(list(zip(ids, order))):
            start, end = spans[slot]
            self.lines[start:end] = blocks[name]
        self._reparse()


def clean_title(title: str) -> str:
    title = re.sub(r"\s+", " ", title).strip()
    if not title:
        raise TaskEditError("empty_title")
    return title


def check_tag(tag: str) -> str:
    tag = tag.strip().lower()
    if tag and tag not in KNOWN_TAGS:
        raise TaskEditError("bad_tag", tag)
    return tag


def compose(title: str, tag: Optional[str], explicit_id: Optional[str], after: Sequence[str]) -> str:
    parts = (["[%s]" % tag] if tag else []) + [title]
    meta = (["#" + explicit_id] if explicit_id else []) + (["after: " + ", ".join(after)] if after else [])
    if meta:
        parts.append("{%s}" % " ".join(meta))
    return " ".join(parts)


def _detail_lines(details: str, indent: int) -> List[str]:
    return [" " * (indent + 6) + line.strip() for line in details.replace("\r\n", "\n").split("\n") if line.strip()]


def newly_closed(before: Sequence[Task], after: Sequence[Task]) -> List[Task]:
    """Задачи, которые закрылись между двумя чтениями файла (в новой нумерации)."""
    was_open: Counter[str] = Counter(task.key for task in before if not task.done)
    still_open: Counter[str] = Counter(task.key for task in after if not task.done)
    closed: Dict[str, int] = {key: was_open[key] - still_open[key] for key in was_open}
    result = []
    for task in reversed(list(after)):
        if task.done and closed.get(task.key, 0) > 0:
            closed[task.key] -= 1
            result.append(task)
    return result[::-1]


def reopen(path: Path, tasks: Sequence[Task]) -> None:
    """Возвращает [x] обратно на [ ]."""
    if not tasks:
        return
    editor = TaskFile(path)
    numbers = {task.line_no for task in tasks}
    for task in list(editor.tasks):
        if task.line_no in numbers and task.done:
            editor.set_done(task, False)
    editor.save()
