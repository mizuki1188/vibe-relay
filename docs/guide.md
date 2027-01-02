# Guide

The [README](../README.md) explains the idea. This is the reference.

## Writing tasks

```markdown
- [ ] [arch] Design the order schema {#db}
      Tables for users and orders, the result goes to docs/db.md
- [ ] [code] Implement the order model {after: db}
- [ ] [test] Cover the order model with tests {after: prev}
- [ ] [ui] Lay out the order page
- [ ] Update the changelog
```

- One line is one sitting of an agent. The more exact the task, the better the result. Indented lines below it are its details.
- Tasks go from top to bottom. `[ui]` and `[review]` are skipped until you give them to an agent, so do not put tasks that depend on them below.
- `{#db}` names a task, `{after: db}` makes another one wait for it. `{after: prev}` waits for the previous task, `{after: all}` for everything above. You need them mostly for parallel runs.
- Examples inside code fences and HTML comments do not count as tasks.

| Tag | First | Then |
| --- | --- | --- |
| `[arch]`, no tag | Claude Code | Codex |
| `[code]`, `[test]` | Codex | Claude Code |
| `[ui]`, `[review]` | you, for example in Antigravity IDE | |

Agents that you turn on later join the end of every row. Change the order in **Settings → Routing** or in `routing` in the config.

## The QA gate

After every task vibe-relay runs the commands from the Commands section of `AGENTS.md`:

```markdown
## Commands
- Install: `npm ci`
- Tests: `npm test`
- Linter: `npm run lint`
```

Install commands and commands that never end (`npm run dev`, `npm test -- --watch`, `vitest watch`) are not used as checks, nor are documents and folders named in the same line. If you need more control, put a `vibe.toml` into the project. It takes priority:

```toml
[qa]
timeout_sec = 600

[[qa.checks]]
name = "tests"
command = "npm test"

[worktree]
setup = ["npm ci"]  # prepares each parallel working copy
copy = [".env"]     # files that are not in git, but the project needs them
```

Without `setup`, each copy is prepared with the install commands from `AGENTS.md`. If that fails, the next run prepares the copy again before an agent gets it. Instead of installing into every copy you can share one folder: `link = ["node_modules"]`. Do not combine it with `npm ci`, which empties the folder that the link points to.

Turn the gate off with `vibe run --no-qa` for one run, or with `enabled = false` in `[qa]`.

## Commands

| Command | What it does |
| --- | --- |
| `vibe init [--force]` | creates the relay files |
| `vibe run` | works through the tasks |
| `vibe run --wait` | when every agent is resting, waits for the first one and continues |
| `vibe run --parallel 3 [--auto-merge]` | independent tasks at the same time, each in its own worktree |
| `vibe run --max-tasks 3` | stops after three closed tasks |
| `vibe run --cooldown-min 90` | cooldown for a CLI that names no reset time |
| `vibe run --no-qa` | no checks after the tasks |
| `vibe run --dry-run [--simulate-limit codex]` | shows the plan, and what happens at a limit |
| `vibe status` | cooldowns, tasks left, the latest journal entry |
| `vibe reset-cooldown [claude\|codex\|all]` | removes a cooldown by hand, a run that waits for it goes on at once |
| `vibe agents [enable\|disable NAME]` | lists, connects and turns off CLIs |
| `vibe stats [--project PATH] [--days 7] [--json]` | tokens, money and time by agent |
| `vibe worktrees` | working copies of parallel tasks |
| `vibe diff ID` | shows what a finished task changed |
| `vibe merge ID [--keep-history] [--drop-files]` | merges it, as one commit by default. For `--drop-files` see [Files that look like secrets](#files-that-look-like-secrets) |
| `vibe send-back ID "comment"`, `vibe discard ID` | return the work to an agent, or throw it away |
| `vibe rollback ID` | undoes a merge with a revert commit |
| `vibe worktree BRANCH` | a neighbouring folder for your own parallel work |
| `vibe daemon` | the local server of the desktop app, usually not needed by hand |

If `vibe` is taken by another program, use the second name, `vibe-relay`. If Windows does not find it, run `py -m vibe_relay`.

| How a run ends | Exit code |
| --- | --- |
| Every task is closed, or only `[ui]` and `[review]` are left | 0 |
| A task could not be closed, or its checks could not be repaired | 1 |
| Every agent is on cooldown | 3 |

When only tasks for you are left, `vibe run` prints a ready prompt for an IDE and saves it as `.vibe_logs/antigravity_prompt.md`. The full output of every agent is in `.vibe_logs/`.

## Settings

Everything is in `~/.vibe_relay_config.json` (`C:\Users\You\.vibe_relay_config.json`), and the app's Settings edit the same file. Delete it to get the defaults back.

| Field | Meaning |
| --- | --- |
| `language` | language of the `vibe` command: `en` or `ru` |
| `cooldown_min` | cooldown in minutes when the reset time is unknown |
| `max_attempts` | how many times in a row an agent may fail to close a task |
| `agent_timeout_min` | longest run of one agent, 0 means no limit |
| `routing`, `manual_tags` | order of agents for each tag, and the tags left for you |
| `limit_patterns` | limit patterns for a CLI that ended with an error |
| `limit_patterns_strict` | the same for exit code 0 while the task is still open |
| `qa` | `enabled`, `timeout_sec`, `max_fix_attempts` for all projects |

The file is created with the limit patterns of that day. After an update, press **Use the built-in patterns** in **Settings → Limits** to get the newest list.

Your own CLI:

```json
"agents": {
  "mycli": {"command": ["mycli", "run", "--yes"], "output": "text"}
},
"routing": {"code": ["mycli", "codex"]}
```

The prompt goes to the CLI's stdin. If it wants the prompt as an argument, put `{prompt}` in its place, and `{prompt_file}` for a path to a file with it. An agent can also have:

- `usage_patterns`: where to find the spending in its text, for example `{"input_tokens": "in: ([\\d,]+)"}`
- `prices`: dollars per million tokens (`input`, `output`, `cache_read`, `cache_write`) for a CLI that does not name the cost itself
- `idle_timeout_min`: after so many silent minutes the CLI counts as stuck

## What agents may do

Agents work without asking you, so their rights are limited by default:

- **Claude Code** runs in `auto` mode: Claude Code itself checks risky commands and refuses them. If your version or plan has no `auto` mode, it can edit files but not run commands. In that case replace `Read,Edit,Write` with `Read,Edit,Write,Bash` in its command. That allows every command without a check.
- **Codex CLI** runs in its `workspace-write` sandbox: it writes only inside the project and has no network. Install dependencies yourself before a task that needs them.
- **Antigravity CLI** runs with `--mode accept-edits`: it edits files, and runs only the shell commands that you allowed in `~/.gemini/antigravity-cli/settings.json`, for example `{"permissions": {"allow": ["command(regex:npm run (build|lint|test))"]}}`. It needs version 1.1.15 or newer. Antigravity IDE is a different program, and with the same account it may share its limit with the CLI.
- **Aider** and **OpenCode** edit files without asking and have no sandbox.

Flags like `--dangerously-skip-permissions` remove the protection completely. Use them only in a virtual machine or a container.

## Git

If the project is a git repository with uncommitted changes, vibe-relay makes a safety commit before each task, so the work of an agent can always be undone. All your uncommitted changes in the folder go into it, except new files that look like secrets. Git hooks and commit signing are off for this commit. During an unfinished merge or rebase nothing is started. The changes of the last task stay uncommitted for you to check.

### Files that look like secrets

New files such as `.env`, `.npmrc`, `*.pem` or `credentials.json` never go into a commit of vibe-relay, not even after `git add`. If you want one in git, commit it yourself.

If an agent makes such a file on a parallel branch, **Review**, `vibe worktrees` and `vibe diff` name it. Merging puts it into your project folder, uncommitted. If that folder already has another version of the file, nothing is merged and the working copy stays until you decide: take what you need from it, then confirm in the app or run `vibe merge ID --drop-files`. Your version stays, the agent's is deleted. Files from `copy` that the agent did not change are left alone.

### When a merge stops halfway

If you stop a merge, or the computer goes down in the middle of it, the branch goes back to where it was. Merge it again. After a conflict that no agent could resolve you can do the same, or send the branch back with a comment.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| `claude was not found in PATH` | open a new terminal after installing the CLI, or put the full path into `command` |
| An agent ends with an error at once | open the newest `.log` in `.vibe_logs/`. Usually it wants you to sign in, or a flag has changed |
| `authentication required` from Antigravity CLI | run `agy login` and start again |
| A cooldown that should not be there | `vibe reset-cooldown`, or the button next to the agent in the app |
| A limit was not recognized | add the phrase from the log in **Settings → Limits** and test it there |
| Checks fail because of the environment | run the command from `AGENTS.md` by hand. If a parallel copy needs `.env`, add it to `copy` in `vibe.toml` |
| The app cannot reach its service | see `~/.vibe_relay/desktop-daemon.log` |
| The AppImage does not start, or its window stays empty | make it executable with `chmod +x`. A minimal Linux system may also need `sudo apt install libegl1 libgles2` |
| "Another relay service is running" | a daemon of another version is running: close the old app, or `vibe daemon` in a terminal |

## Uninstall

Remove the app like any other program, and the command with `pip uninstall vibe-relay`. Then delete `.vibe_relay_config.json`, `.vibe_relay_state.json` and the `.vibe_relay` folder from your home folder.
