import { readdir, readFile, writeFile } from "node:fs/promises";
import { extname, join } from "node:path";
import { promisify } from "node:util";
import { brotliCompress, constants, gzip } from "node:zlib";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

/**
 * Every visit starts by asking who is signed in. Asking while the script is still on its way saves a round trip: 0.5 s on slow 4G.
 * The font is left out on purpose: preloading it takes the line from the script, and the first text appeared 0.5 s later.
 */
function preloadSession(): Plugin {
  return {
    name: "preload-session",
    apply: "build",
    transformIndexHtml: () => [{ tag: "link", attrs: { rel: "preload", href: "/api/session", as: "fetch", crossorigin: true }, injectTo: "head" }],
  };
}

/** The licence texts travel with the app, at /licences/. As .txt, because browsers download .md instead of showing it. */
function licences(): Plugin {
  const at = (path: string) => new URL(path, import.meta.url);
  return {
    name: "licences",
    apply: "build",
    async generateBundle() {
      const emit = (name: string, source: string | Buffer) => this.emitFile({ type: "asset", fileName: `licences/${name}`, source });
      emit("THIRD_PARTY.txt", (await readFile(at("../THIRD_PARTY.md"), "utf8")).replaceAll("docs/licences/", "/licences/"));
      emit("mediapipe-NOTICE.txt", await readFile(at("node_modules/@mediapipe/tasks-vision/NOTICE")));
      for (const name of await readdir(at("../docs/licences"))) emit(name, await readFile(at(`../docs/licences/${name}`)));
    },
  };
}

const TEXT = [".css", ".js", ".svg", ".txt", ".wasm", ".webmanifest"];      // not index.html: the server fills in its own address
const MODELS = [".onnx", ".task"];       // hardly compressible, so a gzip copy is not worth its place in the image
const LARGE = 1 << 20;

/** Writes `file.br` and `file.gz` next to each file, which api/second_attempt/web.py serves. Only for `npm run build`: it takes seconds. */
function precompress(): Plugin {
  let out = "";
  return {
    name: "precompress",
    apply: () => process.env.PRECOMPRESS === "1",
    configResolved(config) { out = config.build.outDir; },
    async closeBundle() {
      const files = (await readdir(out, { recursive: true })).map((f) => join(out, f));
      await Promise.all(files.map(async (file) => {
        const model = MODELS.includes(extname(file));
        if (!model && !TEXT.includes(extname(file))) return;
        const plain = await readFile(file);
        const quality = model ? 5 : plain.length > LARGE ? 9 : 11;
        const params = { [constants.BROTLI_PARAM_QUALITY]: quality, [constants.BROTLI_PARAM_SIZE_HINT]: plain.length };
        const copies: [string, Buffer][] = [[".br", await promisify(brotliCompress)(plain, { params })]];
        if (!model) copies.push([".gz", await promisify(gzip)(plain, { level: 9 })]);
        await Promise.all(copies.filter(([, c]) => c.length < plain.length).map(([suffix, c]) => writeFile(file + suffix, c)));
      }));
    },
  };
}

export default defineConfig({
  plugins: [react(), preloadSession(), licences(), precompress()],
  resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } },
  worker: { format: "es" },
  server: { proxy: { "/api": "http://localhost:8000" } },
  build: {
    target: "es2022",
    chunkSizeWarningLimit: 650,          // three.js, which loads only when a 3D view opens
    // React changes far less often than the app, so a returning visitor keeps it across releases.
    rolldownOptions: { output: { codeSplitting: { groups: [{ name: "react", test: /node_modules\/(react|react-dom|scheduler)\// }] } } },
  },
  test: { include: ["src/**/*.test.{ts,tsx}", "tests-vision/**/*.test.ts"], testTimeout: 60_000, environment: "node" },
});
