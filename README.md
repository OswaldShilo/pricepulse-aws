# PricePulse

Retail data platform: raw CSVs (`datas/bronze`) → PySpark Silver (`pipeline/silver`) → Gold star schema (`pipeline/gold`) → store console (`web/`).

- **Setup (WSL/Linux, Python 3.11 or 3.12 + JDK 17):** `make setup` (Windows: `.\make.ps1 setup`, also needs HADOOP_HOME + winutils)
- **Run:** `make silver` then `make gold` (one table: `make silver-table T=orders`, `make gold-table T=fact_sales`); reports in `datas/_reports`
- **Test / lint:** `make test`, `make lint`. CI (`.github/workflows/ci.yml`) runs `ruff check`, `ruff format --check` and the full `pytest` suite on Python 3.12 + JDK 17 for every push and pull request.
- **Tests without Spark (e.g. Windows without JDK 17 / HADOOP_HOME):** `pytest -m "not spark"` runs everything except the tests marked `@pytest.mark.spark` (Silver, Gold and the catalog snapshot), i.e. the Lambda and API tests. A test that uses the `spark` fixture without the mark fails collection.
- **Config:** copy `.env.example` to `.env` (`LAKE_ROOT` local path or `s3://…`); no secrets in the repo
- **Rules:** Silver in `pipeline/silver/tables.yaml` + `checks.py`; Gold model and checks in `pipeline/gold/README.md`; Athena SQL in `sql/athena/`
- **Console:** `cd web && npm install && npm run dev` (demo data from `npm run seed`); see `web/README.md`

## Running in AWS

S3 layout under the lake root `s3://<bucket>`:

```
bronze/<table>/<table>.csv     source CSVs (scripts/upload_bronze.py; run manifests in bronze/_manifest/)
silver/<table>/                Silver Parquet; silver/_rejects/<table>/ for rejected rows
gold/<table>/                  Gold Parquet: dim_*, fact_*, agg_daily_sales
_reports/                      silver_<timestamp>.json, gold_<timestamp>.json
code/                          pipeline.zip, silver_job.py, gold_job.py  (from `make build-glue`)
```

Two Glue 5.0 jobs (Spark 3.5, Python 3.11). Run Silver, then Gold.

| Job | Script | Job parameters |
| --- | --- | --- |
| Silver | `s3://<bucket>/code/silver_job.py` | `--table all` (or one table), `--lake_root s3://<bucket>` |
| Gold | `s3://<bucket>/code/gold_job.py` | `--table all` (or one table), `--lake_root s3://<bucket>` |

Both jobs: `--extra-py-files s3://<bucket>/code/pipeline.zip`. Add `--additional-python-modules pyyaml` if the
runtime lacks PyYAML. A HARD check failure or any error fails the job run. Details are in the `_reports/` JSON and
in CloudWatch (the job prints its arguments at start).

To query in Athena, register `silver/` and `gold/` as the databases `pricepulse_silver` and `pricepulse_gold`,
then use `sql/athena/`.

## Analytics API

`backend/analytics/` is a Python 3.12 Lambda (standard library + boto3) behind an API Gateway HTTP API (payload 2.0).
It runs the Athena queries in `queries.py` against `pricepulse_gold` and returns the shapes in
`web/src/lib/api/types.ts`. Every request value is validated and bound as an Athena `?` parameter. Build it with
`make build-lambda`, which writes `dist/analytics_lambda.zip` (handler.py and queries.py at the zip root).

| Route | Params | Returns | Used by |
| --- | --- | --- | --- |
| `GET /health` | none | `{"ok": true}` | checks |
| `GET /stores` | none | `Store[]` (active stores) | store switcher (every page) |
| `GET /stores/{id}/overview` | `id` = `ST` + 4 digits | `Overview` | `/` Overview, `/billing` (next invoice number) |
| `GET /stores/{id}/inventory` | `id` | `InventoryReport` | `/inventory`, `/billing` product grid, sidebar low-stock badge |
| `GET /stores/{id}/sales` | `id`, `period=week\|month\|quarter\|year` | `SalesReport` | `/sales` |
| `GET /analytics/{name}` | the query's params: `store_id` (`ST0007` or `all`), dates as `YYYY-MM-DD` | `{"name", "params", "rows"}` | ops and debugging |

`{name}` is a key of `QUERIES`: `stores`, `data_as_of`, `sales_daily`, `sales_hourly`, `sales_products`,
`recent_bills`, `bill_count`, `inventory`. Bad input gets 400, an unknown route, query or store gets 404, Athena
running past about 25 s gets 504 (the query is stopped), and a failed query gets 500. Every error body is
`{"error": "...", "detail": "..."}`. Responses carry `X-Cache: HIT|MISS` (in-memory per warm container).

Sample, `GET /stores/ST0007/inventory` (trimmed):

```json
{"storeId": "ST0007", "asOf": "2026-11-02", "hasCompetitorFeed": false,
 "items": [{"productId": "PRD000001", "sku": "SKU-000001", "name": "Basmati Rice 5kg", "category": "Staples",
            "supplier": "Acme Foods", "unit": "bag", "price": 410.0, "cost": 300.0, "taxRate": 0.05,
            "onHand": 50, "reorderPoint": 10, "status": "ok", "competitorPrice": null}]}
```

| Env var | Default | Meaning |
| --- | --- | --- |
| `ATHENA_WORKGROUP` | `pricepulse` | Workgroup (it sets the results location and the per-query scan limit) |
| `ATHENA_DATABASE` | `pricepulse_gold` | Glue database |
| `ALLOWED_ORIGINS` | empty (no CORS) | Comma-separated console origins, e.g. `http://localhost:3000,https://console.example.com` |
| `CACHE_SECONDS` | `3600` | Cache TTL; `0` turns the cache off |

Region comes from `AWS_REGION`, which the Lambda runtime sets.

Lambda console settings: runtime **Python 3.12**, handler **`handler.lambda_handler`**, memory **256 MB**, timeout
**30 s**, execution role **PricePulseAnalyticsRole** (policy: `infra/iam/analytics-lambda-policy.json`, plus
`AWSLambdaBasicExecutionRole` for logs). In API Gateway, route `GET /{proxy+}` and `OPTIONS /{proxy+}` to the
function (or the explicit routes above). Each query logs its QueryExecutionId and duration to CloudWatch.
