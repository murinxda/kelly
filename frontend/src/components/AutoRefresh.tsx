"use client";

// Renders the page again on the server every minute while the tab is visible, and at once
// when the tab comes back after a minute or more: the P&L moves between cycles. The API's
// answers are cached for a minute (lib/api.ts), so a refresh asks the API at most once a
// minute however many tabs are open. Nothing is fetched while the tab is hidden.
import { useRouter } from "next/navigation";
import { useEffect } from "react";

const EVERY_MS = 60_000;

export default function AutoRefresh() {
  const router = useRouter();
  useEffect(() => {
    let last = Date.now();
    const refresh = () => {
      last = Date.now();
      router.refresh();
    };
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") refresh();
    }, EVERY_MS);
    const onVisible = () => {
      if (document.visibilityState === "visible" && Date.now() - last >= EVERY_MS) refresh();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [router]);

  return (
    <p className="flex items-center justify-end gap-1.5 text-xs text-zinc-500">
      <span aria-hidden className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
      Live · refreshed every minute
    </p>
  );
}
