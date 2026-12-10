import Link from "next/link";
import { Figure } from "@/components/KeyFigures";
import LocalTime from "@/components/LocalTime";
import Section, { Unavailable } from "@/components/Section";
import { getEvaluation, type Evaluation } from "@/lib/api";
import type {
  Backtest,
  ExposureAdjusted,
  LiveCalibration,
  PUpBand,
  RationaleCheck,
  StopsHit,
} from "@/lib/api-types";

// Are Kelly's decisions sound? Four checks, each with its own card: Timestral replayed on
// the past (D-028), the live forecasts against what happened (D-051), the numbers Kelly
// cites (D-052), and its return against the market at its own exposure (D-053).
export default async function EvaluationPage() {
  const evaluation = await getEvaluation();
  if (!evaluation.ok) {
    return <Unavailable error={evaluation.error} />;
  }
  const { backtest, calibration, rationale, exposure_adjusted, stops_hit } =
    evaluation.data;
  return (
    <div className="grid gap-6 md:grid-cols-2">
      <div className="md:col-span-2">
        <Headlines evaluation={evaluation.data} />
      </div>
      <Section title="Backtest: Timestral replayed on the past" wide>
        {backtest ? (
          <BacktestTables backtest={backtest} />
        ) : (
          <Empty>Not run yet.</Empty>
        )}
      </Section>
      <Section title="Live calibration: the forecasts Kelly saw" wide>
        <CalibrationTables calibration={calibration} />
      </Section>
      <Section title="Rationale check: the numbers Kelly cites">
        <RationaleList rationale={rationale} />
      </Section>
      <Section title="Return at Kelly's own exposure">
        <ExposureTable exposure={exposure_adjusted} stops={stops_hit} />
      </Section>
    </div>
  );
}

function Headlines({ evaluation }: { evaluation: Evaluation }) {
  const { backtest, rationale, exposure_adjusted } = evaluation;
  const horizon = backtest?.by_step.at(-1);
  const in80 = backtest
    ? mean(backtest.by_step.map((s) => s.in80_timestral))
    : null;
  const found = rationale.checked
    ? 1 - rationale.unsupported.length / rationale.checked
    : null;
  const segments = exposure_adjusted.segments.length;
  const gap = exposure_adjusted.kelly - exposure_adjusted.benchmark;
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <Figure
        label="Backtest: inside the 80% range"
        value={in80 === null ? "–" : percent(in80)}
        detail={
          in80 === null
            ? "not run yet"
            : `target 80% · ${backtest!.forecasts} forecasts replayed`
        }
      />
      <Figure
        label={`Median error ${horizon ? `${horizon.step}h` : ""} ahead`}
        value={horizon ? horizon.mase_timestral.toFixed(2) : "–"}
        detail={
          horizon
            ? `random walk ${horizon.mase_random_walk.toFixed(2)} (MASE, lower is better)`
            : "not run yet"
        }
      />
      <Figure
        label="Cited numbers found"
        value={found === null ? "–" : percent(found)}
        detail={
          found === null
            ? "no conversation kept yet"
            : `${rationale.checked} numbers in ${rationale.cycles} cycles · ${rationale.unsupported.length} not found`
        }
      />
      <Figure
        label="Added by Kelly's picks"
        value={segments ? signedPercent(gap) : "–"}
        tone={segments ? gap : null}
        detail={
          segments
            ? `over ${segments} segments · a few days are mostly noise`
            : "needs two cycles that traded"
        }
      />
    </div>
  );
}

function BacktestTables({ backtest }: { backtest: Backtest }) {
  return (
    <div className="space-y-5">
      <p className="text-sm text-zinc-500">
        Run on {backtest.computed_on}: {backtest.origins} past cycle hours × 9
        symbols, each forecast from the bars before it only, scored against what
        followed. Lower is better for CRPS (the whole range, in basis points)
        and MASE (the median); the 80% range should hold about 80% of outcomes.
      </p>
      <Table
        head={[
          "Hours ahead",
          "CRPS Timestral",
          "CRPS empirical",
          "MASE Timestral",
          "MASE random walk",
          "In 80% Timestral",
          "In 80% empirical",
        ]}
        rows={backtest.by_step.map((s) => [
          `${s.step}h`,
          <Versus
            key="c"
            value={s.crps_timestral}
            baseline={s.crps_empirical}
            digits={1}
          />,
          s.crps_empirical.toFixed(1),
          <Versus
            key="m"
            value={s.mase_timestral}
            baseline={s.mase_random_walk}
            digits={2}
          />,
          s.mase_random_walk.toFixed(2),
          <Coverage key="t" share={s.in80_timestral} target={0.8} />,
          <Coverage key="e" share={s.in80_empirical} target={0.8} />,
        ])}
      />
      <PUpTable bands={backtest.p_up} />
      <Legend />
    </div>
  );
}

function CalibrationTables({ calibration }: { calibration: LiveCalibration }) {
  if (calibration.scored === 0) {
    return <Empty>No forecast point has its close known yet.</Empty>;
  }
  return (
    <div className="space-y-5">
      <p className="text-sm text-zinc-500">
        {calibration.scored} of the {calibration.points} forecast points kept by{" "}
        {calibration.cycles} cycles have their close known. Each range should
        hold its share of outcomes; errors in basis points of the last close.
        Few points: read the trend, not the decimals.
      </p>
      <Table
        head={[
          "Hours ahead",
          "Points",
          "In 50%",
          "In 80%",
          "In 90%",
          "CRPS",
          "Median error",
          "Random walk error",
        ]}
        rows={calibration.by_step.map((s) => [
          `${s.step}h`,
          String(s.count),
          <Coverage key="50" share={s.in50} target={0.5} count={s.count} />,
          <Coverage key="80" share={s.in80} target={0.8} count={s.count} />,
          <Coverage key="90" share={s.in90} target={0.9} count={s.count} />,
          s.crps_bps.toFixed(1),
          <Versus
            key="m"
            value={s.median_error_bps}
            baseline={s.random_walk_error_bps}
            digits={1}
            count={s.count}
          />,
          s.random_walk_error_bps.toFixed(1),
        ])}
      />
      {calibration.p_up.length > 0 ? (
        <PUpTable bands={calibration.p_up} />
      ) : (
        <Empty>
          No point at the 7-hour horizon yet, where p_up is measured.
        </Empty>
      )}
      <Legend />
    </div>
  );
}

// p_up in the risk engine's bands against how often the price really went up.
function PUpTable({ bands }: { bands: PUpBand[] }) {
  return (
    <Table
      head={["p_up band", "Forecasts", "Mean p_up", "Went up"]}
      rows={bands.map((b) => [
        b.band,
        String(b.count),
        b.mean_p_up.toFixed(2),
        <Coverage
          key="u"
          share={b.share_up}
          target={b.mean_p_up}
          count={b.count}
        />,
      ])}
    />
  );
}

function RationaleList({ rationale }: { rationale: RationaleCheck }) {
  if (rationale.checked === 0) {
    return <Empty>No cycle with its conversation kept yet.</Empty>;
  }
  return (
    <div className="space-y-3 text-sm">
      <p className="text-zinc-500">
        Every decimal number in Kelly&apos;s rationales, looked up in what it
        was given.{" "}
        {rationale.unsupported.length === 0
          ? "All were found."
          : "Not found: a computation of Kelly's, or an invention. Read the sentence."}
      </p>
      <ul className="space-y-2">
        {rationale.unsupported.map((u, i) => (
          <li key={i}>
            <Link
              href={`/cycles/${u.cycle}`}
              className="font-medium hover:underline"
            >
              #{u.cycle} {u.symbol}
            </Link>{" "}
            <span className="font-mono">{u.number}</span>
            <span className="text-zinc-500"> in “…{u.text}…”</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ExposureTable({
  exposure,
  stops,
}: {
  exposure: ExposureAdjusted;
  // Missing from an API older than the page: Vercel can deploy the page before the
  // backend is (D-055), and builds it against the live API.
  stops: StopsHit | undefined;
}) {
  // D-025 expects about 1 stop in 5 positions from the forecast's noise alone.
  const hit = stops?.openings
    ? `${stops.stops} stops hit for ${stops.openings} positions opened (${percent(stops.stops / stops.openings)}; about 1 in 5 expected from noise alone).`
    : null;
  if (exposure.segments.length === 0) {
    return (
      <div className="space-y-4 text-sm">
        <Empty>Needs two cycles that traded (dry runs change nothing).</Empty>
        {hit && <p className="text-zinc-500">{hit}</p>}
      </div>
    );
  }
  return (
    <div className="space-y-4 text-sm">
      <p className="text-zinc-500">
        Between two cycles, the benchmark holds SPY at the net exposure Kelly
        held after the first one&apos;s trades, lowered at each stop that filled
        in between. Kelly <strong>{signedPercent(exposure.kelly)}</strong>,
        benchmark <strong>{signedPercent(exposure.benchmark)}</strong>, SPY held{" "}
        {signedPercent(exposure.spy)}.
      </p>
      <Table
        head={["From", "Net exposure", "Kelly", "Benchmark", "SPY", "Stops"]}
        rows={exposure.segments.map((s) => [
          <LocalTime key="t" iso={s.start} />,
          signedPercent(s.exposure, 0),
          signedPercent(s.kelly),
          signedPercent(s.benchmark),
          signedPercent(s.spy),
          s.stops ?? "–",
        ])}
      />
      {hit && <p className="text-zinc-500">{hit}</p>}
    </div>
  );
}

// The first column is a label; the others are numbers, right-aligned.
function Table({ head, rows }: { head: string[]; rows: React.ReactNode[][] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm tabular-nums">
        <thead>
          <tr className="border-b border-zinc-200 text-xs text-zinc-500 dark:border-zinc-800">
            {head.map((h, i) => (
              <th
                key={h}
                className={`py-2 pr-3 font-normal ${i ? "text-right" : "text-left"}`}
              >
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, r) => (
            <tr
              key={r}
              className="border-b border-zinc-100 dark:border-zinc-900"
            >
              {row.map((cell, i) => (
                <td
                  key={i}
                  className={`py-1.5 pr-3 ${i ? "text-right" : "text-left"}`}
                >
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// What needs attention, in three grades. The color is never alone: a mark (↓ ↑ ✓) and a
// tooltip say the same, and the legend under each table explains them.
type Grade = "good" | "watch" | "alert" | "few";

const GRADE_STYLE: Record<Grade, string> = {
  good: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  watch: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  alert: "bg-red-500/15 text-red-700 dark:text-red-300",
  few: "text-zinc-400",
};

// Below this many points, a share moves by 10 points from one outcome to the next: not
// graded.
const MIN_POINTS = 30;

function Cell({
  grade,
  mark,
  title,
  children,
}: {
  grade: Grade;
  mark: string;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <span
      title={title}
      className={`rounded px-1.5 py-0.5 ${GRADE_STYLE[grade]}`}
    >
      {children}
      {mark && <span className="ml-1 text-xs">{mark}</span>}
    </span>
  );
}

// A share of outcomes against the share announced: within 5 points is calibrated, within
// 10 worth watching, beyond an alert. Below the target, the ranges are too narrow (or
// p_up too sure of itself): the dangerous side, as stops and sizes rely on them.
function Coverage({
  share,
  target,
  count,
}: {
  share: number;
  target: number;
  count?: number;
}) {
  const gap = share - target;
  const text = percent(share);
  if (count !== undefined && count < MIN_POINTS) {
    return (
      <Cell grade="few" mark="" title={`only ${count} points: not graded`}>
        {text}
      </Cell>
    );
  }
  const grade: Grade =
    Math.abs(gap) <= 0.05 ? "good" : Math.abs(gap) <= 0.1 ? "watch" : "alert";
  const mark = grade === "good" ? "✓" : gap < 0 ? "↓" : "↑";
  const title =
    grade === "good"
      ? `calibrated: target ${percent(target)}`
      : `${gap < 0 ? "too low" : "too high"}: target ${percent(target)}`;
  return (
    <Cell grade={grade} mark={mark} title={title}>
      {text}
    </Cell>
  );
}

// A score against its baseline, lower is better: 2% better or more is a gain, within 2%
// a tie (no color: no edge), 2% worse or more worth watching.
function Versus({
  value,
  baseline,
  digits,
  count,
}: {
  value: number;
  baseline: number;
  digits: number;
  count?: number;
}) {
  const text = value.toFixed(digits);
  if (count !== undefined && count < MIN_POINTS) {
    return (
      <Cell grade="few" mark="" title={`only ${count} points: not graded`}>
        {text}
      </Cell>
    );
  }
  const change = value / baseline - 1;
  if (Math.abs(change) < 0.02) {
    return <span title="a tie with the baseline">{text}</span>;
  }
  return change < 0 ? (
    <Cell
      grade="good"
      mark="✓"
      title={`${percent(-change)} better than the baseline`}
    >
      {text}
    </Cell>
  ) : (
    <Cell
      grade="watch"
      mark="↑"
      title={`${percent(change)} worse than the baseline`}
    >
      {text}
    </Cell>
  );
}

function Legend() {
  return (
    <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-zinc-500">
      <span>
        <Cell grade="good" mark="✓" title="">
          ok
        </Cell>{" "}
        calibrated, or beats its baseline by 2%+
      </span>
      <span>
        <Cell grade="watch" mark="↓↑" title="">
          watch
        </Cell>{" "}
        5 to 10 points off, or 2%+ worse
      </span>
      <span>
        <Cell grade="alert" mark="↓↑" title="">
          alert
        </Cell>{" "}
        over 10 points off target
      </span>
      <span>
        ↓ too narrow / too sure · grey: under {MIN_POINTS} points, not graded
      </span>
    </p>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-zinc-500">{children}</p>;
}

function mean(values: number[]): number {
  return values.reduce((a, b) => a + b, 0) / values.length;
}

function percent(value: number): string {
  return `${(value * 100).toFixed(0)}%`;
}

function signedPercent(value: number, digits = 2): string {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value * 100).toFixed(digits)}%`;
}
