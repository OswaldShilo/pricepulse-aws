# PricePulse

Retail data platform: raw CSVs (`datas/bronze`) → PySpark Silver (`pipeline/silver`) → Gold star schema (`pipeline/gold`) → store console (`web/`).

- **Setup (WSL/Linux, Python 3.11 + JDK 17):** `make setup` (Windows: `.\make.ps1 setup`, also needs HADOOP_HOME + winutils)
- **Run:** `make silver` then `make gold` (one table: `make silver-table T=orders`, `make gold-table T=fact_sales`); reports in `datas/_reports`
- **Test / lint:** `make test`, `make lint`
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
