"""The journal as text: a decision's change in one line (for the worker's log), and a
whole cycle to read without SQL (`python -m kelly.journal [cycle_id]`)."""

from kelly.journal.models import Cycle, Decision


def change_text(
    direction: str, size: float, approved_direction: str, approved_size: float
) -> str:
    """What was proposed and what the risk engine kept: `flat 0.0% -> short 3.2%`."""
    return f"{direction:<5} {size:6.1%} -> {approved_direction:<5} {approved_size:6.1%}"


def decision_change(d: Decision) -> str:
    """A decision's proposal and what the risk engine kept. A row saved before
    `approved_direction` existed reads the proposed direction instead."""
    return change_text(
        d.direction,
        d.size,
        d.approved_direction or d.direction,
        d.approved_size or 0.0,
    )


def cycle_text(cycle: Cycle) -> str:
    """One cycle in full, as text: to debug a cycle without writing SQL.

    Inputs, prompt, each submission with the risk engine's verdict, the decisions with
    their thesis and notes, then the orders and their fills. A cycle that failed early has
    only part of it: what is missing is left out.
    """
    lines = [
        f"Cycle {cycle.id}: {cycle.status}, started {cycle.started_at:%Y-%m-%d %H:%M:%S} UTC"
    ]
    if cycle.finished_at is not None:
        seconds = (cycle.finished_at - cycle.started_at).total_seconds()
        lines[0] += f", {seconds:.0f} s"
    if cycle.error:
        lines.append(f"Error: {cycle.error}")

    inputs = cycle.inputs
    if inputs:
        market = "open" if inputs.get("market_open") else "closed"
        expired = ", ".join(inputs.get("expired", [])) or "none"
        lines += [
            "",
            f"== Inputs: equity {inputs.get('equity', 0):.2f}, market {market}, expired: {expired}",
        ]
        for p in inputs.get("positions", []):
            lines.append(
                f"  position {p['symbol']} {p['qty']:g} shares, {p['market_value']:.2f}"
            )
        lines.append(
            f"  {'symbol':<6} {'price':>9} {'p_up':>6} {'median':>8} {'range':>7}"
        )
        for symbol, s in inputs.get("signals", {}).items():
            lines.append(
                f"  {symbol:<6} {s['price']:>9.2f} {s['p_up']:>6.3f}"
                f" {s['median_return']:>+8.2%} {s['range_width']:>7.2%}"
            )

    if cycle.prompt:
        lines += ["", "== Prompt", cycle.prompt]
    submissions = (cycle.llm_output or {}).get("submissions", [])
    for i, submission in enumerate(submissions, 1):
        lines += ["", f"== Submission {i}: proposed -> approved by the risk engine"]
        # The verdict holds the side the risk engine kept; the proposal is the target.
        proposed = {t["symbol"]: t for t in submission.get("targets", [])}
        for v in submission["verdicts"]:
            asked = proposed.get(v["symbol"], v)
            change = change_text(
                asked["direction"], v["size"], v["direction"], v["approved_size"]
            )
            lines.append(
                f"  {v['symbol']:<5} {change}  {'; '.join(v['notes'])}".rstrip()
            )

    if cycle.decisions:
        lines += ["", "== Decisions"]
    for d in cycle.decisions:
        line = f"  {d.symbol:<5} {decision_change(d)}"
        if d.direction != "flat":
            line += (
                f", confidence {d.confidence:.2f}, horizon {d.horizon_hours} h,"
                f" stop {d.invalidation}, target {d.target}"
            )
            if d.expires_at is not None:
                line += f", expires {d.expires_at:%Y-%m-%d %H:%M} UTC"
        lines.append(line)
        if d.thesis:
            lines.append(f"        thesis: {d.thesis}")
        lines.append(f"        rationale: {d.rationale}")
        if d.risk_note:
            lines.append(f"        notes: {d.risk_note}")

    if cycle.orders:
        lines += ["", "== Orders"]
    for o in cycle.orders:
        limit = f"limit {o.limit_price}" if o.limit_price is not None else "market"
        lines.append(
            f"  {o.client_order_id}: {o.side} {o.qty} {o.symbol}, {limit}, {o.status}"
        )
        for f in o.fills:
            lines.append(
                f"        filled {f.qty} at {f.price}, {f.filled_at:%H:%M:%S} UTC"
            )
    return "\n".join(lines)
