import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { useStore } from "@/lib/store";

let cache: { token: string; flags: Record<string, boolean> } | null = null;
let inflight: Promise<Record<string, boolean>> | null = null;

function load(token: string): Promise<Record<string, boolean>> {
  if (cache && cache.token === token) return Promise.resolve(cache.flags);
  if (!inflight) {
    inflight = api.get<{ flags: Record<string, boolean> }>("/flags/evaluate")
      .then((r) => { cache = { token, flags: r.flags }; return r.flags; })
      .catch(() => ({} as Record<string, boolean>))
      .finally(() => { inflight = null; });
  }
  return inflight;
}

/** SAM-281: ask whether a feature flag is on for the signed-in person. Unknown flags and failed reads are off. */
export function useFlag(key: string): boolean {
  const token = useStore((s) => s.session?.token ?? "");
  const [on, setOn] = useState<boolean>(cache && cache.token === token ? !!cache.flags[key] : false);
  useEffect(() => {
    let live = true;
    if (token) load(token).then((f) => { if (live) setOn(!!f[key]); });
    return () => { live = false; };
  }, [key, token]);
  return on;
}
