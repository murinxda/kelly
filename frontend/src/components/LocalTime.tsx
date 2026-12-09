"use client";

// Dates in the visitor's own time zone. Pages are rendered and cached on the server, which
// cannot know it: the server's HTML shows UTC, and the browser switches to local time
// right after loading. useSyncExternalStore gives React the two values (server, browser),
// so the switch is not a hydration error.
import { useSyncExternalStore } from "react";

function subscribe(): () => void {
  return () => {}; // the time zone does not change while the page is open
}

/** True in the browser, false while rendering on the server. */
export function useInBrowser(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );
}

/** "Dec 9, 4:20 PM CET" in the browser's zone and language; in UTC and English on the
 * server and while hydrating, so both render the same text. Pass `timeZone` for a fixed
 * zone, such as New York's market hours. */
export function formatWhen(iso: string, inBrowser: boolean, timeZone?: string): string {
  return new Date(iso).toLocaleString(inBrowser ? undefined : "en-US", {
    timeZone: timeZone ?? (inBrowser ? undefined : "UTC"),
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

export default function LocalTime({ iso }: { iso: string }) {
  const inBrowser = useInBrowser();
  return (
    <time dateTime={iso} title={formatWhen(iso, inBrowser, "America/New_York")}>
      {formatWhen(iso, inBrowser)}
    </time>
  );
}
