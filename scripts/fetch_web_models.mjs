#!/usr/bin/env node
/**
 * Self-hosts the pose model and the MediaPipe runtime under web/public. Safe to run again.
 * The plate detector is separate: scripts/quantise_plate.py makes it, and the app works without it.
 */
import { createHash } from "node:crypto";
import { cp, mkdir, readFile, readdir, rename, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const web = join(dirname(fileURLToPath(import.meta.url)), "..", "web");
const MODELS = [{
  name: "pose_landmarker_full.task",
  url: "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_full/float16/latest/pose_landmarker_full.task",
  sha256: "4eaa5eb7a98365221087693fcc286334cf0858e2eb6e15b506aa4a7ecdcec4ad",
}];
const sha256 = (b) => createHash("sha256").update(b).digest("hex");

await mkdir(join(web, "public/models"), { recursive: true });
for (const m of MODELS) {
  const path = join(web, "public/models", m.name);
  const have = await readFile(path).catch(() => null);
  if (have && sha256(have) === m.sha256) { console.log(`${m.name}: present`); continue; }
  const res = await fetch(m.url);
  if (!res.ok) throw new Error(`${m.name}: HTTP ${res.status}`);
  const bytes = Buffer.from(await res.arrayBuffer());
  if (sha256(bytes) !== m.sha256) throw new Error(`${m.name}: checksum mismatch, got ${sha256(bytes)}`);
  await writeFile(`${path}.part`, bytes);
  await rename(`${path}.part`, path);
  console.log(`${m.name}: ${(bytes.length / 1e6).toFixed(1)} MB`);
}

const from = join(web, "node_modules/@mediapipe/tasks-vision/wasm"), to = join(web, "public/wasm");
await mkdir(to, { recursive: true });
for (const f of await readdir(from)) if (f.startsWith("vision_wasm")) await cp(join(from, f), join(to, f));
console.log("MediaPipe runtime: copied");
