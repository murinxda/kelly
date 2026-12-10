"use client";

// The menu on the left (on top on a phone) and the page's title, both from the current
// path. Client-side only to know that path; the icons are inline SVG, no icon library.
// On a wide screen each icon has its page's name beside it; a phone shows icons only.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense } from "react";

const PAGES = [
  {
    href: "/",
    title: "Overview",
    // Four tiles.
    icon: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  },
  {
    href: "/positions",
    title: "Positions",
    // A stack of layers: the book.
    icon: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5M3 17.5l9 5 9-5",
  },
  {
    href: "/cycles",
    title: "Cycles",
    // A clock with an arrow around it: the cycles over time.
    icon: "M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 7v5l3 2",
  },
  {
    href: "/evaluation",
    title: "Evaluation",
    // A tick in a circle: are the decisions sound?
    icon: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0zM8.5 12.5l2.5 2.5 4.5-5",
  },
];

function current(pathname: string) {
  // /cycles/3 belongs to Cycles.
  return PAGES.findLast((p) =>
    p.href === "/" ? pathname === "/" : pathname.startsWith(p.href),
  );
}

// The path is only known when a page is asked for (/cycles/3): until then, on pages
// prerendered without it, the menu shows with no page highlighted.
export default function Sidebar() {
  return (
    <Suspense fallback={<Menu />}>
      <ActiveMenu />
    </Suspense>
  );
}

function ActiveMenu() {
  return <Menu active={current(usePathname())} />;
}

function Menu({ active }: { active?: (typeof PAGES)[number] }) {
  return (
    <nav
      aria-label="Pages"
      className="flex shrink-0 items-center gap-2 border-b border-zinc-200 bg-zinc-50 px-3 py-2 md:sticky md:top-0 md:h-screen md:w-48 md:flex-col md:items-stretch md:border-r md:px-3 md:border-b-0 md:py-4 dark:border-zinc-800 dark:bg-zinc-950"
    >
      <Link
        href="/"
        aria-label="Kelly"
        className="mr-2 flex items-center gap-3 md:mr-0 md:mb-4 md:px-0.5"
      >
        <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-sky-500 to-blue-700 font-semibold text-white">
          K
        </span>
        <span className="hidden font-semibold md:inline">Kelly</span>
      </Link>
      {PAGES.map((page) => {
        const isActive = page === active;
        return (
          <Link
            key={page.href}
            href={page.href}
            title={page.title}
            aria-label={page.title}
            aria-current={isActive ? "page" : undefined}
            className={`relative flex h-10 w-10 shrink-0 items-center justify-center rounded-lg text-sm transition-colors md:w-full md:justify-start md:gap-3 md:px-2.5 ${
              isActive
                ? "bg-zinc-200 text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100"
                : "text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
            }`}
          >
            <svg
              viewBox="0 0 24 24"
              className="h-5 w-5 shrink-0"
              fill="none"
              stroke="currentColor"
              strokeWidth={1.75}
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden
            >
              <path d={page.icon} />
            </svg>
            <span className="hidden md:inline">{page.title}</span>
            {/* The active page's dot: under the icon on a phone, at the end of the row on a
                wide screen. */}
            {isActive && (
              <span
                aria-hidden
                className="absolute bottom-0.5 left-1/2 h-1.5 w-1.5 -translate-x-1/2 rounded-full bg-blue-600 md:static md:ml-auto md:translate-x-0 dark:bg-blue-400"
              />
            )}
          </Link>
        );
      })}
    </nav>
  );
}

export function PageTitle() {
  return (
    <Suspense
      fallback={
        <h1 className="text-2xl font-semibold tracking-tight">Kelly</h1>
      }
    >
      <ActiveTitle />
    </Suspense>
  );
}

function ActiveTitle() {
  const page = current(usePathname());
  return (
    <h1 className="text-2xl font-semibold tracking-tight">
      {page?.title ?? "Kelly"}
    </h1>
  );
}
