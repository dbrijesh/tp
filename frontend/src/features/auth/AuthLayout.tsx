import { useEffect, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import { ShieldCheck } from "lucide-react";

export function useBrand() {
  return useQuery({ queryKey: ["login-page"], queryFn: () => api.get<any>("/auth/login-page", undefined, { noAuth: true }), staleTime: 300_000 });
}

export function AuthLayout({ title, subtitle, children, staff }: { title: string; subtitle?: string; children: ReactNode; staff?: boolean }) {
  const { data } = useBrand();
  useEffect(() => { if (data?.primary_color) document.documentElement.style.setProperty("--brand-500", data.primary_color); }, [data]);
  return (
    <div className="grid min-h-full lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <aside className={`relative hidden flex-col justify-between overflow-hidden p-10 text-white lg:flex ${staff ? "bg-slate-header" : "bg-brand-700"}`}>
        <div className="absolute -right-24 -top-24 h-72 w-72 rounded-full bg-white/10" aria-hidden />
        <div className="absolute -bottom-32 -left-16 h-80 w-80 rounded-full bg-white/10" aria-hidden />
        <div className="relative flex items-center gap-3">
          {data?.logo_url ? <img src={data.logo_url} alt="" className="h-9" /> : <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-white/90 text-brand-700"><ShieldCheck size={22} aria-hidden /></div>}
          <span className="text-lg font-semibold">{data?.bank_name ?? "Demo Bank"}</span>
        </div>
        <div className="relative max-w-md">
          <h2 className="text-3xl font-semibold leading-tight">{staff ? "Back Office" : "Treasury"}</h2>
          <p className="mt-3 text-white/85">{data?.message ?? (staff ? "Operations, fraud, compliance and client service in one console." : "Your cash, payments and risk in one secure place.")}</p>
        </div>
        <p className="relative text-xs text-white">Release {data?.release ?? ""}{data?.env === "dev" ? " · demo environment" : ""}</p>
      </aside>
      <main id="main" className="flex items-center justify-center p-6">
        <div className="w-full max-w-md">
          <div className="mb-6 lg:hidden"><span className="text-lg font-semibold text-brand-700">{data?.bank_name ?? "Demo Bank"} Treasury</span></div>
          <h1 className="text-2xl">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-ink-muted">{subtitle}</p>}
          <div className="mt-6">{children}</div>
        </div>
      </main>
    </div>
  );
}
