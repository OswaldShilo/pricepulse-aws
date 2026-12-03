# PricePulse Store Console

The frontend for PricePulse, a supermarket POS and analytics app. Managers see sales and stock; cashiers ring up bills.
Built with Next.js (App Router), TypeScript, Tailwind CSS v4 and hand-drawn SVG charts. The design follows
`../ref/PricePulse Store Console.html`.

```bash
npm install
cp .env.example .env.local   # demo mode by default
npm run seed                 # build public/seed/ from ../datas/bronze/ (needs `python` 3.11+; output is committed)
npm run dev                  # http://localhost:3000
```

## Pages

| Route | What it shows |
| --- | --- |
| `/` Overview | Day KPIs vs the same weekday last week, cumulative sales by hour, category donut, most sold, low-stock alerts, recent bills, "Ask PricePulse" chat |
| `/billing` Billing & POS | Product grid (search, SKU + Enter, category chips), live bill with qty, discount, GST by slab, round-off, payment method, receipt |
| `/inventory` | Stock table: sortable, searchable, category and status filters (`?status=low|out`), margin, competitor gap. Rows stack into cards on phones |
| `/sales` | Week / month / quarter / year revenue, bars per bucket, products sold, revenue by category |

## Configuration

Everything comes from `NEXT_PUBLIC_*` env vars (see `.env.example`). There is no settings screen. These values are
inlined at build time, so rebuild after changing them, and never put secrets in them.

| Variable | Meaning |
| --- | --- |
| `NEXT_PUBLIC_DATA_MODE` | `demo` (local seed files) or `live` (the API) |
| `NEXT_PUBLIC_API_BASE_URL` | API Gateway stage URL. Required for `live` |
| `NEXT_PUBLIC_DEFAULT_STORE_ID` | Store selected on first visit (default `ST0007`) |
| `NEXT_PUBLIC_CURRENCY` | ISO currency for formatting (`INR` adds lakh/crore) |

In demo mode the top bar shows a **Demo data** pill.

## Data layer

Pages only import `api` from `src/lib/api`. It picks one of two adapters that implement the same typed `DataApi`
(`src/lib/api/types.ts`):

- `demo/`: reads `public/seed/*.json` and does the aggregation in the browser. Bills rung up in demo mode reduce stock
  and add to sales for the rest of the browser session.
- `live/`: plain `fetch` calls to API Gateway, with `getAuthHeaders()` added to every request.

### Demo seed (`npm run seed`)

`../scripts/build_seed.py` (Python, standard library only) reads the raw Bronze CSVs and applies Silver-style rules:
it drops rows with bad ids or values and counts them in `meta.json`, and it never invents values. Run it from here
with `npm run seed`, or from the repo root with `python scripts/build_seed.py`. Specifically:

- **Sales** use `COMPLETED` orders only. Revenue is the sum of `line_amount` (after line discounts, before GST).
  Timestamps are converted to the store's local time.
- **As-of date** is the last full trading day in the extract (**2 Nov 2026** for the current Bronze data). Demo mode treats it
  as "today" and says so on screen.
- **Stock** is the latest inventory snapshot per store × product, for active products. Low stock means
  `on_hand ≤ reorder_point`.
- **Shelf price** is the list price, or the store's latest `price_changes` row if there is one.
- **Inactive stores** (ST0005, ST0015, ST0024) are left out of the store switcher.
- **Competitor prices** are optional. Bronze has no `competitor_prices` table yet, so that column shows "—". The
  script picks up `../datas/bronze/competitor_prices/competitor_prices.csv` once it exists, or pass the generator's
  simulated feed: `npm run seed -- --competitors path/to/competitor_prices.csv`.

## Live API contract

The live adapter calls these endpoints. Each response body must match the type in `src/lib/api/types.ts`.

| Method & path | Returns |
| --- | --- |
| `GET /stores` | `Store[]` (active stores, from `gold_dim_stores`) |
| `GET /stores/{id}/overview` | `Overview` |
| `GET /stores/{id}/inventory` | `InventoryReport` |
| `GET /stores/{id}/sales?period=week\|month\|quarter\|year` | `SalesReport` |
| `POST /stores/{id}/bills` body `BillRequest` | `Receipt` (the server recomputes totals and checks stock) |
| `POST /stores/{id}/assistant` body `{ question }` | `AssistantReply` (Bedrock with Gold-table context) |

Errors should return a non-2xx status with `{ "message": "..." }`. The UI shows that message. Bill maths lives in
`src/lib/billing.ts` (discount spread across lines, then GST per product slab, then rounding to the rupee); the Lambda
should use the same rules so the till and the receipt agree.

## Auth (Cognito, later)

There is no sign-in yet. The places to wire it up are marked `AUTH`:

- `src/lib/auth/session.ts`: `getSession()` and `getAuthHeaders()`
- `src/components/providers.tsx`: wrap the app in the auth provider
- `src/app/(console)/layout.tsx`: gate the console on a signed-in user
- `src/components/shell/Sidebar.tsx`: the user block at the bottom of the sidebar

## Layout

```
../scripts/build_seed.py     Bronze CSV -> public/seed/*.json
src/app/(console)/           routes: / billing inventory sales
src/components/shell/        sidebar (top tab bar under 900px), top bar, store switcher
src/components/<page>/       one view per page
src/components/charts.tsx    SVG line, bar and donut charts
src/lib/api/                 types + demo/live adapters
src/lib/billing.ts           shared bill maths
src/lib/format.ts            currency and date helpers
```
