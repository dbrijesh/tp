/** Money helpers. Amounts travel as decimal strings; arithmetic uses BigInt minor units (4 decimals) so nothing is lost to floats. */
const SCALE = 10000n;
const ZERO_DEC = new Set(["JPY", "KRW", "VND"]);

export function toUnits(v: string | number | null | undefined): bigint {
  if (v === null || v === undefined || v === "") return 0n;
  const s = String(v).trim();
  const neg = s.startsWith("-");
  const [i, f = ""] = s.replace(/^[-+]/, "").replace(/,/g, "").split(".");
  const frac = (f + "0000").slice(0, 4);
  const n = BigInt(i || "0") * SCALE + BigInt(frac || "0");
  return neg ? -n : n;
}

export function fromUnits(n: bigint): string {
  const neg = n < 0n;
  const a = neg ? -n : n;
  const i = a / SCALE, f = (a % SCALE).toString().padStart(4, "0");
  return `${neg ? "-" : ""}${i}.${f}`;
}

export const sumMoney = (vals: (string | number | null | undefined)[]): string => fromUnits(vals.reduce<bigint>((a, v) => a + toUnits(v), 0n));

export interface MoneyPrefs { debitsNegative?: boolean; locale?: string }

export function fmtMoney(v: string | number | null | undefined, ccy = "USD", opts: { signed?: boolean; compact?: boolean; hideCcy?: boolean } = {}): string {
  if (v === null || v === undefined || v === "") return "—";
  const dec = ZERO_DEC.has(ccy) ? 0 : 2;
  const u = toUnits(v);
  const neg = u < 0n;
  const abs = neg ? -u : u;
  const half = ZERO_DEC.has(ccy) ? SCALE / 2n : SCALE / 200n;
  const step = ZERO_DEC.has(ccy) ? SCALE : SCALE / 100n;
  const rounded = ((abs + half) / step) * step;
  const whole = (rounded / SCALE).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const cents = dec ? "." + (rounded % SCALE).toString().padStart(4, "0").slice(0, 2) : "";
  const body = `${whole}${cents}`;
  const sign = neg ? "-" : opts.signed && rounded > 0n ? "+" : "";
  return opts.hideCcy ? `${sign}${body}` : `${sign}${body} ${ccy}`;
}

export function fmtCompact(v: string | number, ccy = "USD"): string {
  const n = Number(toUnits(v)) / 10000;
  const a = Math.abs(n);
  const s = a >= 1e9 ? `${(n / 1e9).toFixed(2)}B` : a >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : a >= 1e3 ? `${(n / 1e3).toFixed(1)}K` : n.toFixed(2);
  return `${s} ${ccy}`;
}

/** Parses a user-typed amount: accepts 1,250.50 and 1250,5 style, k/m suffixes are not accepted in forms. Returns null when invalid. */
export function parseAmount(s: string): string | null {
  const t = s.trim().replace(/[\s$€£]/g, "");
  if (!t) return null;
  const normalised = /^\d{1,3}(\.\d{3})+,\d+$/.test(t) ? t.replace(/\./g, "").replace(",", ".") : /^\d+,\d{1,2}$/.test(t) ? t.replace(",", ".") : t.replace(/,/g, "");
  return /^-?\d+(\.\d+)?$/.test(normalised) ? normalised : null;
}

export const isNegative = (v: string | number | null | undefined) => toUnits(v) < 0n;
