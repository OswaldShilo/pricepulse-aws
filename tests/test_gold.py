"""Gold layer on the fixture lake: Silver fixtures plus tests/fixtures/gold/ (a guest order with 3 lines)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from pyspark.sql import functions as F

from pipeline.gold import checks as gold_checks
from pipeline.gold.dims import DIMENSIONS, GUEST_SK, NO_PROMOTION_SK
from pipeline.gold.run import TABLES, main
from pipeline.gold.run import run as run_gold
from pipeline.silver.run import run as run_silver
from tests.conftest import FIXTURES, make_lake

pytestmark = pytest.mark.spark  # every test here starts Spark

GOLD_EXTRA = FIXTURES / "gold"


def _read(spark, root: Path, table: str) -> list[dict]:
    return [r.asDict() for r in spark.read.parquet(str(root / "gold" / table)).collect()]


def _dim_keys(spark, root: Path) -> dict[str, set]:
    out = {}
    for dim, (_, sk, nk) in DIMENSIONS.items():
        out[dim] = {(r[nk], r[sk]) for r in _read(spark, root, dim)}
    return out


@pytest.fixture(scope="module")
def gold_lake(spark, cfgs, tmp_path_factory):
    """Silver, then Gold twice. Returns (root, first report, second report, dim keys of run 1)."""
    root = make_lake(tmp_path_factory.mktemp("gold_lake"))
    for csv in GOLD_EXTRA.glob("*.csv"):
        shutil.copy(csv, root / "bronze" / csv.stem / f"{csv.stem}_gold.csv")
    run_silver(None, root=str(root), spark=spark, cfgs=cfgs, run_id="silver-test")
    first = run_gold(None, root=str(root), spark=spark, run_id="gold-test-1")
    keys_first = _dim_keys(spark, root)
    sales_first = sorted(
        (r["order_line_id"], r["product_sk"], r["customer_sk"]) for r in _read(spark, root, "fact_sales")
    )
    second = run_gold(None, root=str(root), spark=spark, run_id="gold-test-2")
    return root, first, second, keys_first, sales_first


@pytest.fixture(scope="module")
def gold(spark, gold_lake):
    root = gold_lake[0]
    return lambda table: _read(spark, root, table)


def _sk(gold, dim: str, natural_key: str):
    _, sk, nk = DIMENSIONS[dim]
    return next(r[sk] for r in gold(dim) if r[nk] == natural_key)


def test_every_table_built_and_no_hard_failures(gold_lake):
    _, report, *_ = gold_lake
    assert [t["table"] for t in report["tables"]] == list(TABLES)
    hard = [c for c in report["checks"] if c["severity"] == "HARD" and c["status"] != "pass"]
    assert hard == []
    assert report["status"] == "passed"
    assert report["report_path"].endswith(".json") and "/_reports/gold_" in report["report_path"]


def test_guest_orders_get_customer_minus_one(gold):
    orders = {r["order_id"]: r for r in gold("fact_orders_daily")}
    assert orders["ORD000000002"]["customer_sk"] == GUEST_SK  # CANCELLED guest order
    assert orders["ORD000000007"]["customer_sk"] == GUEST_SK  # COMPLETED guest order
    guest = [r for r in gold("dim_customers") if r["customer_sk"] == GUEST_SK]
    assert [(g["customer_id"], g["customer_segment"]) for g in guest] == [("GUEST", "Guest")]
    assert {r["customer_sk"] for r in gold("fact_sales") if r["order_id"] == "ORD000000007"} == {GUEST_SK}


def test_orders_without_promotion_get_zero(gold):
    orders = {r["order_id"]: r for r in gold("fact_orders_daily")}
    assert orders["ORD000000003"]["promotion_sk"] == NO_PROMOTION_SK
    assert orders["ORD000000001"]["promotion_sk"] == _sk(gold, "dim_promotions", "PROMO00001")
    none = [r for r in gold("dim_promotions") if r["promotion_sk"] == NO_PROMOTION_SK]
    assert [r["promotion_name"] for r in none] == ["No promotion"]


def test_no_null_foreign_keys(gold):
    from pipeline.gold.facts import FOREIGN_KEYS

    for table, fks in FOREIGN_KEYS.items():
        for row in gold(table):
            assert all(row[c] is not None for c in fks), (table, row)


def test_three_line_order_counts_once_in_agg(gold):
    st2 = _sk(gold, "dim_stores", "ST0002")
    row = next(r for r in gold("agg_daily_sales") if r["store_sk"] == st2 and r["date_sk"] == 20250310)
    assert row["bill_count"] == 1
    assert row["line_count"] == 3
    assert row["units_sold"] == 6
    assert float(row["line_revenue"]) == 100.0
    assert float(row["total_amount"]) == 105.0  # not 315: the order total is not repeated per line
    assert float(row["avg_bill_value"]) == 105.0


def test_date_sk_is_the_ist_business_date(gold):
    orders = {r["order_id"]: r for r in gold("fact_orders_daily")}
    # 2025-01-10T20:00Z is 2025-01-11 01:30 in India
    assert orders["ORD000000001"]["date_sk"] == 20250111
    assert orders["ORD000000001"]["order_hour_ist"] == 1
    # 2025-03-01T01:00+05:30 is 2025-02-28 in UTC but 1 March in India
    assert orders["ORD000000004"]["date_sk"] == 20250301
    assert {r["date_sk"] for r in gold("fact_sales") if r["order_id"] == "ORD000000001"} == {20250111}


def test_dim_date_covers_silver_dates(gold):
    days = {r["date_sk"]: r for r in gold("dim_date")}
    assert -1 in days
    d = days[20250111]
    assert (d["weekday_name"], d["day_of_week"], d["is_weekend"], d["quarter"]) == ("Saturday", 6, True, 1)
    assert min(k for k in days if k > 0) == 20250105  # earliest IST event date (a price change)


def test_keys_identical_across_runs(spark, gold_lake):
    root, _, _, keys_first, sales_first = gold_lake
    assert _dim_keys(spark, root) == keys_first
    sales = sorted((r["order_line_id"], r["product_sk"], r["customer_sk"]) for r in _read(spark, root, "fact_sales"))
    assert sales == sales_first


def test_fact_sales_only_completed_orders(gold):
    assert {r["order_id"] for r in gold("fact_sales")} == {"ORD000000001", "ORD000000004", "ORD000000007"}
    statuses = {r["order_id"]: r["is_sale"] for r in gold("fact_orders_daily")}
    assert statuses == {
        "ORD000000001": True,
        "ORD000000002": False,
        "ORD000000003": False,
        "ORD000000004": True,
        "ORD000000007": True,
    }


def test_quirks_are_flagged_not_dropped(gold):
    orders = {r["order_id"]: r for r in gold("fact_orders_daily")}
    assert orders["ORD000000004"]["has_payment_mismatch"] is True  # COMPLETED with a FAILED payment
    assert orders["ORD000000004"]["is_promo_out_of_window"] is True  # PROMO00002 runs in June
    assert orders["ORD000000001"]["has_payment_mismatch"] is False
    returns = {r["return_id"]: r["is_order_refunded"] for r in gold("fact_returns")}
    assert returns == {"RET000000001": False, "RET000000003": True, "RET000000004": False}
    inv = {r["snapshot_id"]: r for r in gold("fact_inventory_daily")}
    assert (inv["INV_000000000002"]["is_over_reserved"], inv["INV_000000000002"]["available_qty"]) == (True, 0)
    assert inv["INV_000000000003"]["is_out_of_stock"] is True


def test_billed_total_includes_shipping(gold):
    o = {r["order_id"]: r for r in gold("fact_orders_daily")}["ORD000000002"]
    assert float(o["billed_total_incl_shipping"]) == 52.50 + 40


def test_missing_dimension_row_fails_fk_check(spark, gold_lake):
    root = gold_lake[0]
    frames = {t: spark.read.parquet(str(root / "gold" / t)) for t in TABLES}
    frames["dim_stores"] = frames["dim_stores"].where(F.col("store_id") != "ST0002")
    results = gold_checks.run_checks(["fact_sales"], frames, {}, {})
    failed = {c.name for c in results if c.is_hard_failure}
    assert "fk_store_sk_dim_stores" in failed


def test_missing_silver_is_a_setup_error(tmp_path):
    assert main(["--all", "--lake-root", str(tmp_path)]) == 2
