# Architecture

For people who change the code. How to use vibe-relay is in the [README](README.md) and the [guide](docs/guide.md).

## Overview

```
terminal ── vibe (cli.py) ─────────────┐
                                       ├─ engine.py ── adapters/ ── claude, codex, antigravity, aider, opencode
Tauri window ─ vibe-relayd (server.py) ┘      │
   React        REST + WebSocket              ├─ qa.py              the project's checks
                127.0.0.1                     ├─ worktree_manager   branches and merging
                                              ├─ limits.py, store   limits and cooldowns
                                              └─ telemetry.py       local statistics, SQLite
```

There is one engine. The terminal and the app do not repeat its logic, they listen to the same events: the terminal prints them (`terminal.py`), the daemon sends them to its subscribers (`sessions.py`). A run started in the app behaves exactly like `vibe run`.

The files of the project stay the source of truth about tasks: `TASKS.md`, `HANDOFF.md`, `AGENTS.md`. There is no task database. People, agents and the app edit these files at the same time, and the daemon notices changes by the version of the file.

| What | Where |
| --- | --- |
| Settings | `~/.vibe_relay_config.json` |
| Cooldowns, shared by all projects | `~/.vibe_relay_state.json` |
| Statistics | `~/.vibe_relay/telemetry.db` |
| List of projects, port and token of the daemon | `~/.vibe_relay/` |
| Logs, the event feed, memory of failed checks | `.vibe_logs/` in the project |

## Decisions and reasons

### Core

- **Only the standard library.** It makes one small executable, and there is nothing to break on an update. The one exception is `tomli` on Python 3.9 and 3.10, which have no `tomllib`. HTTP and WebSocket are therefore written by hand on `http.server` and RFC 6455, with limits on the size of requests.
- **Events instead of printing.** The engine prints nothing. It gives out a `Notice` (what happened, as a code with parameters) and an `AgentEvent` (what an agent does). Texts come from the catalog in `messages.py`, in English and Russian. The `vibe` command speaks the language from the config, English by default. The app is always in English. Prompts and journal entries follow the language of the project's own files.
- **A task is closed only when two sides agree:** the agent ticked the box, and the checks passed. A failure unticks the box, and the end of the log goes into the next prompt. Three failed repairs in a row stop the task, so that nobody burns a limit on one error.
- **Checks are read from `AGENTS.md`** and not from a file of our own: that section is there for the agents anyway. `vibe.toml` is for projects that need more.
- **Waiting for a limit looks at the clock and at the cooldowns every second** instead of sleeping until the time. A cooldown removed by hand ends the wait, and so does a laptop that wakes up late.
- **Text files keep their encoding.** Windows still has many in the old one. What is not UTF-8 is read in a guessed encoding that gives back the same bytes, so an edit changes one line and nothing else.
- **Limits have two lists of patterns.** When a CLI ended with an error, the wide one is used. When it ended successfully but the task is open, only the strict one: otherwise a task about rate limits in the project itself would look like a limit of the agent. If the CLI prints JSON events, those come first and text second.
- **Processes are stopped together with their children:** a process group on macOS and Linux, `taskkill /T` on Windows.

### Parallel branches

- Working copies lie next to the project and not inside it, where linters, bundlers and the agents themselves would find them.
- **Main never sees a conflict.** It is merged into the task's branch first, conflicts are resolved and checks run there, and then the finished tree lands in main as one commit. The commit the branch had before that is kept in `worktrees.json`, so a merge cut off by Stop, a crash or a power failure is undone before the next step.
- An agent resolves the conflict, but such a merge always waits for a human, even with `--auto-merge`. If main moves after that and a new conflict comes up, the human is asked again: a yes covers only what was on the screen.
- **The commit for main is made with `git commit-tree`** from the tree of the branch, and main moves to it with `--ff-only`. The index of the main folder is not involved, so what somebody has staged there stays staged.
- **Files that look like secrets are in no commit,** so git cannot bring them over. They are listed in `left_out` of the branch, and a merge copies them into the project folder. It never overwrites another version there: that is a question for a human. `copied` holds the checksums of the files that vibe-relay put into the working copy itself, so that an untouched copy is not taken for the work of an agent.
- **Whoever works on a branch holds its lock,** `.vibe_logs/tree-<id>.lock`. The status in `worktrees.json` says what was going on, the lock says whether it still is, in any process. So a run does not touch a branch that was sent back from the app, and `vibe discard` does not delete a folder under a working agent.
- `TASKS.md` and `HANDOFF.md` are not part of a task's branch. They would conflict every time, so vibe-relay carries new entries and new tasks over itself.
- A rollback is a revert commit. History is never rewritten.

### Daemon

- **It listens only on `127.0.0.1`.** The address is in the code, there is no setting for it.
- **Three checks on every request.** `Host` must be local, which stops DNS rebinding. `Origin`, if there is one, must be the app's window, otherwise any website in the browser could knock on the port. The token is new at each start, lies in a file with mode `0600` and is compared in constant time. A browser cannot send headers with a WebSocket, so there the token travels as a subprotocol and not in the address, because addresses end up in logs.
- The API opens only the three relay files, and only inside the project folder. Links that lead outside are refused.
- **An edit does not overwrite somebody else's.** The client sends the version of the file that it saw. If the file has changed since, the answer is 409, and the interface offers a choice.
- Answers to commands come over REST, everything that happens by itself over WebSocket. After a lost connection the client reads the state and the feed again in full, so there is nothing that could drift apart.
- Programs started from Finder on macOS get a short PATH, so the daemon asks the login shell for the full one.

### App

- **Tauri 2 and not Electron:** the system WebView draws the window, and the Linux package is about 15 MB with the Python core inside.
- **The core travels inside as one file** built by PyInstaller. People who use the app do not need Python.
- **Our own code in `daemon.rs` starts the daemon, not the shell plugin.** Its stdin has to stay open: when the app closes or crashes, the pipe breaks, and the daemon stops the agents and exits. With the plugin, a crashed app would leave agents working with nobody watching.
- The app and the core must have the same version. A daemon of another version is neither used nor killed, the app explains what to do.
- Closing the window while agents work asks for a confirmation.
- The Windows installer stops `vibe-relayd.exe` before it replaces files. Otherwise the old file is locked and stays ([tauri#15134](https://github.com/tauri-apps/tauri/issues/15134)).
- On macOS the core needs the `disable-library-validation` entitlement: PyInstaller unpacks the Python libraries at start, and the hardened runtime would not load them under a foreign signature.
- On Linux the AppImage tools rewrite every program they pack. The PyInstaller core survives both `strip` and `patchelf`, and the release build starts the finished AppImage to be sure.
- The window's CSP allows connections only to `127.0.0.1`. The interface loads nothing from the network, fonts included.
- TypeScript stays at 6.0, because `typescript-eslint` does not work with a newer one yet.

### Money and tokens

The numbers come from the CLIs themselves. If a CLI does not name a price, the statistics show a dash: there is no built-in price list, because it would go stale. You can enter prices in the `prices` field of an agent, and such sums are marked as an estimate. Claude Code prints running totals, so the last value counts and not the sum. Codex names only the total number of tokens in text mode, and input and output with `--json`.

## Adapters: what was checked

Commands and formats were checked in December 2026 against the help of the CLIs installed from their official packages, their sources and their documentation. The handoff from Codex to Claude Code has happened twice on a real usage limit, in the author's own work with versions 1.0 and 2.0. Antigravity CLI, Aider and OpenCode have not been tested with real accounts. Automated tests use recorded samples and fake CLIs.

| CLI | Version | Started as | Format | Notes |
| --- | --- | --- | --- | --- |
| Claude Code | 2.1.358 | `claude -p` | `stream-json` | price and tokens by model are in the last event; an error can come with the subtype "success", so `is_error` counts |
| Codex CLI | 0.180.0 | `codex exec` | text or `--json` | there is no `--full-auto` any more, `--sandbox workspace-write` replaces it |
| Antigravity CLI | 1.6.7 | `agy`, prompt through stdin | `stream-json` in both directions | only from the documentation and issue reports, see below |
| OpenCode | 1.19.6 | `opencode run` | `json` | repeats the request silently at a limit, so 30 minutes without output count as stuck |
| Aider | 0.86.2 | `--message-file` | text | exits with 0 even after API errors, so the text counts; needs Python older than 3.13 |

How to add one is in [CONTRIBUTING.md](CONTRIBUTING.md#add-a-cli).

### Antigravity CLI

Google installs `agy` only with its own script, so it was never started during development. The format comes from the [headless mode documentation](https://antigravity.google/docs/cli/headless), the behavior in failures from reports in [google-antigravity/antigravity-cli](https://github.com/google-antigravity/antigravity-cli/issues).

- **The prompt goes to stdin as a line of JSON** (`--input-format stream-json`, since 1.1.15). It cannot be an argument: a command line on Windows is limited to about 32 thousand characters. Empty output through a pipe ([#76](https://github.com/google-antigravity/antigravity-cli/issues/76)) was fixed in 1.0.15 and 1.1.1.
- **The exit code proves nothing.** `agy` exits with 0 after refused actions and sometimes after a limit. The `status` of the `result` event counts. A success with an empty answer and not a single token ([#840](https://github.com/google-antigravity/antigravity-cli/issues/840)) is treated as an error.
- **A limit ends the run.** At its quota `agy` may repeat the request inside the process for hours ([#1018](https://github.com/google-antigravity/antigravity-cli/issues/1018)). At the first such event the adapter sets `exhausted`, and the engine stops the process and hands the task over. Some versions report the limit as an ordinary answer, so that is recognized too, but only if it is the last thing said and starts with those words.
- **`--mode accept-edits` and not `auto`:** `auto` is not available on every system and account, and without it `agy` silently falls back to a mode that does not even write files in a new folder. The working copy of a parallel task is always a new folder.
- **Tokens:** `input_tokens` includes what was read from the cache, and `output_tokens` includes thinking, so the cache is subtracted. `agy` names no price.
- **Google's terms.** [Clause 6](https://antigravity.google/terms) allows calling the unmodified `agy` from another program, headless mode included, and forbids taking its sign-in tokens, going around it or sharing access. vibe-relay starts the official program with the user's own sign-in and does not read its tokens.
- **The CLI and the IDE have different names in every text:** `antigravity` is the agent `agy`, while `[ui]` and `[review]` are for a human in Antigravity IDE. The field `antigravity_prompt` and the file `antigravity_prompt.md` date from version 1.0 and belong to the IDE.

## Tests

- **Core:** `unittest`, `ruff`, `mypy --strict`. Agents are played by scripts that edit files, fail, sleep or "hit a limit" as the marks in the task text tell them.
- **Interface:** Vitest and Testing Library for components, Playwright against a live daemon with the same fake agents. There are no separate API stubs, so a mismatch between interface and core shows up at once.
- **Shell:** Rust tests for starting, crashing and stopping the daemon, and `scripts/smoke_app.py` for the built app.
- **Site:** the model behind the live demo in Vitest, the page on a desktop and a phone screen in Playwright.
