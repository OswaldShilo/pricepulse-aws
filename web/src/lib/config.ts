/**
 * All runtime configuration comes from NEXT_PUBLIC_* env vars (see .env.example).
 * They are inlined at build time, so each must be referenced literally.
 */
export type DataMode = "demo" | "live";

// Default is the live API. NEXT_PUBLIC_USE_MOCKS=true switches to the local seed files for offline work;
// NEXT_PUBLIC_DATA_MODE=demo is the older spelling of the same switch and still works.
const useMocks =
  (process.env.NEXT_PUBLIC_USE_MOCKS ?? "").trim().toLowerCase() === "true" ||
  (process.env.NEXT_PUBLIC_DATA_MODE ?? "").trim().toLowerCase() === "demo";

export const config = {
  dataMode: (useMocks ? "demo" : "live") as DataMode,
  apiBaseUrl: (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").trim().replace(/\/+$/, ""),
  defaultStoreId: (process.env.NEXT_PUBLIC_DEFAULT_STORE_ID ?? "ST0007").trim(),
  currency: (process.env.NEXT_PUBLIC_CURRENCY ?? "INR").trim().toUpperCase(),
};

export const isDemo = config.dataMode === "demo";
