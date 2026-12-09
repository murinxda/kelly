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
      className={`rounded-lg border border-zinc-200 p-5 dark:border-zinc-800 ${wide ? "md:col-span-2" : ""}`}
    >
      <h2 className="mb-3 text-sm font-medium uppercase tracking-wide text-zinc-500">{title}</h2>
      {children}
    </section>
  );
}

export function Unavailable({ error }: { error: string }) {
  return <p className="text-sm text-amber-600">API unavailable ({error})</p>;
}
