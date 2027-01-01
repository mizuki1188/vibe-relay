"""Локальная статистика запусков: ~/.vibe_relay/telemetry.db. Никуда не отправляется."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .events import Usage
from .i18n import t
from .store import VibeError, data_dir

SUCCESS = "success"
LIMIT = "limit"
QA_FAILED = "qa_failed"
ERROR = "error"
STOPPED = "stopped"

_SCHEMA = """
CREATE TABLE attempts (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    branch TEXT NOT NULL DEFAULT '',
    task_key TEXT NOT NULL,
    task_label TEXT NOT NULL,
    tag TEXT NOT NULL DEFAULT '',
    agent TEXT NOT NULL,
    model TEXT,
    started_at REAL NOT NULL,
    duration_ms INTEGER NOT NULL,
    status TEXT NOT NULL,
    exit_code INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cache_read_tokens INTEGER,
    cache_write_tokens INTEGER,
    total_tokens INTEGER,
    cost_usd REAL,
    cost_source TEXT,
    turns INTEGER,
    qa_status TEXT NOT NULL DEFAULT '',
    qa_first INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX attempts_started ON attempts (started_at);
CREATE INDEX attempts_project ON attempts (project, started_at);
CREATE TABLE checks (
    attempt_id TEXT NOT NULL REFERENCES attempts (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    command TEXT NOT NULL,
    status TEXT NOT NULL,
    exit_code INTEGER,
    duration_ms INTEGER NOT NULL
);
CREATE INDEX checks_attempt ON checks (attempt_id);
"""
_VERSION = 1

_SUMS = """
    COUNT(*) AS attempts,
    SUM(status = 'success') AS closed,
    SUM(status = 'limit') AS limits,
    SUM(status = 'qa_failed') AS qa_failed,
    SUM(status = 'error') AS errors,
    SUM(status = 'stopped') AS stopped,
    SUM(input_tokens) AS input_tokens,
    SUM(output_tokens) AS output_tokens,
    SUM(cache_read_tokens) AS cache_read_tokens,
    SUM(cache_write_tokens) AS cache_write_tokens,
    SUM(total_tokens) AS total_tokens,
    SUM(cost_usd) AS cost_usd,
    SUM(cost_usd IS NULL) AS without_cost,
    SUM(cost_source = 'estimated') AS estimated_cost,
    SUM(duration_ms) AS duration_ms,
    SUM(turns) AS turns,
    SUM(qa_first) AS qa_first,
    SUM(qa_first = 1 AND qa_status = 'passed') AS qa_first_passed
"""


@dataclass
class Attempt:
    """Один запуск одного агента над одной задачей."""

    id: str
    project: str
    task_key: str
    task_label: str
    agent: str
    started_at: float
    duration_ms: int
    status: str
    tag: str = ""
    branch: str = ""
    exit_code: Optional[int] = None
    usage: Usage = field(default_factory=Usage)
    qa_status: str = ""
    qa_first: bool = False  # первая проверка этой задачи, а не починка
    checks: Sequence[Mapping[str, Any]] = ()


def database_path() -> Path:
    return data_dir() / "telemetry.db"


def estimate_cost(usage: Usage, prices: Optional[Mapping[str, Any]]) -> None:
    """Если CLI не назвал стоимость, считает её по ценам из конфига (за миллион токенов)."""
    if usage.cost_usd is not None or not prices:
        return
    pairs = [(usage.input_tokens, "input"), (usage.output_tokens, "output"),
             (usage.cache_read_tokens, "cache_read"), (usage.cache_write_tokens, "cache_write")]
    known = [(tokens, float(prices[name])) for tokens, name in pairs if tokens is not None and name in prices]
    if known:
        usage.cost_usd = sum(tokens * price for tokens, price in known) / 1e6
        usage.cost_source = "estimated"


class Telemetry:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or database_path()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=10)
        try:
            self._prepare(connection)
        except BaseException:
            connection.close()
            raise
        return connection

    @staticmethod
    def _prepare(connection: sqlite3.Connection) -> None:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        if connection.execute("PRAGMA user_version").fetchone()[0] < _VERSION:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                # Пока ждали блокировку, схему мог создать соседний процесс.
                if connection.execute("PRAGMA user_version").fetchone()[0] < _VERSION:
                    for statement in _SCHEMA.split(";"):
                        if statement.strip():
                            connection.execute(statement)
                    connection.execute("PRAGMA user_version = %d" % _VERSION)

    def record(self, attempt: Attempt) -> None:
        usage = attempt.usage
        row = {
            "id": attempt.id, "project": attempt.project, "branch": attempt.branch, "task_key": attempt.task_key,
            "task_label": attempt.task_label, "tag": attempt.tag, "agent": attempt.agent, "model": usage.model,
            "started_at": attempt.started_at, "duration_ms": attempt.duration_ms, "status": attempt.status,
            "exit_code": attempt.exit_code, "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens, "cache_write_tokens": usage.cache_write_tokens,
            "total_tokens": usage.total(), "cost_usd": usage.cost_usd, "cost_source": usage.cost_source,
            "turns": usage.turns, "qa_status": attempt.qa_status, "qa_first": int(attempt.qa_first),
        }
        with closing(self._connect()) as connection, connection:
            connection.execute("INSERT OR REPLACE INTO attempts (%s) VALUES (%s)" % (
                ", ".join(row), ", ".join(":" + name for name in row)), row)
            connection.executemany("INSERT INTO checks VALUES (?, ?, ?, ?, ?, ?)", [
                (attempt.id, item["name"], item["command"], item["status"], item["exit_code"], item["duration_ms"])
                for item in attempt.checks])

    def _query(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            with closing(self._connect()) as connection:
                return [dict(row) for row in connection.execute(sql, params)]
        except sqlite3.Error as exc:
            raise VibeError(t("stats.broken", path=self.path, error=exc)) from exc

    def summary(self, project: Optional[str] = None, days: int = 30, now: Optional[float] = None) -> Dict[str, Any]:
        """Сводка за последние days календарных дней, считая сегодняшний."""
        now = time.time() if now is None else now
        midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        first_day = midnight - timedelta(days=days - 1)
        where = "started_at >= ?"
        params: List[Any] = [first_day.timestamp()]
        if project:
            where, params = where + " AND project = ?", params + [project]

        def grouped(column: str, order: str = "MAX(started_at) DESC") -> List[Dict[str, Any]]:
            return self._query("SELECT %s, MAX(started_at) AS last_at, %s FROM attempts WHERE %s GROUP BY %s ORDER BY %s"
                               % (column, _SUMS, where, column, order), params)

        totals = self._query("SELECT %s FROM attempts WHERE %s" % (_SUMS, where), params)
        by_day = self._query(
            "SELECT date(started_at, 'unixepoch', 'localtime') AS day, agent, SUM(total_tokens) AS total_tokens, "
            "SUM(cost_usd) AS cost_usd, SUM(status = 'success') AS closed, COUNT(*) AS attempts "
            "FROM attempts WHERE %s GROUP BY day, agent ORDER BY day, agent" % where, params)
        return {
            "days": days,
            "from": first_day.strftime("%Y-%m-%d"),
            "to": midnight.strftime("%Y-%m-%d"),
            "project": project,
            "totals": _with_rates(totals[0] if totals else {}),
            "by_project": [_with_rates(row) for row in grouped("project")],
            "by_agent": [_with_rates(row) for row in grouped("agent")],
            "by_day": by_day,
        }

    def recent(self, project: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        where = "WHERE project = ?" if project else ""
        params: List[Any] = [project, limit] if project else [limit]
        rows = self._query("SELECT * FROM attempts %s ORDER BY started_at DESC LIMIT ?" % where, params)
        checks: Dict[str, List[Dict[str, Any]]] = {}
        if rows:
            marks = ", ".join("?" * len(rows))
            for check in self._query("SELECT * FROM checks WHERE attempt_id IN (%s)" % marks, [r["id"] for r in rows]):
                checks.setdefault(check.pop("attempt_id"), []).append(check)
        return [dict(row, checks=checks.get(row["id"], [])) for row in rows]


def _with_rates(row: Dict[str, Any]) -> Dict[str, Any]:
    """Добавляет проценты. Лимит и ручная остановка неудачей агента не считаются."""
    counted = ("attempts", "closed", "limits", "qa_failed", "errors", "stopped", "duration_ms", "turns", "qa_first",
               "qa_first_passed", "without_cost", "estimated_cost")
    result = dict(row)
    for name in counted:
        result[name] = result.get(name) or 0
    for name in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "total_tokens", "cost_usd"):
        result.setdefault(name, None)
    finished = result["closed"] + result["qa_failed"] + result["errors"]
    result["success_rate"] = result["closed"] / finished if finished else None
    result["first_pass_rate"] = result["qa_first_passed"] / result["qa_first"] if result["qa_first"] else None
    return result


# ---------------------------------------------------------------- вид для терминала


def short_number(value: Optional[float]) -> str:
    """1234567 -> 1.2M. Неизвестное показывается прочерком, а не нулём."""
    if value is None:
        return "—"
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if value >= limit * 0.9995:
            text = "%.1f" % (value / limit)
            return (text[:-2] if text.endswith(".0") else text) + suffix
    return "%d" % value


def money(row: Mapping[str, Any]) -> str:
    """~ значит, что стоимость посчитана по ценам из конфига; + что известна не для всех запусков."""
    cost = row.get("cost_usd")
    if cost is None:
        return "—"
    return "%s$%.2f%s" % ("~" if row.get("estimated_cost") else "", cost, "+" if row.get("without_cost") else "")


def percent(value: Optional[float]) -> str:
    return "—" if value is None else "%d%%" % round(value * 100)


def table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> List[str]:
    """Первый столбец по левому краю, остальные по правому."""
    widths = [max(len(row[index]) for row in [header, *rows]) for index in range(len(header))]
    return ["  ".join([row[0].ljust(widths[0])] + [cell.rjust(width) for cell, width in zip(row[1:], widths[1:])])
            for row in [header, *rows]]
