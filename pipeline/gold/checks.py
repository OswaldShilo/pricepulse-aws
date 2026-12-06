"""Gold data-quality checks. Run against Gold read back from Parquet (and Silver, for reconciliation).

HARD (fail the run): surrogate keys unique and not NULL, no NULL foreign keys, every foreign key exists in its
dimension, each fact unique at its grain, fact_sales and agg_daily_sales reconcile with Silver and with each other.
WARN: a Gold table with 0 rows. Quirk flag counts (payment mismatch, promo window, ...) are reported as info.

A check whose inputs aren't built yet is reported as skipped.
"""

from __future__ import annotations

from collections.abc import Callable

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from ..common import dq
from ..common.dq import CheckResult, Severity, Status
from ..common.report import GoldTableStats
from .dims import DIMENSIONS
from .facts import FOREIGN_KEYS, GRAIN, SALE_STATUS

HARD, WARN = Severity.HARD, Severity.WARN
MONEY_TOLERANCE = 0.01

Frames = dict[str, DataFrame]

# table -> {flag column: label} counted into the report as info
QUIRK_FLAGS = {
    "fact_orders_daily": {
        "has_payment_mismatch": "orders whose payment status disagrees",
        "is_promo_out_of_window": "promotion orders outside the promotion window",
    },
    "fact_returns": {"is_order_refunded": "returns on REFUNDED orders"},
    "fact_inventory_daily": {"is_over_reserved": "store-product-days with reserved > on hand"},
}


def _sum(df: DataFrame, col: str) -> float:
    return float(df.agg(F.sum(col)).first()[0] or 0)


def _money_equal(name: str, table: str, description: str, actual: float, expected: float) -> CheckResult:
    ok = abs(actual - expected) <= MONEY_TOLERANCE
    return CheckResult(
        name,
        table,
        HARD,
        Status.PASS if ok else Status.FAIL,
        description,
        failed_rows=0 if ok else 1,
        details={"actual": round(actual, 2), "expected": round(expected, 2), "difference": round(actual - expected, 2)},
    )


def _not_empty(table: str, rows: int) -> CheckResult:
    return CheckResult(
        "has_rows", table, WARN, Status.PASS if rows else Status.FAIL, "table is not empty", details={"rows": rows}
    )


def _needs(table: str, name: str, severity: Severity, description: str, missing: list[str]) -> CheckResult | None:
    return dq.skipped(name, table, severity, description, f"not built yet: {missing}") if missing else None


def _structure_checks(t: str, gold: Frames) -> list[CheckResult]:
    df = gold[t]
    results: list[CheckResult] = []
    if t in DIMENSIONS:
        _, sk, nk = DIMENSIONS[t]
        results += [dq.not_null(df, t, [sk]), dq.unique(df, t, [sk]), dq.unique(df, t, [nk])]
    if t in GRAIN:
        results.append(dq.unique(df, t, GRAIN[t]))
    for col, dim in FOREIGN_KEYS.get(t, {}).items():
        results.append(dq.not_null(df, t, [col]))
        rule = f"{t}.{col} -> {dim}.{col}"
        if dim not in gold:
            results.append(dq.skipped(f"fk_{col}_{dim}", t, HARD, rule, f"{dim} not built yet"))
            continue
        results.append(dq.foreign_key(df, t, col, gold[dim], dim, DIMENSIONS[dim][1], nullable=False))
    return results


def _completed(silver: Frames) -> DataFrame:
    return silver["orders"].where(F.col("order_status") == SALE_STATUS)


def _fact_sales_checks(gold: Frames, silver: Frames) -> list[CheckResult]:
    t, desc = "fact_sales", "line revenue = sum(Silver order_lines.line_amount) of COMPLETED orders (+/-0.01)"
    skip = _needs(t, "revenue_matches_silver", HARD, desc, [s for s in ("orders", "order_lines") if s not in silver])
    if skip:
        return [skip]
    lines = silver["order_lines"].join(_completed(silver).select("order_id"), "order_id")
    return [
        _money_equal("revenue_matches_silver", t, desc, _sum(gold[t], "line_amount"), _sum(lines, "line_amount")),
        dq.expect_equal(
            "rows_match_silver",
            t,
            HARD,
            "one row per Silver order line of a COMPLETED order",
            gold[t].count(),
            lines.count(),
        ),
    ]


def _fact_orders_checks(gold: Frames, silver: Frames) -> list[CheckResult]:
    t, desc = "fact_orders_daily", "one row per Silver order"
    skip = _needs(t, "rows_match_silver", HARD, desc, [s for s in ("orders",) if s not in silver])
    return [skip or dq.expect_equal("rows_match_silver", t, HARD, desc, gold[t].count(), silver["orders"].count())]


def _agg_checks(gold: Frames, silver: Frames) -> list[CheckResult]:
    t = "agg_daily_sales"
    results: list[CheckResult] = []
    desc = "sum(bill_count) = number of COMPLETED Silver orders (each order counted once)"
    skip = _needs(t, "bill_count_matches_orders", HARD, desc, [s for s in ("orders",) if s not in silver])
    results.append(
        skip
        or dq.expect_equal(
            "bill_count_matches_orders", t, HARD, desc, int(_sum(gold[t], "bill_count")), _completed(silver).count()
        )
    )
    desc = "sum(line_revenue) = fact_sales line revenue (+/-0.01)"
    skip = _needs(t, "revenue_matches_fact_sales", HARD, desc, [g for g in ("fact_sales",) if g not in gold])
    results.append(
        skip
        or _money_equal(
            "revenue_matches_fact_sales",
            t,
            desc,
            _sum(gold[t], "line_revenue"),
            _sum(gold["fact_sales"], "line_amount"),
        )
    )
    desc = "sum(total_amount) = total_amount of COMPLETED orders in fact_orders_daily (+/-0.01)"
    skip = _needs(t, "order_total_matches_orders", HARD, desc, [g for g in ("fact_orders_daily",) if g not in gold])
    results.append(
        skip
        or _money_equal(
            "order_total_matches_orders",
            t,
            desc,
            _sum(gold[t], "total_amount"),
            _sum(gold["fact_orders_daily"].where("is_sale"), "total_amount"),
        )
    )
    return results


def _quirk_info(t: str, df: DataFrame) -> CheckResult:
    flags = QUIRK_FLAGS[t]
    counts = df.agg(*[F.sum(F.col(c).cast("int")).alias(c) for c in flags]).first().asDict()
    info = "; ".join(f"{counts[c] or 0:,} {label}" for c, label in flags.items())
    return CheckResult(
        "quirk_flags",
        t,
        WARN,
        Status.PASS,
        "Silver WARN quirks kept and flagged (counts only)",
        details={**{c: counts[c] or 0 for c in flags}, "info": info},
    )


BUSINESS: dict[str, Callable[[Frames, Frames], list[CheckResult]]] = {
    "fact_sales": _fact_sales_checks,
    "fact_orders_daily": _fact_orders_checks,
    "agg_daily_sales": _agg_checks,
}


def run_checks(tables: list[str], gold: Frames, silver: Frames, stats: dict[str, GoldTableStats]) -> list[CheckResult]:
    """All checks owned by `tables`, against Gold DataFrames in `gold` (read back) and Silver in `silver`."""
    results: list[CheckResult] = []
    for t in tables:
        if t in stats:
            results.append(_not_empty(t, stats[t].rows))
        if t not in gold:
            results.append(dq.skipped("structure", t, HARD, "key, grain and foreign key checks", "not built yet"))
            continue
        results += _structure_checks(t, gold)
        if t in BUSINESS:
            results += BUSINESS[t](gold, silver)
        if t in QUIRK_FLAGS:
            results.append(_quirk_info(t, gold[t]))
    return results
