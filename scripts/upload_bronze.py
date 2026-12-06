"""
Upload source CSVs to the S3 Bronze layer without modifying them.

One object per table, in the layout the pipeline reads (pipeline/common/paths.py):
  s3://<bucket>/bronze/<table>/<table>.csv          table = the CSV file name without .csv

--input can be the generator output (synthetic/*.csv, external/**/*.csv) or a local lake's bronze/ folder
(<table>/<table>.csv); every *.csv below it is picked up. A run manifest (sizes, sha256) goes to
bronze/_manifest/<run_id>.json, outside every table folder, so Spark never reads it as data.

  python scripts/upload_bronze.py --input datas/bronze --bucket <bucket> --dry-run
"""

import argparse
import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import boto3


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def known_tables():
    """Table names from pipeline/silver/tables.yaml, or None if the pipeline package isn't importable."""
    try:
        from pipeline.silver.config import load_config
    except ImportError:
        return None
    return set(load_config())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True, help="folder containing the CSVs (searched recursively)")
    p.add_argument("--bucket", required=True)
    p.add_argument("--region", default=os.getenv("AWS_REGION", "ap-south-1"))
    p.add_argument("--prefix", default="bronze")
    p.add_argument("--run-id", default=None)
    p.add_argument("--dry-run", action="store_true", help="print the plan; upload nothing")
    args = p.parse_args()

    input_dir = Path(args.input)
    prefix = args.prefix.strip("/")
    run_id = args.run_id or f"ingest-{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"

    files = {}
    for f in sorted(input_dir.rglob("*.csv")):
        if f.stem in files:
            raise SystemExit(f"Two CSVs for table {f.stem!r}: {files[f.stem]} and {f}")
        files[f.stem] = f
    if not files:
        raise SystemExit(f"No CSV files under {input_dir}.")
    tables = known_tables()
    unknown = sorted(set(files) - tables) if tables else []
    if unknown:
        print(f"note: not in tables.yaml, Silver will ignore them: {', '.join(unknown)}")

    s3 = None if args.dry_run else boto3.client("s3", region_name=args.region)
    manifest = {"project": "PricePulse", "run_id": run_id, "uploaded_at": datetime.now(UTC).isoformat(), "objects": []}
    for table, f in files.items():
        key = f"{prefix}/{table}/{table}.csv"
        size, digest = f.stat().st_size, sha256_file(f)
        print(f"{table:22} {size:>12,} bytes -> s3://{args.bucket}/{key}")
        if s3:
            s3.upload_file(
                str(f),
                args.bucket,
                key,
                ExtraArgs={"ContentType": "text/csv", "Metadata": {"run-id": run_id, "sha256": digest}},
            )
        manifest["objects"].append({"table": table, "s3_key": key, "size_bytes": size, "sha256": digest})

    manifest_key = f"{prefix}/_manifest/{run_id}.json"
    print(f"manifest -> s3://{args.bucket}/{manifest_key}")
    if s3:
        s3.put_object(
            Bucket=args.bucket,
            Key=manifest_key,
            Body=json.dumps(manifest, indent=2).encode(),
            ContentType="application/json",
        )
    print("Dry run: nothing uploaded." if args.dry_run else "Bronze upload complete.")


if __name__ == "__main__":
    main()
