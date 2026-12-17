from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pipeline.silver.transform import DUPLICATE_REASON, run_table
from tests.conftest import make_lake

pytestmark = pytest.mark.spark  # every test here starts Spark

# fixture rows per table: (bronze, silver, rejects)
EXPECTED_COUNTS = {
    "suppliers": (7, 5, 2),
    "stores": (5, 4, 1),
    "customers": (6, 4, 2),
    "products": (7, 5, 2),
    "promotions": (5, 4, 1),
    "orders": (7, 4, 3),
    "order_lines": (8, 5, 3),
    "payments": (5, 4, 1),
    "returns": (4, 3, 1),
    "inventory_snapshots": (6, 4, 2),
    "price_changes": (5, 4, 1),
}


def test_latest_version_wins(silver):
    orders = [r for r in silver("orders") if r["order_id"] == "ORD000000001"]
    assert len(orders) == 1
    assert orders[0]["order_status"] == "COMPLETED"  # updated_at 21:00 beats the 20:30 PENDING version
    stale = [r for r in silver("_rejects/orders") if r["order_id"] == "ORD000000001"]
    assert [(r["order_status"], r["reject_reason"]) for r in stale] == [("PENDING", DUPLICATE_REASON)]


def test_identical_duplicates_keep_one(silver):
    assert [r["order_line_id"] for r in silver("order_lines")].count("ORD000000002-L01") == 1
    dupes = [r for r in silver("_rejects/order_lines") if r["order_line_id"] == "ORD000000002-L01"]
    assert [r["reject_reason"] for r in dupes] == [DUPLICATE_REASON]


def test_counts_reconcile_for_every_table(built):
    _, report = built
    got = {t["table"]: (t["bronze_rows"], t["silver_rows"], t["rejected_rows"]) for t in report["tables"]}
    assert got == EXPECTED_COUNTS
    assert report["totals"]["bronze_rows"] == report["totals"]["silver_rows"] + report["totals"]["rejected_rows"]


def test_rerun_overwrites_and_gives_the_same_result(spark, cfgs, tmp_path):
    root = str(make_lake(tmp_path, {"orders"}))
    first = run_table(spark, cfgs["orders"], root, "r1", datetime.now(UTC))
    second = run_table(spark, cfgs["orders"], root, "r2", datetime.now(UTC))
    assert (first.bronze_rows, first.silver_rows, first.rejected_rows) == EXPECTED_COUNTS["orders"]
    assert (second.silver_rows, second.rejected_rows) == (first.silver_rows, first.rejected_rows)
    rows = spark.read.parquet(f"{root}/silver/orders").collect()
    assert len(rows) == 4 and {r["_run_id"] for r in rows} == {"r2"}
