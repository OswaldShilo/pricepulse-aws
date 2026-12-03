/**
 * The one data layer pages use. NEXT_PUBLIC_DATA_MODE picks the adapter; callers can't tell which.
 */
import { config } from "../config";
import { demoApi } from "./demo";
import { liveApi } from "./live";
import type { DataApi } from "./types";

export const api: DataApi = config.dataMode === "live" ? liveApi : demoApi;
export type * from "./types";
