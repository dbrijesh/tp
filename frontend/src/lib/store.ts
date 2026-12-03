import { create } from "zustand";

export interface UserInfo {
  id: string; login_id: string; display_name: string; email?: string | null; mobile?: string | null; user_type: "client" | "bank";
  staff_role?: string | null; company_id?: string | null; timezone: string; locale?: string; landing_page?: string; security_phrase?: string | null;
  prefs?: Record<string, any>;
}
export interface CompanyInfo { id: string; name: string; short_code: string; segment: string; base_currency: string; environment: string; settings: Record<string, any>; parent_company_id?: string | null }
export interface Entitlements { permissions: string[]; services: string[]; account_restrictions: Record<string, string[]>; is_bank: boolean; company_settings: Record<string, any> }

export interface Session {
  token: string; user: UserInfo; company: CompanyInfo | null; sessionId?: string; impersonatedBy?: string | null; idleSeconds: number; warningSeconds: number;
  banners: { id: string; title: string; body_md: string; priority: string }[]; ent: Entitlements | null;
  companies?: { id: string; name: string; short_code: string }[]; release?: string;
}

interface State {
  session: Session | null;
  booted: boolean;
  setSession: (s: Session | null) => void;
  patch: (p: Partial<Session>) => void;
  setBooted: () => void;
  toasts: { id: number; kind: "ok" | "err" | "info"; text: string }[];
  toast: (kind: "ok" | "err" | "info", text: string) => void;
  dismiss: (id: number) => void;
  helpScreen: string | null;
  setHelpScreen: (s: string | null) => void;
  helpOpen: boolean;
  setHelpOpen: (v: boolean) => void;
  assistantOpen: boolean;
  setAssistantOpen: (v: boolean) => void;
}

let n = 1;
export const useStore = create<State>((set, get) => ({
  session: null,
  booted: false,
  setSession: (session) => set({ session }),
  patch: (p) => set((s) => (s.session ? { session: { ...s.session, ...p } } : s)),
  setBooted: () => set({ booted: true }),
  toasts: [],
  toast: (kind, text) => {
    const id = n++;
    set((s) => ({ toasts: [...s.toasts, { id, kind, text }] }));
    setTimeout(() => get().dismiss(id), kind === "err" ? 8000 : 4500);
  },
  dismiss: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
  helpScreen: null,
  setHelpScreen: (helpScreen) => set({ helpScreen }),
  helpOpen: false,
  setHelpOpen: (helpOpen) => set({ helpOpen }),
  assistantOpen: false,
  setAssistantOpen: (assistantOpen) => set({ assistantOpen }),
}));

export const token = () => useStore.getState().session?.token ?? null;
export const can = (perm: string): boolean => !!useStore.getState().session?.ent?.permissions.includes(perm);
export function useCan(perm: string): boolean {
  return useStore((s) => !!s.session?.ent?.permissions.includes(perm));
}
export function useCanAny(perms: string[]): boolean {
  return useStore((s) => !!s.session?.ent?.permissions.some((p) => perms.includes(p)));
}
export const toast = (kind: "ok" | "err" | "info", text: string) => useStore.getState().toast(kind, text);
