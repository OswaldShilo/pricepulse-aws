# PricePulse source-aware Bronze architecture package

`datas/` is also the local data lake: `bronze/<table>/<table>.csv`, plus `silver/`, `gold/` and `_reports/`. The
data in those folders is git-ignored and the folders themselves are kept with `.gitkeep`. The helper scripts now live
in `../scripts/`, so run the commands below from the repo root. See the root README for the Silver pipeline.

This version separates the local data by origin and uploads source-aware paths to S3 Bronze.

## 1. Generate linked synthetic source data

```bash
python scripts/generate_data.py --out ./pricepulse_data --orders 100000 --seed 42
```

The generator creates:
```text
pricepulse_data/
├── synthetic/
│   ├── stores.csv
│   ├── suppliers.csv
│   ├── products.csv
│   ├── customers.csv
│   ├── promotions.csv
│   ├── orders.csv
│   ├── order_lines.csv
│   ├── payments.csv
│   ├── returns.csv
│   ├── inventory_snapshots.csv
│   ├── price_changes.csv
│   └── ...
└── external/
    └── simulated_competitor_feed/
        └── competitor_prices.csv
```

Synthetic CSVs are linked by IDs. Defects are injected for Silver-layer validation. Use `--clean-only` to create a clean reference set.

## 2. Add the website seed fixtures to the generated directory

Copy the two JSON files from this package into `pricepulse_data/`:

```powershell
Copy-Item .\website_seed_products.json .\pricepulse_data\
Copy-Item .\website_seed_transactions.json .\pricepulse_data\
```

These are starter frontend seed records. Actual browser activity does not automatically sync to S3; live ingestion later should use API Gateway/Lambda and Kinesis/Firehose.

## 3. Upload to S3 Bronze

```bash
pip install boto3
aws configure
aws sts get-caller-identity
```

Dry run:
```bash
python scripts/upload_bronze.py --input ./pricepulse_data --bucket YOUR_BUCKET --region ap-south-1 --dry-run
```

Upload:
```bash
python scripts/upload_bronze.py --input ./pricepulse_data --bucket YOUR_BUCKET --region ap-south-1 --run-id capstone-seed-v1
```

## 4. S3 layout

```text
s3://YOUR_BUCKET/pricepulse/bronze/
├── source=synthetic/
│   └── dataset=orders/ingestion_date=YYYY-MM-DD/run_id=.../orders.csv
├── source=simulated_competitor_feed/
│   └── dataset=competitor_prices/ingestion_date=.../run_id=.../competitor_prices.csv
├── source=website_seed/
│   ├── dataset=website_seed_products/...
│   └── dataset=website_seed_transactions/...
└── _metadata/manifests/ingestion_date=.../run_id=.../manifest.json
```

## Classification rule
- `website_seed`: initial sample records associated with the frontend.
- `synthetic`: generated historical retail data (not actual app activity).
- `simulated_competitor_feed`: simulated external data. It is **not real competitor data**.
- `external`: reserve for future real/sourced external files such as legitimate competitor feeds or supplier feeds.
- `_metadata`: ingestion manifests.

Bronze retains the source files unchanged. Glue/Silver later validates schemas, types, duplicates, referential integrity, and business rules. Invalid records should be quarantined with a reason and lineage metadata rather than silently deleted.

## Security
Use AWS CLI credentials / IAM Identity Center / a role. Never hardcode keys. Grant `s3:PutObject` only to the required bucket/prefix. No AWS credentials belong in Vercel browser code.
