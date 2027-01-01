"""Шаблоны файлов, которые создаёт vibe init, и промпты агентов. На двух языках."""

from __future__ import annotations

from typing import Dict

JOURNAL_MARKER = "<!-- vibe:journal -->"

AGENTS_MD = """\
# AGENTS.md: правила проекта

Этот файл читают все ИИ-агенты: Claude Code (через CLAUDE.md), Codex, Aider, OpenCode, Antigravity CLI и Antigravity IDE.

## О проекте

- **Что это:** опиши проект одной-двумя фразами.
- **Стек:** языки, фреймворки, версии.
- **Структура:** где лежит основной код, тесты, ресурсы.

## Команды

- **Установка:** `...`
- **Запуск:** `...`
- **Тесты:** `...`
- **Линтер и сборка:** `...`

## Правила кода

- Следуй стилю, который уже есть в проекте.
- Меняй только то, что нужно для задачи. Попутный рефакторинг оформляй новой задачей в TASKS.md.
- Не добавляй зависимости без необходимости. Если добавил, запиши причину в HANDOFF.md.
- Не записывай ключи, пароли и токены в код, логи и HANDOFF.md.

## Протокол эстафеты (обязателен)

Над проектом по очереди работают несколько агентов. Они не видят переписку друг друга,
поэтому всё важное передаётся только через файлы.

**До работы:**

1. Прочитай `HANDOFF.md`: верхняя запись журнала описывает, где остановился предыдущий агент.
2. Возьми ОДНУ задачу, которую тебе указали. Если задача не указана, возьми первую
   незакрытую `- [ ]` в `TASKS.md`, подходящую тебе по тегу.
3. Проверь `git status` и последний коммит: предыдущий агент мог остановиться на середине
   этой же задачи. Тогда продолжай его работу, а не начинай заново.

**Во время работы:**

4. Делай только эту задачу. Следующую не начинай, даже если осталось время.
5. Запусти проверки из раздела «Команды». Если проверку нельзя запустить, так и запиши.

**После работы:**

6. В `TASKS.md` замени `[ ]` на `[x]` у своей задачи, но только если она действительно готова.
   Текст задачи не меняй. Новые найденные задачи добавляй отдельными строками с тегом.
7. Добавь запись в `HANDOFF.md` сразу под строкой `<!-- vibe:journal -->`:
   что сделано, какие файлы изменены, статус проверок, следующий шаг.
8. Если задача не закончена, оставь `[ ]` и напиши в `HANDOFF.md`, что именно мешает.

**Нельзя:** делать `git push`, переписывать историю git, удалять чужие записи из `HANDOFF.md`,
отмечать `[x]` у задачи с падающими проверками.
"""

CLAUDE_MD_FALLBACK = """\
Read and strictly follow AGENTS.md

@AGENTS.md
"""

TASKS_MD = """\
# TASKS.md: бэклог

Одна строка = одна задача на один заход агента. Порядок строк = порядок выполнения.
Подробности пиши строками с отступом под задачей.

| Тег | Кто делает |
| --- | --- |
| `[arch]` | Claude: архитектура, планирование, сложные решения |
| `[code]` `[test]` | Codex: код и тесты |
| `[ui]` `[review]` | Antigravity IDE: интерфейс и ревью, вручную |
| без тега | первый свободный CLI-агент |

Для параллельного запуска задаче можно дать имя и указать, от чего она зависит: `{#login}`, `{after: login}`.

Пример (этот блок `vibe` не считает задачами):

```
- [ ] [arch] Спроектировать схему базы данных {#db}
      Таблицы пользователей и заказов, результат в docs/db.md
- [ ] [code] Реализовать модель заказа по docs/db.md {after: db}
- [ ] [test] Покрыть модель заказа тестами
- [ ] [ui] Сверстать страницу заказа
- [ ] [review] Проверить страницу заказа в браузере
```

## Задачи

- [ ] [arch] Изучить проект и заполнить в AGENTS.md разделы «О проекте» и «Команды»
      Если папка пока пустая, записать в HANDOFF.md, каких данных не хватает.
"""

HANDOFF_MD = """\
# HANDOFF.md: журнал передачи смены

Новая запись добавляется сверху, сразу под строкой `<!-- vibe:journal -->`. Старые не удаляются.

Формат записи:

```
## ГГГГ-ММ-ДД ЧЧ:ММ · агент · задача
- **Сделано:** что готово, что осталось
- **Файлы:** какие файлы изменены
- **Проверки:** что запускалось и с каким результатом
- **Следующий шаг:** с чего начать следующему агенту
```

<!-- vibe:journal -->

## {date} · vibe init · старт эстафеты
- **Сделано:** созданы файлы эстафеты
- **Файлы:** AGENTS.md, CLAUDE.md, TASKS.md, HANDOFF.md
- **Проверки:** не запускались
- **Следующий шаг:** взять первую задачу из TASKS.md
"""

PROMPT = """\
{intro}
Папка проекта: {project}
Сейчас: {date}

ТВОЯ ЕДИНСТВЕННАЯ ЗАДАЧА (TASKS.md, строка {line_no}):
{task}

Порядок работы:
1. Прочитай AGENTS.md и HANDOFF.md. Подробности задачи смотри в строках под ней в TASKS.md.
2. Проверь git status и последний коммит: предыдущий агент мог остановиться на середине этой задачи. Если работа уже начата, продолжи её.
3. Выполни только эту задачу и запусти проверки, описанные в AGENTS.md.
4. Если задача готова, замени в TASKS.md `[ ]` на `[x]` у этой строки. Текст задачи не меняй. Если не готова, оставь `[ ]`.
5. Добавь запись в HANDOFF.md сразу под строкой `<!-- vibe:journal -->`: что сделано, какие файлы изменены, статус проверок, следующий шаг.
6. Остановись. Следующую задачу не бери, git push не делай.
{extra}"""

AGENTS_MD_EN = """\
# AGENTS.md: project rules

Every AI agent reads this file: Claude Code (through CLAUDE.md), Codex, Aider, OpenCode, Antigravity CLI and Antigravity IDE.

## About the project

- **What it is:** describe the project in a sentence or two.
- **Stack:** languages, frameworks, versions.
- **Layout:** where the main code, tests and assets live.

## Commands

- **Install:** `...`
- **Run:** `...`
- **Tests:** `...`
- **Lint and build:** `...`

## Code rules

- Follow the style the project already has.
- Change only what the task needs. Put side refactoring into TASKS.md as a new task.
- Do not add dependencies without a need. If you add one, write the reason in HANDOFF.md.
- Never write keys, passwords or tokens into code, logs or HANDOFF.md.

## Relay protocol (mandatory)

Several agents work on this project in turn. They cannot see each other's conversations,
so everything important is passed on through files only.

**Before the work:**

1. Read `HANDOFF.md`: the top journal entry says where the previous agent stopped.
2. Take the ONE task you were given. If none was given, take the first open `- [ ]`
   in `TASKS.md` that fits you by its tag.
3. Check `git status` and the last commit: the previous agent may have stopped in the middle
   of this same task. If so, continue its work instead of starting over.

**During the work:**

4. Do this task only. Do not start the next one, even if there is time left.
5. Run the checks from the "Commands" section. If a check cannot be run, say so in the journal.

**After the work:**

6. In `TASKS.md` replace `[ ]` with `[x]` on your task, but only if it is really finished.
   Do not change the task text. Add newly found tasks as separate lines with a tag.
7. Add an entry to `HANDOFF.md` right below the line `<!-- vibe:journal -->`:
   what was done, which files changed, the state of the checks, the next step.
8. If the task is not finished, leave `[ ]` and write in `HANDOFF.md` what is in the way.

**Never:** run `git push`, rewrite git history, delete other entries from `HANDOFF.md`,
or mark `[x]` on a task whose checks fail.
"""

TASKS_MD_EN = """\
# TASKS.md: backlog

One line = one task for one agent run. The order of lines is the order of work.
Put details on indented lines below the task.

| Tag | Who does it |
| --- | --- |
| `[arch]` | Claude: architecture, planning, hard decisions |
| `[code]` `[test]` | Codex: code and tests |
| `[ui]` `[review]` | Antigravity IDE: interface and review, by hand |
| no tag | the first free CLI agent |

For parallel runs, give a task an id and list what it depends on: `{#login}`, `{after: login}`.

Example (`vibe` does not count this block as tasks):

```
- [ ] [arch] Design the database schema {#db}
      Users and orders tables, the result goes to docs/db.md
- [ ] [code] Implement the order model from docs/db.md {after: db}
- [ ] [test] Cover the order model with tests
- [ ] [ui] Build the order page
- [ ] [review] Check the order page in a browser
```

## Tasks

- [ ] [arch] Study the project and fill in "About the project" and "Commands" in AGENTS.md
      If the folder is still empty, write in HANDOFF.md what information is missing.
"""

HANDOFF_MD_EN = """\
# HANDOFF.md: shift handoff journal

New entries go on top, right below the line `<!-- vibe:journal -->`. Old entries are never deleted.

Entry format:

```
## YYYY-MM-DD HH:MM · agent · task
- **Done:** what is ready, what is left
- **Files:** which files changed
- **Checks:** what was run and with what result
- **Next step:** where the next agent should start
```

<!-- vibe:journal -->

## {date} · vibe init · relay started
- **Done:** the relay files are created
- **Files:** AGENTS.md, CLAUDE.md, TASKS.md, HANDOFF.md
- **Checks:** not run
- **Next step:** take the first task from TASKS.md
"""

PROMPT_EN = """\
{intro}
Project folder: {project}
Now: {date}

YOUR ONLY TASK (TASKS.md, line {line_no}):
{task}

How to work:
1. Read AGENTS.md and HANDOFF.md. The task's details are on the lines below it in TASKS.md.
2. Check git status and the last commit: the previous agent may have stopped in the middle of this task. If work has started, continue it.
3. Do only this task and run the checks described in AGENTS.md.
4. If the task is finished, replace `[ ]` with `[x]` on that line in TASKS.md. Do not change the task text. If it is not finished, leave `[ ]`.
5. Add an entry to HANDOFF.md right below the line `<!-- vibe:journal -->`: what was done, which files changed, the state of the checks, the next step.
6. Stop. Do not take the next task and do not run git push.
{extra}"""

MERGE_PROMPT = """\
{intro}
Папка проекта: {project}

ЗАДАЧА: СЛИЯНИЕ ВЕТОК
В ветку {branch} вливается свежая {base}. В ветке сделана задача:
{task}

Файлы с конфликтами:
{files}
{failure}
Порядок работы:
1. Посмотри `git log --oneline -5 HEAD`, `git log --oneline -5 MERGE_HEAD` и конфликты в файлах, чтобы понять намерение обеих сторон.
2. Собери результат, в котором работают обе стороны. Не выбрасывай чужую работу, чтобы убрать конфликт.
3. Убери все метки <<<<<<<, ======= и >>>>>>>.
4. Если выше приведён лог упавших проверок, почини их. Сами тесты и команды проверки не ослабляй.
5. TASKS.md и HANDOFF.md не меняй. git commit, git merge --abort, git reset и git push не делай: коммит создаст vibe.
"""

MERGE_PROMPT_EN = """\
{intro}
Project folder: {project}

TASK: MERGE BRANCHES
The latest {base} is being merged into the branch {branch}. The branch contains this task:
{task}

Files with conflicts:
{files}
{failure}
How to work:
1. Look at `git log --oneline -5 HEAD`, `git log --oneline -5 MERGE_HEAD` and the conflicts in the files to understand what both sides meant to do.
2. Build a result in which both sides work. Do not throw away the other side's work to get rid of a conflict.
3. Remove every <<<<<<<, ======= and >>>>>>> marker.
4. If a log of failed checks is shown above, fix them. Do not weaken the tests or the check commands.
5. Do not change TASKS.md or HANDOFF.md. Do not run git commit, git merge --abort, git reset or git push: vibe makes the commit.
"""

FILES: Dict[str, Dict[str, str]] = {
    "ru": {"AGENTS.md": AGENTS_MD, "TASKS.md": TASKS_MD, "HANDOFF.md": HANDOFF_MD},
    "en": {"AGENTS.md": AGENTS_MD_EN, "TASKS.md": TASKS_MD_EN, "HANDOFF.md": HANDOFF_MD_EN},
}

# {intro} и {extra} подставляет handoff.build_prompt
PROMPTS: Dict[str, Dict[str, str]] = {
    "ru": {
        "body": PROMPT,
        "agent": "Ты агент {agent} в эстафете vibe-relay. Работаешь без человека: вопросов не задавай, "
                 "спорные решения записывай в HANDOFF.md.",
        "antigravity": "Ты агент Antigravity IDE в эстафете vibe-relay. Продолжи работу над проектом "
                       "по протоколу из AGENTS.md.",
        "merge": MERGE_PROMPT,
    },
    "en": {
        "body": PROMPT_EN,
        "agent": "You are the agent {agent} in a vibe-relay relay. Nobody is watching: ask no questions, "
                 "and write debatable decisions in HANDOFF.md.",
        "antigravity": "You are the Antigravity IDE agent in a vibe-relay relay. Continue the work on the project "
                       "by the protocol in AGENTS.md.",
        "merge": MERGE_PROMPT_EN,
    },
}
