import { useEffect } from "react";
import { useStore } from "@/lib/store";

/** Registers the current screen for contextual help and sets the document title. */
export function useScreen(screenId: string, title?: string) {
  const set = useStore((s) => s.setHelpScreen);
  useEffect(() => {
    set(screenId);
    if (title) document.title = `${title} · eTreasury`;
    return () => set(null);
  }, [screenId, title, set]);
}
