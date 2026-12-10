// A position's side: green for a long, red for a short, grey when flat.
export default function Pill({ direction, children }: { direction: string; children: React.ReactNode }) {
  const colors =
    direction === "long"
      ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-100"
      : direction === "short"
        ? "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-100"
        : "bg-zinc-100 text-zinc-600 dark:bg-zinc-700 dark:text-zinc-200";
  return (
    <span className={`rounded-full px-2.5 py-0.5 text-sm font-medium tabular-nums ${colors}`}>
      {children}
    </span>
  );
}
