/**
 * The typed contract between the UI and the data layer. Both adapters (demo + live) implement
 * `DataApi`; pages only ever import from `@/lib/api`. The live API (API Gateway -> Lambda -> Athena
 * over the Gold star schema) must return these shapes. See README "Live API contract".
 */

export type StoreId = string;
/** Local calendar date, "YYYY-MM-DD". */
export type DateStr = string;
/** Local wall-clock timestamp in the store's timezone, "YYYY-MM-DDTHH:mm". */
export type LocalTime = string;

export interface Store {
  id: StoreId;
  /** e.g. "Chennai 07" */
  name: string;
  city: string;
  country: string;
  type: "SUPERMARKET" | "EXPRESS" | "ONLINE_FULFILLMENT" | string;
  timezone: string;
}

export type StockStatus = "ok" | "low" | "out";
export type PaymentMethod = "Cash" | "Card" | "UPI";

export interface StockItem {
  productId: string;
  sku: string;
  name: string;
  category: string;
  supplier: string;
  unit: string;
  /** Store shelf price (list price unless the store has a price change). */
  price: number;
  /** Unit cost; null when the source value failed validation. */
  cost: number | null;
  /** GST rate as a fraction, e.g. 0.05. */
  taxRate: number;
  onHand: number;
  reorderPoint: number;
  status: StockStatus;
  /** Latest competitor observation; null when there is no feed for this product. */
  competitorPrice: number | null;
}

export interface DayStats {
  revenue: number;
  bills: number;
  units: number;
}

export interface BillSummary {
  invoiceNo: string;
  time: LocalTime;
  items: number;
  payment: string;
  total: number;
}

export interface CategoryRevenue {
  category: string;
  revenue: number;
}

export interface ProductSales {
  productId: string;
  name: string;
  sku: string;
  category: string;
  units: number;
  revenue: number;
}

export interface Overview {
  storeId: StoreId;
  /** The trading day shown as "today". In demo mode this is the last full day in the seed data. */
  date: DateStr;
  /** Same weekday one week earlier. */
  compareDate: DateStr;
  /** True when `date` is the real current day (live mode), so figures are "so far". */
  isToday: boolean;
  today: DayStats;
  compare: DayStats;
  /** Cumulative item sales at the end of each hour 0..23. `today` may be shorter when the day is in progress. */
  hourly: { today: number[]; compare: number[] };
  categories: CategoryRevenue[];
  topProducts: ProductSales[];
  lowStock: { items: StockItem[]; lowCount: number; outCount: number };
  recentBills: BillSummary[];
  nextInvoiceNo: string;
}

export interface InventoryReport {
  storeId: StoreId;
  asOf: DateStr;
  items: StockItem[];
  /** False when no competitor feed is loaded, so the UI can explain the empty column. */
  hasCompetitorFeed: boolean;
}

export type SalesPeriod = "week" | "month" | "quarter" | "year";

export interface PeriodTotals {
  revenue: number;
  bills: number;
  units: number;
}

export interface SalesReport {
  storeId: StoreId;
  period: SalesPeriod;
  /** Short name, e.g. "Last 30 days" */
  name: string;
  /** Date range, e.g. "4 Oct – 2 Nov 2026" */
  label: string;
  /** What the comparison window is, e.g. "the 30 days before" */
  previousLabel: string;
  /** "day" | "week" | "month" */
  bucketUnit: string;
  current: PeriodTotals;
  previous: PeriodTotals;
  /** `label` is the short axis label; `longLabel` names the bucket on its own, e.g. "Sun 1 Nov". */
  buckets: { label: string; longLabel: string; revenue: number }[];
  products: ProductSales[];
  categories: CategoryRevenue[];
}

export interface BillLineRequest {
  productId: string;
  qty: number;
}

export interface BillRequest {
  /** One UUID per bill, made by the till and reused when the same bill is retried, so it is recorded once. */
  eventId: string;
  lines: BillLineRequest[];
  discountPct: number;
  payment: PaymentMethod;
}

export interface ReceiptLine {
  productId: string;
  name: string;
  qty: number;
  unitPrice: number;
  amount: number;
  taxRate: number;
}

export interface Receipt {
  invoiceNo: string;
  storeId: StoreId;
  issuedAt: string;
  cashier: string;
  lines: ReceiptLine[];
  items: number;
  subtotal: number;
  discountPct: number;
  discount: number;
  taxes: { rate: number; amount: number }[];
  tax: number;
  roundOff: number;
  total: number;
  payment: PaymentMethod;
  /** True when this event id was already billed: the server returned the first bill's receipt. */
  duplicate?: boolean;
}

export interface AssistantReply {
  answer: string;
  /** Gold tables the answer was drawn from. */
  sources: string[];
}

export interface DataSourceInfo {
  mode: "demo" | "live";
  /** Freshness line for the sidebar, e.g. "Seed data as of 2 Nov 2026". */
  freshness: string;
  source: string;
}

export interface DataApi {
  getSourceInfo(): Promise<DataSourceInfo>;
  listStores(): Promise<Store[]>;
  getOverview(storeId: StoreId): Promise<Overview>;
  getInventory(storeId: StoreId): Promise<InventoryReport>;
  getSalesReport(storeId: StoreId, period: SalesPeriod): Promise<SalesReport>;
  createBill(storeId: StoreId, bill: BillRequest): Promise<Receipt>;
  askAssistant(storeId: StoreId, question: string): Promise<AssistantReply>;
}
