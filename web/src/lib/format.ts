import { config } from "./config";

const locale = config.currency === "INR" ? "en-IN" : "en-US";
const symbol =
  new Intl.NumberFormat(locale, { style: "currency", currency: config.currency, currencyDisplay: "narrowSymbol" })
    .formatToParts(0)
    .find((p) => p.type === "currency")?.value ?? config.currency;

const isInr = config.currency === "INR";

/** Whole currency units: ₹1,23,456 */
export const money = (n: number) => symbol + Math.round(n).toLocaleString(locale);

/** Two decimals: ₹1,234.50 */
export const money2 = (n: number) =>
  symbol + n.toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Large totals: ₹12.34 L / ₹1.20 Cr for INR, $1.2M otherwise. */
export function moneyBig(n: number) {
  if (isInr) {
    if (n >= 1e7) return `${symbol}${(n / 1e7).toFixed(2)} Cr`;
    if (n >= 1e5) return `${symbol}${(n / 1e5).toFixed(2)} L`;
  } else if (n >= 1e6) return `${symbol}${(n / 1e6).toFixed(2)}M`;
  return money(n);
}

/** Compact axis labels: ₹12k, ₹1.2L */
export function moneyAxis(n: number) {
  if (isInr) {
    if (n >= 1e7) return `${symbol}${(n / 1e7).toFixed(1)}Cr`;
    if (n >= 1e5) return `${symbol}${+(n / 1e5).toFixed(1)}L`;
  } else if (n >= 1e6) return `${symbol}${+(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${symbol}${+(n / 1e3).toFixed(n >= 1e4 ? 0 : 1)}k`;
  return `${symbol}${Math.round(n)}`;
}

export const int = (n: number) => Math.round(n).toLocaleString(locale);
/** "1 unit", "12 units". */
export const count = (n: number, word: string) => `${int(n)} ${word}${Math.round(n) === 1 ? "" : "s"}`;

/** Percentage change of a vs b, or null when b is zero. */
export const change = (a: number, b: number) => (b ? (a / b - 1) * 100 : null);

// ---------- dates (all arithmetic on local "YYYY-MM-DD" strings, in UTC to avoid DST drift) ----------
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const DOW_LONG = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

const d = (s: string) => new Date(s.slice(0, 10) + "T00:00:00Z");
export const addDays = (s: string, n: number) => new Date(d(s).getTime() + n * 864e5).toISOString().slice(0, 10);
export const weekday = (s: string) => DOW[d(s).getUTCDay()];
export const weekdayLong = (s: string) => DOW_LONG[d(s).getUTCDay()];
export const monthName = (s: string) => MON[d(s).getUTCMonth()];
/** "Mon 2 Nov" */
export const dayLabel = (s: string) => `${weekday(s)} ${d(s).getUTCDate()} ${monthName(s)}`;
/** "2 Nov 2026" */
export const dateLabel = (s: string) => `${d(s).getUTCDate()} ${monthName(s)} ${d(s).getUTCFullYear()}`;
/** "4 Oct – 2 Nov 2026" */
export function rangeLabel(a: string, b: string) {
  const A = d(a), B = d(b);
  const left = A.getUTCFullYear() === B.getUTCFullYear() ? `${A.getUTCDate()} ${monthName(a)}` : dateLabel(a);
  return `${left} – ${dateLabel(b)}`;
}
/** "5:41 PM" from a LocalTime */
export function clockTime(t: string) {
  const [h, m] = t.slice(11, 16).split(":").map(Number);
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h >= 12 ? "PM" : "AM"}`;
}
export const hourLabel = (h: number) => `${h % 12 || 12} ${h >= 12 ? "PM" : "AM"}`;
export { MON, DOW };
