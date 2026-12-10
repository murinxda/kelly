// Run with `npm test` (Node's own test runner, which reads TypeScript).
import assert from "node:assert/strict";
import { test } from "node:test";

import { orderStatus } from "./orderStatus.ts";

test("a canceled order filled in part is a partial fill", () => {
  assert.equal(orderStatus("canceled", 17, 32), "partial fill");
});

test("other orders keep Alpaca's status", () => {
  assert.equal(orderStatus("canceled", 0, 32), "canceled"); // nothing filled
  assert.equal(orderStatus("filled", 32, 32), "filled");
  assert.equal(orderStatus("rejected", 0, 10), "rejected");
});
