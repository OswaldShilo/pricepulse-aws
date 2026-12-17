"""
Build the transactions Lambda's catalog snapshot from a local Gold lake, the same file the Gold job writes.

    python scripts/export_catalog.py                          # -> datas/serving/catalog/products.json
    python scripts/export_catalog.py --upload                 # ... and upload to $CATALOG_S3_URI
    python scripts/export_catalog.py --upload s3://bucket/serving/catalog/products.json

Reads <LAKE_ROOT>/gold/{dim_products,fact_price_changes,dim_stores}. Uploading uses your AWS CLI credentials.
The Lambda caches the catalog per container: after an upload, new containers see it at once, warm ones on their next
cold start (or update the function's configuration to recycle them).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.common.paths import lake_path, lake_root, load_env, path_exists  # noqa: E402
from pipeline.common.spark import get_spark  # noqa: E402
from pipeline.gold.catalog import build_catalog, catalog_path, write_catalog  # noqa: E402

DEFAULT_S3 = "s3://pricepulse-065948378116-ap-south-1-an/serving/catalog/products.json"


def main(argv: list[str] | None = None) -> int:
    load_env()
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("--lake-root", default=None, help="overrides LAKE_ROOT (default ./datas)")
    p.add_argument("--out", default=None, help="local output file (default <lake_root>/serving/catalog/products.json)")
    p.add_argument(
        "--upload",
        nargs="?",
        const=os.environ.get("CATALOG_S3_URI", DEFAULT_S3),
        default=None,
        metavar="S3_URI",
        help=f"also upload to this s3:// URI (default $CATALOG_S3_URI or {DEFAULT_S3})",
    )
    args = p.parse_args(argv)

    root = lake_root(args.lake_root)
    spark = get_spark("local", app_name="pricepulse-export-catalog")
    try:

        def read(table: str):
            path = lake_path("gold", table, root)
            return spark.read.parquet(path) if path_exists(spark, path) else None

        products = read("dim_products")
        if products is None:
            print(f"gold/dim_products not found under {root}; run the Gold job first", file=sys.stderr)
            return 2
        doc = build_catalog(products, read("fact_price_changes"), read("dim_stores"))
    finally:
        spark.stop()

    n = len(doc["products"])
    with_store = sum(1 for x in doc["products"] if "store_prices" in x)
    out = write_catalog(doc, args.out or catalog_path(root))
    print(f"{n:,} products ({sum(x['active'] for x in doc['products']):,} active, {with_store} with store prices)")
    print(f"wrote {out}  ({Path(out).stat().st_size:,} bytes)")
    if args.upload:
        write_catalog(doc, args.upload)
        print(f"uploaded {args.upload}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
