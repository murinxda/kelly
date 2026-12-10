import DecisionTimeline from "@/components/DecisionTimeline";
import Section, { Unavailable } from "@/components/Section";
import { getCycles } from "@/lib/api";

// Every cycle the API lists (its last 100, about a month), newest first: its outcome here,
// the details on its own page.
export default async function CyclesPage() {
  const cycles = await getCycles();
  return (
    <Section title="Every cycle">
      {cycles.ok ? <DecisionTimeline cycles={cycles.data} /> : <Unavailable error={cycles.error} />}
    </Section>
  );
}
