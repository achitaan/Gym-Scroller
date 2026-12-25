import { useEffect, useMemo, useRef, useState } from "react";
import type { SetAnalysis } from "@/contracts";
import { Button, Checkbox, Notice, Segmented, Sheet, Spinner, useToast, useUnits } from "@/ui";
import { stickingTime } from "@/viz/math";
import { buildCard, type Card } from "./card";
import { drawCard, loadFonts, readPalette, type Shape, SIZE, type Still } from "./draw";
import { frameAt } from "./frame";
import "@/viz/viz.css";
import "./share.css";

interface Clip { sources: { src: string; type?: string }[]; own: boolean }
interface Props { analysis: SetAnalysis; clip: Clip | null; open: boolean; onClose: () => void }

export function ShareSheet({ open, onClose, ...rest }: Props) {
  return (
    <Sheet open={open} onClose={onClose} title="Share this set">
      <Maker {...rest} />
    </Sheet>
  );
}

const alt = (c: Card) => `${c.headline} ${c.lift}${c.load ? `, ${c.load}` : ""}, ${c.reps.length} ${c.reps.length === 1 ? "rep" : "reps"}. ${c.columns.map((x) => `${x.name}, ${x.speed}`).join(". ")}.${c.synthetic ? " Synthetic data." : ""}`;

function Maker({ analysis: a, clip }: { analysis: SetAnalysis; clip: Clip | null }) {
  const units = useUnits();
  const toast = useToast();
  const root = useRef<HTMLDivElement>(null);
  const [shape, setShape] = useState<Shape>("story");
  const [withFrame, setWithFrame] = useState(false);
  const [image, setImage] = useState<{ file: File; url: string; shape: Shape; withFrame: boolean } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the formatters change with the unit system only
  const card = useMemo(() => buildCard(a, { weight: units.weight, measure: units.measure }), [a, units.system]);

  useEffect(() => {
    if (!card || !root.current) return;
    let live = true;
    const palette = readPalette(root.current);
    void (async () => {
      try {
        await loadFonts();
        let still: Still | null = null;
        if (withFrame && clip) {
          const rep = card.columns.at(-1)!.rep;
          const time = stickingTime(a.trajectory, rep) ?? rep.concentric.end_s;
          const video = await frameAt(clip.sources, time).catch(() => null);
          if (!live) return;
          if (!video) {
            setWithFrame(false);
            setProblem("This browser could not read a frame from the clip, so the image was made without it.");
            return;
          }
          still = { video, time };
        }
        const canvas = document.createElement("canvas");
        Object.assign(canvas, { width: SIZE[shape].w, height: SIZE[shape].h });
        drawCard(canvas.getContext("2d")!, { analysis: a, card, shape, palette, still });
        const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/png"));
        if (!live) return;
        if (!blob) throw new Error("The image could not be made.");
        const file = new File([blob], `second-attempt-${a.lift}-${shape}.png`, { type: "image/png" });
        setImage({ file, url: URL.createObjectURL(file), shape, withFrame });
      } catch (e) {
        if (live) setProblem(e instanceof Error ? e.message : "The image could not be made.");
      }
    })();
    return () => { live = false; };
  }, [a, card, clip, shape, withFrame]);
  useEffect(() => () => { if (image) URL.revokeObjectURL(image.url); }, [image]);

  if (!card) return <Notice title="There is no rep to draw">The image shows the bar path of a rep, and no rep was found in this clip.</Notice>;

  // Never offer a file that differs from what the switches say.
  const ready = image && image.shape === shape && image.withFrame === withFrame ? image : null;
  const canShare = typeof navigator.share === "function" && !!ready && navigator.canShare?.({ files: [ready.file] }) === true;
  const share = async () => {
    try {
      await navigator.share({ files: [ready!.file] });
    } catch (e) {
      if (!(e instanceof DOMException && e.name === "AbortError")) toast("Sharing did not work here. Save the image and post it from your photos.", "error");
    }
  };

  return (
    <div className="viz share" ref={root}>
      <div className="share-preview" style={{ aspectRatio: `${SIZE[shape].w} / ${SIZE[shape].h}`, width: `min(100%, 47dvh * ${SIZE[shape].w / SIZE[shape].h})` }} aria-busy={!ready}>
        {ready ? <img src={ready.url} width={SIZE[shape].w} height={SIZE[shape].h} alt={alt(card)} /> : <Spinner label="Drawing the image" />}
      </div>
      <div className="stack">
        <Segmented block label="Image shape" value={shape} options={[{ value: "story", label: "Story 9:16" }, { value: "post", label: "Post 4:5" }]} onChange={setShape} />
        {clip && (
          <Checkbox checked={withFrame} onChange={(v) => { setProblem(null); setWithFrame(v); }}>
            <strong>Put a frame of the video in it</strong>
            <span className="share-warn">
              {clip.own
                ? "Your body, your face if it is in view, and anyone behind you will be visible to everyone who sees the image."
                : "This demo clip shows a drawn lifter. With your own clip, your body would be visible to everyone who sees the image."}
            </span>
          </Checkbox>
        )}
        {problem && <Notice tone="warn">{problem}</Notice>}
        <div className="share-actions">
          {canShare && <Button onClick={share}>Share</Button>}
          <a className={`btn ${canShare ? "btn-secondary" : "btn-primary"}`} href={ready?.url} download={ready?.file.name} aria-disabled={!ready}>Save image</a>
        </div>
        <p className="quiet">Made on this device. Nothing is uploaded, and this is exactly the file you share.</p>
      </div>
    </div>
  );
}
