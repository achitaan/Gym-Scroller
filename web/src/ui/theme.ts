export type ThemeChoice = "system" | "light" | "dark";
const KEY = "sa:theme";

export function themeChoice(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

/** public/theme.js owns applying it, because it has to run before the first paint. */
export function chooseTheme(v: ThemeChoice) {
  try {
    if (v === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, v);
  } catch { /* storage blocked: the choice lasts until reload */ }
  window.dispatchEvent(new Event("sa:theme-choice"));
}
