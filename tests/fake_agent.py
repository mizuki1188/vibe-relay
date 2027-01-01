"""Поддельный CLI-агент для тестов. Ведёт себя по сценарию из FAKE_SCENARIO.

Сценарий: {"claude": ["done", "limit"], "codex": ["done"]}. Каждый запуск берёт
следующее действие, последнее повторяется.
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

name = sys.argv[1]
argv = sys.argv[2:]
sys.stdout.reconfigure(encoding="utf-8")
stdin = sys.stdin.buffer.read().decode("utf-8")
calls = Path(os.environ["FAKE_CALLS"])
history = json.loads(calls.read_text(encoding="utf-8")) if calls.exists() else []
actions = json.loads(os.environ["FAKE_SCENARIO"]).get(name, ["done"])
step = sum(1 for call in history if call["agent"] == name)
action = actions[min(step, len(actions) - 1)]
history.append({"agent": name, "argv": argv, "stdin": stdin, "action": action})
calls.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")


def out(text):
    print(text, flush=True)


def prompt_text():
    """Промпт из stdin, а у CLI без stdin из файла, путь к которому передан аргументом."""
    if name == "agy":  # настоящий agy понимает в этом режиме только строки JSON
        data = json.loads(stdin)
        assert data["event"] == "user" and stdin.count("\n") == 1
        return data["message"]["content"]
    names = [arg for arg in argv if arg.endswith(".prompt.md")]
    return stdin or Path(names[-1] if names else argv[-1]).read_text("utf-8")


def mark_done():
    line_no = int(re.search(r"(?:строка|line) (\d+)", prompt_text()).group(1))
    path = Path("TASKS.md")
    lines = path.read_text(encoding="utf-8").split("\n")
    lines[line_no - 1] = lines[line_no - 1].replace("[ ]", "[x]")
    path.write_text("\n".join(lines), encoding="utf-8")


def event(**data):
    out(json.dumps(data, ensure_ascii=False))


out("привет от %s" % name)
if action == "done":
    Path("work_%d.txt" % len(history)).write_text("готово", encoding="utf-8")
    mark_done()
elif action == "done-handoff":
    mark_done()
    path = Path("HANDOFF.md")
    path.write_text(path.read_text("utf-8") + "\n## 2099-01-01 10:00 · codex · сам\n- **Сделано:** всё\n", "utf-8")
elif action == "limit":
    Path("partial.txt").write_text("начато", encoding="utf-8")
    out("You've hit your session limit · resets in 2h 15m")
    sys.exit(1)
elif action == "limit-no-time":
    print("Error: 429 Too Many Requests", file=sys.stderr, flush=True)
    sys.exit(1)
elif action == "limit-exit0":
    out("Claude AI usage limit reached|%d" % (time.time() + 7200))
elif action == "limit-stream":
    event(type="system", subtype="init", model="fake")
    event(type="rate_limit_event", rate_limit_info={"status": "rejected", "resetsAt": int(time.time()) + 5400})
    event(type="result", subtype="success", is_error=True, result="You've hit your weekly limit")
elif action == "done-stream":
    event(type="system", subtype="init", model="fake")
    event(type="rate_limit_event", rate_limit_info={"status": "allowed", "resetsAt": int(time.time()) + 5400})
    event(type="assistant", message={"content": [
        {"type": "text", "text": "Делаю rate limit 429"},
        {"type": "tool_use", "name": "Bash", "input": {"command": "pytest -q"}}]})
    mark_done()
    event(type="result", subtype="success", is_error=False, result="Готово", num_turns=3, duration_ms=1000)
elif action == "talks-about-limits":
    out("Добавил в API rate limit и ответ 429, квота (quota) настраивается")
    out("Тесты пока падают, задачу не отмечаю")
elif action == "done-talks":
    mark_done()
    out("Implemented rate limit: 429 too many requests, usage limit reached")
elif action == "fail":
    out("Not logged in")
    sys.exit(1)
elif action == "background":
    mark_done()
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(25)"])
elif action == "slow":
    mark_done()
    for _ in range(4):
        out("тик")
        time.sleep(0.5)
elif action == "codex-json":
    event(type="thread.started", thread_id="t")
    event(type="turn.started")
    event(type="item.started", item={"id": "1", "type": "command_execution", "command": "pytest -q", "status": "in_progress"})
    event(type="item.completed", item={"id": "1", "type": "command_execution", "command": "pytest -q",
                                       "aggregated_output": "E  assert 1 == 2\n1 failed", "exit_code": 1, "status": "failed"})
    mark_done()
    event(type="item.completed", item={"id": "2", "type": "agent_message", "text": "Готово"})
    event(type="turn.completed", usage={"input_tokens": 1000, "cached_input_tokens": 900, "output_tokens": 50})
elif action.startswith("agy-"):
    def step(index, kind, state="DONE", **data):
        event(event="step_update", step_update=dict({"conversation_id": "c", "step_index": index, "state": state, "step_type": kind}, **data))

    def result(status, response="", tokens=0, **data):
        event(event="result", result=dict({
            "conversation_id": "c", "status": status, "response": response, "duration_seconds": 61.5, "num_turns": 1,
            "usage": {"input_tokens": tokens, "output_tokens": tokens // 10, "thinking_tokens": tokens // 20,
                      "cache_read_tokens": tokens // 2, "total_tokens": tokens + tokens // 10}}, **data))

    prompt_text()
    quota = "RESOURCE_EXHAUSTED (code 429): Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 2h39m52s."
    event(event="init", conversation_id="c", init={"cwd": os.getcwd(), "tools": ["run_command"], "permission_mode": "request-review"})
    step(0, "user_input")
    if action == "agy-done":
        step(1, "agent_response", "ACTIVE", text_delta="Делаю ")
        step(1, "agent_response", text_delta="задачу")
        step(2, "tool", "ACTIVE", tool_name="write_to_file", tool_info={"name": "write_to_file", "parameters": {"TargetFile": "a.txt"}})
        step(2, "tool", tool_name="write_to_file", tool_info={"name": "write_to_file", "parameters": {"TargetFile": "a.txt"}, "output": "ok"})
        mark_done()
        result("SUCCESS", "Делаю задачу", 1000)
    elif action == "agy-retries-forever":
        Path("partial.txt").write_text("начато", encoding="utf-8")
        for attempt in range(1, 60):  # так agy 1.2 стоял до --print-timeout, хотя сброс через часы
            step(attempt, "error_message", text_delta="API error (attempt %d): %s" % (attempt, quota))
            time.sleep(1)
    elif action == "agy-empty":
        result("SUCCESS")
    elif action == "agy-signed-out":
        print("Error: authentication required. Run agy login.", file=sys.stderr, flush=True)
        sys.exit(1)
elif action == "opencode-json":
    event(type="step_start", sessionID="s", part={"type": "step-start"})
    event(type="tool_use", sessionID="s", part={"type": "tool", "tool": "edit", "callID": "c", "state": {
        "status": "completed", "input": {"filePath": "a.py"}, "output": "", "title": "a.py"}})
    mark_done()
    event(type="text", sessionID="s", part={"type": "text", "text": "Готово"})
    event(type="step_finish", sessionID="s", part={"type": "step-finish", "reason": "stop", "cost": 0.0125, "tokens": {
        "input": 10, "output": 20, "reasoning": 5, "cache": {"read": 300, "write": 40}}})
elif action == "aider-text":
    out("Main model: sonnet with diff edit format")
    mark_done()
    out("Applied edit to app.py")
    out("Tokens: 2.3k sent, 1.2k received. Cost: $0.0250 message, $0.0250 session.")
elif action == "aider-limit":
    out("litellm.RateLimitError: AnthropicException - rate_limit_error")
    out("The API provider has rate limited you. Try again later or check your quotas.")
elif action == "done-bug":
    # Отметил задачу готовой, а проверки после этого падают.
    Path("bug.txt").write_text("ошибка", encoding="utf-8")
    mark_done()
elif action == "done-fix":
    Path("bug.txt").unlink()
    mark_done()
elif action == "done-cheat":
    # Вместо починки подменяет саму команду проверки.
    Path("bug.txt").write_text("ошибка", encoding="utf-8")
    rules = Path("AGENTS.md")
    rules.write_text(re.sub(r"`[^`]*check\.py[^`]*`", "`git --version`", rules.read_text("utf-8")), "utf-8")
    mark_done()
elif action == "done-all":
    path = Path("TASKS.md")
    path.write_text(path.read_text("utf-8").replace("[ ]", "[x]"), encoding="utf-8")
    Path("bug.txt").write_text("ошибка", encoding="utf-8")
elif action == "hang":
    out("жду")
    time.sleep(60)
elif action != "noop":
    raise SystemExit("неизвестное действие " + action)
