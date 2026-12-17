"""Catalog snapshot for the transactions Lambda: <lake_root>/serving/catalog/products.json.

The till never sends prices the server trusts; the Lambda reprices every bill from this file. It is rebuilt from Gold
after each Gold run (pipeline.gold.run) and can be built from a local lake with scripts/export_catalog.py.

    {"schema_version": 1, "generated_at": "...Z", "currency": "INR",
     "products": [{"product_id": "PRD001010", "name": "Apples #1010", "unit_price": 111.45, "discount": 0.0,
                   "gst_rate": 0.0, "active": true, "store_prices": {"ST0007": 109.99}}]}

unit_price is the chain list price. store_prices holds the latest price change per store, the same rule the analytics
inventory query uses (COALESCE(latest new_price, list_price)), so the till and the Lambda charge the same price.
discount is a fraction off unit_price; Gold has no product-level discount yet, so it is 0.0 for every product.
Products without a valid list price or GST rate are left out: the Lambda rejects them as unknown.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

from ..common.paths import is_remote, lake_root

SCHEMA_VERSION = 1
CATALOG_KEY = "serving/catalog/products.json"
GST_RATES = (0.0, 0.05, 0.12, 0.18)


def catalog_path(root: str | None = None) -> str:
    return f"{lake_root(root)}/{CATALOG_KEY}"


def build_catalog(dim_products: DataFrame, fact_price_changes: DataFrame | None, dim_stores: DataFrame | None) -> dict:
    """The products.json document from Gold DataFrames (small: one row per product)."""
    products = (
        dim_products.where(F.col("product_sk") > 0)  # skip the Unknown member
        .where(F.col("list_price").isNotNull() & (F.col("list_price") >= 0))
        .where(F.col("tax_rate").cast("double").isin(*GST_RATES))
        .select(
            "product_id",
            "product_sk",
            F.col("product_name").alias("name"),
            F.col("list_price").cast("decimal(12,2)").alias("unit_price"),
            F.col("tax_rate").cast("decimal(5,4)").alias("gst_rate"),
            F.coalesce(F.col("is_active"), F.lit(False)).alias("active"),
        )
    )
    store_prices: dict[str, dict[str, float]] = {}
    if fact_price_changes is not None and dim_stores is not None:
        latest = Window.partitionBy("store_sk", "product_sk").orderBy(F.col("effective_timestamp").desc())
        rows = (
            fact_price_changes.where(F.col("new_price").isNotNull() & (F.col("new_price") >= 0))
            .withColumn("rn", F.row_number().over(latest))
            .where("rn = 1")
            .join(dim_stores.select("store_sk", "store_id"), "store_sk")
            .join(products.select("product_sk", "product_id"), "product_sk")
            .select("product_id", "store_id", F.col("new_price").cast("decimal(12,2)").alias("price"))
            .collect()
        )
        for r in rows:
            store_prices.setdefault(r["product_id"], {})[r["store_id"]] = float(r["price"])

    out = []
    for r in products.orderBy("product_id").collect():
        entry: dict[str, Any] = {
            "product_id": r["product_id"],
            "name": r["name"],
            "unit_price": float(r["unit_price"]),
            "discount": 0.0,
            "gst_rate": float(r["gst_rate"]),
            "active": bool(r["active"]),
        }
        if r["product_id"] in store_prices:
            entry["store_prices"] = dict(sorted(store_prices[r["product_id"]].items()))
        out.append(entry)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "currency": "INR",
        "products": out,
    }


def write_catalog(doc: dict, path: str) -> str:
    """Write the document to a local path or s3://bucket/key. Returns the path."""
    data = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    if is_remote(path):
        import boto3

        bucket, _, key = path.split("://", 1)[1].partition("/")
        boto3.client("s3").put_object(
            Bucket=bucket, Key=key, Body=data, ContentType="application/json", CacheControl="no-cache"
        )
    else:
        from pathlib import Path

        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_bytes(data)
        tmp.replace(p)  # readers never see a half-written file
    return path


def export_catalog(read_gold, root: str | None = None, path: str | None = None) -> tuple[str, int]:
    """Build from Gold (read_gold(table) -> DataFrame | None) and write. Returns (path, product count)."""
    products = read_gold("dim_products")
    if products is None:
        raise RuntimeError("gold/dim_products not found; build Gold first")
    doc = build_catalog(products, read_gold("fact_price_changes"), read_gold("dim_stores"))
    return write_catalog(doc, path or catalog_path(root)), len(doc["products"])
