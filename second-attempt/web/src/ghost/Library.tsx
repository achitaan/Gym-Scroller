import { useEffect, useMemo, useState } from "react";
import { Button, Icon, IconButton, Notice, Sheet, Skeleton, useUnits } from "@/ui";
import { ghostApi, message, posterUrl, settled, usable, usePoll } from "./api";
import type { Recording } from "./contracts.gen";
import { go } from "./route";
import { Upload } from "./Upload";
import { LIFT, LIFTS, plural, recordedOn, short } from "./words";

export function groupRecordings(list: Recording[]) {
  const key = (r: Recording) => r.meta.recorded_on ?? r.created_at.slice(0, 10);
  return LIFTS.flatMap((lift) => {
    const mine = list.filter((r) => r.meta.lift === lift).sort((a, b) => key(b).localeCompare(key(a)));
    if (!mine.length) return [];
    const blocks = new Map<string, Recording[]>();
    for (const r of mine) { const b = r.meta.block?.trim() || ""; blocks.set(b, [...(blocks.get(b) ?? []), r]); }
    return [{ lift, blocks: [...blocks].map(([name, items]) => ({ name, items })) }];
  });
}

export function Library() {
  const { data, error, reload } = usePoll((s) => ghostApi.recordings(s), (list) => list.some((r) => !settled(r)), 1500);
  const [adding, setAdding] = useState(false);
  const [doomed, setDoomed] = useState<Recording | null>(null);
  const [demo, setDemo] = useState<{ busy: boolean; error?: string }>({ busy: false });
  const groups = useMemo(() => groupRecordings(data ?? []), [data]);
  const loadDemo = async () => {
    setDemo({ busy: true });
    try { await ghostApi.demo(); setDemo({ busy: false }); reload(); } catch (e) { setDemo({ busy: false, error: message(e) }); }
  };
  const busy = data?.filter((r) => !settled(r)).length ?? 0;

  return (
    <div className="gm-page">
      <header className="gm-lib-head">
        <h1>Ghost mode</h1>
        <p>Lay one rep over another. See where the bar path and the speed part ways.</p>
        {!!data?.length && <Button onClick={() => setAdding(true)}>Add a lift</Button>}
      </header>
      <p className="visually-hidden" role="status">{busy ? `${plural(busy, "lift")} being tracked` : ""}</p>
      {error && <Notice tone="error" title={data ? "The list may be out of date" : "Your lifts could not be loaded"} actions={<Button size="sm" variant="secondary" onClick={reload}>Try again</Button>}>{error.message}</Notice>}
      {demo.error && <Notice tone="error" title="Demo lifts could not be loaded">{demo.error}</Notice>}
      {!data && !error && <div className="gm-rows" aria-label="Loading lifts">{[0, 1, 2].map((k) => <div className="gm-row" key={k}><Skeleton height={104} /><Skeleton height={24} width="60%" /></div>)}</div>}

      {data?.length === 0 && (
        <section className="gm-empty">
          <GhostMark />
          <h2>Add two lifts to compare them</h2>
          <p>Film from the side with the plate in view and the camera still. Any phone works.</p>
          <div className="row"><Button onClick={() => setAdding(true)}>Add a lift</Button>
            <Button variant="secondary" busy={demo.busy} onClick={loadDemo}>Load demo lifts</Button></div>
          <p className="quiet">Demo lifts are synthetic: drawn by a computer, not filmed.</p>
        </section>
      )}

      {groups.map((g) => (
        <section key={g.lift} className="gm-lift" aria-labelledby={`gm-${g.lift}`}>
          <h2 id={`gm-${g.lift}`}>{LIFT[g.lift]}</h2>
          <div>{g.blocks.map((b) => (
            <div key={b.name} className="gm-block">
              <h3>{b.name || "No training block"}</h3>
              <ul className="gm-rows">{b.items.map((r) => <Row key={r.id} r={r} onDelete={() => setDoomed(r)} />)}</ul>
            </div>
          ))}</div>
        </section>
      ))}
      {!!data?.length && !data.some((r) => r.is_demo) && (
        <p className="gm-demo-line quiet">No second lift to compare yet? <Button variant="quiet" size="sm" busy={demo.busy} onClick={loadDemo}>Load demo lifts</Button> They are synthetic.</p>
      )}

      <Upload open={adding} onClose={() => setAdding(false)} blocks={[...new Set((data ?? []).flatMap((r) => r.meta.block ?? []))]} onDone={reload} />
      <Delete r={doomed} onClose={() => setDoomed(null)} onDone={reload} />
    </div>
  );
}

function Row({ r, onDelete }: { r: Recording; onDelete: () => void }) {
  const u = useUnits();
  const [poster, setPoster] = useState(true);
  useEffect(() => setPoster(true), [r.status]);
  const name = short(r.meta.label);
  return (
    <li className="gm-row">
      <div className="gm-thumb">{poster && r.video ? <img src={posterUrl(r.id)} alt="" loading="lazy" onError={() => setPoster(false)} /> : <Icon name="film" />}</div>
      <div className="gm-row-main">
        <h4>{name}</h4>
        <p className="gm-meta">
          {[recordedOn(r), r.reps != null && settled(r) ? plural(r.reps, "rep") : null, r.meta.variation].filter(Boolean).join(", ")}
        </p>
        <p className="gm-flags">{r.meta.is_pr && <b>PR</b>}{r.meta.outcome === "failed" && <b className="gm-miss">Missed</b>}{r.is_demo && <span>Synthetic demo</span>}</p>
      </div>
      <div className="gm-load num">{r.meta.load_kg != null ? <>{u.weightNumber(r.meta.load_kg)}<small>{u.weightUnit}</small></> : <span className="gm-noload">No load</span>}</div>
      <div className="gm-row-act">
        <Status r={r} />
        {usable(r) && <Button size="sm" onClick={() => go({ page: "choose", subject: { recording_id: r.id, rep: r.reps ?? 1 } })}>Compare</Button>}
        {(r.status === "ready" || r.status === "needs_review") && (
          <Button size="sm" variant={r.status === "needs_review" ? "secondary" : "quiet"} onClick={() => go({ page: "correct", id: r.id })}>{r.status === "needs_review" ? "Review tracking" : "Correct tracking"}</Button>
        )}
        <IconButton label={`Delete ${r.meta.label}`} icon="trash" onClick={onDelete} />
      </div>
    </li>
  );
}

function Status({ r }: { r: Recording }) {
  if (r.status === "queued") return <span className="gm-status">Waiting to be tracked</span>;
  if (r.status === "processing") {
    const p = Math.round((r.progress ?? 0) * 100);
    return <span className="gm-status gm-status-run"><span>Tracking the bar, <span className="num">{p}%</span></span><progress max={100} value={p} aria-label="Tracking progress" /></span>;
  }
  if (r.status === "failed") return <span className="gm-status gm-miss">{r.error ?? "This video could not be tracked."}</span>;
  if (r.status === "needs_review") return <span className="gm-status gm-caution">Tracking needs a look</span>;
  return (r.reps ?? 0) === 0 ? <span className="gm-status">No reps found. Mark them under Correct tracking.</span> : null;
}

function Delete({ r, onClose, onDone }: { r: Recording | null; onClose: () => void; onDone: () => void }) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState<string | null>(null);
  const close = () => { setErr(null); onClose(); };
  return (
    <Sheet open={!!r} onClose={close} title="Delete this lift?">
      <div className="stack">
        <p>{r?.meta.label}. The video, the tracking and your corrections are removed from the server. This can not be undone.</p>
        {err && <Notice tone="error">{err}</Notice>}
        <div className="row"><Button variant="danger" busy={busy} onClick={async () => {
          setBusy(true);
          try { await ghostApi.remove(r!.id); close(); onDone(); } catch (e) { setErr(message(e)); } finally { setBusy(false); }
        }}>Delete lift</Button><Button variant="secondary" onClick={close}>Keep it</Button></div>
      </div>
    </Sheet>
  );
}

/** Two bar paths from the same start: the idea in one drawing. */
const GhostMark = () => (
  <svg className="gm-mark" viewBox="0 0 220 150" aria-hidden="true" fill="none" strokeWidth="3">
    <path d="M0 135H220" stroke="var(--rule-strong)" strokeWidth="1" />
    <g stroke="var(--gm-then)"><path d="M92 105C80 84 86 60 92 30" /><circle cx="92" cy="30" r="22" /><circle cx="92" cy="30" r="3" fill="var(--gm-then)" /></g>
    <g stroke="var(--gm-now)"><path d="M92 105C98 90 116 80 122 62" /><circle cx="122" cy="62" r="22" /><circle cx="122" cy="62" r="3" fill="var(--gm-now)" /></g>
    <circle cx="92" cy="105" r="4" fill="var(--ink-2)" />
  </svg>
);
