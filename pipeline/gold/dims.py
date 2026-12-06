"""Gold dimensions, built from Silver. SCD type 1: one row per natural key with its current values.

Surrogate keys are xxhash64 of the natural key (BIGINT), so the same id gets the same key on every run, on every
machine, without a key table. Each dimension also carries special rows that facts point at instead of NULL:

    -1  Unknown       an id that isn't in the dimension (every dim); in dim_customers -1 is Guest instead
    -2  Unknown       dim_customers only: a customer_id that isn't in Silver customers
     0  No promotion  dim_promotions only: orders without a promotion

SCD type 2 would go here: add valid_from / valid_to / is_current, key on (natural key, valid_from), and have facts
look up the version current at the event date. Nothing downstream changes shape except that lookup.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pyspark.sql import Column, DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import StructField, StructType

from ..silver.config import TableConfig

UNKNOWN_SK = -1
GUEST_SK = -1
UNKNOWN_CUSTOMER_SK = -2
NO_PROMOTION_SK = 0
UNKNOWN_DATE_SK = -1


@dataclass
class GoldContext:
    spark: SparkSession
    silver: Callable[[str], DataFrame]  # Silver table name -> DataFrame (raises if it isn't built)
    silver_cfgs: dict[str, TableConfig]
    business_tz: str


def surrogate_key(col: str | Column) -> Column:
    """Deterministic BIGINT key from a natural key."""
    c = F.col(col) if isinstance(col, str) else col
    return F.xxhash64(c.cast("string"))


def date_key(col: str | Column) -> Column:
    """yyyymmdd INT from a date (the IST business date); UNKNOWN_DATE_SK when the date is NULL."""
    c = F.col(col) if isinstance(col, str) else col
    return F.coalesce(F.date_format(c, "yyyyMMdd").cast("int"), F.lit(UNKNOWN_DATE_SK))


def lookup_sk(
    df: DataFrame,
    col: str,
    parent: DataFrame,
    parent_col: str,
    sk_name: str,
    if_null: int = UNKNOWN_SK,
    if_unmatched: int = UNKNOWN_SK,
) -> DataFrame:
    """Add sk_name for df[col]: the parent's hash key when the id exists in parent, else a special row. Never NULL."""
    ids = parent.select(F.col(parent_col).alias("__id")).distinct().withColumn("__hit", F.lit(True))
    sk = (
        F.when(F.col(col).isNull(), F.lit(if_null))
        .when(F.col("__hit").isNull(), F.lit(if_unmatched))
        .otherwise(surrogate_key(col))
    )
    return (
        df.join(F.broadcast(ids), F.col(col) == F.col("__id"), "left")
        .withColumn(sk_name, sk.cast("bigint"))
        .drop("__id", "__hit")
    )


def with_special_rows(spark: SparkSession, df: DataFrame, rows: list[dict[str, Any]]) -> DataFrame:
    """Prepend fixed rows (missing columns are NULL) using the dimension's own schema."""
    schema = StructType([StructField(f.name, f.dataType, True) for f in df.schema.fields])
    special = spark.createDataFrame([tuple(r.get(f.name) for f in schema.fields) for r in rows], schema)
    return special.unionByName(df)


def _unknown(sk: str, nk: str, label_col: str, sk_value: int = UNKNOWN_SK, nk_value: str = "UNKNOWN", label="Unknown"):
    return {sk: sk_value, nk: nk_value, label_col: label}


# ---------------------------------------------------------------- dimensions


def dim_suppliers(ctx: GoldContext) -> DataFrame:
    df = ctx.silver("suppliers").select(
        surrogate_key("supplier_id").alias("supplier_sk"),
        "supplier_id",
        "supplier_name",
        "country",
        "lead_time_days",
        "payment_terms",
        "is_active",
    )
    return with_special_rows(ctx.spark, df, [_unknown("supplier_sk", "supplier_id", "supplier_name")])


def dim_products(ctx: GoldContext) -> DataFrame:
    p = lookup_sk(ctx.silver("products"), "supplier_id", ctx.silver("suppliers"), "supplier_id", "supplier_sk")
    df = p.select(
        surrogate_key("product_id").alias("product_sk"),
        "product_id",
        "sku",
        "product_name",
        "category",
        "brand",
        "supplier_sk",  # snowflake link to dim_suppliers
        "supplier_id",
        "unit_cost",
        "list_price",
        "currency",
        "tax_rate",
        "unit",
        "is_active",
        "created_at",
    )
    unknown = _unknown("product_sk", "product_id", "product_name") | {"supplier_sk": UNKNOWN_SK}
    return with_special_rows(ctx.spark, df, [unknown])


def dim_stores(ctx: GoldContext) -> DataFrame:
    df = ctx.silver("stores").select(
        surrogate_key("store_id").alias("store_sk"),
        "store_id",
        "store_name",
        "city",
        "country",
        "store_type",
        "opened_date",
        "timezone",
        "is_active",
    )
    return with_special_rows(ctx.spark, df, [_unknown("store_sk", "store_id", "store_name")])


def dim_customers(ctx: GoldContext) -> DataFrame:
    df = ctx.silver("customers").select(
        surrogate_key("customer_id").alias("customer_sk"),
        "customer_id",
        "customer_segment",
        "city",
        "country",
        "signup_date",
        "loyalty_tier",
        "is_active",
        F.col("email").isNotNull().alias("has_email"),  # the address itself stays in Silver
    )
    special = [
        _unknown("customer_sk", "customer_id", "customer_segment", GUEST_SK, "GUEST", "Guest"),
        _unknown("customer_sk", "customer_id", "customer_segment", UNKNOWN_CUSTOMER_SK),
    ]
    return with_special_rows(ctx.spark, df, special)


def dim_promotions(ctx: GoldContext) -> DataFrame:
    df = ctx.silver("promotions").select(
        surrogate_key("promotion_id").alias("promotion_sk"),
        "promotion_id",
        "promotion_name",
        "promotion_type",
        "discount_value",
        "start_date",
        "end_date",
        "channel",
        "status",
    )
    special = [
        _unknown("promotion_sk", "promotion_id", "promotion_name", NO_PROMOTION_SK, "NONE", "No promotion"),
        _unknown("promotion_sk", "promotion_id", "promotion_name"),
    ]
    return with_special_rows(ctx.spark, df, special)


def _business_date_range(ctx: GoldContext) -> tuple[dt.date, dt.date] | None:
    """Min and max IST business date over every Silver event-date column (from tables.yaml event_dates)."""
    lows, highs = [], []
    for table, cfg in ctx.silver_cfgs.items():
        for col in cfg.event_dates.values():
            r = ctx.silver(table).agg(F.min(col).alias("lo"), F.max(col).alias("hi")).first()
            if r["lo"] is not None:
                lows.append(r["lo"])
                highs.append(r["hi"])
    return (min(lows), max(highs)) if lows else None


def dim_date(ctx: GoldContext) -> DataFrame:
    """One row per day from the first to the last business date in Silver, plus -1 Unknown."""
    found = _business_date_range(ctx)
    bounds = found or (dt.date(1970, 1, 1), dt.date(1970, 1, 1))
    days = ctx.spark.range(1).select(
        F.explode(F.sequence(F.lit(bounds[0]), F.lit(bounds[1]), F.expr("INTERVAL 1 DAY"))).alias("date")
    )
    dow = ((F.dayofweek("date") + 5) % 7) + 1  # 1 = Monday ... 7 = Sunday
    df = days.select(
        date_key("date").alias("date_sk"),
        "date",
        F.dayofmonth("date").alias("day_of_month"),
        dow.alias("day_of_week"),
        F.date_format("date", "EEEE").alias("weekday_name"),
        (dow >= 6).alias("is_weekend"),
        F.weekofyear("date").alias("week_of_year"),
        F.date_trunc("week", "date").cast("date").alias("week_start"),
        F.month("date").alias("month"),
        F.date_format("date", "MMMM").alias("month_name"),
        F.date_format("date", "yyyy-MM").alias("year_month"),
        F.quarter("date").alias("quarter"),
        F.year("date").alias("year"),
    )
    if found is None:
        df = df.limit(0)
    return with_special_rows(ctx.spark, df, [{"date_sk": UNKNOWN_DATE_SK, "weekday_name": "Unknown"}])


DIMENSIONS: dict[str, tuple[Callable[[GoldContext], DataFrame], str, str]] = {
    # name: (builder, surrogate key, natural key)
    "dim_date": (dim_date, "date_sk", "date"),
    "dim_suppliers": (dim_suppliers, "supplier_sk", "supplier_id"),
    "dim_products": (dim_products, "product_sk", "product_id"),
    "dim_stores": (dim_stores, "store_sk", "store_id"),
    "dim_customers": (dim_customers, "customer_sk", "customer_id"),
    "dim_promotions": (dim_promotions, "promotion_sk", "promotion_id"),
}
