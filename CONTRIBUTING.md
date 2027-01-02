# Contributing

Small pull requests are welcome, above all new limit messages and new CLIs. Tests use fake agents, so nothing here spends your limits.

## Run it locally

**The core and the `vibe` command** need Python 3.9 or newer and git:

```
pip install -e . ruff mypy
python scripts/check.py
```

`check.py` runs ruff, mypy and every test. It takes about a minute. The core uses only the standard library, please keep it that way.

**The interface** needs Node.js 24. No Rust is necessary to work on it in a browser:

```
vibe daemon --allow-origin http://127.0.0.1:1420    # in one terminal
cd desktop && npm ci && npm run dev                 # in another one
```

Open `http://127.0.0.1:1420` and enter the port and the token from `~/.vibe_relay/daemon.json`.

| What changed | Check it with |
| --- | --- |
| `vibe_relay/`, `tests/`, `scripts/` | `python scripts/check.py` |
| `desktop/src/` | in `desktop`: `npm run check`, then `npx playwright install chromium` once and `npm run e2e` |
| `desktop/src-tauri/` | there: `cargo clippy --all-targets` and `cargo test` |
| `landing/` | in `landing`: `npm run check` and `npm run e2e` |

CI runs all of it on every push and pull request.

## Update the limit patterns

1. Take the exact line from the newest `.log` in `.vibe_logs/`.
2. Try it in the app: **Settings → Limits → Try a line from a log**.
3. Add it to `test_messages_of_real_clis` in [tests/test_limits.py](tests/test_limits.py). If the test passes already, the pattern is fine, and the line is still worth a pull request.
4. If it fails, extend `DEFAULT_LIMIT_PATTERNS` in [vibe_relay/limits.py](vibe_relay/limits.py). Touch `DEFAULT_STRICT_PATTERNS` only if the CLI ends with exit code 0 after a limit. Those patterns must not match an agent that merely writes about limits.
5. A new way to name the reset time goes into `parse_reset` in the same file, with a test next to the others.

## Add a CLI

For your own use no code is needed: **Settings → Agents → Add another CLI**. To ship it with vibe-relay:

1. Add a preset to [vibe_relay/adapters/presets.py](vibe_relay/adapters/presets.py): title, install command, the command for a run without a human, and the output format. The preset must not switch off the CLI's own protection.
2. If the CLI prints plain text, `"output": "text"` is enough. If it prints JSON events, add an adapter next to [opencode.py](vibe_relay/adapters/opencode.py), the shortest example. It turns each line into an `AgentEvent`, counts tokens and reports errors to the limit detector. Register it in [adapters/\_\_init\_\_.py](vibe_relay/adapters/__init__.py).
3. Add tests to [tests/test_adapters.py](tests/test_adapters.py): recorded lines of a real run (without private data) and a full run through [tests/fake_agent.py](tests/fake_agent.py).
4. Give it a title and a color in [desktop/src/lib/agents.ts](desktop/src/lib/agents.ts) and [desktop/src/index.css](desktop/src/index.css).
5. Add it to the table in the README.

Say in the pull request which version of the CLI you tried it with.

## Build the desktop app

You need Python 3.11 or newer, Node.js 24, [Rust](https://rustup.rs) and the [system packages for Tauri](https://v2.tauri.app/start/prerequisites/) (on Windows, Visual Studio Build Tools with "Desktop development with C++").

```
pip install -e . pyinstaller
python scripts/build_sidecar.py
cd desktop
npm ci
npm run tauri dev
```

`npm run tauri build` makes the installers for your system in `desktop/src-tauri/target/release/bundle`. On Linux, add `-- --bundles deb` to skip the AppImage, which downloads its own build tools.

Run `build_sidecar.py` again after every change in `vibe_relay/`: the app carries its own copy of the core.

## Release

The version is written in `vibe_relay/__init__.py`, `pyproject.toml`, `desktop/package.json` and `desktop/src-tauri/Cargo.toml`. A test checks that they agree.

```
git tag v2.0.1
git push origin v2.0.1
```

[release.yml](.github/workflows/release.yml) runs all checks, builds the daemon and the installers for Windows, macOS and Linux, starts each built app once, and publishes a GitHub Release with `SHA256SUMS.txt`. **Run workflow** on the Actions page does the same without publishing.

The site in `landing/` is published by [pages.yml](.github/workflows/pages.yml): choose **Settings → Pages → Source: GitHub Actions** once, then press **Run workflow**.

## Style

Explain why in comments, not what. Older comments in the code are in Russian, new ones are in English. Messages for people live in `vibe_relay/messages.py` in both languages, and a test checks that neither is missing.
