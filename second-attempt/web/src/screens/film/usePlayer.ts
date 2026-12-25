import { useCallback, useEffect, useRef, useState } from "react";
import type { Playhead } from "@/viz/playhead";

export type Rate = "0.25" | "0.5" | "1";

interface Options { head: Playhead; video: HTMLVideoElement | null; window: { start: number; end: number }; loop: boolean }

/** Plays the shared clock. The video leads when there is one; otherwise real time does. */
export function usePlayer({ head, video, window: span, loop }: Options) {
  const [playing, setPlaying] = useState(false);
  const [rate, setRate] = useState<Rate>("0.5");
  const fromVideo = useRef(false);

  useEffect(() => {
    if (video) video.playbackRate = Number(rate);
  }, [video, rate]);

  // The clock moved by hand: bring the video to it, one seek at a time.
  useEffect(() => {
    if (!video) return;
    let wanted: number | null = null;
    const seek = (t: number) => {
      if (fromVideo.current) return;
      if (video.seeking) wanted = t;
      else if (Math.abs(video.currentTime - t) > 1e-3) video.currentTime = t;
    };
    const settled = () => {
      if (wanted == null) return;
      const t = wanted;
      wanted = null;
      seek(t);
    };
    seek(head.time);
    video.addEventListener("seeked", settled);
    const off = head.subscribe(seek);
    return () => {
      off();
      video.removeEventListener("seeked", settled);
    };
  }, [head, video]);

  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let last = performance.now();
    if (head.time >= span.end - 0.02 || head.time < span.start) head.set(span.start);
    if (video) {
      video.currentTime = head.time;
      void video.play().catch(() => setPlaying(false));
    }
    const tick = (now: number) => {
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      if (!video?.seeking) {
        const next = video ? video.currentTime : head.time + dt * Number(rate);
        if (next >= span.end || video?.ended) {
          if (loop) {
            head.set(span.start);
            if (video?.paused) void video.play().catch(() => setPlaying(false));
          } else {
            head.set(span.end);
            setPlaying(false);
            return;
          }
        } else {
          fromVideo.current = !!video;
          head.set(next);
          fromVideo.current = false;
        }
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      video?.pause();
    };
  }, [playing, head, video, span.start, span.end, loop, rate]);

  const pause = useCallback(() => setPlaying(false), []);
  return { playing, setPlaying, pause, rate, setRate };
}
