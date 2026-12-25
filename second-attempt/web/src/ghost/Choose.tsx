import { useEffect, useState } from "react";
import { Button, Icon, Notice, Skeleton, useUnits } from "@/ui";
import { ghostApi, message, posterUrl, usable, usePoll } from "./api";
import type { ComparisonKind, Recording, RepRef, Suggestion } from "./contracts.gen";
import { go } from "./route";
import { KINDS, LIFT, plural, recordedOn, short } from "./words";

const same = (a: RepRef, b: RepRef) => a.recording_id === b.recording_id && a.rep === b.rep;

export function Back({ children = "All lifts", onClick }: { children?: string; onClick?: () => void }) {
  return <button type="button" className="gm-back" onClick={onClick ?? (() => go({ page: "library" }))}><Icon name="back" width={16} height={16} />{children}</button>;
}

/** Pick what the subject rep is compared with. */
export function Choose({ subject }: { subject: RepRef }) {
  const u = useUnits();
  const { data: all, error, reload } = usePoll((s) => ghostApi.recordings(s), () => false);
  const [tips, setTips] = useState<Suggestion[] | null>(null);
  const [tipError, setTipError] = useState<string | null>(null);
  const [kind, setKind] = useState<ComparisonKind>("vs_reference");
  const [refs, setRefs] = useState<RepRef[]>([]);
  const { recording_id, rep } = subject;
  useEffect(() => {
    const c = new AbortController();
    setTips(null); setTipError(null); setRefs((r) => r.filter((x) => !same(x, { recording_id, rep })));
    ghostApi.suggestions({ recording_id, rep }, c.signal).then(setTips, (e) => { if (!c.signal.aborted) { setTips([]); setTipError(message(e)); } });
    return () => c.abort();
  }, [recording_id, rep]);

  const me = all?.find((r) => r.id === recording_id);
  if (error) return <div className="gm-page"><Back /><Notice tone="error" title="Your lifts could not be loaded" actions={<Button size="sm" onClick={reload}>Try again</Button>}>{error.message}</Notice></div>;
  if (!all) return <div className="gm-page"><Back /><Skeleton height={40} width="70%" /></div>;
  if (!me) return <div className="gm-page"><Back /><Notice tone="warn" title="That lift no longer exists" /></div>;
  const pool = all.filter((r) => r.meta.lift === me.meta.lift && usable(r) && !(r.id === me.id && (r.reps ?? 0) < 2));
  const toggle = (r: RepRef) => setRefs((xs) => (xs.some((x) => same(x, r)) ? xs.filter((x) => !same(x, r)) : xs.length < 30 ? [...xs, r] : xs));
  const start = () => { const [a, ...rest] = refs; if (a) go({ page: "compare", request: { kind, mode: "real_time", subject, references: [a, ...rest] } }); };

  return (
    <div className="gm-page gm-choose">
      <Back />
      <header className="gm-subject">
        <Thumb r={me} />
        <div>
          <p className="gm-who gm-who-now"><i />Now</p>
          <h1>{short(me.meta.label)}</h1>
          <p className="muted">{LIFT[me.meta.lift]}, {u.weight(me.meta.load_kg)}, {recordedOn(me)}{me.is_demo ? ", synthetic demo" : ""}</p>
          {(me.reps ?? 0) > 1 && <RepPick label="Rep to look at" n={me.reps!} on={(k) => k === rep} pick={(k) => go({ page: "choose", subject: { recording_id, rep: k } }, true)} type="radio" />}
        </div>
      </header>

      <section aria-labelledby="gm-tips">
        <h2 id="gm-tips">Suggested comparisons</h2>
        {!tips && <Skeleton height={64} />}
        {tipError && <Notice tone="warn">{tipError}</Notice>}
        {tips?.length === 0 && !tipError && <p className="muted">Nothing to suggest yet. Choose a rep below.</p>}
        <ul className="gm-tips">{tips?.map((s, k) => (
          <li key={k}><button type="button" onClick={() => go({ page: "compare", request: s.request })}><span><b>{s.title}</b><span>{s.why}</span></span><Icon name="next" /></button></li>
        ))}</ul>
      </section>

      <section aria-labelledby="gm-own" className="gm-own">
        <h2 id="gm-own">Choose your own</h2>
        <fieldset className="gm-kinds"><legend>What are you comparing?</legend>
          {KINDS.map((k) => (
            <label key={k.value}><input type="radio" name="gm-kind" checked={kind === k.value} onChange={() => setKind(k.value)} /><span><b>{k.label}</b><span>{k.why}</span></span></label>
          ))}
        </fieldset>
        <fieldset className="gm-refs"><legend>Compare with</legend>
          {!pool.length && <p className="muted">Add another {LIFT[me.meta.lift].toLowerCase()} first.</p>}
          {pool.map((r) => (
            <div className="gm-ref" key={r.id}>
              <Thumb r={r} />
              <div><b>{short(r.meta.label)}</b><span className="gm-meta">{u.weight(r.meta.load_kg)}, {recordedOn(r)}{r.id === me.id ? ", same video" : ""}</span>
                <RepPick label={`Reps of ${r.meta.label}`} n={r.reps!} type="checkbox" skip={r.id === me.id ? rep : undefined}
                  on={(k) => refs.some((x) => same(x, { recording_id: r.id, rep: k }))} pick={(k) => toggle({ recording_id: r.id, rep: k })} /></div>
            </div>
          ))}
        </fieldset>
        <div className="gm-go"><span role="status">{refs.length ? `${plural(refs.length, "reference rep")} chosen` : "Choose at least one rep"}{refs.length > 0 && refs.length < 3 ? ". Three or more also show a normal range." : ""}</span><Button disabled={!refs.length} onClick={start}>Compare</Button></div>
      </section>
    </div>
  );
}

function Thumb({ r }: { r: Recording }) {
  const [ok, setOk] = useState(true);
  return <div className="gm-thumb">{ok ? <img src={posterUrl(r.id)} alt="" loading="lazy" onError={() => setOk(false)} /> : <Icon name="film" />}</div>;
}

function RepPick({ label, n, on, pick, type, skip }: { label: string; n: number; on: (k: number) => boolean; pick: (k: number) => void; type: "radio" | "checkbox"; skip?: number }) {
  return (
    <fieldset className="gm-reps"><legend className={type === "radio" ? "" : "visually-hidden"}>{label}</legend>
      {Array.from({ length: n }, (_, k) => k + 1).filter((k) => k !== skip).map((k) => (
        <label key={k}><input type={type} name={type === "radio" ? "gm-subject-rep" : undefined} checked={on(k)} onChange={() => pick(k)} /><span>{n === 1 ? "The rep" : <>Rep <b className="num">{k}</b></>}</span></label>
      ))}
    </fieldset>
  );
}
