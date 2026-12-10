import DecisionTimeline from "@/components/DecisionTimeline";
import { Unavailable } from "@/components/Section";
import { getCycles } from "@/lib/api";

// Every cycle the API lists (its last 100, about a month), newest first: its outcome here,
// the details on its own page. The cards sit on the page itself, not in a section's card.
export default async function CyclesPage() {
  const cycles = await getCycles();
  return cycles.ok ? <DecisionTimeline cycles={cycles.data} /> : <Unavailable error={cycles.error} />;
}
