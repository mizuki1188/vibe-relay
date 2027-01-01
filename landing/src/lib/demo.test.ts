import { afterEach, describe, expect, it, vi } from "vitest";

import { RELEASES, REPO, SITE } from "../../site.mjs";
import { advance, breakTests, type Demo, hitLimit, initial, isAway, remaining, visibleTasks } from "./demo";

const steps = (demo: Demo, count: number): Demo => Array.from({ length: count }).reduce<Demo>((state) => advance(state), demo);
const texts = (demo: Demo): string[] => demo.log.map((line) => `${line.agent} ${line.kind}`);

describe("demo", () => {
  it("opens in the middle of the work", () => {
    const demo = initial();
    expect([demo.closed, demo.task, demo.phase]).toEqual([[0], 1, "editing"]);
    expect(demo.log.length).toBeGreaterThan(3);
  });

  it("closes a task only after the checks", () => {
    const demo = steps(initial(), 2);
    expect(demo.closed).toEqual([0, 1]);
    expect(texts(demo).slice(-2)).toEqual(["codex pass", "codex start"]);
  });

  it("gives the same task to the next agent at a limit", () => {
    const before = initial();
    const after = hitLimit(before);
    expect([after.task, after.agent, after.phase]).toEqual([before.task, "claude", "reading"]);
    expect([isAway(after, "codex"), remaining(after, "codex")]).toEqual([true, "2:15"]);
    expect(after.log.at(-2)?.text).toBe("Codex hit its limit, back in 2h 15m");
  });

  it("waits for the first one back when everyone is resting", () => {
    const resting = hitLimit(hitLimit(hitLimit(initial())));
    expect([resting.phase, resting.agent]).toEqual(["waiting", "antigravity"]);
    expect(hitLimit(resting), "ждущему лимит ничего не меняет").toBe(resting);
    const woken = advance(resting);
    expect([woken.phase, woken.agent, isAway(woken, "antigravity")]).toEqual(["reading", "antigravity", false]);
  });

  it("reopens the task when the checks fail, then lets the fix through", () => {
    const broken = steps(breakTests(initial()), 2);
    expect([broken.phase, broken.reopened, broken.closed]).toEqual(["fixing", 1, [0]]);
    const fixed = steps(broken, 2);
    expect([fixed.reopened, fixed.closed]).toEqual([null, [0, 1]]);
  });

  it("never runs out of tasks or log space", () => {
    const demo = steps(initial(), 200);
    expect(visibleTasks(demo).map((row) => row.state)).toEqual(["closed", "active", "open", "open"]);
    expect(new Set(visibleTasks(demo).map((row) => row.index)).size).toBe(4);
    expect(demo.log).toHaveLength(7);
  });
});

describe("site address", () => {
  it("follows the repository", () => {
    expect(REPO).toMatch(/^https:\/\/github\.com\/[^/]+\/[^/]+$/);
    expect(RELEASES).toBe(`${REPO}/releases/latest`);
    expect(SITE.pathname.endsWith("/")).toBe(true);
  });
});

describe("site address from the workflow", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  const siteFor = async (address: string) => {
    vi.stubEnv("SITE_URL", address);
    vi.resetModules();
    return (await import("../../site.mjs")).SITE.href;
  };

  it("works in a folder and at the root of a domain of its own", async () => {
    expect(await siteFor("https://owner.github.io/vibe-relay")).toBe("https://owner.github.io/vibe-relay/");
    expect(await siteFor("https://example.com")).toBe("https://example.com/");
  });

  it("is always https, also while GitHub Pages still reports http for a new domain", async () => {
    expect(await siteFor("http://example.com")).toBe("https://example.com/");
  });
});
