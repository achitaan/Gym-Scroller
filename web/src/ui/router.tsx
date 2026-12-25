import { type AnchorHTMLAttributes, useSyncExternalStore } from "react";

const EVENT = "sa:navigate";

const SETTLE_MS = 8000;
let stopFollowing = () => {};

/**
 * After a path change, moves focus to the new page's heading so the keyboard and the screen reader start there.
 * A screen may load first and swap its heading, so this follows the heading until the page settles or the reader moves on.
 */
function focusHeading() {
  stopFollowing();
  const from = document.activeElement;
  let heading: HTMLElement | null = null;
  const follow = () => {
    const now = document.activeElement;
    if (now && ![from, heading, document.body, document.getElementById("main")].includes(now as HTMLElement)) return stopFollowing();
    const h1 = document.querySelector<HTMLElement>("#main h1");
    if (!h1 || h1 === now) return;
    heading = h1;
    h1.tabIndex = -1;
    h1.focus({ preventScroll: true });
  };
  const observer = new MutationObserver(follow);
  const frame = requestAnimationFrame(() => {
    follow();
    observer.observe(document.body, { childList: true, subtree: true });
  });
  const timer = setTimeout(() => stopFollowing(), SETTLE_MS);
  stopFollowing = () => {
    cancelAnimationFrame(frame);
    clearTimeout(timer);
    observer.disconnect();
  };
}

export function navigate(to: string, opts: { replace?: boolean } = {}) {
  const from = location.pathname;
  if (opts.replace) history.replaceState(null, "", to);
  else history.pushState(null, "", to);
  window.dispatchEvent(new Event(EVENT));
  window.scrollTo(0, 0);
  if (location.pathname !== from) focusHeading();
}

const subscribe = (cb: () => void) => {
  window.addEventListener("popstate", cb);
  window.addEventListener(EVENT, cb);
  return () => {
    window.removeEventListener("popstate", cb);
    window.removeEventListener(EVENT, cb);
  };
};

export const usePath = () => useSyncExternalStore(subscribe, () => location.pathname);

export function Link({ href, onClick, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) {
  return (
    <a
      href={href}
      onClick={(e) => {
        onClick?.(e);
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        navigate(href);
      }}
      {...rest}
    />
  );
}
