import { type ChildProcess, spawn } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

import { expect, type Page, test as base } from "@playwright/test";

const here = dirname(fileURLToPath(import.meta.url));
const python = process.env.VIBE_PYTHON ?? (process.platform === "win32" ? "python" : "python3");

export interface ProjectSetup {
  name: string;
  files?: Record<string, string>;
  repo?: boolean;
}

export interface Setup {
  projects?: ProjectSetup[];
  config?: object;
  history?: number;
  agents?: string[];
}

export interface Relay {
  port: number;
  token: string;
  folder: string;
  projects: Record<string, string>;
  read: (path: string) => string;
  write: (path: string, text: string) => void;
  open: (page: Page, route?: string) => Promise<void>;
  api: <T>(method: string, path: string, body?: unknown) => Promise<T>;
}

/** Проверка, которую поддельный агент умеет ломать и чинить: падает, пока есть bug.txt. */
export const CHECK = 'import os, sys\nif os.path.exists("bug.txt"):\n    print("AssertionError: total is 90, expected 100")\n    sys.exit(1)\nprint("3 passed")\n';

export function project(name: string, tasks: string[], files: Record<string, string> = {}): ProjectSetup {
  return {
    name,
    files: {
      "AGENTS.md": '# Rules\n\n## Commands\n- **Tests:** `"{python}" check.py`\n',
      "HANDOFF.md": "# HANDOFF\n\nEvery shift adds one entry.\n",
      "TASKS.md": `# TASKS\n\n${tasks.map((task) => `- [ ] ${task}`).join("\n")}\n`,
      "check.py": CHECK,
      ".gitignore": ".vibe_logs/\n",
      ...files,
    },
  };
}

async function start(setup: Setup): Promise<{ relay: Relay; child: ChildProcess }> {
  const child = spawn(python, [join(here, "daemon.py"), JSON.stringify(setup)], { stdio: ["pipe", "pipe", "inherit"] });
  const line = await new Promise<string>((resolve, reject) => {
    createInterface({ input: child.stdout }).once("line", resolve);
    child.once("exit", (code) => reject(new Error(`The daemon stopped with code ${code}`)));
  });
  const info = JSON.parse(line) as Pick<Relay, "port" | "token" | "folder" | "projects">;
  const relay: Relay = {
    ...info,
    read: (path) => readFileSync(join(info.folder, path), "utf-8"),
    write: (path, text) => writeFileSync(join(info.folder, path), text),
    open: async (page, route = "") => {
      await page.goto(`/#daemon=${info.port}&token=${info.token}`);
      await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
      if (route) await page.evaluate((hash) => (location.hash = hash), route);
    },
    api: async <T>(method: string, path: string, body?: unknown) => {
      const response = await fetch(`http://127.0.0.1:${info.port}${path}`, {
        method,
        headers: { Authorization: `Bearer ${info.token}`, "Content-Type": "application/json" },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
      if (!response.ok) throw new Error(`${method} ${path}: ${response.status} ${await response.text()}`);
      return (await response.json()) as T;
    },
  };
  return { relay, child };
}

/** relay(настройки) поднимает отдельный демон. После теста он останавливается вместе с агентами. */
export const test = base.extend<{ startRelay: (setup?: Setup) => Promise<Relay> }>({
  startRelay: async ({ page }, provide) => {
    const problems: string[] = [];
    page.on("pageerror", (error) => problems.push(error.message));
    page.on("console", (message) => {
      // Отказы API (409 и прочие) браузер тоже пишет в консоль, их проверяют сами тесты.
      if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) problems.push(message.text());
    });
    const children: ChildProcess[] = [];
    await provide(async (setup = {}) => {
      const { relay, child } = await start(setup);
      children.push(child);
      return relay;
    });
    for (const child of children) {
      const gone = new Promise((resolve) => child.once("exit", resolve));
      child.stdin?.end();
      await gone;
    }
    expect(problems, "ошибки в консоли страницы").toEqual([]);
  },
});

export { expect };
