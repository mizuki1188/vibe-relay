import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import { agentColor, byAgentOrder } from "./agents";
import { connectionFor, findDaemon } from "./connection";
import { pairLines, parseDiff, unquote } from "./diff";
import { ago, count, countdown, daysBetween, duration, folderName, money, moneyOf, percent, plural } from "./format";
import { highlightLines, languageOf } from "./highlight";
import { parseRoute } from "./router";

describe("format", () => {
  it("counts down without jumping to zero early", () => {
    expect([0.2, 59, 61, 3600, 8100.5, 90000].map(countdown)).toEqual(["0:01", "0:59", "1:01", "1:00:00", "2:15:01", "1d 1h"]);
    expect(countdown(-5)).toBe("0:00");
  });

  it("never shows an unknown number as zero", () => {
    expect([count(null), money(undefined), percent(null), duration(null)]).toEqual(["–", "–", "–", "–"]);
    expect([count(0), money(0), percent(0)]).toEqual(["0", "$0.00", "0%"]);
  });

  it("formats numbers", () => {
    expect([count(9999), count(12_345), count(9_300_000)]).toEqual(["9,999", "12.3K", "9.3M"]);
    expect([money(0.004), money(1234.5)]).toEqual(["<$0.01", "$1,234.50"]);
    expect([duration(900), duration(42_000), duration(5_400_000)]).toEqual(["0.9s", "42s", "1h 30m"]);
    expect([plural(1, "task"), plural(2, "branch", "branches")]).toEqual(["1 task", "2 branches"]);
  });

  it("marks estimated and partial cost", () => {
    expect(moneyOf({ cost_usd: 2, estimated_cost: 1, without_cost: 3 })).toBe("~$2.00+");
    expect(moneyOf({ cost_usd: 2, estimated_cost: 0, without_cost: 0 })).toBe("$2.00");
  });

  it("takes the folder from Windows and POSIX paths", () => {
    expect([folderName("C:\\code\\shop"), folderName("/home/me/shop/")]).toEqual(["shop", "shop"]);
  });

  it("lists days across a month and a leap day", () => {
    expect(daysBetween("2028-02-28", "2028-03-01")).toEqual(["2028-02-28", "2028-02-29", "2028-03-01"]);
  });

  it("says how long ago", () => {
    expect([ago(1000, 1010), ago(1000, 1300), ago(1000, 9000)]).toEqual(["just now", "5 min ago", "2 h ago"]);
  });
});

describe("router", () => {
  it("reads every route and falls back to home", () => {
    expect(parseRoute("")).toEqual({ name: "home" });
    expect(parseRoute("#/project/a%20b")).toEqual({ name: "project", id: "a b" });
    expect(parseRoute("#/project/x/review")).toEqual({ name: "review", id: "x", tree: null });
    expect(parseRoute("#/project/x/review/t1")).toEqual({ name: "review", id: "x", tree: "t1" });
    expect(parseRoute("#/settings/general")).toEqual({ name: "settings", tab: "general" });
    expect(parseRoute("#/settings/nope")).toEqual({ name: "settings", tab: "agents" });
    expect(parseRoute("#/nope")).toEqual({ name: "home" });
  });
});

describe("connection", () => {
  it("only ever talks to this computer", () => {
    expect(connectionFor(47821, " abc ")).toEqual({ url: "http://127.0.0.1:47821", token: "abc" });
    expect(() => connectionFor(70000, "abc")).toThrow("port");
    expect(() => connectionFor(1, " ")).toThrow("token");
  });

  it("takes the token from the fragment once and hides it", async () => {
    location.hash = "#daemon=5000&token=t0k";
    expect(await findDaemon()).toEqual({ url: "http://127.0.0.1:5000", token: "t0k" });
    expect(location.hash).toBe("#/");
    expect(await findDaemon()).toEqual({ url: "http://127.0.0.1:5000", token: "t0k" });
  });

  it("finds nothing when nothing was given", async () => {
    expect(await findDaemon()).toBeNull();
  });
});

describe("agents", () => {
  it("keeps the order and the color of an agent", () => {
    expect(["my-cli", "antigravity", "codex", "claude", "aider"].sort(byAgentOrder)).toEqual(["claude", "codex", "aider", "antigravity", "my-cli"]);
    expect([agentColor("codex"), agentColor("my-cli")]).toEqual(["var(--agent-codex)", "var(--agent-other)"]);
  });
});

describe("diff", () => {
  const folders: string[] = [];
  afterEach(() => folders.splice(0).forEach((folder) => rmSync(folder, { recursive: true, force: true })));

  const git = (cwd: string, ...args: string[]): string =>
    execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", ...args], { cwd, encoding: "utf-8" });

  it("reads what git really prints", () => {
    const folder = mkdtempSync(join(tmpdir(), "diff "));
    folders.push(folder);
    git(folder, "init", "-q");
    writeFileSync(join(folder, "keep.ts"), "one\ntwo\nthree\n");
    writeFileSync(join(folder, "old name.txt"), "a\nb\nc\nd\n");
    writeFileSync(join(folder, "gone.txt"), "-- not a header\n++ neither\n");
    writeFileSync(join(folder, "bytes.bin"), Buffer.from([0, 1, 2, 0]));
    git(folder, "add", "-A");
    git(folder, "commit", "-qm", "start");
    writeFileSync(join(folder, "keep.ts"), "one\n2\nthree");
    git(folder, "mv", "old name.txt", "новое имя.txt");
    git(folder, "rm", "-q", "gone.txt");
    writeFileSync(join(folder, "bytes.bin"), Buffer.from([0, 9, 9, 0]));
    writeFileSync(join(folder, "empty.txt"), "");
    git(folder, "add", "-A");
    const files = parseDiff(git(folder, "diff", "--cached", "--find-renames"));
    const byPath = Object.fromEntries(files.map((file) => [file.path, file]));
    expect(Object.keys(byPath).sort()).toEqual(["bytes.bin", "empty.txt", "gone.txt", "keep.ts", "новое имя.txt"]);
    expect(byPath["новое имя.txt"]).toMatchObject({ status: "renamed", oldPath: "old name.txt", hunks: [] });
    expect(byPath["gone.txt"]).toMatchObject({ status: "deleted" });
    expect(byPath["gone.txt"]?.hunks[0]?.lines.map((line) => line.text)).toEqual(["-- not a header", "++ neither"]);
    expect(byPath["bytes.bin"]?.binary).toBe(true);
    expect(byPath["empty.txt"]?.status).toBe("added");
    expect(byPath["keep.ts"]?.hunks[0]?.lines).toEqual([
      { kind: "same", text: "one", old: 1, new: 1 },
      { kind: "del", text: "two", old: 2, new: null },
      { kind: "del", text: "three", old: 3, new: null },
      { kind: "add", text: "2", old: null, new: 2 },
      { kind: "add", text: "three", old: null, new: 3, noNewline: true },
    ]);
  });

  it("unquotes names", () => {
    expect(unquote('"a/\\321\\204.txt"')).toBe("a/ф.txt");
    expect(unquote('"tab\\there"')).toBe("tab\there");
    expect(unquote("plain.txt")).toBe("plain.txt");
  });

  it("puts removed lines next to added ones", () => {
    const [file] = parseDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,3 +1,2 @@\n-a\n-b\n+c\n d\n");
    const pairs = pairLines(file?.hunks[0]?.lines ?? []);
    expect(pairs.map(({ left, right }) => [left?.text, right?.text])).toEqual([["a", "c"], ["b", undefined], ["d", "d"]]);
  });

  it("returns nothing for an empty diff", () => expect(parseDiff("")).toEqual([]));
});

describe("highlight", () => {
  it("keeps the text and the number of lines", () => {
    const lines = ["/* a", "b */", "const x = '1';", ""];
    const result = highlightLines(lines, "typescript");
    expect(result.map((tokens) => tokens.map((token) => token.text).join(""))).toEqual(lines);
    expect(result[1]?.[0]?.className).toContain("hljs-comment");
  });

  it("shows unknown languages as they are", () => {
    expect(languageOf("a/b/notes.xyz")).toBeNull();
    expect([languageOf("src/App.tsx"), languageOf("Makefile"), languageOf("pyproject.toml")]).toEqual(["typescript", "makefile", "ini"]);
    expect(highlightLines(["<b>"], null)).toEqual([[{ text: "<b>", className: "" }]]);
  });
});
