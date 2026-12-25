/** Contract dates are either "YYYY-MM-DD" (a calendar day, no zone) or ISO datetimes. */
export function parseDay(s: string): Date {
  const [y, m, d] = s.slice(0, 10).split("-").map(Number);
  return new Date(y ?? 1970, (m ?? 1) - 1, d ?? 1);
}
const toDate = (s: string) => (s.length === 10 ? parseDay(s) : new Date(s));

export const shortDate = (s: string) => toDate(s).toLocaleDateString("en", { day: "numeric", month: "short" });
export const longDate = (s: string) => toDate(s).toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" });

export function ago(iso: string, now = Date.now()): string {
  const min = Math.round((now - new Date(iso).getTime()) / 60000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  const h = Math.round(min / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.round(h / 24);
  return d === 1 ? "yesterday" : d < 30 ? `${d} days ago` : longDate(iso);
}
