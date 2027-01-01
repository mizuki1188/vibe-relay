"""PATH для демона, запущенного из графического приложения.

Программа из Finder или меню рабочего стола получает урезанный PATH: в нём нет ни
~/.local/bin, ни Homebrew, ни node из nvm, а значит не видно и самих агентов.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import List

_MARK = "__VIBE_PATH__"
_COMMON = [
    "~/.local/bin", "~/.claude/local", "~/.bun/bin", "~/.cargo/bin", "~/.opencode/bin", "~/.npm-global/bin",
    "~/.volta/bin", "~/.deno/bin", "/opt/homebrew/bin", "/usr/local/bin",
]


def login_shell_path(timeout: float = 5) -> List[str]:
    """PATH, который видит пользователь в терминале. Пусто, если спросить не вышло."""
    shell = os.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/sh")
    try:
        result = subprocess.run(
            [shell, "-ilc", 'printf "%s%%s%s" "$PATH"' % (_MARK, _MARK)], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, start_new_session=True)
    except (OSError, subprocess.TimeoutExpired):
        return []
    parts = result.stdout.decode("utf-8", errors="replace").split(_MARK)
    return [item for item in parts[1].split(os.pathsep) if item] if len(parts) == 3 else []


def enrich() -> None:
    """Дополняет PATH процесса. Порядок пользователя сохраняется, повторы убираются."""
    if os.name == "nt":
        return  # Windows отдаёт полный PATH и графическим программам
    current = [item for item in os.environ.get("PATH", "").split(os.pathsep) if item]
    common = [str(path) for path in (Path(item).expanduser() for item in _COMMON) if path.is_dir()]
    os.environ["PATH"] = os.pathsep.join(dict.fromkeys([*login_shell_path(), *current, *common]))
