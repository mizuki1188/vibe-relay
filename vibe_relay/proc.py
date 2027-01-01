"""Дочерние процессы: запуск группой, построчный вывод, остановка вместе с потомками."""

from __future__ import annotations

import locale
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Union

# Процесс мог оставить фонового потомка (dev-сервер), который держит его stdout
# открытым. Столько секунд ждём остаток вывода после выхода самого процесса.
DRAIN_SECONDS = 3
_NOTHING = object()


class Interrupted(Exception):
    """Процесс остановлен по команде пользователя (stop, switch) или по таймауту."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def child_env(**extra: str) -> Dict[str, str]:
    """Окружение для дочерних программ без следов упаковки самого vibe (PyInstaller)."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            original = env.pop(name + "_ORIG", None)
            if original is not None:
                env[name] = original
            else:
                env.pop(name, None)
    # В pipe Python на Windows пишет в старой кодировке и падает на символах, которых в ней нет:
    # проверка, зелёная в консоли, у нас стала бы красной.
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.update(extra)
    return env


def spawn(command: Union[str, Sequence[str]], cwd: str, env: Dict[str, str], stdin: bool = False,
          shell: bool = False) -> subprocess.Popen[bytes]:
    """Запускает процесс в собственной группе, чтобы остановить его целиком."""
    options: Dict[str, Any] = {}
    if os.name == "nt":
        options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        options["start_new_session"] = True
    return subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        shell=shell,
        stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        **options,
    )


def decode(raw: bytes) -> str:
    """UTF-8, а если не вышло, кодировка системы (старые программы на Windows)."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        if os.name == "nt":
            return raw.decode(locale.getpreferredencoding(False), errors="replace")
        return raw.decode("utf-8", errors="replace")


def stream(process: subprocess.Popen[bytes], stdin_text: Optional[str] = None,
           interrupt: Optional[Callable[[], Optional[str]]] = None,
           timeout: Optional[float] = None, idle_timeout: Optional[float] = None) -> Iterator[str]:
    """Строки вывода по мере появления. Чтение в потоке, чтобы работал Ctrl+C на Windows.

    interrupt() опрашивается пять раз в секунду; его непустой ответ или таймаут
    останавливают процесс исключением Interrupted.
    """
    lines: queue.Queue[Any] = queue.Queue()

    def read() -> None:
        assert process.stdout is not None
        try:
            for raw in iter(process.stdout.readline, b""):
                lines.put(decode(raw).rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        lines.put(None)
        process.stdout.close()

    def write() -> None:
        if process.stdin is None:
            return
        try:
            if stdin_text is not None:
                process.stdin.write(stdin_text.encode("utf-8"))
            process.stdin.close()
        except OSError:
            pass  # программа закрыла stdin раньше; причина будет видна в её выводе

    threading.Thread(target=write, daemon=True).start()
    threading.Thread(target=read, daemon=True).start()
    started = heard = time.monotonic()
    exited_at: Optional[float] = None
    checked = 0.0
    while True:
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            line = _NOTHING
        now = time.monotonic()
        if now - checked >= 0.2:
            checked = now
            reason = interrupt() if interrupt else None
            if not reason and timeout and now - started > timeout:
                reason = "timeout"
            if not reason and idle_timeout and line is _NOTHING and now - heard > idle_timeout:
                reason = "idle"
            if reason:
                raise Interrupted(reason)
        if line is None:
            return
        if line is not _NOTHING:
            heard = now
            yield line
        elif process.poll() is not None:
            exited_at = exited_at or now
            if now - exited_at > DRAIN_SECONDS:
                return


def kill_tree(process: subprocess.Popen[bytes], grace: float = 5) -> None:
    """Останавливает процесс вместе с дочерними: сначала просьбой, потом силой."""
    if os.name == "nt":
        if process.poll() is None:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _wait(process, grace)
        if process.poll() is None:
            process.kill()
        return
    steps: List[int] = [signal.SIGINT, signal.SIGTERM, signal.SIGKILL]
    for step in steps:
        if not _signal_group(process.pid, step):
            return  # в группе не осталось никого
        _wait(process, grace)
        if process.poll() is not None and step != signal.SIGKILL:
            # Сам процесс вышел. Потомкам даём столько же времени и добиваем.
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                if not _signal_group(process.pid, 0):
                    return
                time.sleep(0.05)


def _wait(process: subprocess.Popen[bytes], seconds: float) -> None:
    try:
        process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        pass


def _signal_group(pid: int, number: int) -> bool:
    try:
        os.killpg(pid, number)
        return True
    except (ProcessLookupError, PermissionError):
        return False
