import { mkdirSync } from "node:fs";
import { join } from "node:path";

import { expect, project, test } from "./relay";

test("add a folder, create the relay files, edit them and reorder tasks", async ({ page, startRelay }) => {
  const relay = await startRelay();
  mkdirSync(join(relay.folder, "new game"));
  await relay.open(page);
  await expect(page.getByText("Add your first project")).toBeVisible();
  await page.getByRole("main").getByRole("button", { name: "Add project" }).click();
  await page.getByLabel("Folder").fill(join(relay.folder, "no such folder"));
  await page.getByRole("dialog").getByRole("button", { name: "Add project" }).click();
  await expect(page.getByRole("list", { name: "Notifications" })).toContainText("folder");
  await page.getByLabel("Folder").fill(join(relay.folder, "new game"));
  await page.getByRole("dialog").getByRole("button", { name: "Add project" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "new game" })).toBeVisible();
  await expect(page.getByTestId("task")).toHaveCount(1);

  await page.getByRole("tab", { name: "TASKS.md" }).click();
  await page.getByLabel("TASKS.md").fill("# TASKS\n\n- [ ] [code] One\n- [ ] [code] Two\n- [ ] [code] Three\n");
  await page.getByRole("button", { name: "Save file" }).click();
  await expect(page.getByText("TASKS.md saved.")).toBeVisible();
  await page.getByRole("tab", { name: "Tasks", exact: true }).click();
  await expect(page.getByTestId("task")).toHaveCount(3);

  await test.step("drag with the mouse", async () => {
    const handle = await page.getByRole("button", { name: "Move “Three”" }).boundingBox();
    const target = await page.getByTestId("task").first().boundingBox();
    if (!handle || !target) throw new Error("the list is not visible");
    await page.mouse.move(handle.x + 5, handle.y + 8);
    await page.mouse.down();
    await page.mouse.move(handle.x + 5, target.y + 20, { steps: 8 });
    await page.mouse.move(handle.x + 5, target.y + 4, { steps: 4 });
    await page.mouse.up();
    await expect.poll(() => relay.read("new game/TASKS.md")).toBe("# TASKS\n\n- [ ] [code] Three\n- [ ] [code] One\n- [ ] [code] Two\n");
  });

  await test.step("move with the keyboard", async () => {
    const handle = page.getByRole("button", { name: "Move “Three”" });
    const spoken = page.locator("[id^=DndLiveRegion]");
    await handle.focus();
    await page.keyboard.press("Space");
    await expect(handle).toHaveAttribute("aria-pressed", "true");
    // The list is measured and starts to listen to the arrows a moment later. An arrow pressed before that is lost.
    await expect(spoken).toContainText("“Three” moved to position 1 of 3.");
    await page.keyboard.press("ArrowDown");
    await expect(spoken).toContainText("“Three” moved to position 2 of 3.");
    await page.waitForTimeout(300);
    await page.keyboard.press("Space");
    await expect.poll(() => relay.read("new game/TASKS.md")).toBe("# TASKS\n\n- [ ] [code] One\n- [ ] [code] Three\n- [ ] [code] Two\n");
  });

  await test.step("a change made in another editor shows up", async () => {
    relay.write("new game/TASKS.md", "- [ ] [test] Written outside\n");
    await expect(page.getByTestId("task").filter({ hasText: "Written outside" })).toBeVisible();
    await expect(page.getByTestId("task")).toHaveCount(1);
  });

  await test.step("remove the project, keep its files", async () => {
    await page.getByRole("button", { name: "Project actions" }).click();
    await page.getByRole("menuitem", { name: "Remove from the list" }).click();
    await expect(page.getByText("Add your first project")).toBeVisible();
    expect(relay.read("new game/TASKS.md")).toContain("Written outside");
  });
});

test("Antigravity CLI is turned on in Settings and runs a task", async ({ page, startRelay }) => {
  const relay = await startRelay({ agents: ["agy"], projects: [project("shop", ["[code] Cart <<write cart.txt: 1>>"])] });
  await relay.open(page, "#/settings/agents");
  const row = page.getByRole("listitem").filter({ hasText: "Antigravity CLI" });
  await row.getByRole("button", { name: "Turn on" }).click();
  await expect(row.getByRole("button", { name: "Turn off" })).toBeVisible();
  await page.goto(page.url().replace(/#.*/, `#/project/${relay.projects.shop ?? ""}`));
  await page.getByRole("button", { name: "Start" }).click();
  await expect(page.getByTestId("outcome")).toHaveAttribute("data-status", "done");
  expect(relay.read("shop/cart.txt")).toBe("1\n");
  await expect(page.getByText("cart.txt").first()).toBeVisible();

  await page.getByRole("link", { name: "Analytics", exact: true }).click();
  await expect(page.getByRole("table").last().getByRole("row").nth(1)).toContainText("Antigravity CLI");
});

test("settings reach the config file", async ({ page, startRelay }) => {
  const relay = await startRelay({ projects: [project("shop", ["[arch] Plan"])] });
  const config = (): Record<string, unknown> => JSON.parse(relay.read("home/.vibe_relay_config.json")) as Record<string, unknown>;
  await relay.open(page, "#/settings/agents");
  await page.getByRole("listitem").filter({ hasText: "OpenCode" }).getByRole("button", { name: "Turn on" }).click();
  await expect(page.getByText("Skipped until installed")).toBeVisible();

  await page.getByRole("button", { name: "Add another CLI" }).click();
  await page.getByLabel("Name").fill("my-agent");
  await page.getByRole("dialog").getByLabel("Command").fill("my-agent\n--yes");
  await page.getByRole("button", { name: "Add agent" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "my-agent" })).toBeVisible();
  expect(config()).toMatchObject({ agents: { "my-agent": { command: ["my-agent", "--yes"] } } });

  await page.getByRole("link", { name: "Routing" }).click();
  await page.getByRole("button", { name: "Move Codex earlier for arch" }).click();
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Settings saved.")).toBeVisible();
  expect(config()).toMatchObject({ routing: { arch: ["codex", "claude", "opencode"] } });

  await page.getByRole("link", { name: "Limits" }).click();
  await page.getByRole("button", { name: "Test", exact: true }).click();
  await expect(page.getByText(/^Recognized as a limit/)).toBeVisible();
  await page.getByLabel("Limit patterns, when the CLI ends with an error").fill("(");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByRole("alert")).toContainText("limit_patterns");

  await page.getByRole("link", { name: "General" }).click();
  await page.getByLabel("Attempts per task").fill("5");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect.poll(() => config().max_attempts).toBe(5);
});

test("the palette works from the keyboard", async ({ page, startRelay }) => {
  const relay = await startRelay({ projects: [project("shop", ["[code] One"]), project("bot", ["[code] Two"])] });
  await relay.open(page);
  await page.keyboard.press("ControlOrMeta+k");
  await page.getByRole("combobox").fill("open bot");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "bot" })).toBeVisible();
  await page.keyboard.press("ControlOrMeta+k");
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("says so when the service goes away, and connects with a token", async ({ page, startRelay }) => {
  const relay = await startRelay({ projects: [project("shop", ["[code] One"])] });
  await page.goto("/");
  await page.getByLabel("Port").fill(String(relay.port));
  await page.getByLabel("Session token").fill(relay.token);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByRole("heading", { name: "Command Center" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Command Center" }), "вкладка помнит подключение").toBeVisible();
  await relay.api("POST", "/api/shutdown", {});
  await expect(page.getByText("The connection to the relay service was lost.")).toBeVisible();
});
