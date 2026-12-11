// Run with `npm test` (Node's own test runner, which reads TypeScript).
import assert from "node:assert/strict";
import { test } from "node:test";

import { isStop, orderStatus } from "./orderStatus.ts";

test("a canceled order filled in part is a partial fill", () => {
  assert.equal(orderStatus("canceled", 17, 32), "partial fill");
});

test("other orders keep Alpaca's status", () => {
  assert.equal(orderStatus("canceled", 0, 32), "canceled"); // nothing filled
  assert.equal(orderStatus("filled", 32, 32), "filled");
  assert.equal(orderStatus("rejected", 0, 10), "rejected");
});

test("a stop is named stop-… in the journal, Kelly's own orders kelly-…", () => {
  assert.equal(isStop("stop-6f1c2a9e-1b2c-4d5e-8f90-123456789abc"), true);
  assert.equal(isStop("kelly-2-XLE-0-sell-79"), false);
});
