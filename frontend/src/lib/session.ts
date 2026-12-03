import { api } from "@/api/client";
import { useStore, type Session } from "@/lib/store";

/** Turns the login / refresh response into the app session, then loads entitlements and the company list. */
export async function applySessionPayload(d: any): Promise<void> {
  const base: Session = {
    token: d.access_token, user: d.user, company: d.company, sessionId: d.session_id, impersonatedBy: d.impersonated_by,
    idleSeconds: d.idle_timeout_seconds ?? 900, warningSeconds: d.warning_seconds ?? 120, banners: d.banner_bulletins ?? [], ent: null,
  };
  // a token refresh must not blank the app: keep the access data we already have while the new copy loads, otherwise the page unmounts and unsaved forms are lost
  const prev = useStore.getState().session;
  if (prev && prev.user.id === d.user?.id) { base.ent = prev.ent; (base as any).companies = (prev as any).companies; (base as any).release = (prev as any).release; }
  useStore.getState().setSession(base);
  const [ent, me] = await Promise.all([api.get("/me/entitlements"), api.get("/me")]);
  useStore.getState().setSession({ ...base, ent, companies: me.companies, release: me.release_version });
  const density = d.user?.prefs?.density;
  document.documentElement.dataset.density = density === "compact" ? "compact" : "comfortable";
}

/** Re-reads the signed-in user (after preferences change) without touching the token. */
export async function reloadMe(): Promise<void> {
  const s = useStore.getState().session;
  if (!s) return;
  const me = await api.get("/me");
  useStore.getState().setSession({ ...s, user: me.user, company: me.company, companies: me.companies });
  document.documentElement.dataset.density = me.user?.prefs?.density === "compact" ? "compact" : "comfortable";
}

export async function signOut(): Promise<void> {
  try { await api.post("/auth/logout"); } catch { /* already signed out */ }
  useStore.getState().setSession(null);
  location.assign("/login");
}
