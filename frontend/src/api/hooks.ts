import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryKey, type UseQueryOptions } from "@tanstack/react-query";
import { api, ApiError } from "@/api/client";
import { toast } from "@/lib/store";

type Q = Record<string, any>;

export function useGet<T = any>(path: string | null, query?: Q, o: Partial<UseQueryOptions<T, ApiError>> = {}) {
  return useQuery<T, ApiError>({ queryKey: [path, query], queryFn: () => api.get<T>(path!, query), enabled: !!path && (o.enabled ?? true), staleTime: 15_000, ...o });
}

/** POST used as a read (search endpoints). */
export function usePostQuery<T = any>(path: string | null, body: unknown, o: Partial<UseQueryOptions<T, ApiError>> = {}) {
  return useQuery<T, ApiError>({ queryKey: [path, body], queryFn: () => api.post<T>(path!, body), enabled: !!path && (o.enabled ?? true), staleTime: 15_000, placeholderData: keepPreviousData as any, ...o });
}

export interface MutOpts<T> { invalidate?: QueryKey[]; okMessage?: string; onOk?: (d: T) => void; quiet?: boolean }

export function useMut<T = any, V = any>(fn: (v: V) => Promise<T>, o: MutOpts<T> = {}) {
  const qc = useQueryClient();
  return useMutation<T, ApiError, V>({
    mutationFn: fn,
    onSuccess: (d) => {
      o.invalidate?.forEach((k) => qc.invalidateQueries({ queryKey: k }));
      if (!o.invalidate) qc.invalidateQueries();
      if (o.okMessage) toast("ok", o.okMessage);
      o.onOk?.(d);
    },
    onError: (e) => { if (!o.quiet) toast("err", e.message); },
  });
}

export const invalidateAll = () => undefined;

let cat: any = null;
export function useCatalogues() {
  return useQuery<any, ApiError>({ queryKey: ["catalogues"], queryFn: async () => (cat ??= await api.get("/meta/catalogues")), staleTime: Infinity });
}

export function useReference(kind: string, q?: string) {
  return useQuery<{ items: any[] }, ApiError>({ queryKey: ["ref", kind, q], queryFn: () => api.get(`/meta/reference/${kind}`, { q }), staleTime: 300_000 });
}

export function errMessage(e: unknown): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : "Something went wrong.";
}
