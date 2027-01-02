"""Поддельный CLI-агент, который слушается самой задачи. Без общего состояния,
поэтому годится для параллельных запусков и для сквозных тестов интерфейса.

В тексте или подробностях задачи:
    <<write путь: текст>>   записать файл (\\n это перевод строки)
    <<append путь: текст>>  дописать в файл
    <<sleep 1.5>>           подождать
    <<meet 3>>              ждать, пока начнут работу три агента; не дождался за минуту, вышел с ошибкой
    <<limit codex>>         этот агент упирается в лимит
    <<bug>>                 первая попытка ломает проверку файлом bug.txt, починка его убирает
    <<fail>>                завершиться, не закрыв задачу
    <<task текст>>          добавить в TASKS.md новую задачу
    <<say текст>>           сказать это вместо обычной первой строки
    <<journal текст>>       записать смену в HANDOFF.md

Каждый вызов пишет свой файл в FAKE_DIR. При слиянии агент оставляет обе стороны
конфликта; FAKE_MERGE=stuck не решает конфликт, FAKE_MERGE=break ломает проверку.
FAKE_SLEEP=3 заставляет подумать три секунды перед любой работой.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

name, argv = sys.argv[1], sys.argv[2:]
sys.stdout.reconfigure(encoding="utf-8")
prompt = sys.stdin.buffer.read().decode("utf-8")
if name == "agy":
    prompt = json.loads(prompt)["message"]["content"]
if not prompt:
    files = [arg for arg in argv if arg.endswith(".prompt.md")]
    prompt = Path(files[-1]).read_text("utf-8")
folder = os.environ.get("FAKE_DIR")
if folder:
    Path(folder).mkdir(parents=True, exist_ok=True)
    (Path(folder) / ("%d-%d.json" % (time.time_ns(), os.getpid()))).write_text(
        json.dumps({"agent": name, "argv": argv, "prompt": prompt, "cwd": os.getcwd()}, ensure_ascii=False), "utf-8")

time.sleep(float(os.environ.get("FAKE_SLEEP") or 0))
as_json = "stream-json" in argv and name == "claude"


steps = []


def event(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)


def agy_step(kind, **data):
    steps.append(kind)
    event(event="step_update", step_update=dict({"step_index": len(steps), "state": "DONE", "step_type": kind}, **data))


def say(text):
    if as_json:
        event(type="assistant", message={"content": [{"type": "text", "text": text}]})
    elif name == "agy":
        agy_step("agent_response", text_delta=text)
    else:
        print(text, flush=True)


def tool(tool_name, **arguments):
    if as_json:
        event(type="assistant", message={"content": [{"type": "tool_use", "id": "t%d" % time.time_ns(), "name": tool_name,
                                                      "input": arguments}]})
    elif name == "agy":
        agy_step("tool", tool_name=tool_name, tool_info={"name": tool_name, "parameters": arguments})
    else:
        print("%s %s" % (tool_name, " ".join(arguments.values())), flush=True)


def finish(text="Готово", error=False):
    if as_json:
        event(type="result", subtype="success", is_error=error, result=text, num_turns=3, duration_ms=1200,
              total_cost_usd=0.0421, modelUsage={"fake-model": {"inputTokens": 1200, "outputTokens": 340,
                                                                "cacheReadInputTokens": 15000, "cacheCreationInputTokens": 800}})
    elif name == "agy":
        event(event="result", result={"status": "ERROR" if error else "SUCCESS", "response": text, "error": text if error else "",
                                      "duration_seconds": 1.2, "num_turns": 1,
                                      "usage": {"input_tokens": 9000, "output_tokens": 500, "cache_read_tokens": 6000, "total_tokens": 9500}})
    else:
        print(text, flush=True)
        if name == "codex" and not error:
            print("tokens used\n4,321", flush=True)
    sys.exit(1 if error else 0)


if as_json:
    event(type="system", subtype="init", model="fake-model")
if re.search("СЛИЯНИЕ ВЕТОК|MERGE BRANCHES", prompt):
    say("Работает %s" % name)
    mode = os.environ.get("FAKE_MERGE", "")
    for path in re.findall(r"^- (.+)$", prompt, re.MULTILINE):
        target = Path(path)
        if mode == "stuck" or not target.is_file():
            continue
        text = target.read_text("utf-8")
        tool("Edit", file_path=path)
        target.write_text(re.sub(r"^(?:<<<<<<<|=======|>>>>>>>).*\n", "", text, flags=re.MULTILINE), "utf-8")
    if mode == "break":
        Path("bug.txt").write_text("x", "utf-8")
    elif Path("bug.txt").exists():
        Path("bug.txt").unlink()
    finish("Конфликт решён")

number = int(re.search(r"(?:строка|line) (\d+)\):", prompt).group(1))
tasks = Path("TASKS.md")
lines = tasks.read_text("utf-8").split("\n")
block = [lines[number - 1]]
for line in lines[number:]:
    if not line.startswith("      "):
        break
    block.append(line)
orders = re.findall(r"<<(\w+)\s*(.*?)>>", "\n".join(block))
if not any(verb == "say" for verb, _ in orders):
    say("Работает %s" % name)
fixing = bool(re.search("Исправь падающие проверки|Fix the failing checks", prompt))
for verb, rest in orders:
    if verb == "limit" and rest.strip() == name:
        Path("partial.txt").write_text("начато", "utf-8")
        text = "You've hit your session limit · resets in 2h 15m"
        finish(text, error=True)
    elif verb == "say":
        say(rest)
    elif verb == "journal":
        journal = Path("HANDOFF.md")
        head, _, tail = journal.read_text("utf-8").partition("\n\n")
        stamp = time.strftime("%Y-%m-%d %H:%M")
        journal.write_text("%s\n\n## %s, %s\n%s\n\n%s" % (head, stamp, name, rest, tail), "utf-8")
    elif verb == "sleep":
        time.sleep(float(rest))
    elif verb == "meet":
        deadline = time.monotonic() + 60
        while len(list(Path(folder).glob("*.json"))) < int(rest):
            if time.monotonic() > deadline:
                finish("Никто не пришёл", error=True)
            time.sleep(0.05)
    elif verb in ("write", "append"):
        path, _, text = rest.partition(":")
        text = text.strip().replace("\\n", "\n") + "\n"
        target = Path(path.strip())
        target.parent.mkdir(parents=True, exist_ok=True)
        old = target.read_text("utf-8") if verb == "append" and target.exists() else ""
        tool("Write" if verb == "write" else "Edit", file_path=path.strip())
        target.write_text(old + text, "utf-8")
    elif verb == "bug":
        if fixing:
            tool("Bash", command="rm bug.txt")
            Path("bug.txt").unlink(missing_ok=True)
        else:
            Path("bug.txt").write_text("ошибка", "utf-8")
    elif verb == "task":
        lines.append("- [ ] " + rest)
if any(verb == "fail" for verb, _ in orders):
    tasks.write_text("\n".join(lines), "utf-8")
    finish("Не вышло")
lines[number - 1] = lines[number - 1].replace("[ ]", "[x]", 1)
tasks.write_text("\n".join(lines), "utf-8")
finish()
