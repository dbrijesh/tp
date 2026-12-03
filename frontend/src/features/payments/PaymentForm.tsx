import { Star } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useCatalogues, useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { AmountField, CheckField, DateField, SelectField, TextArea, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, PageHeader, Skeleton } from "@/components/ui/Layout";
import { Modal } from "@/components/ui/Overlay";
import { AccountPicker, PayeePicker } from "@/components/ui/Pickers";
import { useCan } from "@/lib/store";
import { fmtMoney } from "@/lib/money";
import { fmtDate } from "@/lib/dates";

/** Which launcher node each fixed screen starts from. */
const FIXED: Record<string, { rail: string; type: string; sub?: string }> = {
  tax: { rail: "ach_credit", type: "tax", sub: "federal" },
  "child-support": { rail: "ach_credit", type: "child_support", sub: "ded" },
  transfer: { rail: "book", type: "internal_transfer", sub: "same_currency" },
};

interface Sel { rail: string; payment_type: string; payment_subtype?: string | null }

export function PaymentLauncher({ onPick }: { onPick: (n: Sel) => void }) {
  const [q, setQ] = useState("");
  const { data, isLoading } = useGet<any>("/payments/launcher", { q });
  const fav = useMut((key: string) => api.post("/payments/favourites", { key }), { invalidate: [["/payments/launcher"]], quiet: true });
  if (isLoading && !data) return <Skeleton />;
  return (
    <div className="space-y-4">
      <TextField label="Search payment types" placeholder='Try "tax", "child support", "CCD" or "wire"' value={q} onChange={(e) => setQ(e.target.value)} />
      {data?.recent?.length > 0 && !q && <div><p className="mb-1 text-xs font-semibold uppercase text-ink-muted">Recently used</p><div className="flex flex-wrap gap-2">{data.recent.map((r: any, i: number) => <button key={i} className="btn btn-sm" onClick={() => onPick(r)}>{r.payment_type.replace(/_/g, " ")}{r.payment_subtype ? ` · ${r.payment_subtype.replace(/_/g, " ")}` : ""}</button>)}</div></div>}
      {data?.rails.length === 0 && <EmptyState title="Nothing matches">Try a different word, or ask your administrator for access to more payment types.</EmptyState>}
      <div className="grid gap-3 lg:grid-cols-2">
        {data?.rails.map((r: any) => (
          <Card key={r.rail} title={r.label}>
            <ul className="space-y-3">{r.types.map((t: any) => (
              <li key={t.payment_type}><p className="text-sm font-semibold">{t.label}</p>
                <ul className="mt-1 flex flex-wrap gap-1.5">{t.subtypes.map((s: any) => { const key = `${r.rail}|${t.payment_type}|${s.payment_subtype}`; const on = data.favourites.includes(key); return (
                  <li key={key} className="inline-flex overflow-hidden rounded-lg border border-line">
                    <button className="px-2 py-1 text-sm hover:bg-brand-50" onClick={() => onPick({ rail: r.rail, payment_type: t.payment_type, payment_subtype: s.payment_subtype })}>{s.label}{s.sec_code && <span className="ml-1 text-xs text-ink-muted">{s.sec_code}</span>}</button>
                    <button className="border-l border-line px-1.5 hover:bg-brand-50" aria-label={on ? `Remove ${s.label} from favourites` : `Add ${s.label} to favourites`} aria-pressed={on} onClick={() => fav.mutate(key)}><Star size={13} className={on ? "fill-amber-400 text-amber-500" : "text-ink-muted"} /></button>
                  </li>); })}</ul></li>))}</ul>
          </Card>))}
      </div>
    </div>
  );
}

export function PaymentNew({ fixedKey }: { fixedKey?: string }) {
  useScreen(fixedKey === "tax" ? "tax-payment" : fixedKey === "child-support" ? "child-support" : "payment-new", "New payment");
  const [sp, setSp] = useSearchParams();
  const fixed = fixedKey ? FIXED[fixedKey] : undefined;
  const rail = sp.get("rail") ?? fixed?.rail;
  const type = sp.get("type") ?? fixed?.type;
  const sub = sp.get("sub") ?? fixed?.sub;
  const edit = sp.get("edit");
  const draft = useGet<any>(edit ? `/payments/${edit}` : null);
  const sel: Sel | null = edit && draft.data ? { rail: draft.data.rail, payment_type: draft.data.payment_type, payment_subtype: draft.data.payment_subtype } : rail && type ? { rail, payment_type: type, payment_subtype: sub } : null;
  return (
    <div>
      <PageHeader screenId={fixedKey === "tax" ? "tax-payment" : fixedKey === "child-support" ? "child-support" : "payment-new"} title={edit ? "Edit payment" : fixedKey === "tax" ? "Tax payment" : fixedKey === "child-support" ? "Child support payment" : "New payment"} subtitle={sel ? undefined : "Choose what kind of payment you want to make."}
        actions={sel && !fixed && !edit ? <button className="btn" onClick={() => setSp({})}>Change type</button> : undefined} />
      {edit && draft.isLoading ? <Skeleton /> : sel ? <PaymentForm sel={sel} draft={draft.data} from={sp.get("from") ?? undefined} templateId={sp.get("template") ?? undefined} /> : <PaymentLauncher onPick={(n) => setSp({ rail: n.rail, type: n.payment_type, ...(n.payment_subtype ? { sub: n.payment_subtype } : {}) })} />}
    </div>
  );
}

const BLANK_OT = { name: "", type: "business", country: "US", bank_country: "US", routing_number: "", account_number: "", bic: "", iban: "", bank_name: "" };

export function PaymentForm({ sel, draft, from, templateId, embedded, onDone }: { sel: Sel; draft?: any; from?: string; templateId?: string; embedded?: boolean; onDone?: (p: any) => void }) {
  const nav = useNavigate();
  const cat = useCatalogues().data;
  const node = useMemo(() => cat?.payments.tree.find((n: any) => n.rail === sel.rail && n.payment_type === sel.payment_type && (sel.payment_subtype == null || n.payment_subtype === sel.payment_subtype)), [cat, sel]);
  const canOneTime = useCan("payees.onetime");
  const canFx = useCan("fx.quote");
  const tpl = useGet<any>(templateId ? "/payment-templates" : null, { q: undefined });
  const [debit, setDebit] = useState<any>(null);
  const [debitId, setDebitId] = useState(from ?? draft?.debit_account_id ?? "");
  const [creditId, setCreditId] = useState(draft?.credit_account_id ?? "");
  const [payeeId, setPayeeId] = useState(draft?.payee_id ?? "");
  const [payee, setPayee] = useState<any>(null);
  const [payeeAcct, setPayeeAcct] = useState(draft?.payee_account_id ?? "");
  const [oneTime, setOneTime] = useState(false);
  const [ot, setOt] = useState<any>(BLANK_OT);
  const [amount, setAmount] = useState(draft?.amount ?? "");
  const [ccy, setCcy] = useState(draft?.currency ?? "");
  const [date, setDate] = useState(draft?.value_date ?? "");
  const [purpose, setPurpose] = useState(draft?.purpose_code ?? "");
  const [charges, setCharges] = useState(draft?.charges ?? "SHA");
  const [remit, setRemit] = useState(draft?.remittance_text ?? "");
  const [custRef, setCustRef] = useState(draft?.customer_reference ?? "");
  const [sameDay, setSameDay] = useState(!!draft?.same_day_ach);
  const [entryDesc, setEntryDesc] = useState(draft?.ach_entry_desc ?? "");
  const [ad, setAd] = useState<any>(() => (draft?.addenda?.[0]?.fields ?? {}));
  const [quote, setQuote] = useState<any>(null);
  const [useInter, setUseInter] = useState<boolean>(!!draft?.intermediary);
  const [inter, setInter] = useState<any>(() => ({ bic: draft?.intermediary?.bic ?? "", aba: draft?.intermediary?.aba ?? "", name: draft?.intermediary?.name ?? "", account: draft?.intermediary?.account ?? "" }));
  const [warns, setWarns] = useState<string[]>([]);
  const [errs, setErrs] = useState<Record<string, string>>({});
  const [topErr, setTopErr] = useState<ApiError | null>(null);
  const [dupOpen, setDupOpen] = useState<string | null>(null);
  const [dupReason, setDupReason] = useState("");
  const [cutoff, setCutoff] = useState<string | null>(null);
  const isBook = sel.rail === "book";
  const isBookPayee = isBook && sel.payment_type === "book_transfer";
  const needsPayee = !isBook || isBookPayee;
  const isIntl = sel.rail === "wire_intl";
  const isWire = sel.rail === "wire_intl" || sel.rail === "wire_domestic";
  const isAch = sel.rail === "ach_credit" || sel.rail === "ach_debit";
  const payCcy = ccy || (isIntl ? "EUR" : debit?.currency ?? "USD");
  const fxNeeded = debit && payCcy !== debit.currency;

  useEffect(() => { if (draft && debitId && !debit) setDebit({ currency: draft.debit_currency ?? draft.currency }); }, [draft, debitId, debit]);
  const earliest = useGet<any>(node ? "/payments/earliest-date" : null, { rail: sel.rail, same_day: sameDay, currency: payCcy });
  const fee = useGet<any>(node ? "/payments/fee" : null, { rail: sel.rail, payment_subtype: sel.payment_subtype ?? undefined, same_day: sameDay, fx: !!fxNeeded });
  const limits = useGet<any>(node && debitId ? "/payments/limits" : null, { rail: sel.rail, sec_code: node?.sec, account_id: debitId });
  useEffect(() => { if (!date && earliest.data?.date) setDate(earliest.data.date); }, [earliest.data, date]);
  void tpl;

  const build = () => {
    const body: any = { rail: sel.rail, payment_type: sel.payment_type, payment_subtype: sel.payment_subtype ?? undefined, debit_account_id: debitId || undefined, amount, currency: payCcy, value_date: date || undefined,
      remittance_text: remit || undefined, customer_reference: custRef || undefined, entry_mode: templateId ? "template" : "single", template_id: templateId };
    if (isBook && !isBookPayee) body.credit_account_id = creditId || undefined;
    if (needsPayee) { if (oneTime) body.one_time_payee = { ...ot, name: ot.name.trim() }; else { body.payee_id = payeeId || undefined; body.payee_account_id = payeeAcct || undefined; } }
    if (isAch) { body.same_day_ach = sameDay; body.ach_entry_desc = entryDesc || undefined; }
    if (isIntl) { body.charges = charges; body.purpose_code = purpose || undefined; }
    if (quote) body.fx_quote_id = quote.id;
    if (isWire) body.intermediary = useInter ? inter : {};
    if (node?.addenda === "TXP" || node?.addenda === "DED" || node?.addenda === "EDI820") body.addenda = ad;
    return body;
  };
  const fail = (e: ApiError) => { setErrs(e.fields); setTopErr(e); };
  const save = useMut(async (submit: boolean) => {
    setErrs({}); setTopErr(null);
    const body = build();
    const p = draft?.id ? await api.patch(`/payments/${draft.id}`, body) : await api.post("/payments", body);
    setWarns(p.warnings ?? []);
    return { p, submit };
  }, { quiet: true, invalidate: [["/payments/tab-counts"]] });
  const submitM = useMut((v: { id: string; accept_next_day?: boolean; reason?: string }) => api.post(`/payments/${v.id}/submit`, { accept_next_day: !!v.accept_next_day, duplicate_override_reason: v.reason }), { quiet: true });

  const go = async (submit: boolean) => {
    try {
      const { p } = await save.mutateAsync(submit);
      if (!submit) { onDone ? onDone(p) : nav(`/payments/${p.id}`); return; }
      await doSubmit(p.id);
    } catch (e) { fail(e as ApiError); }
  };
  const doSubmit = async (id: string, opts: { accept_next_day?: boolean; reason?: string } = {}) => {
    try {
      const p = await submitM.mutateAsync({ id, ...opts });
      onDone ? onDone(p) : nav(`/payments/${p.id}`);
    } catch (e) {
      const err = e as ApiError;
      if (err.code === "DUPLICATE_PAYMENT") { setDupOpen(id); return; }
      if (err.code === "CUTOFF_PASSED") { setCutoff(id); setTopErr(err); return; }
      setTopErr(err);
      // the draft exists even though submission failed: keep the user on the form with the message, and a link to the draft
      setWarns((w) => [...w, `Your draft was saved. Fix the problem and submit again, or open the draft from the payment centre.`]);
    }
  };
  const getQuote = useMut(() => api.post("/fx/quotes", { buy_currency: payCcy, sell_currency: debit.currency, amount, side: "buy" }), { onOk: setQuote, invalidate: [], quiet: false });
  const [secs, setSecs] = useState(0);
  useEffect(() => { if (!quote) return; const t = setInterval(() => setSecs(Math.max(0, Math.floor((new Date(quote.expires_at).getTime() - Date.now()) / 1000))), 500); return () => clearInterval(t); }, [quote]);
  useEffect(() => { setQuote(null); }, [amount, payCcy, debitId]);

  if (!cat) return <Skeleton />;
  if (!node) return <Alert tone="warn" title="That payment type is not available">Choose a different type.</Alert>;
  const E = (k: string) => errs[k];
  const accts = payee?.accounts ?? [];
  const label = `${node.type_label} · ${node.subtype_label}`;

  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <div className="space-y-4 lg:col-span-2">
        {topErr && <Alert tone="bad" title={topErr.code === "CUTOFF_PASSED" ? "The cut-off for today has passed" : "Please fix this first"} action={cutoff ? <button className="btn btn-sm" onClick={() => { doSubmit(cutoff, { accept_next_day: true }); setCutoff(null); }}>Send on {fmtDate(topErr.details?.earliest)}</button> : undefined}>{topErr.message}</Alert>}
        {warns.map((w) => <Alert key={w} tone="warn">{w}</Alert>)}
        <Card title={label} actions={<span className="flex gap-1">{node.sec && <Badge tone="info">{node.sec}</Badge>}{node.fx && <Badge tone="info">FX</Badge>}</span>}>
          <div className="grid gap-4 sm:grid-cols-2">
            <AccountPicker label={isBook ? "From account" : "Debit account"} value={debitId} onChange={(id, a) => { setDebitId(id); setDebit(a); }} perm={isBook ? "transfers.internal.initiate" : `${node.permission}.initiate`} required error={E("debit_account_id")} />
            {isBook && !isBookPayee && <AccountPicker label="To account" value={creditId} onChange={setCreditId} perm="accounts.view" exclude={debitId} currency={node.fx ? undefined : debit?.currency} required error={E("credit_account_id")} />}
            {needsPayee && !oneTime && (
              <>
                <PayeePicker label={sel.rail === "ach_debit" ? "Customer (payer)" : "Payee"} value={payeeId} onChange={(id, p) => { setPayeeId(id); setPayee(p); setPayeeAcct(p?.accounts?.length === 1 ? p.accounts[0].id : ""); }} rail={sel.rail} required error={E("payee_id")} />
                {payee && accts.length > 1 && <SelectField label="Payee account" value={payeeAcct} placeholder="Choose" onChange={(e) => setPayeeAcct(e.target.value)} options={accts.map((a: any) => ({ value: a.id, label: `${a.bank_name ?? "Bank"} ${a.number_masked}` }))} />}
                {payee?.in_cool_off && <div className="sm:col-span-2"><Alert tone="warn" title="This payee was changed recently">Bank details changed and are in a cool-off period. Large payments may be held until {fmtDate(payee.cool_off_until)}.</Alert></div>}
              </>
            )}
            <AmountField label="Amount" value={amount} onChange={setAmount} currency={payCcy} required error={E("amount")} help={limits.data?.items?.[0] ? `Your remaining limit: ${fmtMoney(limits.data.items[0].remaining ?? limits.data.items[0].remaining_daily, "USD", { hideCcy: true })} USD` : undefined} />
            {(isIntl || node.fx) && <SelectField label="Payment currency" value={payCcy} onChange={(e) => setCcy(e.target.value)} options={cat.misc.currencies} />}
            <DateField label="Value date" value={date} onChange={setDate} min={undefined} error={E("value_date")} help={earliest.data?.reason ?? (earliest.data?.cutoff?.open && earliest.data?.cutoff.minutes_left != null ? `Cut-off in ${earliest.data.cutoff.minutes_left} minutes` : undefined)} />
          </div>
          {needsPayee && canOneTime && !isBookPayee && (
            <div className="mt-3"><CheckField label="Pay someone who is not saved as a payee (one-time payee)" checked={oneTime} onChange={setOneTime} help="One-time payees carry extra fraud risk. Save payees you pay again." /></div>
          )}
          {oneTime && (
            <fieldset className="mt-3 grid gap-3 rounded-lg border border-line p-3 sm:grid-cols-2"><legend className="px-1 text-xs font-semibold text-ink-muted">Beneficiary</legend>
              <TextField label="Name" value={ot.name} onChange={(e) => setOt({ ...ot, name: e.target.value })} required />
              <SelectField label="Type" value={ot.type} onChange={(e) => setOt({ ...ot, type: e.target.value })} options={[{ value: "business", label: "Business" }, { value: "consumer", label: "Consumer" }]} />
              <SelectField label="Bank country" value={ot.bank_country} onChange={(e) => setOt({ ...ot, bank_country: e.target.value, country: e.target.value })} options={["US", "GB", "DE", "FR", "IN", "CA", "MX", "AE", "BR", "CN", "JP", "SG", "AU", "NL", "IE"]} />
              <TextField label="Bank name" value={ot.bank_name} onChange={(e) => setOt({ ...ot, bank_name: e.target.value })} />
              {(sel.rail !== "wire_intl") && <TextField label="ABA routing number" inputMode="numeric" maxLength={9} value={ot.routing_number} onChange={(e) => setOt({ ...ot, routing_number: e.target.value.replace(/\D/g, "") })} />}
              {isIntl && <><TextField label="SWIFT / BIC" value={ot.bic} onChange={(e) => setOt({ ...ot, bic: e.target.value.toUpperCase() })} /><TextField label="IBAN" value={ot.iban} onChange={(e) => setOt({ ...ot, iban: e.target.value })} /></>}
              <TextField label="Account number" value={ot.account_number} onChange={(e) => setOt({ ...ot, account_number: e.target.value.replace(/\s/g, "") })} />
              {E("one_time_payee") && <p role="alert" className="error-text sm:col-span-2">{E("one_time_payee")}</p>}
            </fieldset>
          )}
          {fxNeeded && (
            <div className="mt-3 rounded-lg bg-surface-alt p-3 text-sm">
              <p>The debit account is in <strong>{debit.currency}</strong> and the payment is in <strong>{payCcy}</strong>. {canFx ? "Get a firm quote, or one is booked at the current rate when you submit." : "A rate is booked when you submit."}</p>
              {canFx && <button className="btn btn-sm mt-2" disabled={!amount || getQuote.isPending} onClick={() => getQuote.mutate(undefined)}>Get FX quote</button>}
              {quote && <p className="mt-2">Rate <strong>{Number(quote.rate).toFixed(4)}</strong> · you pay <strong>{fmtMoney(quote.sell_amount, quote.sell_currency)}</strong> · {secs > 0 ? `valid for ${secs}s` : <span className="text-bad">expired, get a new quote</span>}</p>}
            </div>
          )}
          {isAch && <div className="mt-3 grid gap-3 sm:grid-cols-2"><TextField label="Entry description (10 characters)" maxLength={10} value={entryDesc} onChange={(e) => setEntryDesc(e.target.value)} placeholder="PAYROLL" /><div className="pt-6"><CheckField label="Same-day ACH" checked={sameDay} onChange={(v) => { setSameDay(v); setDate(""); }} help="Settles today if sent before the same-day cut-off. A fee applies." /></div></div>}
          {isIntl && (
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <SelectField label="Who pays charges" value={charges} onChange={(e) => setCharges(e.target.value)} options={[{ value: "SHA", label: "Shared (SHA)" }, { value: "OUR", label: "I pay all (OUR)" }, { value: "BEN", label: "Beneficiary pays (BEN)" }]} />
              <TextField label="Purpose code" value={purpose} onChange={(e) => setPurpose(e.target.value.toUpperCase())} error={E("purpose_code")} help="Required for some countries, for example India and the UAE." />
            </div>
          )}
          {isWire && (
            <div className="mt-3">
              <CheckField label="Send through an intermediary bank" checked={useInter} onChange={setUseInter} help="Only if the beneficiary's bank asked for one." />
              {useInter && (
                <fieldset className="mt-2 grid gap-3 rounded-lg border border-line p-3 sm:grid-cols-2"><legend className="px-1 text-xs font-semibold text-ink-muted">Intermediary bank</legend>
                  <TextField label="SWIFT / BIC" value={inter.bic} onChange={(e) => setInter({ ...inter, bic: e.target.value.toUpperCase() })} error={E("intermediary")} />
                  <TextField label="or ABA routing number" inputMode="numeric" maxLength={9} value={inter.aba} onChange={(e) => setInter({ ...inter, aba: e.target.value.replace(/\D/g, "") })} />
                  <TextField label="Bank name" value={inter.name} maxLength={35} onChange={(e) => setInter({ ...inter, name: e.target.value })} />
                  <TextField label="Your beneficiary's account at this bank" value={inter.account} maxLength={34} onChange={(e) => setInter({ ...inter, account: e.target.value })} />
                </fieldset>
              )}
            </div>
          )}
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <TextField label="Customer reference" value={custRef} maxLength={35} onChange={(e) => setCustRef(e.target.value)} />
            <TextArea label="Remittance information" value={remit} maxLength={140} onChange={(e) => setRemit(e.target.value)} />
          </div>
        </Card>
        {node.addenda === "TXP" && (
          <Card title="Tax details"><div className="grid gap-3 sm:grid-cols-2">
            <TextField label="Taxpayer ID (EIN)" value={ad.taxpayer_id ?? ""} onChange={(e) => setAd({ ...ad, taxpayer_id: e.target.value })} error={E("addenda.taxpayer_id")} required />
            <SelectField label="Tax type" value={ad.tax_type_code ?? ""} placeholder="Choose" onChange={(e) => setAd({ ...ad, tax_type_code: e.target.value })} error={E("addenda.tax_type_code")} options={[["94105", "Federal 941 (employment)"], ["09405", "Federal 940 (unemployment)"], ["11205", "Corporate income tax 1120"], ["01100", "State withholding"]].map(([value, label]) => ({ value, label }))} />
            <DateField label="Tax period end" value={ad.period_end ?? ""} onChange={(v) => setAd({ ...ad, period_end: v })} error={E("addenda.period_end")} required />
          </div></Card>
        )}
        {node.addenda === "DED" && (
          <Card title="Child support case"><div className="grid gap-3 sm:grid-cols-2">
            <TextField label="Case ID" value={ad.case_id ?? ""} onChange={(e) => setAd({ ...ad, case_id: e.target.value })} error={E("addenda.case_id")} required />
            <TextField label="Employee name" value={ad.employee_name ?? ""} onChange={(e) => setAd({ ...ad, employee_name: e.target.value })} error={E("addenda.employee_name")} required />
            <DateField label="Pay date" value={ad.pay_date ?? ""} onChange={(v) => setAd({ ...ad, pay_date: v })} error={E("addenda.pay_date")} required />
            <TextField label="FIPS code" value={ad.fips_code ?? ""} onChange={(e) => setAd({ ...ad, fips_code: e.target.value })} error={E("addenda.fips_code")} required />
            <TextField label="Employee SSN (last 4 shown later)" value={ad.ssn ?? ""} maxLength={9} inputMode="numeric" onChange={(e) => setAd({ ...ad, ssn: e.target.value.replace(/\D/g, "") })} />
          </div></Card>
        )}
        {node.addenda === "EDI820" && (
          <Card title="Invoice lines (CTX)">
            {(ad.invoices ?? []).map((l: any, i: number) => (
              <div key={i} className="mb-2 grid grid-cols-[1fr_1fr_auto] gap-2"><TextField label="Invoice number" value={l.invoice ?? ""} onChange={(e) => { const x = [...ad.invoices]; x[i] = { ...l, invoice: e.target.value }; setAd({ ...ad, invoices: x }); }} /><TextField label="Amount" value={l.amount ?? ""} onChange={(e) => { const x = [...ad.invoices]; x[i] = { ...l, amount: e.target.value }; setAd({ ...ad, invoices: x }); }} /><button className="btn btn-sm mt-6" onClick={() => setAd({ ...ad, invoices: ad.invoices.filter((_: any, j: number) => j !== i) })}>Remove</button></div>))}
            <button className="btn btn-sm" onClick={() => setAd({ ...ad, invoices: [...(ad.invoices ?? []), { invoice: "", amount: "" }] })}>Add invoice</button>
            {E("addenda") && <p role="alert" className="error-text">{E("addenda")}</p>}
          </Card>
        )}
      </div>
      <aside className="space-y-3">
        <Card title="Summary">
          <dl className="space-y-2 text-sm">
            <div className="flex justify-between"><dt className="text-ink-muted">Amount</dt><dd className="font-semibold tabular-nums">{amount ? fmtMoney(amount, payCcy) : "—"}</dd></div>
            {fxNeeded && quote && <div className="flex justify-between"><dt className="text-ink-muted">Debit</dt><dd className="tabular-nums">{fmtMoney(quote.sell_amount, quote.sell_currency)}</dd></div>}
            <div className="flex justify-between"><dt className="text-ink-muted">Fee</dt><dd className="tabular-nums">{fee.data ? fmtMoney(fee.data.amount, fee.data.currency) : "—"}</dd></div>
            {isWire && useInter && (inter.bic || inter.aba) && <div className="flex justify-between"><dt className="text-ink-muted">Via</dt><dd>{inter.name || inter.bic || inter.aba}</dd></div>
            }
            <div className="flex justify-between"><dt className="text-ink-muted">Value date</dt><dd>{date ? fmtDate(date) : "—"}</dd></div>
          </dl>
        </Card>
        <div className="flex flex-col gap-2">
          <button className="btn btn-primary" disabled={save.isPending || submitM.isPending || !debitId || !amount} onClick={() => go(true)} data-tour-id="payment-submit">Submit for approval</button>
          <button className="btn" disabled={save.isPending || !debitId || !amount} onClick={() => go(false)}>Save as draft</button>
          {!embedded && <Link className="btn btn-ghost no-underline" to="/payments">Cancel</Link>}
        </div>
      </aside>
      <Modal open={!!dupOpen} onClose={() => setDupOpen(null)} title="This looks like a duplicate" size="sm" footer={<><button className="btn" onClick={() => setDupOpen(null)}>Cancel</button><button className="btn btn-primary" disabled={dupReason.trim().length < 3} onClick={() => { const id = dupOpen!; setDupOpen(null); doSubmit(id, { reason: dupReason }); }}>Submit anyway</button></>}>
        <p className="mb-2 text-sm">A payment to the same payee for the same amount already exists around this date. If this is intended, say why.</p>
        <TextField label="Reason" value={dupReason} onChange={(e) => setDupReason(e.target.value)} />
      </Modal>
    </div>
  );
}
