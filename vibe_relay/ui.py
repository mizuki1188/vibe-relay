"""Вывод в терминал: UTF-8, ANSI-цвета, звуковой сигнал."""

from __future__ import annotations

import os
import sys
from typing import Optional

from .i18n import t

_COLORS = {
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
    "bold": "1",
    "dim": "2",
    "alert": "1;97;41",
}
_use_color = False


def setup() -> None:
    """Переводит вывод в UTF-8 и включает ANSI (в том числе в консоли Windows)."""
    global _use_color
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError, OSError):
            pass
    if os.environ.get("NO_COLOR"):
        _use_color = False
    elif os.environ.get("FORCE_COLOR"):
        _use_color = True
    else:
        _use_color = bool(getattr(sys.stdout, "isatty", lambda: False)())
    if _use_color and os.name == "nt":
        _enable_windows_ansi()


def _enable_windows_ansi() -> None:
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel32.GetStdHandle(-11))
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            # 0x0004 = ENABLE_VIRTUAL_TERMINAL_PROCESSING
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        # Старая консоль без ANSI: цвет не критичен, работа продолжается.
        pass


def color(text: str, name: str) -> str:
    if not _use_color:
        return text
    return "\033[%sm%s\033[0m" % (_COLORS[name], text)


def say(text: str = "", name: Optional[str] = None) -> None:
    print(color(text, name) if name else text, flush=True)


def error(text: str) -> None:
    sys.stdout.flush()
    print(color(text, "red"), file=sys.stderr, flush=True)


def bell() -> None:
    sys.stdout.write("\a")
    sys.stdout.flush()


def rule(title: str = "") -> None:
    line = "─" * 64
    say("── %s %s" % (title, line[: max(4, 60 - len(title))]) if title else line, "dim")


def human_duration(seconds: float) -> str:
    """3725 -> '1 ч 03 мин'."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return t("time.seconds", n=seconds)
    minutes = (seconds + 59) // 60
    if minutes < 60:
        return t("time.minutes", n=minutes)
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return t("time.hours", h=hours, m=minutes)
    days, hours = divmod(hours, 24)
    return t("time.days", d=days, h=hours)
