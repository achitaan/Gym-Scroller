import type { AiOverview } from "@/contracts";
import { Button, useToast } from "@/ui";
import { APP_NAME, askApps, askUrl, needsCopy } from "./prompts";

/** The older way still works where the newer one is missing: on http pages and inside some apps. */
async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch { /* tried below */ }
  const back = document.activeElement as HTMLElement | null;
  const box = document.createElement("textarea");
  box.value = text;
  box.style.cssText = "position:fixed;opacity:0";
  document.body.append(box);
  box.select();
  const copied = document.execCommand("copy");
  box.remove();
  back?.focus({ preventScroll: true });
  return copied;
}

export function useCopy() {
  const toast = useToast();
  return (text: string, done: string) => void copyText(text).then((ok) => (ok ? toast(done) : toast("This browser did not allow copying. Select the text and copy it by hand.", "error")));
}

/** "Ask Claude about this set". `title` tells links with the same words apart for a screen reader. */
export function AskButtons({ ai, prompt, training, about = "", title }: { ai: AiOverview; prompt: string; training?: boolean; about?: string; title?: string }) {
  const copy = useCopy();
  const hidden = title && <span className="visually-hidden">: {title}</span>;
  return (
    <div className="row ask">
      {askApps(ai, training).map((app) => (
        <a
          key={app} className="btn btn-secondary btn-sm" href={askUrl(app, prompt)} target="_blank" rel="noopener noreferrer"
          onClick={() => copy(prompt, "Copied. Paste it if the box is empty.")}
        >
          <span>Ask {APP_NAME[app]}{about && ` ${about}`}{hidden}<span className="visually-hidden"> (opens a new tab)</span></span>
        </a>
      ))}
      {needsCopy(ai) && <Button size="sm" variant="secondary" onClick={() => copy(prompt, "Question copied.")}><span>Copy the question{hidden}</span></Button>}
    </div>
  );
}
