import { useStore } from "@/lib/store";

const userTz = () => useStore.getState().session?.user.timezone || "America/New_York";

export function fmtDate(iso?: string | null, style: "short" | "long" = "short"): string {
  if (!iso) return "—";
  const d = /^\d{4}-\d{2}-\d{2}$/.test(iso) ? new Date(iso + "T12:00:00") : new Date(iso);
  if (isNaN(d.getTime())) return iso;
  const fmt = useStore.getState().session?.user.prefs?.date_format;
  if (fmt === "ISO") return d.toISOString().slice(0, 10);
  return new Intl.DateTimeFormat(useStore.getState().session?.user.locale || "en-US", { year: "numeric", month: style === "long" ? "long" : "short", day: "numeric", timeZone: /^\d{4}-\d{2}-\d{2}$/.test(iso) ? "UTC" : userTz() }).format(
    /^\d{4}-\d{2}-\d{2}$/.test(iso) ? new Date(iso + "T00:00:00Z") : d);
}

export function fmtDateTime(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: userTz() }).format(d);
}

export function fmtTime(iso?: string | null): string {
  if (!iso) return "—";
  return new Intl.DateTimeFormat("en-US", { hour: "2-digit", minute: "2-digit", timeZone: userTz() }).format(new Date(iso));
}

export function timeAgo(iso?: string | null): string {
  if (!iso) return "";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export const todayIso = () => new Date().toISOString().slice(0, 10);
export const addDays = (iso: string, n: number) => { const d = new Date(iso + "T12:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
export const isoWeekday = (iso: string) => ((new Date(iso + "T12:00:00Z").getUTCDay() + 6) % 7);
