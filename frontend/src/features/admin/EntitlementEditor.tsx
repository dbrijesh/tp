import { useMemo, useState } from "react";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { DataTable } from "@/components/ui/DataTable";
import { CheckField, SelectField, TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, PageHeader, Skeleton, Tabs } from "@/components/ui/Layout";
import { toast, useCan } from "@/lib/store";

type Item = { op: "add_grant"; grant: Record<string, any> } | { op: "revoke_grant"; grant_id: string; label: string };
const itemLabel = (i: Item) => (i.op === "add_grant" ? `${i.grant.effect === "deny" ? "Deny" : "Allow"} ${i.grant.permission_code}` : `Remove ${i.label}`);

/** ENT-23..25: edit what a person, a role or a resource can do. Edits wait in a basket, show their effect, and go for approval together. */
export function EntitlementEditor() {
  useScreen("admin-entitlements", "Entitlement editor");
  const canEdit = useCan("admin.entitlements.edit");
  const [tab, setTab] = useState("user");
  const users = useGet<any>("/admin/users", { limit: 300 });
  const [uid, setUid] = useState("");
  const user = (users.data?.items ?? []).find((u: any) => u.id === uid);
  const perms = useGet<any>("/entitlements/permissions");
  const detail = useGet<any>(uid ? `/admin/users/${uid}` : null);
  const grants = useGet<any>(uid ? "/grants" : null, { subject_id: uid });
  const roles = useGet<any>(tab === "role" ? "/admin/roles" : null);
  const [basket, setBasket] = useState<Item[]>([]);
  const [sim, setSim] = useState<any>(null);
  const [find, setFind] = useState("");
  const [onlyGranted, setOnlyGranted] = useState(false);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [reason, setReason] = useState("");

  const direct = useMemo(() => Object.fromEntries((grants.data?.items ?? []).map((g: any) => [g.permission_code, g])), [grants.data]);
  const modules = useMemo(() => {
    const by: Record<string, any[]> = {};
    for (const p of perms.data?.items ?? []) {
      if (find && !`${p.code} ${p.description}`.toLowerCase().includes(find.toLowerCase())) continue;
      if (onlyGranted && !direct[p.code]) continue;
      (by[p.module] ??= []).push(p);
    }
    return Object.entries(by).sort(([a], [b]) => a.localeCompare(b));
  }, [perms.data, find, onlyGranted, direct]);

  const addItem = (i: Item) => { setBasket((b) => [...b, i]); setSim(null); };
  const grantItem = (code: string, effect: "allow" | "deny"): Item => ({ op: "add_grant", grant: { subject_type: "user", subject_id: uid, permission_code: code, effect } });
  const check = useMut(() => api.post<any>("/entitlements/simulate", { user_id: uid, items: basket.map(({ label, ...rest }: any) => rest) }), { onOk: setSim, invalidate: [], quiet: false });
  const submit = useMut(async () => {
    const items = basket.map(({ label, ...rest }: any) => rest);
    const ch = await api.post<any>("/entitlement-changes", { target_user_id: uid, items, summary: `${user?.display_name}: ${basket.length} change${basket.length === 1 ? "" : "s"}` });
    return api.post(`/entitlement-changes/${ch.id}/submit`, {}, { query: { justification: reason || undefined } });
  }, { onOk: () => { toast("ok", "Sent for approval. A second administrator needs to approve it."); setBasket([]); setSim(null); setReason(""); grants.refetch(); }, quiet: false });

  // by resource
  const accts = useGet<any>(tab === "resource" ? "/accounts" : null, { limit: 200 });
  const [acct, setAcct] = useState("");
  const [rperm, setRperm] = useState("");
  const who = useGet<any>(tab === "resource" && rperm ? "/entitlements/who-can" : null, { perm: rperm, account_id: acct || undefined });
  const blocked = (sim?.sod ?? []).some((c: any) => c.severity === "block");

  return (
    <div>
      <PageHeader screenId="admin-entitlements" title="Entitlement editor" subtitle="Change what a person can do. Edits wait in the basket until you check them and send them for approval." />
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "user", label: "By person" }, { key: "role", label: "By role" }, { key: "resource", label: "By account" }]} />
      {tab === "user" && (
        <div className="grid gap-3 lg:grid-cols-[1fr_340px]">
          <div className="space-y-3">
            <Card>
              <div className="grid items-end gap-3 sm:grid-cols-3">
                <SelectField label="Person" value={uid} placeholder="Choose a person" onChange={(e) => { setUid(e.target.value); setBasket([]); setSim(null); }} options={(users.data?.items ?? []).map((u: any) => ({ value: u.id, label: `${u.display_name} (${u.login_id})` }))} />
                <TextField label="Search rights" value={find} onChange={(e) => setFind(e.target.value)} />
                <CheckField label="Only rights set directly" checked={onlyGranted} onChange={setOnlyGranted} />
              </div>
              {detail.data && <p className="mt-3 text-sm text-ink-soft">Roles: {(detail.data.roles ?? []).map((r: any) => r.name ?? r).join(", ") || "none"}. Holds {detail.data.effective_permissions?.length ?? 0} rights in total. Rights from roles are not listed below; open <b>By role</b> to see them.</p>}
            </Card>
            {!uid ? <Alert tone="info" title="Choose a person">Pick someone to see the rights you can set for them.</Alert> : perms.isLoading || grants.isLoading ? <Skeleton rows={6} /> : (
              <div className="space-y-2">
                {modules.map(([mod, list]) => (
                  <section key={mod} className="card">
                    <button className="flex w-full items-center justify-between px-3 py-2 text-left" aria-expanded={open[mod] ?? !!find} onClick={() => setOpen({ ...open, [mod]: !(open[mod] ?? !!find) })}>
                      <span className="text-sm font-semibold capitalize">{mod.replace(/_/g, " ")}</span>
                      <span className="text-xs text-ink-muted">{list.filter((p) => direct[p.code]).length} set · {list.length} rights</span>
                    </button>
                    {(open[mod] ?? !!find) && (
                      <ul className="divide-y divide-line border-t border-line">
                        {list.slice(0, 200).map((p) => {
                          const g = direct[p.code];
                          const queued = basket.some((i) => (i.op === "add_grant" ? i.grant.permission_code === p.code : i.grant_id === g?.id));
                          return (
                            <li key={p.code} className="flex flex-wrap items-center justify-between gap-2 px-3 py-1.5 text-sm">
                              <span className="min-w-0"><code className="text-xs">{p.code}</code><span className="block truncate text-xs text-ink-muted">{p.description}</span></span>
                              <span className="flex items-center gap-2">
                                {g && <Badge tone={g.effect === "deny" ? "bad" : "ok"}>{g.effect === "deny" ? "Denied" : "Allowed"} directly</Badge>}
                                {p.sensitive && <Badge tone="warn">Sensitive</Badge>}
                                {canEdit && !queued && (g
                                  ? <button className="btn btn-sm" onClick={() => addItem({ op: "revoke_grant", grant_id: g.id, label: p.code })}>Remove</button>
                                  : <><button className="btn btn-sm" onClick={() => addItem(grantItem(p.code, "allow"))}>Allow</button><button className="btn btn-sm" onClick={() => addItem(grantItem(p.code, "deny"))}>Deny</button></>)}
                                {queued && <Badge tone="info">In basket</Badge>}
                              </span>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </section>
                ))}
                {modules.length === 0 && <p className="text-sm text-ink-muted">No rights match.</p>}
              </div>
            )}
          </div>
          <aside aria-label="Change basket" className="lg:sticky lg:top-2 lg:self-start">
            <Card title={`Basket (${basket.length})`}>
              {basket.length === 0 ? <p className="text-sm text-ink-muted">Nothing yet. Choose Allow, Deny or Remove on a right.</p> : (
                <ul className="space-y-1 text-sm">{basket.map((i, n) => <li key={n} className="flex items-center justify-between gap-2"><span className="break-all">{itemLabel(i)}</span><button className="btn btn-sm" aria-label={`Take out ${itemLabel(i)}`} onClick={() => { setBasket(basket.filter((_, k) => k !== n)); setSim(null); }}>Take out</button></li>)}</ul>
              )}
              {basket.length > 0 && (
                <div className="mt-3 space-y-2">
                  <button className="btn w-full" disabled={check.isPending} onClick={() => check.mutate(undefined)}>Check the effect</button>
                  {sim && (
                    <div className="space-y-2 text-sm">
                      <Alert tone={blocked ? "bad" : sim.sod?.length ? "warn" : "ok"} title={sim.summary}>{blocked ? "A rule blocks this change. Take out the conflicting right." : sim.sod?.length ? "Review the conflicts before you send it." : "No conflicts found."}</Alert>
                      {sim.gains?.length > 0 && <p><b>Gains:</b> {sim.gains.slice(0, 8).join(", ")}{sim.gain_count > 8 ? ` and ${sim.gain_count - 8} more` : ""}</p>}
                      {sim.loses?.length > 0 && <p><b>Loses:</b> {sim.loses.slice(0, 8).join(", ")}{sim.lose_count > 8 ? ` and ${sim.lose_count - 8} more` : ""}</p>}
                      {(sim.sod ?? []).map((c: any, n: number) => <p key={n}><Badge tone={c.severity === "block" ? "bad" : "warn"}>{c.severity}</Badge> {c.description ?? c.rule}</p>)}
                    </div>
                  )}
                  <TextField label="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
                  <button className="btn btn-primary w-full" disabled={!sim || blocked || submit.isPending} onClick={() => submit.mutate(undefined)}>Send for approval</button>
                  {!sim && <p className="text-xs text-ink-muted">Check the effect first.</p>}
                </div>
              )}
            </Card>
          </aside>
        </div>
      )}
      {tab === "role" && (
        <DataTable caption="Roles" loading={roles.isLoading} error={roles.error} rows={roles.data?.items} rowKey={(r: any) => r.id} emptyTitle="No roles"
          columns={[{ key: "name", label: "Role" }, { key: "user_count", label: "People", align: "right" }, { key: "is_system", label: "Kind", render: (r: any) => (r.is_system ? "Standard" : "Your own") },
            { key: "permissions", label: "Rights", render: (r: any) => <details><summary>{r.permissions.length} rights</summary><p className="max-w-xl break-words text-xs">{r.permissions.join(", ")}</p></details> }]} columnPicker={false} />
      )}
      {tab === "resource" && (
        <Card>
          <div className="grid gap-3 sm:grid-cols-2">
            <SelectField label="Account" value={acct} placeholder="Any account" onChange={(e) => setAcct(e.target.value)} options={(accts.data?.items ?? []).map((a: any) => ({ value: a.id, label: `${a.nickname ?? a.name} ••••${a.last4}` }))} />
            <SelectField label="Right" value={rperm} placeholder="Choose a right" onChange={(e) => setRperm(e.target.value)} options={(perms.data?.items ?? []).filter((p: any) => /^(accounts|payments|reports|transfers)\./.test(p.code)).slice(0, 300).map((p: any) => ({ value: p.code, label: p.code }))} />
          </div>
          <DataTable caption="Who can" loading={who.isLoading} rows={who.data?.items} rowKey={(r: any) => r.user_id} emptyTitle={rperm ? "Nobody holds this right" : "Choose a right to see who holds it"} columnPicker={false}
            columns={[{ key: "display_name", label: "Person" }, { key: "login_id", label: "User ID" }, { key: "via", label: "Through", render: (r: any) => (r.via === "role" ? "A role" : "A direct setting") }]} />
        </Card>
      )}
    </div>
  );
}
