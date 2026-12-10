// Kelly's read-only API (backend/src/kelly/main.py, D-044), called on the server only:
// the browser never talks to the VM. Results are cached by Next (Cache Components), so the
// pages are served from the cache and the API is asked again at most once a minute.
import { cacheLife } from "next/cache";

// Locally the backend's `uvicorn` on port 8000; in production the API's public URL.
const API_URL = process.env.KELLY_API_URL ?? "http://localhost:8000";
// In production, the token the API asks for (D-049). Read on the server only: it never
// reaches the browser (no NEXT_PUBLIC_ prefix).
const API_TOKEN = process.env.KELLY_API_TOKEN;

// The shapes the API sends, generated from its OpenAPI schema (`npm run api-types`): the
// backend's pydantic models are the one definition. Decimal prices arrive as text: turn
// them into numbers with Number() before computing with them.
import type { CycleDetail, CycleSummary, Evaluation, OrderPage, Portfolio } from "./api-types";

export type {
  CycleDetail,
  CycleSummary,
  Decision,
  Evaluation,
  Fill,
  HeldPosition,
  OrderPage,
  OrderRow,
  Portfolio,
  Position,
  RestingStop,
  TradeOrder,
} from "./api-types";

// A failed call is a value, not a thrown error: errors lose their details when they cross
// a cached function, and `next build` in CI has no API to call. The page shows what failed.
export type Result<T> = { ok: true; data: T } | { ok: false; error: string };

async function get<T>(path: string): Promise<Result<T>> {
  try {
    const response = await fetch(`${API_URL}${path}`, {
      headers: API_TOKEN ? { Authorization: `Bearer ${API_TOKEN}` } : {},
    });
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

// Kelly's trades and the stops that filled, newest first, 50 a page (page 1 the newest).
export async function getOrders(page: number): Promise<Result<OrderPage>> {
  "use cache";
  cacheLife("minutes");
  return get<OrderPage>(`/orders?page=${page}`);
}

// Are the decisions sound (D-028, D-051 to D-053)? Recomputed from the journal by the API:
// a minute is fresh enough, and the backtest inside it is frozen anyway.
export async function getEvaluation(): Promise<Result<Evaluation>> {
  "use cache";
  cacheLife("minutes");
  return get<Evaluation>("/evaluation");
}
