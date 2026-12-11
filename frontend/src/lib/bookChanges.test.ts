// Run with `npm test` (Node's own test runner, which reads TypeScript).
import assert from "node:assert/strict";
import { test } from "node:test";

import { bookChanges, changeLabel, keptBook } from "./bookChanges.ts";

const book = (entries: Record<string, number>) => new Map(Object.entries(entries));

test("the kept book: signed weights, flat ones left out", () => {
  assert.deepEqual(
    keptBook([
      { symbol: "AAPL", direction: "long", approved_direction: "long", approved_size: 0.05 },
      { symbol: "XLV", direction: "short", approved_direction: "short", approved_size: 0.045 },
      // the risk engine refused a short: kept flat
      { symbol: "XLE", direction: "short", approved_direction: "flat", approved_size: 0 },
      // a row from before approved_direction: the proposed direction
      { symbol: "SPY", direction: "long", approved_direction: null, approved_size: 0.08 },
    ]),
    book({ AAPL: 0.05, XLV: -0.045, SPY: 0.08 }),
  );
});

test("opened, closed, flipped, grown and cut, largest first", () => {
  const changes = bookChanges(
    book({ SPY: 0.08, XLF: 0.1, XLE: 0.04, QQQ: 0.05 }),
    book({ SPY: 0.028, AAPL: 0.05, XLE: -0.03, QQQ: 0.075 }),
  );
  assert.deepEqual(
    changes.map((c) => [c.kind, changeLabel(c)]),
    [
      ["closed", "−XLF"],
      ["flipped", "XLE 4→−3%"],
      ["cut", "SPY 8→2.8%"],
      ["opened", "+AAPL 5%"],
      ["grown", "QQQ 5→7.5%"],
    ],
  );
});

test("a kept position drifting with its price is not a change", () => {
  // MSFT kept at 5.46%, then trimmed to 5.41% by the net limit.
  assert.deepEqual(bookChanges(book({ MSFT: 0.0546 }), book({ MSFT: 0.0541 })), []);
  // 2 points is the risk engine's minimum trade: a change.
  assert.equal(bookChanges(book({ MSFT: 0.05 }), book({ MSFT: 0.07 })).length, 1);
});

test("a short is a negative weight", () => {
  const [opened] = bookChanges(book({}), book({ XLV: -0.045 }));
  assert.equal(changeLabel(opened), "+XLV −4.5%");
  const [grown] = bookChanges(book({ XLV: -0.045 }), book({ XLV: -0.07 }));
  assert.equal(grown.kind, "grown");
  assert.equal(changeLabel(grown), "XLV −4.5→−7%");
});

test("with no book before, the positions are held, largest first", () => {
  assert.deepEqual(
    bookChanges(null, book({ XLK: 0.03, SPY: 0.08 })).map(changeLabel),
    ["SPY 8%", "XLK 3%"],
  );
});
