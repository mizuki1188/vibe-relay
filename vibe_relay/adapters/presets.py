"""Готовые команды запуска. Проверены по справке самих CLI, версии в ARCHITECTURE.md."""

from __future__ import annotations

import os
from typing import Any, Dict, List

PRESETS: Dict[str, Dict[str, Any]] = {
    "claude": {
        "title": "Claude Code",
        "install": "npm install -g @anthropic-ai/claude-code",
        "config": {
            "command": ["claude", "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "auto",
                        "--allowedTools", "Read,Edit,Write"],
            "output": "claude-stream-json",
        },
    },
    "codex": {
        "title": "Codex CLI",
        "install": "npm install -g @openai/codex",
        "config": {
            "command": ["codex", "exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"],
            "output": "text",
        },
        # Тот же запуск с JSON: видны вызовы инструментов и точный расход токенов.
        "json": {
            "command": ["codex", "exec", "--json", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"],
            "output": "codex-json",
        },
    },
    "antigravity": {
        "title": "Antigravity CLI",
        "install": ("irm https://antigravity.google/cli/install.ps1 | iex" if os.name == "nt"
                    else "curl -fsSL https://antigravity.google/cli/install.sh | bash"),
        "config": {
            # accept-edits: без него agy без человека не пишет файлы в папке, которую ещё не объявили доверенной,
            # а каждая рабочая копия это новая папка.
            "command": ["agy", "--input-format", "stream-json", "--output-format", "stream-json",
                        "--mode", "accept-edits"],
            "output": "antigravity-stream-json",
            # При лимите agy может долго молча повторять запрос.
            "idle_timeout_min": 30,
        },
    },
    "aider": {
        "title": "Aider",
        "install": "python -m pip install aider-install && aider-install",
        "config": {
            "command": ["aider", "--yes-always", "--no-auto-commits", "--no-dirty-commits", "--no-pretty", "--no-stream",
                        "--no-check-update", "--no-show-release-notes", "--no-analytics", "--no-detect-urls",
                        "--no-suggest-shell-commands", "--read", "AGENTS.md", "--file", "TASKS.md", "--file",
                        "HANDOFF.md", "--message-file", "{prompt_file}"],
            "output": "aider-text",
        },
    },
    "opencode": {
        "title": "OpenCode",
        "install": "npm install -g opencode-ai",
        "config": {
            "command": ["opencode", "run", "--format", "json"],
            "output": "opencode-json",
            # При лимите OpenCode молча повторяет запрос: без вывода его считаем зависшим.
            "idle_timeout_min": 30,
        },
    },
}


def names() -> List[str]:
    return list(PRESETS)
