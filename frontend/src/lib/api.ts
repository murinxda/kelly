// Kelly's read-only API (backend/src/kelly/main.py, D-044), called on the server only:
// the browser never talks to the VM. Results are cached by Next (Cache Components), so the
// pages are served from the cache and the API is asked again at most once a minute.
import { cacheLife } from "next/cache";

// Locally the backend's `uvicorn` on port 8000; in production the API's public URL.
const API_URL = process.env.KELLY_API_URL ?? "http://localhost:8000";

// The shapes the API sends. Decimal prices arrive as text: turn them into numbers with
// Number() before computing with them.
export type Position = {
  symbol: string;
  qty: number; // negative for a short
  side: "long" | "short";
  market_value: number; // signed
  unrealized_pl: number | null;
};

export type RestingStop = {
  order_id: string;
  qty: number;
  side: "buy" | "sell";
  trail_percent: number;
};

export type Decision = {
  id: number;
  cycle_id: number;
  symbol: string;
  direction: "long" | "short" | "flat"; // what the LLM proposed
  size: number;
  confidence: number;
  rationale: string;
  thesis: string | null;
  invalidation: string | null;
  target: string | null;
  horizon_hours: number | null;
  approved_size: number | null;
  approved_direction: "long" | "short" | "flat" | null; // what the risk engine kept
  risk_note: string | null;
  expires_at: string | null;
};

export type Portfolio = {
  equity: number;
  gross: number;
  net: number;
  max_gross: number;
  max_net: number;
  positions: { position: Position; stop: RestingStop | null; thesis: Decision | null }[];
};

export type CycleStatus = "running" | "done" | "dry_run" | "failed" | "failed_after_orders";

export type CycleSummary = {
  id: number;
  started_at: string;
  finished_at: string | null;
  status: CycleStatus;
  error: string | null;
  equity: number | null;
  decisions: Decision[];
};

export type Fill = { id: number; filled_at: string; qty: number; price: string };

export type TradeOrder = {
  id: number;
  client_order_id: string;
  symbol: string;
  side: "buy" | "sell";
  qty: number;
  limit_price: string | null;
  alpaca_id: string | null;
  status: string;
};

export type CycleDetail = {
  cycle: Omit<CycleSummary, "equity" | "decisions"> & {
    inputs: Record<string, unknown>;
    prompt: string | null;
    llm_output: Record<string, unknown> | null;
  };
  decisions: Decision[];
  orders: { order: TradeOrder; fills: Fill[] }[];
};

// A failed call is a value, not a thrown error: errors lose their details when they cross
// a cached function, and `next build` in CI has no API to call. The page shows what failed.
export type Result<T> = { ok: true; data: T } | { ok: false; error: string };

async function get<T>(path: string): Promise<Result<T>> {
  try {
    const response = await fetch(`${API_URL}${path}`);
    if (!response.ok) {
      return { ok: false, error: `${path}: HTTP ${response.status}` };
    }
    return { ok: true, data: (await response.json()) as T };
  } catch (error) {
    return { ok: false, error: `${path}: ${(error as Error).message}` };
  }
}

// The book moves between cycles (prices, triggered stops): refreshed every minute.
export async function getPortfolio(): Promise<Result<Portfolio>> {
  "use cache";
  cacheLife("minutes");
  return get<Portfolio>("/portfolio");
}

// Three cycles a day: a minute is fresh enough to see one finish.
export async function getCycles(): Promise<Result<CycleSummary[]>> {
  "use cache";
  cacheLife("minutes");
  return get<CycleSummary[]>("/cycles");
}

export async function getCycle(id: number): Promise<Result<CycleDetail>> {
  "use cache";
  cacheLife("minutes");
  return get<CycleDetail>(`/cycles/${id}`);
}
