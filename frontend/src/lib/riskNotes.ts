// The risk engine's notes on a decision, in plain words. The journal keeps them as the
// backend wrote them ("kept at +0.0546: change below 0.02"), terse for logs; the cycle
// page reads them to a visitor. The formats come from backend/src/kelly/risk.py,
// execution.py and cycle.py; a note in a format not known here is shown as written.

/** One sentence per note of a decision's `risk_note` (notes joined with "; "). */
export function explainNotes(riskNote: string | null | undefined): string[] {
  return riskNote ? riskNote.split("; ").map(explainNote) : [];
}

export function explainNote(note: string): string {
  // The execution's notes start with their symbol ("XLE: dry run, buy 51 not sent").
  const text = note.replace(/^[A-Z.]+: /, "");
  let m: RegExpMatchArray | null;

  // The risk engine kept the position as it was (risk.py, hold).
  if ((m = text.match(/^kept at ([+-][\d.]+): (.*)$/))) {
    const weight = Number(m[1]);
    return `Kept at ${weight > 0 ? "long" : "short"} ${pct(Math.abs(weight))}: ${reason(m[2])}.`;
  }
  // Holding at zero writes the reason alone: the position ends flat.
  if (isReason(text)) return `Flat: ${reason(text)}.`;

  // A limit cut the size (risk.py, cut).
  if ((m = text.match(/^cut from ([\d.]+) to ([\d.]+): (.*)$/))) {
    return `Cut from ${pct(Number(m[1]))} to ${pct(Number(m[2]))}: ${limit(m[3])}.`;
  }

  // The initial stop of a new position (risk.py, initial_stop).
  if ((m = text.match(/^stop at the agent's invalidation ([\d.]+)$/))) {
    return `Stop placed at Kelly's invalidation, ${m[1]}.`;
  }
  if ((m = text.match(/^invalidation ([\d.]+) moved to ([\d.]+): the forecast noise$/))) {
    // The invalidation sat inside the forecast's noise: the stop moved out, beyond it (D-025).
    return `Kelly's invalidation ${m[1]} sat within the forecast's usual swings: the stop moved out to ${m[2]}.`;
  }
  if ((m = text.match(/^invalidation ([\d.]+) moved to ([\d.]+): the max loss of ([\d.]+)$/))) {
    return `Stop moved from Kelly's invalidation ${m[1]} to ${m[2]}: the loss is capped at ${pct(Number(m[3]))}.`;
  }
  if ((m = text.match(/^refused: the forecast noise reaches ([\d.]+), ([\d.]+%) from the entry price ([\d.]+), beyond the max loss of ([\d.]+%)$/))) {
    return `Refused: the forecast's usual swings reach ${m[1]}, ${m[2]} from the entry price ${m[3]}, beyond the ${m[4]} max loss.`;
  }
  if ((m = text.match(/^refused: stop ([\d.]+) within ([\d.]+%) of the entry price ([\d.]+)$/))) {
    return `Refused: no room for a stop, which would sit at ${m[1]}, within ${m[2]} of the entry price ${m[3]}.`;
  }

  // The orders (execution.py, cycle.py).
  if ((m = text.match(/^dry run, (buy|sell) (\d+) not sent$/))) {
    return `Dry run: the order to ${m[1]} ${m[2]} shares was not sent.`;
  }
  if (text === "not easy to borrow, no short opened or grown") {
    // Kelly's own rule (D-031): Alpaca is never asked for a symbol not easy to borrow.
    return "Not easy to borrow: Kelly opens or grows no short on it.";
  }
  if (text === "no usable live quote, opening skipped") {
    return "No usable live quote: the position was not opened.";
  }
  if ((m = text.match(/^price moved ([+-][\d.]+%) since the decision, beyond ([\d.]+%) .*, opening skipped$/))) {
    return `Not opened: the price moved ${m[1]} since the decision, more than the ${m[2]} allowed.`;
  }

  return text.charAt(0).toUpperCase() + text.slice(1);
}

// Why the risk engine kept a position (risk.py: review_book, check_direction).
const REASONS: [RegExp, (m: RegExpMatchArray) => string][] = [
  [/^market closed$/, () => "the market was closed"],
  [
    /^change below ([\d.]+)( after the limits)?$/,
    (m) =>
      `the change was under ${points(Number(m[1]))}, too small to trade${m[2] ? " once the limits applied" : ""}`,
  ],
  [
    /^(horizon passed, )?p_up ([\d.]+) gives no edge for a (long|short)$/,
    (m) =>
      `${m[1] ? "its horizon had passed and " : ""}Timestral's P(up) of ${Number(m[2]).toFixed(2)} does not favour a ${m[3]}`,
  ],
];

function isReason(text: string): boolean {
  return REASONS.some(([pattern]) => pattern.test(text));
}

function reason(text: string): string {
  for (const [pattern, say] of REASONS) {
    const m = text.match(pattern);
    if (m) return say(m);
  }
  return text;
}

// Which limit cut a size (risk.py, review_book).
function limit(text: string): string {
  let m: RegExpMatchArray | null;
  if ((m = text.match(/^at most ([\d.]+) per symbol$/))) {
    return `at most ${pct(Number(m[1]))} per symbol`;
  }
  if ((m = text.match(/^gross exposure ([\d.]+) above ([\d.]+)$/))) {
    return `gross exposure was ${pct(Number(m[1]))}, above the ${pct(Number(m[2]))} limit; every position shrank in proportion`;
  }
  if ((m = text.match(/^net exposure ([+-][\d.]+) outside ±([\d.]+)$/))) {
    const net = Number(m[1]);
    const side = net > 0 ? "long" : "short";
    return `net exposure was ${net > 0 ? "+" : "−"}${pct(Math.abs(net))}, beyond the ±${pct(Number(m[2]))} limit; every ${side} shrank in proportion`;
  }
  return text;
}

// 0.0546 → "5.5%", 0.15 → "15%".
function pct(fraction: number): string {
  return `${Number((fraction * 100).toFixed(1))}%`;
}

// 0.02 → "2 points" (of the portfolio's weight).
function points(fraction: number): string {
  return `${Number((fraction * 100).toFixed(1))} points`;
}
