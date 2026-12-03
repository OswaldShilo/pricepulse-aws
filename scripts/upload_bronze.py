"""
Upload PricePulse source-aware datasets to S3 Bronze without modifying source records.
Expected input:
  input_dir/synthetic/*.csv
  input_dir/external/simulated_competitor_feed/*.csv
  input_dir/website_seed_products.json
  input_dir/website_seed_transactions.json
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


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True)
    p.add_argument("--bucket", required=True)
    p.add_argument("--region", default=os.getenv("AWS_REGION", "ap-south-1"))
    p.add_argument("--prefix", default="pricepulse/bronze")
    p.add_argument("--run-id", default=None)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    input_dir = Path(args.input)
    run_id = args.run_id or f"ingest-{uuid.uuid4().hex[:10]}"
    now = datetime.now(UTC)
    datepart = now.strftime("%Y-%m-%d")
    s3 = boto3.client("s3", region_name=args.region)
    manifest = {
        "project": "PricePulse",
        "run_id": run_id,
        "schema_version": "1.0",
        "ingestion_timestamp_utc": now.isoformat(),
        "objects": [],
    }
    candidates = []
    synth = input_dir / "synthetic"
    if synth.exists():
        candidates += [(f"synthetic/{f.name}", f, "synthetic") for f in sorted(synth.glob("*.csv"))]
    ext = input_dir / "external" / "simulated_competitor_feed"
    if ext.exists():
        candidates += [
            (f"external/simulated_competitor_feed/{f.name}", f, "simulated_competitor_feed")
            for f in sorted(ext.glob("*.csv"))
        ]
    for fname, subpath in [
        ("website_seed_products.json", "website/products"),
        ("website_seed_transactions.json", "website/orders"),
    ]:
        f = input_dir / fname
        if f.exists():
            candidates.append((f"{subpath}/{fname}", f, "website_seed"))
    if not candidates:
        raise SystemExit("No data found. Generate synthetic datasets and copy website seed JSONs into --input.")
    for relative, f, source in candidates:
        digest = sha256_file(f)
        dataset = f.stem
        size = f.stat().st_size
        key = (
            f"{args.prefix.rstrip('/')}/source={source}/dataset={dataset}"
            f"/ingestion_date={datepart}/run_id={run_id}/{f.name}"
        )
        print(f"{source:25} {size:>10,} bytes -> s3://{args.bucket}/{key}")
        if not args.dry_run:
            s3.upload_file(
                str(f),
                args.bucket,
                key,
                ExtraArgs={
                    "Metadata": {
                        "source": source,
                        "dataset": dataset,
                        "run-id": run_id,
                        "schema-version": "1.0",
                        "sha256": digest,
                    },
                    "ContentType": "application/json" if f.suffix.lower() == ".json" else "text/csv",
                },
            )
        manifest["objects"].append(
            {
                "source": source,
                "dataset": dataset,
                "input_path": relative,
                "s3_key": key,
                "size_bytes": size,
                "sha256": digest,
            }
        )
    manifest_key = (
        f"{args.prefix.rstrip('/')}/_metadata/manifests/ingestion_date={datepart}/run_id={run_id}/manifest.json"
    )
    print(f"manifest -> s3://{args.bucket}/{manifest_key}")
    if not args.dry_run:
        s3.put_object(
            Bucket=args.bucket,
            Key=manifest_key,
            Body=json.dumps(manifest, indent=2).encode(),
            ContentType="application/json",
            Metadata={"run-id": run_id, "schema-version": "1.0"},
        )
    print("Dry run complete." if args.dry_run else "Bronze upload complete.")


if __name__ == "__main__":
    main()
