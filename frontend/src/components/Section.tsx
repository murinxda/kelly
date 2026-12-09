// A card of the dashboard, and what it shows when the API does not answer.
export default function Section({
  title,
  wide = false,
  children,
}: {
  title: string;
  wide?: boolean;
  children: React.ReactNode;
}) {
  return (
    <section
      className={`rounded-xl border border-zinc-200 bg-zinc-50 p-5 dark:border-zinc-800 dark:bg-zinc-900/60 ${wide ? "md:col-span-2" : ""}`}
    >
      <h2 className="mb-4 text-base font-semibold text-zinc-900 dark:text-zinc-100">{title}</h2>
      {children}
    </section>
  );
}

export function Unavailable({ error }: { error: string }) {
  return <p className="text-sm text-amber-600">API unavailable ({error})</p>;
}
