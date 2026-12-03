# PricePulse

Retail data platform: raw CSVs (`datas/bronze`) → PySpark Silver (`pipeline/silver`) → Gold (planned) → store console (`web/`).

- **Setup (WSL/Linux, Python 3.11 + JDK 17):** `make setup` (Windows: `.\make.ps1 setup`, also needs HADOOP_HOME + winutils)
- **Run Silver:** `make silver` or `make silver-table T=orders` → `datas/silver`, rejects in `datas/silver/_rejects`, report in `datas/_reports`
- **Test / lint:** `make test`, `make lint`
- **Config:** copy `.env.example` to `.env` (`LAKE_ROOT` local path or `s3://…`); no secrets in the repo
- **Rules:** table definitions in `pipeline/silver/tables.yaml`, data-quality checks in `pipeline/silver/checks.py`, Gold plan in `pipeline/gold/README.md`
- **Glue:** zip `pipeline/`, entry `pipeline/glue_entry/silver_job.py`, args `--table all --lake_root s3://…`, `--additional-python-modules pyyaml`
- **Console:** `cd web && npm install && npm run dev` (demo data from `npm run seed`); see `web/README.md`
