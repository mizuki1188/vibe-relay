import { expect, test } from "@playwright/test";

import { RELEASES, REPO, SITE } from "../site.mjs";

test("the demo passes the task on and reopens it when checks fail", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("./");
  const activity = page.getByRole("list", { name: "Agent activity" });
  await expect(page.getByRole("button", { name: "Play" }), "без анимации сама не запускается").toBeVisible();
  await expect(page.locator("[data-agent=codex]")).toHaveAttribute("data-state", "working");
  const task = await page.locator("[data-state=active]").innerText();

  await page.getByRole("button", { name: "Hit a usage limit" }).click();
  await expect(page.locator("[data-agent=codex]")).toContainText("back in 2:15");
  await expect(page.locator("[data-agent=claude]")).toHaveAttribute("data-state", "working");
  expect(await page.locator("[data-state=active]").innerText(), "задача та же").toBe(task);

  await page.getByRole("button", { name: "Break the tests" }).click();
  await page.getByRole("button", { name: "Play" }).click();
  await expect(activity).toContainText("Checks failed, task reopened", { timeout: 12_000 });
  await expect(page.getByText("checks failed", { exact: true })).toBeVisible();
  await expect(activity).toContainText("Checks passed", { timeout: 12_000 });
});

test("plays by itself only while it is on screen", async ({ page }) => {
  await page.goto("./");
  await page.getByRole("button", { name: "Pause" }).waitFor();
  const last = page.getByRole("list", { name: "Agent activity" }).getByRole("listitem").last();
  const before = await last.innerText();
  await last.scrollIntoViewIfNeeded();
  await expect(last).not.toHaveText(before, { timeout: 6000 });
});

test("sends people to the releases and the repository, and asks for no money", async ({ page }) => {
  await page.goto("./");
  for (const link of await page.getByRole("link", { name: "Download for Free" }).all()) expect(await link.getAttribute("href")).toBe(RELEASES);
  await expect(page.getByRole("link", { name: "Download for Free" })).toHaveCount(3);
  await expect(page.getByRole("link", { name: "Star on GitHub" }).first()).toHaveAttribute("href", REPO);
  const text = await page.locator("body").innerText();
  expect(text).not.toMatch(/\$\d|\bbuy\b|\btrial\b|license key|checkout/i);
});

test("fits the screen, works without errors and keeps every link alive", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  const foreign: string[] = [];
  page.on("request", (request) => new URL(request.url()).hostname !== "127.0.0.1" && foreign.push(request.url()));
  await page.goto("./");
  await page.waitForLoadState("networkidle");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  for (const target of await page.locator("a[href^='#']").evaluateAll((items) => items.map((item) => item.getAttribute("href") ?? ""))) {
    expect(await page.locator(target).count(), target).toBe(1);
  }
  await page.getByText("What do I need to start?").click();
  await expect(page.getByText("installed and signed in")).toBeVisible();
  expect(await page.locator("link[rel=icon]").getAttribute("href"), "адрес учитывает папку GitHub Pages").toBe(`${SITE.pathname}favicon.svg`);
  expect((await page.request.get("./favicon.svg")).ok()).toBe(true);
  expect((await page.request.get("./og.png")).ok()).toBe(true);
  expect(problems).toEqual([]);
  expect(foreign, "страница ничего не грузит со стороны").toEqual([]);
});
