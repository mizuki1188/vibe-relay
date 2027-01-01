import { execFileSync } from "node:child_process";
import { join } from "node:path";

import { expect, project, test } from "./relay";

const git = (folder: string, ...args: string[]): string => execFileSync("git", args, { cwd: folder, encoding: "utf-8" });

test("a task goes from the list to main: limit, switch, failed checks, fix, review, merge", async ({ page, startRelay }) => {
  const relay = await startRelay({ projects: [project("shop", ["[ui] Polish the page"], { "src/total.ts": "export const total = 90;\n" })] });
  const folder = join(relay.folder, "shop");
  await relay.open(page);
  await page.getByRole("link", { name: /^shop/ }).first().click();

  await test.step("add a task", async () => {
    await page.getByLabel("New task", { exact: true }).fill("Fix the total <<limit codex>> <<bug>> <<write src/total.ts: export const total = 100;>>");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.getByTestId("task")).toHaveCount(2);
    expect(relay.read("shop/TASKS.md")).toContain("- [ ] [code] Fix the total");
  });

  // Добавленная задача ещё не в коммите: для рабочих копий это не помеха.
  await test.step("start it on its own branch", async () => {
    await page.getByRole("button", { name: "Options" }).click();
    await page.getByLabel("Tasks at the same time").selectOption("2");
    await page.getByRole("button", { name: "Start" }).click();
  });

  const feed = page.getByTestId("feed");
  await test.step("codex hits a limit, claude takes over", async () => {
    await expect(feed.getByText("You've hit your session limit")).toBeVisible();
    await expect(feed.getByText(/^Back in 2:1\d:\d\d/)).toBeVisible();
    await expect(feed.getByText("Claude Code").first()).toBeVisible();
  });

  await test.step("the QA gate rejects the work, the agent fixes it", async () => {
    await expect(feed.getByTestId("qa-block")).toHaveCount(2);
    await expect(feed.getByTestId("qa-block").first()).toHaveAttribute("data-verdict", "failed");
    await expect(feed.getByText("AssertionError: total is 90, expected 100")).toBeVisible();
    await expect(feed.getByText("Bash: rm bug.txt")).toBeVisible();
    await expect(feed.getByTestId("qa-block").last()).toHaveAttribute("data-verdict", "passed");
    await expect(feed.getByTestId("outcome")).toHaveAttribute("data-status", "done");
    await expect(feed.getByText("1 branch ready to review")).toBeVisible();
  });
  expect(relay.read("shop/src/total.ts"), "в основной папке пока ничего не изменилось").toBe("export const total = 90;\n");

  await test.step("review the diff", async () => {
    await page.getByRole("link", { name: "Ready to review" }).click();
    await expect(page.getByText("1 check passed")).toBeVisible();
    await expect(page.getByText(/failed with exit code/)).toHaveCount(0); // вывод прошедшей проверки не выглядит провалом
    const diff = page.getByRole("region", { name: "src/total.ts", exact: true });
    await expect(diff.getByText("export const total = 100;")).toBeVisible();
    await expect(diff.getByText("export const total = 90;")).toBeVisible();
    await page.getByRole("button", { name: "Side by side" }).click();
    await expect(diff.getByRole("row").nth(1).getByRole("cell")).toHaveCount(4);
  });

  await test.step("merge", async () => {
    await page.getByRole("button", { name: "Merge to main" }).click();
    await expect(page.getByText("Merged to main.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Roll back" })).toBeVisible();
    expect(relay.read("shop/src/total.ts")).toBe("export const total = 100;\n");
    expect(relay.read("shop/TASKS.md")).toContain("- [x] [code] Fix the total");
    expect(git(folder, "branch", "--list", "vibe/*")).toBe("");
    expect(git(folder, "status", "--porcelain")).toBe("");
  });

  await test.step("the numbers are on the other screens", async () => {
    await page.getByRole("link", { name: "Command Center" }).click();
    await expect(page.getByRole("timer", { name: /^Codex is back in 2:1/ })).toBeVisible();
    await page.getByRole("link", { name: "Analytics", exact: true }).click();
    const rows = page.getByRole("table").last().getByRole("row");
    await expect(rows).toHaveCount(4);
    await expect(rows.nth(1)).toContainText("Closed");
    await expect(rows.nth(2)).toContainText("Checks failed");
    await expect(rows.nth(3)).toContainText("Hit a limit");
  });
});

test("pause, resume, switch agent, stop and retry", async ({ page, startRelay }) => {
  const relay = await startRelay({ projects: [project("bot", ["[code] One <<sleep 1.5>>", "[code] Two <<sleep 60>>", "[code] Three"])] });
  await relay.open(page, `#/project/${relay.projects.bot ?? ""}`);
  await page.getByRole("button", { name: "Start" }).click();
  await expect(page.getByTestId("task").first()).toContainText("codex is working");
  await page.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByText("Pausing after this task")).toBeVisible();
  await expect(page.getByText("Paused", { exact: true })).toBeVisible();
  expect(relay.read("bot/TASKS.md").match(/\[x\]/g)).toHaveLength(1);

  await page.getByRole("button", { name: "Resume" }).click();
  await expect(page.getByTestId("task").nth(1)).toContainText("codex is working");
  await page.getByRole("button", { name: "Switch agent" }).click();
  await expect(page.getByRole("menuitem", { name: /Codex/ })).toBeDisabled();
  await page.getByRole("menuitem", { name: "Claude Code" }).click();
  await expect(page.getByTestId("task").nth(1)).toContainText("claude is working");

  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByTestId("outcome")).toHaveAttribute("data-status", "stopped");
  expect(relay.read("bot/TASKS.md").match(/\[x\]/g)).toHaveLength(1);
  relay.write("bot/TASKS.md", relay.read("bot/TASKS.md").replace("<<sleep 60>>", "<<sleep 0>>"));
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByTestId("outcome").last()).toHaveAttribute("data-status", "done");
  await expect(page.getByText("All tasks closed").first()).toBeVisible();
});

test("conflict, comment, discard and rollback", async ({ page, startRelay }) => {
  const write = (text: string): string => `<<write src/name.ts: export const name = "${text}";>>`;
  const relay = await startRelay({
    projects: [project("site", [`[code] Name it Ada ${write("Ada")}`, `[code] Name it Bob ${write("Bob")}`, "[code] Extra file <<append notes.txt: more>>"], { "src/name.ts": 'export const name = "none";\n' })],
  });
  const id = relay.projects.site ?? "";
  await relay.api("POST", "/api/run", { project_id: id, parallel: 3 });
  await relay.open(page, `#/project/${id}/review`);
  const branches = page.getByRole("list", { name: "Branches" });
  await expect(branches.getByText("Ready to merge")).toHaveCount(3);

  await branches.getByText("Name it Ada").click();
  await page.getByRole("button", { name: "Merge to main" }).click();
  await expect(page.getByText("Merged to main.")).toBeVisible();

  await branches.getByText("Name it Bob").click();
  await page.getByRole("button", { name: "Merge to main" }).click();
  await expect(page.getByText("An agent resolved a merge conflict here")).toBeVisible();
  expect(relay.read("site/src/name.ts"), "без подтверждения в main ничего не попадает").toBe('export const name = "Ada";\n');
  await page.getByRole("button", { name: "Merge to main" }).click();
  await expect(branches.getByText("Merged", { exact: true })).toHaveCount(2);
  expect(relay.read("site/src/name.ts")).toContain("Bob");

  await branches.getByText("Extra file").click();
  await page.getByRole("button", { name: "Send back with comment" }).click();
  await page.getByLabel("What should change").fill("One more line, please");
  await page.getByLabel("Agent", { exact: true }).selectOption("claude");
  await page.getByRole("button", { name: "Send back", exact: true }).click();
  await expect(page.getByText("The agent finished the changes you asked for.")).toBeVisible();
  await expect(page.getByRole("region", { name: "notes.txt", exact: true }).getByText("more")).toHaveCount(2);
  await page.getByRole("button", { name: "Discard" }).click();
  await page.getByRole("button", { name: "Discard branch" }).click();
  await expect(branches.getByRole("link")).toHaveCount(2);

  await branches.getByText("Name it Bob").click();
  await page.getByRole("button", { name: "Roll back" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Roll back" }).click();
  await expect(branches.getByText("Rolled back")).toBeVisible();
  expect(relay.read("site/src/name.ts")).toBe('export const name = "Ada";\n');
  expect(relay.read("site/TASKS.md")).toContain("- [ ] [code] Name it Bob");
});
