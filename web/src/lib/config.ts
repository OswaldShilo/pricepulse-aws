/**
 * All runtime configuration comes from NEXT_PUBLIC_* env vars (see .env.example).
 * They are inlined at build time, so each must be referenced literally.
 */
export type DataMode = "demo" | "live";

const mode = (process.env.NEXT_PUBLIC_DATA_MODE ?? "demo").trim().toLowerCase();

export const config = {
  dataMode: (mode === "live" ? "live" : "demo") as DataMode,
  apiBaseUrl: (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").trim().replace(/\/+$/, ""),
  defaultStoreId: (process.env.NEXT_PUBLIC_DEFAULT_STORE_ID ?? "ST0007").trim(),
  currency: (process.env.NEXT_PUBLIC_CURRENCY ?? "INR").trim().toUpperCase(),
};

export const isDemo = config.dataMode === "demo";
