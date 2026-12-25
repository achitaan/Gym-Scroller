import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/** Dev gallery: `npx vite --config src/ghost/panels/dev/vite.config.ts` (from web/). Data: make_fixture.py */
const dir = (p: string) => fileURLToPath(new URL(p, import.meta.url));
export default defineConfig({
  root: dir("."), cacheDir: dir("../../../../node_modules/.vite-gm-panels"), plugins: [react()], resolve: { alias: { "@": dir("../../..") } },
  server: { port: 5175, strictPort: true, fs: { allow: [dir("../../../..")] } },
});
