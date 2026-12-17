/**
 * Live adapter: API Gateway -> Python Lambda -> (S3 / Athena over the Gold star schema).
 * Each function maps 1:1 to an endpoint; the response bodies must match `../types`.
 * Endpoint list and shapes are documented in README "Live API contract".
 */
import { getAuthHeaders, getSession } from "@/lib/auth/session";
import { config } from "@/lib/config";
import type { AssistantReply, BillRequest, DataApi, InventoryReport, Overview, Receipt, SalesReport, Store, StoreId } from "../types";

/** Errors from the API carry its body: {"error": "Store not found", "detail": "ST9999 is not an active store"}. */
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly detail = "") {
    super(detail ? `${message}: ${detail}` : message);
  }
}

// An uncached request runs Athena queries and can take ~8 s; the Lambda gives up well before this.
const TIMEOUT_MS = 30_000;

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  if (!config.apiBaseUrl) throw new ApiError("NEXT_PUBLIC_API_BASE_URL is not set", 0, "set it, or NEXT_PUBLIC_USE_MOCKS=true for offline work");
  let res: Response;
  try {
    res = await fetch(`${config.apiBaseUrl}${path}`, {
      ...init,
      signal: init?.signal ?? AbortSignal.timeout(TIMEOUT_MS),
      headers: { "Content-Type": "application/json", ...(await getAuthHeaders()), ...init?.headers },
    });
  } catch (e) {
    const timedOut = e instanceof DOMException && e.name === "TimeoutError";
    throw new ApiError(timedOut ? "The API took too long to answer" : "Couldn't reach the API", 0, timedOut ? "try again in a moment" : String(e));
  }
  if (!res.ok) {
    let error = `${res.status} ${res.statusText}`.trim(), detail = "";
    try {
      const body = await res.json();
      error = body.error ?? body.message ?? error;
      detail = body.detail ?? "";
    } catch {}
    throw new ApiError(error, res.status, detail);
  }
  return res.json() as Promise<T>;
}

const s = (id: string) => `/stores/${encodeURIComponent(id)}`;

/** POST /stores/{id}/bills response (backend/transactions/handler.py). Every amount is priced by the server. */
interface BillResponse {
  invoice_no: string;
  store_id: string;
  created_at: string;
  payment_method: Receipt["payment"];
  discount_pct: number;
  lines: { product_id: string; name: string; qty: number; unit_price: number; gross: number; tax_rate: number }[];
  taxes: { rate: number; taxable: number; tax: number }[];
  items: number;
  gross_total: number;
  discount_total: number;
  tax_total: number;
  round_off: number;
  amount_payable: number;
  duplicate: boolean;
}

/** Maps the server's receipt onto the till's Receipt as is: no client-side pricing. TOTAL is the amount payable. */
const toReceipt = (r: BillResponse): Receipt => ({
  invoiceNo: r.invoice_no,
  storeId: r.store_id,
  issuedAt: r.created_at,
  cashier: getSession().name, // the API doesn't know the cashier until sign-in exists
  lines: r.lines.map((l) => ({ productId: l.product_id, name: l.name, qty: l.qty, unitPrice: l.unit_price, amount: l.gross, taxRate: l.tax_rate })),
  items: r.items,
  subtotal: r.gross_total,
  discountPct: r.discount_pct,
  discount: r.discount_total,
  taxes: r.taxes.filter((t) => t.rate > 0).map((t) => ({ rate: t.rate, amount: t.tax })),
  tax: r.tax_total,
  roundOff: r.round_off,
  total: r.amount_payable,
  payment: r.payment_method,
  duplicate: r.duplicate,
});

const createBill = async (id: StoreId, { eventId, lines, discountPct, payment }: BillRequest) =>
  toReceipt(
    await request<BillResponse>(`${s(id)}/bills`, {
      method: "POST",
      body: JSON.stringify({ event_id: eventId, lines, discountPct, payment }),
    }),
  );

export const liveApi: DataApi = {
  getSourceInfo: async () => ({ mode: "live", freshness: "Live · API Gateway", source: "pricepulse_gold · Athena" }),
  listStores: () => request<Store[]>("/stores"),
  getOverview: (id) => request<Overview>(`${s(id)}/overview`),
  getInventory: (id) => request<InventoryReport>(`${s(id)}/inventory`),
  getSalesReport: (id, period) => request<SalesReport>(`${s(id)}/sales?period=${period}`),
  createBill,
  askAssistant: (id, question) => request<AssistantReply>(`${s(id)}/assistant`, { method: "POST", body: JSON.stringify({ question }) }),
};
