import { Award, Bot, CheckCircle2, Circle, PlayCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "@/api/client";
import { useGet, useMut } from "@/api/hooks";
import { useScreen } from "@/app/useScreen";
import { TourOverlay } from "@/components/HelpPanel";
import { TextField } from "@/components/ui/Form";
import { Alert, Badge, Card, EmptyState, ErrorState, KV, PageHeader, Skeleton, Tabs } from "@/components/ui/Layout";
import { Markdown } from "@/components/ui/Misc";
import { fmtDate, fmtDateTime } from "@/lib/dates";
import { toast, useStore } from "@/lib/store";

export function Academy() {
  useScreen("academy", "Academy");
  const q = useGet<any>("/academy/courses");
  const certs = useGet<any>("/academy/certificates");
  const [all, setAll] = useState(false);
  const items = (q.data?.items ?? []).filter((c: any) => all || c.recommended);
  return (
    <div>
      <PageHeader screenId="academy" title="Academy" subtitle="Short courses by role. Finish the lessons and pass the quiz for a certificate." actions={<button className="btn" onClick={() => setAll(!all)}>{all ? "Show recommended" : "Show all courses"}</button>} />
      {q.isLoading ? <Skeleton /> : items.length === 0 ? <EmptyState title="No courses to show" /> : <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">{items.map((c: any) => (
        <Card key={c.slug} title={c.title} actions={c.certified ? <Badge tone="ok">Certified</Badge> : c.recommended ? <Badge tone="info">For you</Badge> : undefined}>
          <p className="text-sm text-ink-soft">{c.description}</p><p className="mt-2 text-xs text-ink-muted">{c.lessons} lessons · about {c.minutes} minutes</p>
          <div className="mt-2 h-2 overflow-hidden rounded bg-surface-sunken" role="progressbar" aria-valuenow={c.percent} aria-valuemin={0} aria-valuemax={100} aria-label={`${c.title} progress`}><div className="h-full bg-brand-500" style={{ width: `${c.percent}%` }} /></div>
          <Link className="btn btn-primary btn-sm mt-3 no-underline" to={`/academy/courses/${c.slug}`}>{c.percent === 0 ? "Start" : c.percent === 100 ? "Review" : "Continue"}</Link></Card>))}</div>}
      {(certs.data?.items.length ?? 0) > 0 && <><h2 className="mb-2 mt-6">Your certificates</h2><ul className="space-y-2">{certs.data.items.map((c: any) => <li key={c.id} className="card flex items-center justify-between p-3 text-sm"><span className="flex items-center gap-2"><Award size={18} className="text-brand-600" aria-hidden />{c.course} · {c.score}% · {fmtDate(c.issued)}</span><button className="btn btn-sm" onClick={() => api.download(`/academy/certificates/${c.id}/pdf`, `${c.serial}.pdf`).catch((e) => toast("err", e.message))}>Download {c.serial}</button></li>)}</ul></>}
    </div>
  );
}

export function Course() {
  const { slug = "" } = useParams();
  useScreen("course", "Course");
  const q = useGet<any>(`/academy/courses/${slug}`);
  const [quiz, setQuiz] = useState(false);
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const c = q.data;
  return (
    <div>
      <PageHeader screenId="course" title={c.title} subtitle={c.description} back={{ to: "/academy", label: "Academy" }} />
      <Card pad={false}><ol className="divide-y divide-line">{c.lessons.map((l: any, i: number) => (
        <li key={l.id}><Link to={`/academy/lessons/${l.id}`} className="flex items-center gap-3 px-4 py-3 no-underline hover:bg-surface-alt">{l.completed ? <CheckCircle2 size={20} className="text-ok" aria-label="Completed" /> : <Circle size={20} className="text-ink-muted" aria-label="Not completed" />}<span className="flex-1"><span className="text-sm font-medium text-ink">{i + 1}. {l.title}</span><span className="block text-xs text-ink-muted">{l.kind} · {l.duration_min} min</span></span><PlayCircle size={18} className="text-brand-600" aria-hidden /></Link></li>))}</ol></Card>
      {c.has_quiz && <div className="mt-4 flex items-center gap-3"><button className="btn btn-primary" onClick={() => setQuiz(true)}>Take the quiz</button>{c.best_score != null && <span className="text-sm text-ink-soft">Best score {c.best_score}% (pass mark {c.pass_mark}%)</span>}{c.certificate && <button className="btn" onClick={() => api.download(`/academy/certificates/${c.certificate.id}/pdf`, `${c.certificate.serial}.pdf`)}><Award size={14} aria-hidden /> Certificate {c.certificate.serial}</button>}</div>}
      {quiz && <Quiz slug={slug} onClose={() => { setQuiz(false); q.refetch(); }} />}
    </div>
  );
}

function Quiz({ slug, onClose }: { slug: string; onClose: () => void }) {
  const q = useGet<any>(`/academy/courses/${slug}/quiz`);
  const [ans, setAns] = useState<number[]>([]);
  const [res, setRes] = useState<any>(null);
  const submit = useMut(() => api.post(`/academy/courses/${slug}/quiz`, { answers: ans }), { onOk: setRes, invalidate: [] });
  if (q.isLoading) return <Skeleton />;
  const qs = q.data?.questions ?? [];
  return (
    <Card title="Quiz" className="mt-4">
      {res ? <div className="space-y-2"><Alert tone={res.passed ? "ok" : "warn"} title={res.passed ? `Passed with ${res.score}%` : `${res.score}%. You need ${res.pass_mark}% to pass.`}>{res.certificate ? `Certificate ${res.certificate.serial} issued.` : res.note}</Alert>{res.wrong.map((w: any) => <p key={w.index} className="text-sm">Question {w.index + 1}: {w.explanation ?? "Review the lesson."}</p>)}<button className="btn btn-primary" onClick={onClose}>Close</button></div> : (
        <form onSubmit={(e) => { e.preventDefault(); submit.mutate(undefined); }} className="space-y-4">
          {qs.map((x: any, i: number) => <fieldset key={i}><legend className="mb-1 text-sm font-semibold">{i + 1}. {x.q}</legend>{x.options.map((o: string, j: number) => <label key={j} className="flex items-center gap-2 py-0.5 text-sm"><input type="radio" name={`q${i}`} className="accent-brand-600" checked={ans[i] === j} onChange={() => { const n = [...ans]; n[i] = j; setAns(n); }} />{o}</label>)}</fieldset>)}
          <button className="btn btn-primary" disabled={ans.filter((a) => a !== undefined).length < qs.length || submit.isPending}>Submit answers</button></form>)}
    </Card>
  );
}

export function Lesson() {
  const { id = "" } = useParams();
  useScreen("lesson", "Lesson");
  const nav = useNavigate();
  const q = useGet<any>(`/academy/lessons/${id}`);
  const [tour, setTour] = useState(false);
  const done = useMut(() => api.post(`/academy/lessons/${id}/progress`, { completed: true, position_sec: 0 }), { okMessage: "Marked complete" });
  const [pos, setPos] = useState(0);
  useEffect(() => { if (q.data?.kind !== "video") return; const t = setInterval(() => setPos((p) => p + 5), 5000); return () => clearInterval(t); }, [q.data]);
  useEffect(() => { if (pos && pos % 15 === 0) api.post(`/academy/lessons/${id}/progress`, { position_sec: pos }).catch(() => undefined); }, [pos, id]);
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const l = q.data;
  return (
    <div>
      <PageHeader screenId="lesson" title={l.title} subtitle={`${l.kind} · ${l.duration_min} min`} back={{ to: "/academy", label: "Academy" }} actions={<button className="btn btn-primary" disabled={done.isPending} onClick={() => done.mutate(undefined)}>{l.completed ? "Completed. Mark again" : "Mark as complete"}</button>} />
      {l.kind === "video" && <Card className="mb-3"><div className="flex aspect-video items-center justify-center rounded-lg bg-slate-900 text-white" role="img" aria-label="Demo video placeholder"><div className="text-center"><PlayCircle size={56} className="mx-auto" aria-hidden /><p className="mt-2 text-sm">Demo video: {l.title}</p><p className="text-xs opacity-70">{l.video_url ? "Streams from the Academy library in production." : "This prototype uses a placeholder."}</p><p className="mt-1 text-xs" role="timer">Watched {Math.floor(pos / 60)}:{String(pos % 60).padStart(2, "0")}</p></div></div></Card>}
      {l.tour && <Card className="mb-3"><p className="mb-2 text-sm">This lesson has an interactive walkthrough on the real screen.</p><button className="btn" onClick={() => setTour(true)}>Start the walkthrough</button></Card>}
      {l.body_md && <Card><div className="text-sm"><Markdown text={l.body_md} /></div></Card>}
      {tour && l.tour && <TourOverlay steps={l.tour.steps} onDone={() => setTour(false)} />}
      <div className="sr-only"><button onClick={() => nav(-1)}>Back</button></div>
    </div>
  );
}

export function HelpCentre() {
  useScreen("help-centre", "Help centre");
  const [sp, setSp] = useSearchParams();
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [kind, setKind] = useState("");
  const search = useGet<any>(q.length >= 2 ? "/help/search" : null, { q, kind: kind || undefined });
  const all = useGet<any>("/help/articles", { kind: kind || undefined });
  return (
    <div>
      <PageHeader screenId="help-centre" title="Help centre" subtitle="Articles, FAQs and the glossary. Search tolerates typos." actions={<Link className="btn no-underline" to="/help/whats-new">What's new</Link>} />
      <div className="mb-3 grid gap-3 sm:grid-cols-3"><div className="sm:col-span-2"><TextField label="Search" type="search" value={q} onChange={(e) => { setQ(e.target.value); setSp(e.target.value ? { q: e.target.value } : {}); }} placeholder="For example: sweep, R10, BAI 195" /></div><div><label className="label" htmlFor="hk">Show</label><select id="hk" className="input" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">Everything</option><option value="article">Articles</option><option value="faq">FAQs</option><option value="glossary">Glossary</option></select></div></div>
      {q.length >= 2 ? (search.isLoading ? <Skeleton /> : search.data?.items.length ? <ul className="space-y-2">{search.data.items.map((a: any) => <li key={a.slug} className="card p-3"><Link to={`/help/${a.slug}`} className="font-medium">{a.title}</Link> <Badge>{a.kind}</Badge><p className="mt-1 text-sm text-ink-soft">{a.snippet}…</p></li>)}</ul> : <EmptyState title="Nothing found">Try fewer words or a different spelling.</EmptyState>) : (
        <div className="grid gap-2 md:grid-cols-2 lg:grid-cols-3">{(all.data?.items ?? []).map((a: any) => <Link key={a.slug} to={`/help/${a.slug}`} className="card p-3 text-sm no-underline hover:shadow-pop"><span className="font-medium text-ink">{a.title}</span><span className="mt-1 block text-xs text-ink-muted">{a.kind}</span></Link>)}</div>)}
    </div>
  );
}

export function HelpArticle() {
  const { slug = "" } = useParams();
  useScreen("help-article", "Help");
  const q = useGet<any>(`/help/articles/${slug}`);
  const [comment, setComment] = useState("");
  const [sent, setSent] = useState(false);
  const fb = useMut((helpful: boolean) => api.post(`/help/articles/${slug}/feedback`, { helpful, comment: comment || undefined }), { okMessage: "Thank you", onOk: () => setSent(true), invalidate: [] });
  if (q.isLoading) return <Skeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const a = q.data;
  return (
    <div className="max-w-3xl">
      <PageHeader screenId="help-article" title={a.title} back={{ to: "/help", label: "Help centre" }} />
      {!a.current && <div className="mb-3"><Alert tone="warn" title="This article is for another version">It may not match the screens you see.</Alert></div>}
      <Card><div className="text-sm"><Markdown text={a.body_md} /></div></Card>
      <Card title="Was this helpful?" className="mt-3">{sent ? <p className="text-sm">Thanks for telling us.</p> : <div className="space-y-2"><TextField label="Comment (optional)" value={comment} onChange={(e) => setComment(e.target.value)} /><div className="flex gap-2"><button className="btn" onClick={() => fb.mutate(true)}>Yes</button><button className="btn" onClick={() => fb.mutate(false)}>No</button></div></div>}</Card>
    </div>
  );
}

export function WhatsNew() {
  useScreen("whats-new", "What's new");
  const q = useGet<any>("/help/releases");
  return (
    <div className="max-w-3xl">
      <PageHeader screenId="whats-new" title="What's new" subtitle={q.data ? `You are on version ${q.data.current}` : undefined} />
      {q.isLoading ? <Skeleton /> : <ul className="space-y-3">{q.data.items.map((r: any) => (
        <li key={r.id}><Card title={<span>Version {r.version} <span className="ml-2 text-xs font-normal text-ink-muted">{fmtDate(r.date)}</span></span>} actions={r.version === q.data.current ? <Badge tone="ok">Current</Badge> : undefined}>
          <div className="text-sm"><Markdown text={r.body_md} /></div>{r.new_features_json?.length > 0 && <ul className="mt-2 flex flex-wrap gap-2">{r.new_features_json.map((f: any) => <li key={f.screen_id}><Badge tone="info">New: {f.title}</Badge></li>)}</ul>}</Card></li>))}</ul>}
    </div>
  );
}

export function AssistantPage() {
  useScreen("assistant", "AI assistant");
  const setOpen = useStore((s) => s.setAssistantOpen);
  const convs = useGet<any>("/assistant/conversations");
  const tools = useGet<any>("/assistant/tools");
  const [open, setView] = useState<string | null>(null);
  const conv = useGet<any>(open ? `/assistant/conversations/${open}` : null);
  const del = useMut((id: string) => api.del(`/assistant/conversations/${id}`), { okMessage: "Conversation deleted", onOk: () => setView(null) });
  return (
    <div>
      <PageHeader screenId="assistant" title="AI assistant" subtitle="Ask questions about your data. It only sees what you are allowed to see." actions={<button className="btn btn-primary" onClick={() => setOpen(true)}><Bot size={14} aria-hidden /> Open the assistant</button>} />
      <Alert tone="info" title="What it can and cannot do">It can look things up, explain terms and prepare a draft. It can never submit, approve or release anything: you do that yourself, and every action is recorded.</Alert>
      <div className="mt-3 grid gap-3 lg:grid-cols-2">
        <Card title="Your conversations">{convs.isLoading ? <Skeleton rows={3} /> : (convs.data?.items.length ?? 0) === 0 ? <p className="text-sm text-ink-muted">No conversations yet.</p> : <ul className="divide-y divide-line text-sm">{convs.data.items.map((c: any) => <li key={c.id} className="flex items-center justify-between py-2"><button className="text-left underline-offset-2 hover:underline" onClick={() => setView(c.id)}>{c.title ?? "Conversation"}<span className="block text-xs text-ink-muted">{fmtDateTime(c.updated_at ?? c.created_at)}</span></button><button className="btn btn-sm" onClick={() => confirm("Delete this conversation?") && del.mutate(c.id)}>Delete</button></li>)}</ul>}</Card>
        <Card title="What it can look up"><ul className="space-y-1 text-sm">{(tools.data?.tools ?? []).map((t: any) => <li key={t.name}><strong>{t.name.replace(/_/g, " ")}</strong>{!t.available && <span className="ml-2 text-xs text-ink-muted">(needs access you do not have)</span>}<span className="block text-xs text-ink-muted">{t.description}</span></li>)}</ul></Card>
      </div>
      {open && conv.data && <Card title={conv.data.title ?? "Conversation"} className="mt-3"><ul className="space-y-2 text-sm">{(conv.data.messages ?? []).map((m: any, i: number) => <li key={i} className={m.role === "user" ? "rounded-lg bg-brand-50 p-2" : "rounded-lg bg-surface-alt p-2"}><span className="text-xs font-semibold text-ink-muted">{m.role === "user" ? "You" : "Assistant"}</span><p className="whitespace-pre-wrap">{m.content ?? m.text}</p></li>)}</ul></Card>}
      <div className="sr-only"><KV items={[]} /><Tabs tabs={[]} value="" onChange={() => undefined} /></div>
    </div>
  );
}
