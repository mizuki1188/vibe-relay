import { defineConfig, devices } from "@playwright/test";

import { SITE } from "./site.mjs";

// The same folder as on GitHub Pages, so a wrong path shows up here and not after the deploy.
const baseURL = `http://127.0.0.1:4321${SITE.pathname}`;
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_PATH;

export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  fullyParallel: true,
  workers: 3,
  forbidOnly: Boolean(process.env.CI),
  reporter: [["list"]],
  use: {
    baseURL,
    locale: "en-US",
    trace: "retain-on-failure",
    ...(executablePath ? { launchOptions: { executablePath, args: ["--no-sandbox"] } } : {}),
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1360, height: 860 } } },
    { name: "phone", use: { ...devices["Pixel 7"] } },
  ],
  webServer: [
    // --ignore-lock: astro в средах с ИИ-агентом сам уходит в фон, а тестам нужен обычный процесс.
    { command: "npm run build && npx astro preview --ignore-lock", url: baseURL, reuseExistingServer: !process.env.CI, timeout: 90_000 },
  ],
});
