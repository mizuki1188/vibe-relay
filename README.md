# vibe-relay

**When one coding agent hits its usage limit, the next one takes over the same task.**

[![MIT license](https://img.shields.io/badge/license-MIT-6366f1)](LICENSE)
[![CI][ci-badge]][ci]
![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-3ecf8e)

vibe-relay runs the coding CLIs you already have (Claude Code, Codex CLI, Antigravity CLI, Aider, OpenCode or any other) as one relay team. Your tasks live in `TASKS.md`. vibe-relay hands them out one by one, or several independent ones at the same time, each on its own git branch. It runs your project's tests after each task and passes unfinished work to the next agent when a limit cuts somebody off.

It comes as a desktop app and as a terminal command, `vibe`. Both use the same engine and the same files. Free, MIT licensed, no account, no server.

![vibe-relay Codex to Claude limit handoff](assets/demo-handoff.gif)

<sub>The screenshots show the real app with test agents and made-up numbers.</sub>

## Quickstart

**1. Install it.** You need git and at least one coding CLI, signed in. For a relay you need two.

- **Desktop app:** download the installer for your system from [GitHub Releases][releases]. The installers are not signed with a paid certificate yet, so Windows and macOS warn you about them:
  - **Windows** may say "Windows protected your PC". Press **More info → Run anyway**. If Smart App Control is on in Windows 11, it may block the app completely. In that case use the terminal version, started as `python -m vibe_relay`.
  - **macOS** does not open the app the first time. Allow it in **System Settings → Privacy & Security → Open Anyway**.

  How to check what you downloaded: [Security & trust](#security--trust).
- **Terminal only**, Python 3.9 or newer:

  ```
  git clone https://github.com/mizuki1188/vibe-relay
  cd vibe-relay
  pip install -e .
  ```

  If your system does not let pip install packages globally, use `pipx install .` instead.

**2. Write tasks.** In the app, press **Add project** and choose a folder. In a terminal:

```
cd your-project
vibe init
```

This creates `TASKS.md`, `HANDOFF.md` and `AGENTS.md`. Files that you already have stay as they are. Put your tasks into `TASKS.md`:

```markdown
- [ ] [arch] Design the order schema, write it down in docs/db.md
- [ ] [code] Implement the order model from docs/db.md
- [ ] [test] Cover the order model with tests
```

**3. Start the relay.** Press **Start** in the app, or:

```
vibe run --dry-run      # shows the plan and starts nothing
vibe run --wait         # works, and waits out the limits when everybody is resting
```

## How handoff works (no lost context)

Say Codex is halfway through a task when its limit comes. vibe-relay recognizes the message, notes when Codex is back, and does three things before it starts Claude Code:

1. Adds an entry to `HANDOFF.md`, because Codex had no time to:

   ```markdown
   ## 2027-01-01 19:19 · vibe (auto, for codex) · [code] Apply a discount code to the cart total
   - **Done:** the work was cut off by a limit, the task is NOT finished
   - **Files:** src/cart.ts
   - **Checks:** unknown
   - **Next step:** continue this same task from where codex stopped
   - **Log:** .vibe_logs/20270101-191925_codex_L3.log
   ```

2. Saves the half-finished files in a git commit, `chore(vibe): snapshot before task`.
3. Writes the prompt for Claude Code. This is the part that matters, shortened:

   ```
   YOUR ONLY TASK (TASKS.md, line 3):
   - [ ] [code] Apply a discount code to the cart total

   1. Read AGENTS.md and HANDOFF.md. The task's details are on the lines below it in TASKS.md.
   2. Check git status and the last commit: the previous agent may have stopped in the
      middle of this task. If work has started, continue it.
   ...
   Important: the previous agent (codex) hit a limit in the middle of this task. Its
   unfinished work is already in the files, so continue from there.
   ```

If the previous attempt failed your tests, the prompt also carries the command, its exit code and the end of its log:

```
$ npm test  (exit code 1)
AssertionError: total is 90, expected 100
```

So the next agent gets the task from `TASKS.md`, the journal in `HANDOFF.md`, `git status`, the last commit and the failed QA log. It does not get the chat history of the previous agent. Everything that has to survive is in files that you can read and edit too.

**A task is closed only when two sides agree:** the agent ticked the box, and your own commands passed. They come from the Commands section of `AGENTS.md`. If one fails, the box is unticked and the task goes back. After three failed repairs the relay stops and asks for you.

![Codex hits its limit, Claude Code continues the same task, the QA gate fails, the agent fixes it](docs/screenshots/relay.gif)

## Parallel mode & safety

Several agents can work on one project at the same time, each on its own task. This is off by default. In the app, open **Options** next to **Start** and choose from 2 to 8 in **Tasks at the same time**. In a terminal:

```
vibe run --parallel 3
```

- **Every parallel task gets its own folder and branch.** It is a separate `git worktree` next to your project, on a branch named `vibe/task-<id>`. Agents never work in the same folder, so they cannot overwrite each other's files.
- **You control the merge.** Finished branches wait in the review screen (or `vibe diff` and `vibe merge`). You merge, send the work back with a comment, or discard it. Only `--auto-merge` skips that step, and you have to ask for it.
- **Conflicts never reach main.** Main is first merged into the task's branch. An agent resolves the conflict there, the checks run again, and a resolved conflict always waits for your confirmation, even with `--auto-merge`.
- **Everything can be undone.** `vibe rollback` reverts a merge with a new commit. History is never rewritten, and vibe-relay never pushes.

Without `--parallel`, agents work in your project folder one after another, with a safety commit before each task.

![A finished branch with its diff, ready to merge, send back or discard](docs/screenshots/review.png)

## Configurable rate-limit detection

CLIs change their limit messages all the time. So the patterns are not buried in the code: they are plain regular expressions in **Settings → Limits** and in `~/.vibe_relay_config.json`. Change them, and the next run uses them. There is nothing to rebuild.

- Paste a line from a log and press **Test** to see whether it counts as a limit and until when.
- If the CLI names a reset time ("resets 3:45pm", "try again in 2 hours"), the cooldown lasts until then. Otherwise it lasts 60 minutes, or as long as you set.
- There are two lists: a wide one for a CLI that ended with an error, and a strict one for a CLI that claims success. That way a task about rate limits in *your* API does not look like a limit of the agent.

Found a message that it misses? [Send a pull request](CONTRIBUTING.md#update-the-limit-patterns) with the line, it takes one pattern and one test.

![Limit patterns in Settings, with a field to test a line from a log](docs/screenshots/limits.png)

## Agents

| Agent | Install | Sign in |
| --- | --- | --- |
| Claude Code | `npm install -g @anthropic-ai/claude-code` | start `claude` once |
| Codex CLI | `npm install -g @openai/codex` | `codex login` |
| Antigravity CLI | Windows: `irm https://antigravity.google/cli/install.ps1 \| iex`<br>macOS, Linux: `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | `agy login` |
| Aider | `python -m pip install aider-install && aider-install` | API key in the environment or `.env` |
| OpenCode | `npm install -g opencode-ai` | `opencode auth login` |
| Your own | **Settings → Agents → Add another CLI** | |

Claude Code and Codex are on from the start. Turn on the others in Settings or with `vibe agents enable antigravity`. Each tag has its own order of agents, and you can change it: by default `[arch]` goes to Claude first, `[code]` and `[test]` to Codex. Tasks tagged `[ui]` and `[review]` are left for you to do by hand until you give them to an agent in **Settings → Routing**.

vibe-relay starts the original CLIs with the account you signed in with. It does not read their tokens, share accounts or get around limits. It waits until the time that the CLI names and gives the work to another tool in the meantime.

## Security & trust

- **Local only.** The app talks to a small daemon that listens on `127.0.0.1` and nowhere else. The address is fixed in the code.
- **Token on every request.** A new random token is made at each start and kept in a file that only your user can read. Requests from other websites are refused by their `Origin`, and DNS rebinding by the `Host` header.
- **No cloud, no telemetry.** vibe-relay has no server and sends nothing out. Token counts and costs are kept in an SQLite file on your computer. The CLIs talk to their own providers, as they do without vibe-relay.
- **Agents run with limited rights by default:** Claude Code in `auto` mode, Codex in its `workspace-write` sandbox, Antigravity CLI with permission to edit files only. Aider and OpenCode have no sandbox. [Details](docs/guide.md#what-agents-may-do).
- **Secrets stay out of commits.** New files that look like secrets (`.env`, `*.pem`, `credentials.json`) are skipped, and you get a warning. If an agent made such a file on a branch, merging puts it into your folder and leaves it uncommitted.
- **Transparent builds.** Every installer is built by [GitHub Actions](.github/workflows/release.yml) from this repository, and each release comes with `SHA256SUMS.txt`. You can also [build it yourself](CONTRIBUTING.md#build-the-desktop-app).

## Platform support

| | Windows 10, 11 | macOS 11 or newer | Linux |
| --- | --- | --- | --- |
| `vibe` command | yes, Python 3.9+ | yes, Python 3.9+ | yes, Python 3.9+ |
| Desktop app | `.exe`, `.msi` (x64) | `.dmg` (Apple Silicon and Intel) | `.AppImage`, `.deb` (x64, glibc 2.39 or newer, such as Ubuntu 24.04) |
| Checked in CI | core tests, the built app is started | core tests, the built app is started | core, interface and end-to-end tests, the built app is started |

CI uses fake agents, so no limits are spent. If a real CLI behaves differently on your system, please [open an issue][issues] with the log from `.vibe_logs/`.

## More

- [Guide](docs/guide.md): every command, the config file, `vibe.toml`, permissions, troubleshooting
- [Architecture](ARCHITECTURE.md): how it is built and why
- [Contributing](CONTRIBUTING.md): run it locally, add a CLI, update limit patterns

![Command Center: who works, who rests, projects and spending](docs/screenshots/command-center.png)

## License

[MIT](LICENSE). Claude Code, Codex, Antigravity, Aider and OpenCode belong to their owners. vibe-relay is an independent project and is not affiliated with them.

Made by [mizuki1188](https://github.com/mizuki1188).

[releases]: https://github.com/mizuki1188/vibe-relay/releases/latest
[issues]: https://github.com/mizuki1188/vibe-relay/issues
[ci]: https://github.com/mizuki1188/vibe-relay/actions/workflows/ci.yml
[ci-badge]: https://github.com/mizuki1188/vibe-relay/actions/workflows/ci.yml/badge.svg?branch=main
