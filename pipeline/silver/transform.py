"""Generic Bronze -> Silver transform, driven by one TableConfig.

read CSV with an explicit schema -> trim / empty-to-NULL -> type -> reject unparseable rows -> dedupe on the PK
-> add business dates and audit columns -> write Parquet (silver/<table>/) and rejects (silver/_rejects/<table>/).

Bronze is read with a declared all-string schema, then cast column by column. Reading as strings first is what
lets a bad value (e.g. quantity "two") be quarantined with a reason instead of silently becoming NULL.
"""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass
from datetime import datetime

from pyspark import StorageLevel
from pyspark.sql import Column, DataFrame, SparkSession, Window
from pyspark.sql import functions as F
from pyspark.sql.types import StringType, StructField, StructType

from ..common.paths import lake_path
from ..common.report import TableStats
from .config import TableConfig

CORRUPT = "_corrupt_record"
REASON = "reject_reason"
AUDIT_COLS = ["_ingested_at", "_source_file", "_run_id"]
ROWS_PER_FILE = 500_000

INT_RE = r"^[+-]?[0-9]+$"
DEC_RE = r"^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)$"
DATE_RE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
# ISO-8601 with an explicit offset; values without one are rejected rather than guessed.
TS_RE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,9})?(Z|[+-][0-9]{2}:[0-9]{2})$"

SQL_TYPES = {
    "int": "INT",
    "money": "DECIMAL(12,2)",
    "rate": "DECIMAL(5,4)",
    "timestamp": "TIMESTAMP",
}
TYPE_LABEL = {
    "int": "an integer",
    "money": "a DECIMAL(12,2)",
    "rate": "a DECIMAL(5,4)",
    "date": "a yyyy-MM-dd date",
    "timestamp": "an ISO-8601 timestamp with offset",
    "boolean": "true/false",
}

DUPLICATE_REASON = "duplicate primary key: superseded by a newer or identical row"
MALFORMED_REASON = "malformed CSV row (wrong number of fields)"


@dataclass
class SilverOutput:
    silver: DataFrame
    rejects: DataFrame
    staged: DataFrame  # persisted intermediate; call release() when done


def raw_col(name: str) -> str:
    return f"__raw_{name}"


def bronze_schema(cfg: TableConfig) -> StructType:
    """Declared Bronze schema: every source column as STRING, plus Spark's corrupt-record column."""
    return StructType(
        [StructField(c.source, StringType(), True) for c in cfg.columns] + [StructField(CORRUPT, StringType())]
    )


def read_bronze(spark: SparkSession, cfg: TableConfig, path: str) -> DataFrame:
    """Read every CSV under bronze/<table>/ with the declared schema; a header that doesn't match it fails."""
    return (
        spark.read.schema(bronze_schema(cfg))
        .option("header", True)
        .option("enforceSchema", False)  # validate the header against the schema instead of trusting position
        .option("mode", "PERMISSIVE")
        .option("columnNameOfCorruptRecord", CORRUPT)
        .option("encoding", "UTF-8")
        .csv(path)
        .withColumn("_source_file", F.input_file_name())  # must be taken before any shuffle
    )


def _clean_string(c: Column) -> Column:
    trimmed = F.regexp_replace(c, r"^\s+|\s+$", "")
    return F.when(trimmed == "", None).otherwise(trimmed)


def _try_cast(raw: str, sql_type: str) -> Column:
    return F.expr(f"try_cast(`{raw}` AS {sql_type})")


def _typed(raw: str, type_: str) -> Column:
    """Typed value of the raw string column, NULL when it doesn't parse."""
    s = F.col(raw)
    if type_ == "string":
        return s
    if type_ == "int":
        return F.when(s.rlike(INT_RE), _try_cast(raw, "INT"))
    if type_ in ("money", "rate"):
        return F.when(s.rlike(DEC_RE), _try_cast(raw, SQL_TYPES[type_]))
    if type_ == "date":
        return F.when(s.rlike(DATE_RE), F.to_date(s, "yyyy-MM-dd"))
    if type_ == "timestamp":
        return F.when(s.rlike(TS_RE), _try_cast(raw, "TIMESTAMP"))
    if type_ == "boolean":
        low = F.lower(s)
        return F.when(low == "true", F.lit(True)).when(low == "false", F.lit(False))
    raise ValueError(type_)


def stage(df: DataFrame, cfg: TableConfig) -> DataFrame:
    """Raw (trimmed) strings + typed values + a reject reason (NULL when the row is fine)."""
    raw = df.select(
        *[_clean_string(F.col(c.source)).alias(raw_col(c.name)) for c in cfg.columns],
        F.col(CORRUPT),
        F.col("_source_file"),
    )
    pk_raw = F.col(raw_col(cfg.primary_key))
    reasons = [
        F.when(F.col(CORRUPT).isNotNull(), F.lit(MALFORMED_REASON)),
        F.when(pk_raw.isNull(), F.lit(f"{cfg.primary_key}: missing primary key")),
        F.when(~pk_raw.rlike(cfg.pk_pattern), F.lit(f"{cfg.primary_key}: does not match {cfg.pk_pattern}")),
    ]
    typed = []
    for c in cfg.columns:
        value = _typed(raw_col(c.name), c.type)
        typed.append(value.alias(c.name))
        if c.type != "string":
            reasons.append(
                F.when(
                    F.col(raw_col(c.name)).isNotNull() & value.isNull(), F.lit(f"{c.name}: not {TYPE_LABEL[c.type]}")
                )
            )
    reason = F.concat_ws("; ", *reasons)
    return raw.select(
        "*",
        *typed,
        F.when(reason == "", None).otherwise(reason).alias("__reason"),
    )


def build(df: DataFrame, cfg: TableConfig, run_id: str, ingested_at: datetime, business_tz: str) -> SilverOutput:
    """Turn a Bronze DataFrame (from read_bronze) into Silver rows and rejects. Nothing is written here."""
    staged = stage(df, cfg)

    # Newest wins per key; deterministic tie-breaks so reruns pick the same row.
    order = [F.col(cfg.dedupe_by).desc_nulls_last()] if cfg.dedupe_by else []
    order += [F.col("_source_file").desc(), F.xxhash64(*[raw_col(c) for c in cfg.column_names]).desc()]
    ok = F.col("__reason").isNull()
    w = Window.partitionBy(ok, F.col(raw_col(cfg.primary_key))).orderBy(*order)
    ranked = staged.withColumn("__rn", F.row_number().over(w)).withColumn(
        "__final_reason",
        F.when(~ok, F.col("__reason")).when(F.col("__rn") > 1, F.lit(DUPLICATE_REASON)),
    )
    ranked = ranked.persist(StorageLevel.MEMORY_AND_DISK)

    audit = [
        F.lit(ingested_at.isoformat()).cast("timestamp").alias("_ingested_at"),
        F.col("_source_file"),
        F.lit(run_id).alias("_run_id"),
    ]
    events = [F.to_date(F.from_utc_timestamp(F.col(ts), business_tz)).alias(d) for ts, d in cfg.event_dates.items()]
    silver = ranked.where(F.col("__final_reason").isNull()).select(*cfg.column_names, *events, *audit)
    rejects = ranked.where(F.col("__final_reason").isNotNull()).select(
        *[F.col(raw_col(c)).alias(c) for c in cfg.column_names],
        F.col("__final_reason").alias(REASON),
        F.col(CORRUPT).alias("raw_record"),
        *audit,
    )
    return SilverOutput(silver=silver, rejects=rejects, staged=ranked)


def _files(rows: int) -> int:
    return max(1, math.ceil(rows / ROWS_PER_FILE))


def write_parquet(df: DataFrame, path: str, rows: int) -> None:
    df.coalesce(_files(rows)).write.mode("overwrite").option("compression", "snappy").parquet(path)


def run_table(
    spark: SparkSession,
    cfg: TableConfig,
    root: str,
    run_id: str,
    ingested_at: datetime,
    business_tz: str | None = None,
) -> TableStats:
    """Bronze -> Silver for one table. Overwrites silver/<table>/ and silver/_rejects/<table>/ (safe to rerun)."""
    t0 = time.perf_counter()
    business_tz = business_tz or os.environ.get("BUSINESS_TZ", "Asia/Kolkata")
    bronze = read_bronze(spark, cfg, lake_path("bronze", cfg.name, root))
    bronze_rows = bronze.count()  # counted straight off the files, independently of the Silver/rejects split
    out = build(bronze, cfg, run_id, ingested_at, business_tz)
    try:
        counts = {r["__final_reason"]: r["count"] for r in out.staged.groupBy("__final_reason").count().collect()}
        silver_rows = counts.pop(None, 0)
        rejected = sum(counts.values())
        silver_path = lake_path("silver", cfg.name, root)
        rejects_path = lake_path("silver/_rejects", cfg.name, root)
        write_parquet(out.silver, silver_path, silver_rows)
        write_parquet(out.rejects, rejects_path, rejected)
    finally:
        out.staged.unpersist()
    return TableStats(
        table=cfg.name,
        bronze_rows=bronze_rows,
        silver_rows=silver_rows,
        rejected_rows=rejected,
        reject_reasons=dict(sorted(counts.items(), key=lambda kv: -kv[1])),
        seconds=round(time.perf_counter() - t0, 1),
        output=silver_path,
        rejects_output=rejects_path,
    )
