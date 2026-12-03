import clsx from "clsx";
import { fmtMoney, isNegative } from "@/lib/money";
import { useStore } from "@/lib/store";

/** Amount with currency. Debits get a minus sign unless the user turned that off, and are never shown by colour alone (a hidden "debit" label covers the off case). */
export function Money({ value, ccy = "USD", dc, signed, className, hideCcy }: { value?: string | number | null; ccy?: string; dc?: "D" | "C"; signed?: boolean; className?: string; hideCcy?: boolean }) {
  const prefs = useStore((s) => s.session?.user.prefs) ?? {};
  if (value === null || value === undefined || value === "") return <span className="text-ink-muted">—</span>;
  const neg = isNegative(value) || dc === "D";
  const asMinus = dc === "D" && !isNegative(value) && prefs.debits_negative !== false;
  const text = asMinus ? `-${fmtMoney(value, ccy, { hideCcy })}` : fmtMoney(value, ccy, { signed, hideCcy });
  return <span className={clsx("tabular-nums", neg && prefs.debits_red !== false && "text-bad", className)}>{text}{dc === "D" && !asMinus && !isNegative(value) && <span className="sr-only"> debit</span>}</span>;
}
