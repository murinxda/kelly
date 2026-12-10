// A position's side: green for a long, red for a short, grey when flat.
export default function Pill({ direction, children }: { direction: string; children: React.ReactNode }) {
  const colors =
    direction === "long"
      ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
      : direction === "short"
        ? "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300"
        : "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400";
  return (
    <span className={`rounded-full px-2.5 py-0.5 text-sm font-medium tabular-nums ${colors}`}>
      {children}
    </span>
  );
}
