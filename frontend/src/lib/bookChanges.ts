// What a cycle changed in Kelly's book, against the book before it. Each cycle's decisions
// carry the whole book the risk engine kept, mostly the same from one cycle to the next:
// the cycles page shows only what moved.

// The decision fields the book is read from (the API's Decision has them).
type Kept = {
  symbol: string;
  direction: string;
  approved_direction?: string | null;
  approved_size?: number | null;
};

export type BookChange = {
  symbol: string;
  kind: "opened" | "closed" | "flipped" | "grown" | "cut" | "held";
  from: number; // signed weights, fractions of equity: a short is negative
  to: number;
};

// The risk engine's minimum trade (backend risk.py, MIN_TRADE): a position kept as it is
// drifts with its price (5.46% to 5.41%), which is not a change.
const MIN_CHANGE = 0.02;
const TOLERANCE = 1e-9;

/** The book a cycle's decisions kept: each position's signed weight, flat ones left out.
 * Rows saved before approved_direction existed read the proposed direction. */
export function keptBook(decisions: Kept[]): Map<string, number> {
  const book = new Map<string, number>();
  for (const d of decisions) {
    const size = d.approved_size ?? 0;
    const direction = size > 0 ? (d.approved_direction ?? d.direction) : "flat";
    if (direction === "long") book.set(d.symbol, size);
    if (direction === "short") book.set(d.symbol, -size);
  }
  return book;
}

/** The changes from `before` to `after`, largest first. With no book before (the oldest
 * cycle listed), every position is "held": there is nothing to compare it with. */
export function bookChanges(
  before: Map<string, number> | null,
  after: Map<string, number>,
): BookChange[] {
  if (before === null) {
    return [...after]
      .map(([symbol, to]) => ({ symbol, kind: "held" as const, from: to, to }))
      .sort((a, b) => Math.abs(b.to) - Math.abs(a.to));
  }
  const changes: BookChange[] = [];
  for (const symbol of new Set([...before.keys(), ...after.keys()])) {
    const from = before.get(symbol) ?? 0;
    const to = after.get(symbol) ?? 0;
    if (from === 0 && to !== 0) changes.push({ symbol, kind: "opened", from, to });
    else if (from !== 0 && to === 0) changes.push({ symbol, kind: "closed", from, to });
    else if (from * to < 0) changes.push({ symbol, kind: "flipped", from, to });
    else if (Math.abs(to - from) >= MIN_CHANGE - TOLERANCE) {
      changes.push({ symbol, kind: Math.abs(to) > Math.abs(from) ? "grown" : "cut", from, to });
    }
  }
  return changes.sort((a, b) => Math.abs(b.to - b.from) - Math.abs(a.to - a.from));
}

/** "+AAPL 5%", "−XLF", "SPY 8→2.8%", "XLV −4.5%" (a short), "XLE 4→−3%" (a flip). */
export function changeLabel(c: BookChange): string {
  switch (c.kind) {
    case "opened":
      return `+${c.symbol} ${pct(c.to)}`;
    case "closed":
      return `−${c.symbol}`;
    case "held":
      return `${c.symbol} ${pct(c.to)}`;
    default:
      return `${c.symbol} ${number(c.from)}→${pct(c.to)}`;
  }
}

// 0.05 → "5%", -0.045 → "−4.5%" (a true minus sign, as in the rest of the dashboard).
function pct(weight: number): string {
  return `${number(weight)}%`;
}

function number(weight: number): string {
  const value = Number((Math.abs(weight) * 100).toFixed(1));
  return `${weight < 0 ? "−" : ""}${value}`;
}
