/** Development harness for the vision module: vision-lab.html on the dev server. Not part of the production build. */
import { vision } from "./index";

const video = document.querySelector<HTMLVideoElement>("#v")!;
const log = document.querySelector("#log")!;

function open(src: string) {
  return new Promise<void>((resolve, reject) => {
    video.onloadeddata = () => resolve();
    video.onerror = () => reject(new Error("The video did not load"));
    video.src = src;
  });
}

document.querySelector<HTMLInputElement>("#file")!.onchange = (e) => {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (file) void open(URL.createObjectURL(file));
};
video.onclick = async (e) => {
  const k = video.videoWidth / video.clientWidth;
  const seed = vision.refineTap(video, e.offsetX * k, e.offsetY * k), t0 = performance.now();
  const set = await vision.trackSet({
    video, lift: "deadlift", seed, seedTime: video.currentTime, plateDiameterM: 0.45,
    onProgress: (p) => { log.textContent = `${p.stage} ${(p.fraction * 100).toFixed(0)} %`; },
  });
  const seen = set.frames.filter((f) => f.bar.x !== null).length;
  log.textContent = JSON.stringify({ seed, seconds: (performance.now() - t0) / 1000, seen, ...set, frames: set.frames.length }, null, 1);
};

Object.assign(window, { lab: { vision, video, open } });
