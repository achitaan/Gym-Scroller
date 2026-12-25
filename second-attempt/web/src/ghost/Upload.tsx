import { useEffect, useId, useRef, useState } from "react";
import { Button, Checkbox, IconButton, Notice, NumberField, Segmented, Sheet, useUnits } from "@/ui";
import { ghostApi, message } from "./api";
import type { Lift, RecordingMeta, RepOutcome } from "./contracts.gen";
import { LIFT, LIFTS } from "./words";

interface Item { key: number; file: File; meta: RecordingMeta; share: number; state: "draft" | "sending" | "sent" | "failed"; error?: string }

export const PLATES: { value: string; label: string; m: number | null }[] = [
  { value: "0.45", label: "Standard, 45 cm", m: 0.45 },
  { value: "none", label: "Not standard plates, or unknown", m: null },
  { value: "custom", label: "Another size", m: null },
];

export function PlateSize({ value, onChange }: { value: number | null; onChange: (m: number | null) => void }) {
  const id = useId();
  const [pick, setPick] = useState(value === 0.45 ? "0.45" : value == null ? "none" : "custom");
  const bad = value != null && !(value > 0.1 && value < 0.6);
  return (
    <div className="stack">
      <div className="field"><label className="field-label" htmlFor={id}>Largest plate on the bar</label>
        <select id={id} className="select" value={pick} onChange={(e) => { setPick(e.target.value); onChange(PLATES.find((p) => p.value === e.target.value)?.m ?? null); }}>
          {PLATES.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
        </select>
        <span className="hint">{pick === "none" ? "Distances will be shown in plate widths, not centimetres." : "This sets the scale for distance and speed."}</span>
      </div>
      {pick === "custom" && <NumberField label="Diameter" unit="cm" min={11} max={59} value={value == null || bad ? null : Math.round(value * 1000) / 10} onChange={(v) => onChange(v == null ? null : v / 100)} />}
    </div>
  );
}

export function Upload({ open, onClose, blocks, onDone }: { open: boolean; onClose: () => void; blocks: string[]; onDone: () => void }) {
  const [items, setItems] = useState<Item[]>([]);
  const [consent, setConsent] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const input = useRef<HTMLInputElement>(null), next = useRef(0), ctl = useRef<AbortController | null>(null);
  const patch = (k: number, p: Partial<Item>) => setItems((xs) => xs.map((x) => (x.key === k ? { ...x, ...p } : x)));

  const add = (files: FileList | File[]) => {
    const all = [...files], ok = all.filter((f) => f.type.startsWith("video/") || /\.(mov|mp4|m4v|webm|mkv|avi)$/i.test(f.name));
    setNote(ok.length < all.length ? "Only video files can be added." : null);
    setItems((xs) => {
      const last = xs[xs.length - 1]?.meta;
      return [...xs, ...ok.map((file): Item => ({
        key: next.current++, file, share: 0, state: "draft",
        meta: {
          lift: last?.lift ?? "squat", label: file.name.replace(/\.[^.]+$/, "").slice(0, 120), load_kg: null,
          recorded_on: file.lastModified ? new Date(file.lastModified - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10) : null,
          block: last?.block ?? null, variation: null, is_pr: false, outcome: null, plate_diameter_m: last ? last.plate_diameter_m : 0.45,
        },
      }))];
    });
  };
  const close = () => { ctl.current?.abort(); setItems([]); setConsent(false); setNote(null); setSending(false); onClose(); };
  const send = async () => {
    setSending(true); setNote(null);
    const c = (ctl.current = new AbortController());
    let failed = 0;
    for (const it of items.filter((x) => x.state !== "sent")) {
      patch(it.key, { state: "sending", share: 0, error: undefined });
      try { await ghostApi.upload(it.file, it.meta, (share) => patch(it.key, { share }), c.signal); patch(it.key, { state: "sent", share: 1 }); }
      catch (e) { if (c.signal.aborted) { onDone(); return; } failed++; patch(it.key, { state: "failed", error: message(e) }); }
    }
    setSending(false); onDone();
    if (!failed) close();
  };
  const unnamed = items.some((i) => !i.meta.label.trim());
  const left = items.filter((i) => i.state !== "sent").length;

  return (
    <Sheet open={open} onClose={close} title="Add a lift">
      <div className="stack gm-upload">
        <input ref={input} type="file" accept="video/*" multiple hidden onChange={(e) => { if (e.target.files) add(e.target.files); e.target.value = ""; }} />
        {!items.length ? (
          <div className="gm-drop" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); add(e.dataTransfer.files); }}>
            <h3>Choose one or more videos</h3>
            <p className="muted small">Side view, whole plate visible, camera still. One set per video.</p>
            <Button onClick={() => input.current?.click()}>Choose videos</Button>
          </div>
        ) : <fieldset disabled={sending} className="gm-items"><legend className="visually-hidden">Lift details</legend>
          {items.map((it) => <Fields key={it.key} it={it} blocks={blocks} set={(m) => patch(it.key, { meta: { ...it.meta, ...m } })} remove={() => setItems((xs) => xs.filter((x) => x.key !== it.key))} />)}
          {!sending && <Button variant="quiet" size="sm" onClick={() => input.current?.click()}>Add more videos</Button>}
        </fieldset>}
        {note && <Notice tone="warn">{note}</Notice>}
        {!!items.length && <>
          <div className="rule" />
          <Checkbox checked={consent} onChange={setConsent}>Send {items.length === 1 ? "this video" : "these videos"} to this server for tracking. {items.length === 1 ? "It stays" : "They stay"} there until I delete {items.length === 1 ? "it" : "them"} and {items.length === 1 ? "is" : "are"} never shared.</Checkbox>
          <Button block busy={sending} disabled={!consent || unnamed || !left} onClick={send}>{sending ? "Sending" : left === 1 ? "Send 1 video" : `Send ${left} videos`}</Button>
          <p className="visually-hidden" role="status">{sending ? "Sending videos" : ""}</p>
        </>}
      </div>
    </Sheet>
  );
}

function Fields({ it, set, remove, blocks }: { it: Item; set: (m: Partial<RecordingMeta>) => void; remove: () => void; blocks: string[] }) {
  const id = useId(), u = useUnits(), m = it.meta;
  const [url, setUrl] = useState<string>();
  useEffect(() => { const x = URL.createObjectURL(it.file); setUrl(x); return () => URL.revokeObjectURL(x); }, [it.file]);
  const text = (key: "block" | "variation", label: string, placeholder: string) => (
    <div className="field"><label className="field-label" htmlFor={`${id}${key}`}>{label}</label>
      <input id={`${id}${key}`} className="gm-text" maxLength={80} value={m[key] ?? ""} placeholder={placeholder} list={key === "block" ? `${id}l` : undefined} onChange={(e) => set({ [key]: e.target.value || null })} /></div>
  );
  if (it.state === "sent") return <p className="gm-item">{m.label}: sent.</p>;
  return (
    <div className="gm-item stack">
      <div className="gm-item-head">
        <video src={url} muted playsInline preload="metadata" aria-hidden="true" />
        <div className="field"><label className="field-label" htmlFor={`${id}n`}>Name</label>
          <input id={`${id}n`} className="gm-text" maxLength={120} value={m.label} onChange={(e) => set({ label: e.target.value })} aria-invalid={!m.label.trim()} /></div>
        <IconButton label={`Remove ${m.label}`} icon="close" onClick={remove} />
      </div>
      {it.state === "sending" && <div className="gm-status-run"><span>{it.share < 1 ? <>Sending, <span className="num">{Math.round(it.share * 100)}%</span></> : "Preparing the video"}</span><progress max={1} value={it.share} aria-label={`Sending ${m.label}`} /></div>}
      {it.state === "failed" && <Notice tone="error" title="Not sent">{it.error}</Notice>}
      <Segmented label="Lift" block value={m.lift} onChange={(lift: Lift) => set({ lift })} options={LIFTS.map((l) => ({ value: l, label: l === "bench" ? "Bench" : LIFT[l] }))} />
      <div className="gm-two">
        <NumberField label="Load" unit={u.weightUnit} value={m.load_kg == null ? null : Math.round(u.toDisplay(m.load_kg) * 100) / 100} max={u.system === "imperial" ? 2200 : 1000} onChange={(v) => set({ load_kg: v == null ? null : u.toKg(v) })} />
        <div className="field"><label className="field-label" htmlFor={`${id}d`}>Date</label><input id={`${id}d`} type="date" className="gm-text" value={m.recorded_on ?? ""} onChange={(e) => set({ recorded_on: e.target.value || null })} /></div>
        {text("block", "Training block", "Optional")}{text("variation", "Variation", "Paused")}
      </div>
      <datalist id={`${id}l`}>{blocks.map((b) => <option key={b} value={b} />)}</datalist>
      <div className="field"><span className="field-label">Last rep</span>
        <Segmented label="Last rep" block value={m.outcome ?? "auto"} onChange={(v: RepOutcome | "auto") => set({ outcome: v === "auto" ? null : v })} options={[{ value: "auto", label: "From video" }, { value: "completed", label: "Made" }, { value: "failed", label: "Missed" }]} /></div>
      <Checkbox checked={!!m.is_pr} onChange={(is_pr) => set({ is_pr })}>This was a PR</Checkbox>
      <PlateSize value={m.plate_diameter_m ?? null} onChange={(plate_diameter_m) => set({ plate_diameter_m })} />
    </div>
  );
}
