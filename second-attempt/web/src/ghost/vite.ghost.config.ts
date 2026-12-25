import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/** Standalone host for Ghost Mode: `npx vite --config src/ghost/vite.ghost.config.ts` (from web/). */
const dir = (p: string) => fileURLToPath(new URL(p, import.meta.url));
export default defineConfig({
  root: dir("./dev"),
  plugins: [react()],
  resolve: { alias: { "@": dir("..") } },
  server: { port: 5174, proxy: { "/api": "http://localhost:8000" }, fs: { allow: [dir("../..")] } },
  build: { target: "es2022", outDir: dir("../../dist-ghost"), emptyOutDir: true },
});
