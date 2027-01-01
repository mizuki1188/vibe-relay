import preact from "@astrojs/preact";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "astro/config";

import { SITE } from "./site.mjs";

export default defineConfig({
  site: SITE.origin,
  base: SITE.pathname,
  integrations: [preact()],
  vite: { plugins: [tailwindcss()] },
  server: { host: "127.0.0.1", port: 4321 },
  devToolbar: { enabled: false },
});
