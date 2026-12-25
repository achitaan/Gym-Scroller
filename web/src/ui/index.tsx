import {
  type ButtonHTMLAttributes, createContext, type ReactNode, useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState,
} from "react";
import type { Basis, Measure } from "@/contracts";
import { Icon, type IconName } from "./icons";
import { Link } from "./router";
import { useUnits } from "./units";

export { Icon, type IconName } from "./icons";
export { Link, navigate, usePath } from "./router";
export { useUnits } from "./units";

const cx = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(" ");

type Variant = "primary" | "secondary" | "quiet" | "danger";
interface ButtonLook { variant?: Variant; size?: "sm" | "md"; block?: boolean }
const look = ({ variant = "primary", size = "md", block }: ButtonLook, extra?: string) =>
  cx("btn", `btn-${variant}`, size === "sm" && "btn-sm", block && "btn-block", extra);

/** While busy or waiting the button ignores presses but keeps keyboard focus, which `disabled` would drop. */
export function Button({
  variant, size, block, busy, waiting, className, children, onClick, type = "button", ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & ButtonLook & { busy?: boolean; waiting?: boolean }) {
  const inert = busy || waiting;
  return (
    <button
      type={type} className={look({ variant, size, block }, className)} aria-disabled={inert || undefined} aria-busy={busy || undefined}
      onClick={(e) => (inert ? e.preventDefault() : onClick?.(e))} {...rest}
    >
      {busy && <Spinner />}
      {children}
    </button>
  );
}

export function ButtonLink({ href, variant, size, block, children }: ButtonLook & { href: string; children: ReactNode }) {
  return <Link href={href} className={look({ variant, size, block })}>{children}</Link>;
}

export function IconButton({ label, icon, children, className, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string; icon?: IconName }) {
  return (
    <button type="button" className={cx("icon-btn", className)} aria-label={label} title={label} {...rest}>
      {icon ? <Icon name={icon} /> : children}
    </button>
  );
}

/** Modal bottom sheet on phones, centred dialog on larger screens. Native <dialog> gives focus trap and Escape. */
export function Sheet({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: string; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  useLayoutEffect(() => {
    const d = ref.current;
    return () => d?.close(); // a sheet removed while open still has to hand focus back to what opened it
  }, []);
  return (
    <dialog ref={ref} className="sheet" aria-labelledby={titleId} onClose={onClose} onClick={(e) => e.target === ref.current && onClose()}>
      {open && (
        <>
          <div className="sheet-head">
            <h2 id={titleId}>{title}</h2>
            <IconButton label="Close" icon="close" onClick={onClose} />
          </div>
          <div className="sheet-body">{children}</div>
        </>
      )}
    </dialog>
  );
}

export function Segmented<T extends string>({ label, value, options, onChange, block, disabled }: {
  label: string; value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; block?: boolean; disabled?: boolean;
}) {
  const name = useId();
  return (
    <fieldset className={cx("seg", block && "seg-block")} disabled={disabled}>
      <legend className="visually-hidden">{label}</legend>
      {options.map((o) => (
        <label key={o.value}>
          <input type="radio" name={name} value={o.value} checked={o.value === value} onChange={() => onChange(o.value)} />
          <span>{o.label}</span>
        </label>
      ))}
    </fieldset>
  );
}

/** Decimal input that accepts "102,5", reports null when empty, and never fights the keyboard. */
export function NumberField({ label, value, onChange, unit, hint, error, min = 0, max, hideLabel, placeholder }: {
  label: string; value: number | null; onChange: (v: number | null) => void; unit?: string; hint?: string; error?: string;
  min?: number; max?: number; hideLabel?: boolean; placeholder?: string;
}) {
  const id = useId();
  const [text, setText] = useState(value == null ? "" : String(value));
  const parse = (s: string) => {
    const n = Number(s.replace(",", "."));
    return s.trim() === "" || !Number.isFinite(n) ? null : n;
  };
  useEffect(() => {
    setText((t) => (parse(t) === value ? t : value == null ? "" : String(value)));
  }, [value]);
  const n = parse(text);
  const problem = error ?? (text.trim() && (n == null || n < min || (max != null && n > max))
    ? `Enter a number ${max != null ? `from ${min} to ${max}` : `of ${min} or more`}.` : undefined);
  return (
    <div className="field">
      <label className={hideLabel ? "visually-hidden" : "field-label"} htmlFor={id}>{label}</label>
      <div className="field-box">
        <input
          id={id} inputMode="decimal" autoComplete="off" value={text} placeholder={placeholder}
          aria-invalid={!!problem} aria-describedby={problem || hint ? `${id}-d` : undefined}
          onChange={(e) => {
            setText(e.target.value);
            const v = parse(e.target.value);
            onChange(v != null && (v < min || (max != null && v > max)) ? null : v);
          }}
        />
        {unit && <span className="unit">{unit}</span>}
      </div>
      {(problem || hint) && <span id={`${id}-d`} className={problem ? "err" : "hint"}>{problem ?? hint}</span>}
    </div>
  );
}

export function Checkbox({ checked, onChange, disabled, describedBy, children }: { checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; describedBy?: string; children: ReactNode }) {
  return (
    <label className="check">
      <input type="checkbox" checked={checked} disabled={disabled} aria-describedby={describedBy} onChange={(e) => onChange(e.target.checked)} />
      <span>{children}</span>
    </label>
  );
}

export function Chip({ tone = "plain", children, title }: { tone?: "plain" | "strong" | "miss" | "caution"; children: ReactNode; title?: string }) {
  return <span className={cx("chip", tone !== "plain" && `chip-${tone}`)} title={title}>{children}</span>;
}

export function Notice({ tone = "info", title, children, actions }: { tone?: "info" | "warn" | "error"; title?: string; children?: ReactNode; actions?: ReactNode }) {
  return (
    <div className={cx("notice", `notice-${tone}`)} role={tone === "error" ? "alert" : undefined}>
      <Icon name={tone === "info" ? "info" : "warn"} />
      <div>
        {title && <strong>{title}</strong>}
        {children}
        {actions && <div className="actions">{actions}</div>}
      </div>
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return (
    <>
      <span className="spinner" aria-hidden="true" />
      {label && <span role="status">{label}</span>}
    </>
  );
}

export function Skeleton({ width = "100%", height = 18 }: { width?: number | string; height?: number | string }) {
  return <span className="skeleton" style={{ width, height }} aria-hidden="true" />;
}

const ToastContext = createContext<(message: string, tone?: "plain" | "error") => void>(() => {});
export const useToast = () => useContext(ToastContext);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<{ id: number; message: string; tone: string }[]>([]);
  const next = useRef(0);
  const push = useCallback((message: string, tone: "plain" | "error" = "plain") => {
    const id = next.current++;
    setItems((xs) => [...xs.slice(-2), { id, message, tone }]);
    setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== id)), tone === "error" ? 8000 : 4500);
  }, []);
  return (
    <ToastContext.Provider value={useMemo(() => push, [push])}>
      {children}
      <div className="toasts" aria-live="polite">
        {items.map((t) => <div key={t.id} className={`toast toast-${t.tone}`}>{t.message}</div>)}
      </div>
    </ToastContext.Provider>
  );
}

export function Header({ title, back, actions }: { title: ReactNode; back?: { href: string; label: string }; actions?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        {back && <Link href={back.href} className="back"><Icon name="back" width={16} height={16} />{back.label}</Link>}
        <h1>{title}</h1>
      </div>
      {actions && <div className="row">{actions}</div>}
    </header>
  );
}

export function Page({ title, back, actions, children }: { title?: ReactNode; back?: { href: string; label: string }; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="page">
      {title && <Header title={title} back={back} actions={actions} />}
      {children}
    </div>
  );
}

const BASIS_TEXT: Record<Basis, string> = {
  measured: "Measured from video",
  estimated: "Estimated",
  logged: "Logged in Hevy",
  unavailable: "Not measured",
};

function noteFor(m: Measure): string {
  const basis = BASIS_TEXT[m.basis ?? "unavailable"];
  if (!m.reason) return `${basis}.`;
  return m.reason.toLowerCase().startsWith(basis.toLowerCase()) ? m.reason : `${basis}. ${m.reason}`;
}

/** The only way a Measure reaches the screen: value, uncertainty, where it came from, or why it is missing. */
export function MeasureText({ measure, note = true, signed, className }: { measure: Measure; note?: boolean; signed?: boolean; className?: string }) {
  const { measure: format } = useUnits();
  const shown = format(measure);
  if (!shown) {
    return <span className={cx("measure-missing", className)}>Not measured. {measure.reason}</span>;
  }
  return (
    <span className={cx("measure", className)}>
      <span className="num">{signed && (measure.value ?? 0) > 0 ? "+" : ""}{shown.value}<small>{shown.unit}</small></span>
      {shown.sigma && <span className="sigma num" title="One standard deviation">±{shown.sigma}</span>}
      {note && <span className="measure-note">{noteFor(measure)}</span>}
    </span>
  );
}
