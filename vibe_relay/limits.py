"""Распознавание лимитов в выводе агентов и времени их сброса."""

from __future__ import annotations

import re
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, Iterable, List, Optional, Pattern, Sequence

from .i18n import t

# Применяются, когда агент завершился с ошибкой (к последним строкам вывода).
DEFAULT_LIMIT_PATTERNS = [
    r"rate[ _-]?limit",
    r"usage[ _-]?limit",
    r"\bquota\b|insufficient_quota",
    r"too many requests",
    r"try again (?:in|at)\b",
    r"(?<![\d.,:/#-])429(?!\d)|status[\"']?\s*[:=]\s*429",
    r"limit reached",
    r"(?:hit|reached) your .{0,40}(?:limit|budget)",
    r"out of (?:usage )?credits|credit balance is too low",
]

# Более строгий набор: агент вышел с кодом 0, но задачу не закрыл. Здесь нельзя
# реагировать на любое упоминание "rate limit", иначе задача вида "сделай
# rate limit в API" выглядела бы как исчерпанный лимит самого агента.
DEFAULT_STRICT_PATTERNS = [
    r"(?:hit|reached) your .{0,40}(?:limit|budget)",
    r"usage limit reached|session limit reached|weekly limit reached",
    r"limit.{0,80}try again (?:in|at)\b",
    r"^\W*(?:error:?\s*)?(?:429\W+)?too many requests\W*$",
]

TAIL_FAILED = 15  # сколько последних непустых строк смотреть при ошибке
TAIL_OK = 5  # и сколько при коде 0
STRICT_MAX_LINE = 300
MIN_COOLDOWN = 60  # секунд
MAX_COOLDOWN = 32 * 24 * 3600
RESET_MARGIN = 30  # запас после обещанного времени сброса
JUST_PASSED = 600  # a reset time this fresh is over already, it is not about tomorrow or next week

_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


class LimitHit:
    def __init__(self, line: str, until: Optional[float] = None) -> None:
        self.line = line  # строка вывода, по которой распознан лимит
        self.until = until  # время сброса (epoch) или None, если CLI его не назвал

    def cooldown_until(self, now: float, default_minutes: float) -> float:
        if self.until is not None:
            until = self.until + RESET_MARGIN
        else:
            until = now + default_minutes * 60
        return max(until, now + MIN_COOLDOWN)


class LimitDetector:
    """Копит хвост вывода и после завершения процесса решает, был ли лимит."""

    def __init__(self, patterns: Optional[Sequence[str]] = None,
                 strict_patterns: Optional[Sequence[str]] = None) -> None:
        self._patterns = _compile(patterns or DEFAULT_LIMIT_PATTERNS)
        self._strict = _compile(strict_patterns or DEFAULT_STRICT_PATTERNS)
        self._tail: Deque[str] = deque(maxlen=TAIL_FAILED)
        self._rejected = False
        self._rejected_until: Optional[float] = None
        self._failed = False

    def feed(self, text: str) -> None:
        for line in strip_ansi(text).splitlines():
            line = line.strip()
            if line:
                self._tail.append(line)

    def mark_rejected(self, until: Optional[float]) -> None:
        """Структурное событие CLI: запрос отклонён из-за лимита."""
        self._rejected = True
        if until:
            self._rejected_until = until

    def mark_failed(self) -> None:
        """CLI сам сообщил об ошибке, даже если код возврата равен 0."""
        self._failed = True

    def clear_failed(self) -> None:
        """Ошибка пережита: после неё CLI продолжил работать."""
        self._failed = False
        self._tail.clear()

    def finish(self, exit_code: int, completed: bool, now: float) -> Optional[LimitHit]:
        """LimitHit или None. completed: закрыта ли задача в TASKS.md."""
        failed = self._failed or exit_code != 0
        if not failed and completed:
            return None
        lines = list(self._tail)
        if failed:
            index = _last_match(lines, self._patterns)
        else:
            lines = lines[-TAIL_OK:]
            index = _last_match(lines, self._strict, STRICT_MAX_LINE)
        if index is None and not self._rejected:
            return None
        if index is None:
            line, until = t("event.rejected"), None
        else:
            line = lines[index]
            until = parse_reset(line, now)
            if until is None:
                until = parse_reset(" ".join(lines[index : index + 3]), now)
        if until is None:
            until = _sane(self._rejected_until, now)
        return LimitHit(line[:300], until)


def _compile(patterns: Iterable[str]) -> List[Pattern[str]]:
    return [re.compile(pattern, re.IGNORECASE) for pattern in patterns]


def _last_match(lines: Sequence[str], patterns: Sequence[Pattern[str]],
                max_length: Optional[int] = None) -> Optional[int]:
    for index in range(len(lines) - 1, -1, -1):
        if max_length and len(lines[index]) > max_length:
            continue
        if any(pattern.search(lines[index]) for pattern in patterns):
            return index
    return None


# ---------------------------------------------------------------- время сброса

_UNIT_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
_DURATION = r"\d+(?:\.\d+)?\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![A-Za-z])"
_IN_RE = re.compile(
    r"(?:try again|retry|resets?|available(?: again)?)\s*(?:in|after)\s*:?\s*"
    r"((?:%s[\s,]*(?:and\s+)?)+)" % _DURATION,
    re.IGNORECASE,
)
_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([dhms])", re.IGNORECASE)
_EPOCH_RE = re.compile(r"limit reached\s*\|\s*(\d{10}|\d{13})\b", re.IGNORECASE)

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_TIME = r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?(?::\d{2}(?:\.\d+)?)?\s*(?P<ampm>[ap]\.?m\b\.?)?"
_AT_RE = re.compile(
    r"(?:try again|resets?|available again)(?:\s+(?:at|on|after it resets on))?\s*:?\s+"
    r"(?:"
    r"(?P<iso>\d{4}-\d{2}-\d{2})(?:[T\s]+%s(?P<offset>Z\b|[+-]\d{2}:?\d{2})?)?"
    r"|(?P<month>%s)[a-z]*\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(?P<year>20\d{2})\b)?"
    r"(?:,?\s*(?:at\s+)?%s)?"
    r"|(?:(?P<weekday>%s)[a-z]*\.?,?\s+(?:at\s+)?)?%s"
    r")\s*(?P<tz>UTC|GMT|\([A-Za-z_]+(?:/[A-Za-z_+\-0-9]+)*\))?"
    % (
        _TIME.replace("<", "<i_"),
        "|".join(_MONTHS),
        _TIME.replace("<", "<m_"),
        "|".join(_WEEKDAYS),
        _TIME,
    ),
    re.IGNORECASE,
)


def parse_reset(text: str, now: float) -> Optional[float]:
    """Достаёт из сообщения CLI время сброса лимита. Возвращает epoch или None.

    Понимает форматы Claude Code и Codex: "try again in 2h 15m",
    "resets 3:45pm", "resets Mon 12:00am", "resets 3pm (Europe/Kyiv)",
    "try again at Mar 20th, 2027 3:36 PM", "usage limit reached|1760000000".
    """
    match = _EPOCH_RE.search(text)
    if match:
        return _sane(int(match.group(1)), now)
    match = _IN_RE.search(text)
    if match:
        total = sum(
            float(number) * _UNIT_SECONDS[unit.lower()]
            for number, unit in _PART_RE.findall(match.group(1))
        )
        return _sane(now + total, now)
    match = _AT_RE.search(text)
    if match:
        try:
            return _sane(_resolve_at(match.groupdict(), now), now)
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _sane(until: Optional[float], now: float) -> Optional[float]:
    if not until:
        return None
    if until > 1e11:  # миллисекунды
        until /= 1000.0
    if now - JUST_PASSED < until <= now:
        return now + 1
    return float(until) if now < until <= now + MAX_COOLDOWN else None


def _zone(name: Optional[str]) -> Any:
    if not name:
        return None  # местное время
    name = name.strip("()")
    if name.upper() in ("UTC", "GMT"):
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        # На Windows без пакета tzdata базы зон нет. CLI печатает время в зоне
        # этого же компьютера, поэтому местное время подходит.
        return None


def _resolve_at(parts: Dict[str, Any], now: float) -> float:
    zone = _zone(parts["tz"])
    current = datetime.fromtimestamp(now, zone)

    def clock(prefix: str) -> tuple[int, int]:
        hour = parts[prefix + "hour"]
        if hour is None:
            return 0, 0
        hour, minute = int(hour), int(parts[prefix + "minute"] or 0)
        ampm = (parts[prefix + "ampm"] or "").lower()
        if ampm:
            if not 1 <= hour <= 12:
                raise ValueError("bad 12-hour clock")
            hour = hour % 12 + (12 if ampm.startswith("p") else 0)
        elif prefix == "" and parts["minute"] is None:
            raise ValueError("bare number is not a time")
        return hour, minute

    if parts["iso"]:
        hour, minute = clock("i_")
        date = datetime.strptime(parts["iso"], "%Y-%m-%d")
        if parts["offset"]:
            zone = datetime.strptime(parts["offset"].upper(), "%z").tzinfo
        return datetime(date.year, date.month, date.day, hour, minute, tzinfo=zone).timestamp()

    if parts["month"]:
        hour, minute = clock("m_")
        month = _MONTHS.index(parts["month"].lower()[:3]) + 1
        year = int(parts["year"] or current.year)
        result = datetime(year, month, int(parts["day"]), hour, minute, tzinfo=zone)
        if not parts["year"] and result.timestamp() <= now - JUST_PASSED:
            result = result.replace(year=year + 1)
        return result.timestamp()

    hour, minute = clock("")
    result = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if parts["weekday"]:
        target = _WEEKDAYS.index(parts["weekday"].lower()[:3])
        result += timedelta(days=(target - result.weekday()) % 7)
        if result.timestamp() <= now - JUST_PASSED:
            result += timedelta(days=7)
    elif result.timestamp() <= now - JUST_PASSED:
        result += timedelta(days=1)
    return result.timestamp()
