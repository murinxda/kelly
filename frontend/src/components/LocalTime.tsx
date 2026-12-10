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

/** "Tuesday, December 8, 4:20 PM CET", for a page's title (in UTC on the server, as
 * formatWhen). */
export function LocalDateTime({ iso }: { iso: string }) {
  const inBrowser = useInBrowser();
  const text = new Date(iso).toLocaleString(inBrowser ? undefined : "en-US", {
    timeZone: inBrowser ? undefined : "UTC",
    weekday: "long",
    month: "long",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
  return (
    <time dateTime={iso} title={formatWhen(iso, inBrowser, "America/New_York")}>
      {text}
    </time>
  );
}

/** "4:20 PM", in the browser's zone and language (UTC on the server, as formatWhen). */
export function LocalClock({ iso }: { iso: string }) {
  const inBrowser = useInBrowser();
  const text = new Date(iso).toLocaleTimeString(inBrowser ? undefined : "en-US", {
    timeZone: inBrowser ? undefined : "UTC",
    hour: "numeric",
    minute: "2-digit",
  });
  return (
    <time dateTime={iso} title={formatWhen(iso, inBrowser, "America/New_York")}>
      {text}
    </time>
  );
}

/** A day's heading in a chronology ("Tuesday, December 8"), shown only where the day
 * changes from `previous`: which day a time falls on depends on the visitor's zone, so it
 * is decided here, in the browser. */
export function DayDivider({ iso, previous }: { iso: string; previous?: string }) {
  const inBrowser = useInBrowser();
  const day = (when: string) =>
    new Date(when).toLocaleDateString(inBrowser ? undefined : "en-US", {
      timeZone: inBrowser ? undefined : "UTC",
      weekday: "long",
      month: "long",
      day: "numeric",
    });
  if (previous !== undefined && day(previous) === day(iso)) return null;
  return (
    <div className="my-2 flex items-center gap-3 text-xs font-medium text-zinc-500">
      <span className="h-px flex-1 bg-zinc-200 dark:bg-zinc-800" />
      {day(iso)}
      <span className="h-px flex-1 bg-zinc-200 dark:bg-zinc-800" />
    </div>
  );
}
