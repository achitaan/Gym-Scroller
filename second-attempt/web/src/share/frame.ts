const PATIENCE_MS = 8000;

const once = (el: HTMLVideoElement, event: string) =>
  new Promise<void>((resolve, reject) => {
    const late = setTimeout(() => reject(new Error("timeout")), PATIENCE_MS);
    el.addEventListener(event, () => { clearTimeout(late); resolve(); }, { once: true });
  });

/** A video element parked on one moment of the clip, ready to be drawn. */
export async function frameAt(sources: { src: string; type?: string }[], time: number): Promise<HTMLVideoElement> {
  const el = document.createElement("video");
  el.muted = true;
  el.playsInline = true;
  el.preload = "auto";
  for (const s of sources) {
    const node = document.createElement("source");
    node.src = s.src;
    if (s.type) node.type = s.type;
    el.append(node);
  }
  const ready = once(el, "loadeddata");
  el.load();
  await ready;
  const there = once(el, "seeked");
  el.currentTime = time;
  await there;
  return el;
}
