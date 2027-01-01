/* Records assets/demo-handoff.gif: Codex hits its limit, Claude Code takes over the same task.

     cd desktop && npm ci && npm run build && npx playwright install chromium && cd ..
     node scripts/generate-demo-gif.mjs [folder to keep the frames in]

   Needs Python, git, npm and ffmpeg in PATH. The interface and the daemon are real, the agents are fake
   (scripts/generate-demo-gif.py), so no limits are spent. Only the project's path on the screen is replaced. */
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, statSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const OUTPUT = join(ROOT, "assets", "demo-handoff.gif");
const SHOWN_PATH = "C:\\Users\\dev\\projects\\demo-app";
const FPS = 12.5; // a GIF counts in hundredths of a second, 12.5 is exactly 8 of them
const SIZE = { width: 1024, height: 576 };
const SCALE = 1.25; // 1280x720, and the text stays readable when GitHub shrinks the picture

if (!existsSync(join(ROOT, "desktop", "dist", "index.html"))) throw new Error("Build the interface first: cd desktop && npm ci && npm run build");
const { chromium } = createRequire(join(ROOT, "desktop", "package.json"))("@playwright/test");
const frames = process.argv[2] ?? mkdtempSync(join(tmpdir(), "vibe-frames-"));
mkdirSync(frames, { recursive: true });

const python = process.env.VIBE_PYTHON ?? (process.platform === "win32" ? "python" : "python3");
const daemon = spawn(python, [join(ROOT, "scripts", "generate-demo-gif.py")], { stdio: ["pipe", "pipe", "inherit"] });
const stage = JSON.parse(
  await new Promise((resolve, reject) => {
    createInterface({ input: daemon.stdout }).once("line", resolve);
    daemon.once("exit", (code) => reject(new Error(`The daemon stopped with code ${code}`)));
  }),
);
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_PATH;
const browser = await chromium.launch(executablePath ? { executablePath, args: ["--no-sandbox"] } : {});

try {
  const page = await browser.newPage({ viewport: SIZE, deviceScaleFactor: SCALE, locale: "en-US" });
  page.setDefaultTimeout(20_000);
  const inJson = (text) => JSON.stringify(text).slice(1, -1);
  await page.route(`http://127.0.0.1:${stage.port}/api/**`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, body: (await response.text()).replaceAll(inJson(stage.project), inJson(SHOWN_PATH)) });
  });

  // ---------------------------------------------------------------- camera and pointer

  let count = 0;
  let pointer = { x: 760, y: 430 };
  const frame = async (times = 1) => {
    for (let i = 0; i < times; i++) await page.screenshot({ path: join(frames, `${String(count++).padStart(4, "0")}.png`) });
  };
  const hold = async (seconds) => {
    const text = await page.evaluate(() => document.body.innerText + [...document.querySelectorAll("textarea, input")].map((field) => field.value).join("\n"));
    if (text.includes(stage.project)) throw new Error("The real folder is on the screen");
    await frame(Math.round(seconds * FPS));
  };
  const place = async (point, pressed = false) => {
    pointer = point;
    await page.mouse.move(point.x, point.y);
    await page.evaluate(({ x, y, pressed }) => {
      const cursor = document.getElementById("demo-pointer");
      cursor.style.translate = `${x}px ${y}px`;
      cursor.firstElementChild.style.opacity = pressed ? "1" : "0";
    }, { ...point, pressed });
  };
  /** Calls step(0…1) once per frame, slow at both ends. */
  const ease = async (seconds, step) => {
    const steps = Math.round(seconds * FPS);
    for (let i = 1; i <= steps; i++) {
      const part = i / steps;
      await step(part * part * (3 - 2 * part));
      await frame();
    }
  };
  const click = async (target, seconds) => {
    const box = await target.boundingBox();
    const [from, to] = [pointer, { x: box.x + Math.min(box.width * 0.8, 120), y: box.y + box.height * 0.7 }]; // beside the label, not on it
    await ease(seconds, (part) => place({ x: from.x + (to.x - from.x) * part, y: from.y + (to.y - from.y) * part }));
    await place(to, true);
    await frame(2);
    await target.click({ position: { x: to.x - box.x, y: to.y - box.y } });
    await place(to);
  };
  const cue = (name) => writeFileSync(join(stage.cues, name), "");
  const see = (text) => page.getByRole("main").getByText(text).last().waitFor();

  // ---------------------------------------------------------------- scenes

  const menu = page.getByRole("navigation", { name: "Main" });
  const project = menu.getByRole("link", { name: "demo-app" });
  await page.goto(`${stage.site}/#daemon=${stage.port}&token=${stage.token}`);
  await project.click();
  await page.getByText("Nothing has run here yet").waitFor();
  await page.evaluate(() => {
    document.body.insertAdjacentHTML("beforeend", `
      <div id="demo-pointer" style="position:fixed;left:0;top:0;z-index:9999;pointer-events:none">
        <i style="position:absolute;left:-13px;top:-13px;width:26px;height:26px;border-radius:50%;background:rgb(255 255 255/.28);opacity:0"></i>
        <svg width="18" height="22" viewBox="0 0 18 22" style="position:absolute;left:-2px;top:-1px"><path d="M2 1v16l4.2-3.8 2.7 6.3 2.9-1.2-2.7-6.2H15z" fill="#fff" stroke="#0b0d12" stroke-width="1.4" stroke-linejoin="round"/></svg>
      </div>`);
  });
  await place(pointer);

  // 0 to 4 s: the task is in the queue, Codex takes it.
  await hold(0.7);
  await click(page.getByRole("button", { name: "Start" }), 0.5);
  await see("codex is working");
  await hold(0.6);
  cue("codex-reads");
  await see("Reading AGENTS.md and HANDOFF.md.");
  await hold(0.9);
  cue("codex-writes");
  await see("Edit: src/audio.js");
  await hold(1);

  // 4 to 9 s: the limit, the journal entry, the cooldown on the timeline.
  cue("codex-limit");
  await see(/^Back in /);
  await hold(1.1);
  await click(page.getByRole("tab", { name: "HANDOFF.md" }), 0.4);
  await page.waitForFunction(() => document.querySelector("textarea")?.value.includes("vibe (auto, for codex)"));
  await page.evaluate(() => {
    const journal = document.querySelector("textarea");
    const start = journal.value.indexOf("## ");
    journal.focus();
    journal.setSelectionRange(start, journal.value.indexOf("\n\n", start));
  });
  await hold(1.7);
  await click(menu.getByRole("link", { name: "Command Center" }), 0.4);
  await see("Ready");
  await hold(1);

  // 9 to 14 s: Claude Code takes over by itself.
  cue("handoff");
  await see("Working now");
  await hold(1.4);
  await click(project, 0.4);
  await see("claude is working");
  await hold(0.6);
  cue("claude-reads");
  await see("Codex stopped halfway. Continuing from HANDOFF.md.");
  await hold(1.6);

  // 14 to 17.5 s: the limit patterns, then the finished task.
  await click(menu.getByRole("link", { name: "Settings" }), 0.4);
  await page.evaluate(() => (location.hash = "#/settings/limits"));
  const sample = page.getByLabel("Try a line from a log");
  await sample.fill(stage.limit);
  const scroll = (part) => page.evaluate((part) => {
    const box = document.querySelector("main .overflow-y-auto");
    box.scrollTop = (box.scrollHeight - box.clientHeight) * part;
  }, part);
  await scroll(0);
  await hold(0.5);
  await ease(0.4, scroll);
  cue("claude-finishes");
  await click(page.getByRole("button", { name: "Test", exact: true }), 0.3);
  await see(/^Recognized as a limit/);
  await hold(0.8);
  await click(project, 0.3);
  await page.getByTestId("outcome").waitFor();
  await page.evaluate(() => document.getElementById("demo-pointer").remove());
  await hold(1.6);

  // ---------------------------------------------------------------- GIF

  mkdirSync(join(ROOT, "assets"), { recursive: true });
  const filter = "split[a][b];[a]palettegen[p];[b][p]paletteuse=dither=none:diff_mode=rectangle";
  const { status } = spawnSync("ffmpeg", ["-v", "error", "-y", "-framerate", String(FPS), "-i", join(frames, "%04d.png"), "-vf", filter, OUTPUT], { stdio: "inherit" });
  if (status !== 0) throw new Error("ffmpeg could not build the GIF");
  console.log(`${OUTPUT}: ${(count / FPS).toFixed(1)} s, ${(statSync(OUTPUT).size / 1e6).toFixed(2)} MB`);
} finally {
  await browser.close();
  daemon.stdin.end();
  if (!process.argv[2]) rmSync(frames, { recursive: true, force: true });
}
