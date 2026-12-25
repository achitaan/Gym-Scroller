import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } },
  worker: { format: "es" },
  server: { proxy: { "/api": "http://localhost:8000" } },
  build: { target: "es2022" },
  test: { include: ["src/**/*.test.{ts,tsx}", "tests-vision/**/*.test.ts"], testTimeout: 60_000, environment: "node" },
});
