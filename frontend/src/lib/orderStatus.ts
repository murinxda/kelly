// An order's status in words, for the cycle's page and the order history.

/** Alpaca's status, except for an order filled in part: the rest is canceled after the
 * wait (D-057), and Alpaca reports the whole order "canceled" even though some of it
 * filled. */
export function orderStatus(status: string, filled: number, qty: number): string {
  return status === "canceled" && filled > 0 && filled < qty ? "partial fill" : status;
}
