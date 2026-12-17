/**
 * The one data layer pages use. NEXT_PUBLIC_USE_MOCKS picks the adapter (live API by default); callers can't tell which.
 */
import { config } from "../config";
import { demoApi } from "./demo";
import { liveApi } from "./live";
import type { DataApi } from "./types";

export const api: DataApi = config.dataMode === "live" ? liveApi : demoApi;
export type * from "./types";
