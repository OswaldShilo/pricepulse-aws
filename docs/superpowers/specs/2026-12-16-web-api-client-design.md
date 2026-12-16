# Web API Client Integration Design

## Goal

Connect the `pricepulse-shilo/web` Next.js console to the existing read-only analytics API by default, while retaining fixture-backed offline mode behind an explicit public environment flag. Preserve the API contract and make API failures and pending requests visible.

## Existing context

The console already has a typed `DataApi` interface, a demo adapter, a live adapter, and SWR hooks used by the pages. The live backend supports `GET` and `OPTIONS` only. It returns `{ "error": "...", "detail": "..." }` for errors.

The read endpoints are:

- `GET /stores`
- `GET /stores/{id}/overview`
- `GET /stores/{id}/inventory`
- `GET /stores/{id}/sales?period=week|month|quarter|year`

The overview, inventory, and sales response shapes are represented by `web/src/lib/api/types.ts` and produced by `backend/analytics/handler.py`. No response contract changes are in scope.

## Design

Keep the current typed `DataApi` and SWR page hooks. Add one shared HTTP client responsible for reading `NEXT_PUBLIC_API_BASE_URL`, composing endpoint URLs, encoding store IDs, making the four GET requests, and translating API errors into a typed error with status, error, and detail. The existing page-facing data layer selects the fixture adapter only when `NEXT_PUBLIC_USE_MOCKS` is exactly `true`; otherwise it selects the live API, including when the setting is absent.

The Sales selector passes the existing API period values unchanged: `week`, `month`, `quarter`, and `year`. Query strings and store IDs are constructed by the shared client, not separately by pages.

## Loading and errors

Continue using SWR for request state, caching, and retry. Keep existing page skeletons and make missing states explicit where they are currently hidden: the store list must expose its loading and error state instead of silently appearing as an empty list, and Billing must show a loading state while its inventory request is pending.

Display useful details from the API error shape, including `detail`, while preserving the HTTP status for handling and diagnostics. A missing store (404) and an invalid period (400) remain errors from the API; the client must not substitute data or change the contract. Retry remains available for load failures.

## Mock versus live behavior

- `NEXT_PUBLIC_USE_MOCKS=true`: retain the existing fixture-backed offline behavior.
- Missing or any value other than the exact string `true`: use the live API.
- Set `NEXT_PUBLIC_API_BASE_URL=https://arusgtlp7h.execute-api.ap-south-1.amazonaws.com` in the existing ignored `web/.env.local`, preserving unrelated local settings.
- Add `web/.env.local.example` with a placeholder API URL and the mock flag. Ensure the example is not ignored, while `.env.local` remains ignored.

In live mode, Overview, Inventory, Sales, and Billing's inventory/product view use API-backed reads. The live API does not provide billing or assistant POST routes. Keep those UI areas visible but disable the unsupported actions with a clear explanation. Do not send the POST requests or fabricate success responses. Mock mode retains current offline behavior for those actions.

## Contract gaps to report

- Competitor-price data is not populated by the API: `competitorPrice` is null and `hasCompetitorFeed` is false. The Inventory UI already hides the competitor column when the feed is absent; keep that behavior.
- Live bill creation and live assistant responses are unavailable because their endpoints are not implemented. These are unsupported actions, not missing read-response fields.
- The requested read fields otherwise match the UI's typed Overview, InventoryReport, and SalesReport needs.

## Validation

Run the app with live mode and verify that the store switcher, Overview, Inventory, Billing inventory, and Sales render data from the supplied API. Check period values, visible loading states, and surfaced API errors. Verify mock mode remains usable offline, `.env.local` is ignored, and the example file is trackable. Run the existing web lint, typecheck, and production build. Record any API fields or pages that remain unavailable rather than filling them with invented values.
