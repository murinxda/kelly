// Run with `npm test` (Node's own test runner, which reads TypeScript). The notes are
// written as the backend writes them, most of them copied from the journal.
import assert from "node:assert/strict";
import { test } from "node:test";

import { explainNote, explainNotes } from "./riskNotes.ts";

test("a kept position says where it stayed and why", () => {
  assert.equal(
    explainNote("kept at +0.0546: change below 0.02"),
    "Kept at long 5.5%: the change was under 2 points, too small to trade.",
  );
  assert.equal(
    explainNote("kept at -0.0320: market closed"),
    "Kept at short 3.2%: the market was closed.",
  );
  assert.equal(
    explainNote("kept at +0.0311: change below 0.02 after the limits"),
    "Kept at long 3.1%: the change was under 2 points, too small to trade once the limits applied.",
  );
});

test("a reason alone means the position ends flat", () => {
  assert.equal(explainNote("market closed"), "Flat: the market was closed.");
  assert.equal(
    explainNote("horizon passed, p_up 0.4800 gives no edge for a long"),
    "Flat: its horizon had passed and Timestral's P(up) of 0.48 does not favour a long.",
  );
});

test("a cut names the limit", () => {
  assert.equal(
    explainNote("cut from 0.0546 to 0.0541: net exposure +0.5046 outside ±0.5"),
    "Cut from 5.5% to 5.4%: net exposure was +50.5%, beyond the ±50% limit; every long shrank in proportion.",
  );
  assert.equal(
    explainNote("cut from 0.2000 to 0.1500: at most 0.15 per symbol"),
    "Cut from 20% to 15%: at most 15% per symbol.",
  );
  assert.equal(
    explainNote("cut from 0.1500 to 0.1250: gross exposure 1.2000 above 1.0"),
    "Cut from 15% to 12.5%: gross exposure was 120%, above the 100% limit; every position shrank in proportion.",
  );
});

test("stops and refusals", () => {
  assert.equal(
    explainNote("stop at the agent's invalidation 625.76"),
    "Stop placed at Kelly's invalidation, 625.76.",
  );
  assert.equal(
    explainNote("invalidation 64.19 moved to 63.80: the forecast noise"),
    "Kelly's invalidation 64.19 sat within the forecast's usual swings: the stop moved out to 63.80.",
  );
  assert.equal(
    explainNote("invalidation 600.00 moved to 617.50: the max loss of 0.05"),
    "Stop moved from Kelly's invalidation 600.00 to 617.50: the loss is capped at 5%.",
  );
  assert.equal(
    explainNote("refused: the forecast noise reaches 58.10, 6.2% from the entry price 62.00, beyond the max loss of 5%"),
    "Refused: the forecast's usual swings reach 58.10, 6.2% from the entry price 62.00, beyond the 5% max loss.",
  );
});

test("the execution's notes lose their symbol", () => {
  assert.equal(
    explainNote("XLE: dry run, buy 51 not sent"),
    "Dry run: the order to buy 51 shares was not sent.",
  );
  assert.equal(
    explainNote("XLE: not easy to borrow, no short opened or grown"),
    "Not easy to borrow: Kelly opens or grows no short on it.",
  );
  assert.equal(
    explainNote("XLF: price moved +0.84% since the decision, beyond 0.60% (0.5 of its forecast range), opening skipped"),
    "Not opened: the price moved +0.84% since the decision, more than the 0.60% allowed.",
  );
});

test("an unknown note is shown as written", () => {
  assert.equal(explainNote("something new"), "Something new");
});

test("a decision's notes, one sentence each", () => {
  assert.deepEqual(
    explainNotes("stop at the agent's invalidation 717.45; SPY: dry run, buy 8 not sent"),
    [
      "Stop placed at Kelly's invalidation, 717.45.",
      "Dry run: the order to buy 8 shares was not sent.",
    ],
  );
  assert.deepEqual(explainNotes(null), []);
});
