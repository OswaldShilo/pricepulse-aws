/**
 * Live adapter: API Gateway -> Python Lambda -> (S3 / Athena over the Gold star schema).
 * Each function maps 1:1 to an endpoint; the response bodies must match `../types`.
 * Endpoint list and shapes are documented in README "Live API contract".
 */
import { getAuthHeaders } from "@/lib/auth/session";
import { config } from "@/lib/config";
import type { DataApi, InventoryReport, Overview, Receipt, SalesReport, Store, AssistantReply } from "../types";

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  if (!config.apiBaseUrl) throw new ApiError("NEXT_PUBLIC_API_BASE_URL is not set, but NEXT_PUBLIC_DATA_MODE is live.", 0);
  const res = await fetch(`${config.apiBaseUrl}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(await getAuthHeaders()), ...init?.headers },
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      msg = body.message ?? body.error ?? msg;
    } catch {}
    throw new ApiError(msg, res.status);
  }
  return res.json() as Promise<T>;
}

const s = (id: string) => `/stores/${encodeURIComponent(id)}`;

export const liveApi: DataApi = {
  getSourceInfo: async () => ({ mode: "live", freshness: "Live · API Gateway", source: "pricepulse_gold · Athena" }),
  listStores: () => request<Store[]>("/stores"),
  getOverview: (id) => request<Overview>(`${s(id)}/overview`),
  getInventory: (id) => request<InventoryReport>(`${s(id)}/inventory`),
  getSalesReport: (id, period) => request<SalesReport>(`${s(id)}/sales?period=${period}`),
  createBill: (id, bill) => request<Receipt>(`${s(id)}/bills`, { method: "POST", body: JSON.stringify(bill) }),
  askAssistant: (id, question) => request<AssistantReply>(`${s(id)}/assistant`, { method: "POST", body: JSON.stringify({ question }) }),
};
