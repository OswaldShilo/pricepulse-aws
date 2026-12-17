"""Gold job CLI.

    python -m pipeline.gold.run --all
    python -m pipeline.gold.run --table fact_sales [--table dim_stores] [--env local|glue] [--lake-root s3://bucket]

Reads Silver, writes gold/<table>/ (Parquet, overwrite, so reruns are safe), runs the checks and writes
<lake_root>/_reports/gold_<timestamp>.json. Then, if no HARD check failed, refreshes the catalog snapshot the
transactions Lambda prices bills from: <lake_root>/serving/catalog/products.json (see catalog.py; --no-catalog skips).

Exit codes: 0 = no HARD failures, 1 = at least one HARD check failed, 2 = setup problem (Java, missing Silver input).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pyspark import StorageLevel
from pyspark.sql import DataFrame

from ..common.paths import lake_path, lake_root, load_env, path_exists
from ..common.report import GoldTableStats, build_report, print_summary, write_report
from ..common.spark import ENVS, SparkSetupError, get_spark
from ..silver.config import load_config
from ..silver.transform import write_parquet
from .aggregates import AGGREGATES
from .catalog import export_catalog
from .checks import run_checks
from .dims import DIMENSIONS, GoldContext
from .facts import FACTS

Builder = Callable[[GoldContext], DataFrame]

# Build order: dimensions, facts, aggregate. Each builder only reads Silver, so any subset can run on its own.
TABLES: dict[str, tuple[str, Builder]] = {
    **{name: ("dim", spec[0]) for name, spec in DIMENSIONS.items()},
    **{name: ("fact", fn) for name, fn in FACTS.items()},
    **{name: ("agg", fn) for name, fn in AGGREGATES.items()},
}


class MissingInputError(RuntimeError):
    """A Silver table Gold needs isn't there. Run the Silver job first."""


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m pipeline.gold.run", description="Build Gold from Silver.")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--all", action="store_true", help="every Gold table")
    which.add_argument(
        "--table",
        action="append",
        choices=list(TABLES),
        metavar="TABLE",
        help=f"one table (repeatable): {', '.join(TABLES)}",
    )
    p.add_argument("--env", choices=ENVS, default=os.environ.get("PIPELINE_ENV", "local"))
    p.add_argument("--lake-root", "--lake_root", dest="lake_root", default=None, help="overrides LAKE_ROOT")
    p.add_argument("--run-id", default=None)
    p.add_argument("--no-catalog", action="store_true", help="don't refresh serving/catalog/products.json")
    return p.parse_args(argv)


def _reader(spark, layer: str, root: str, strict: bool) -> Callable[[str], DataFrame | None]:
    cache: dict[str, DataFrame] = {}

    def read(table: str) -> DataFrame | None:
        if table not in cache:
            path = lake_path(layer, table, root)
            if not path_exists(spark, path):
                if strict:
                    raise MissingInputError(f"{layer} table {table!r} not found at {path}; run the Silver job first")
                return None
            cache[table] = spark.read.parquet(path)
        return cache[table]

    return read


def run(
    tables: list[str] | None,
    env: str = "local",
    root: str | None = None,
    run_id: str | None = None,
    spark=None,
    catalog: bool = True,
) -> dict[str, Any]:
    """Build the given Gold tables (None = all), run their checks, write the report. Returns the report dict."""
    selected = [t for t in TABLES if tables is None or t in tables]
    root = lake_root(root)
    spark = spark or get_spark(env, app_name="pricepulse-gold")
    started = datetime.now(UTC)
    run_id = run_id or f"gold_{started:%Y%m%dT%H%M%SZ}_{uuid.uuid4().hex[:6]}"
    business_tz = os.environ.get("BUSINESS_TZ", "Asia/Kolkata")
    silver_cfgs = load_config()
    ctx = GoldContext(spark, _reader(spark, "silver", root, strict=True), silver_cfgs, business_tz)

    print(f"Gold run {run_id}  env={env}  lake={root}  tables={len(selected)}  tz={business_tz}", flush=True)
    stats: dict[str, GoldTableStats] = {}
    for t in selected:
        kind, build = TABLES[t]
        print(f"  {t:<22}", end="", flush=True)
        t0 = time.perf_counter()
        df = build(ctx).persist(StorageLevel.MEMORY_AND_DISK)
        try:
            rows = df.count()
            path = lake_path("gold", t, root)
            write_parquet(df, path, rows)
        finally:
            df.unpersist()
        stats[t] = GoldTableStats(t, kind, rows, round(time.perf_counter() - t0, 1), path)
        print(f"{rows:>9,} rows  ({stats[t].seconds:.1f}s)", flush=True)

    # Checks read Gold back from Parquet: they validate what was written, and can use tables from earlier runs.
    read_gold = _reader(spark, "gold", root, strict=False)
    read_silver = _reader(spark, "silver", root, strict=False)
    gold = {t: df.cache() for t in TABLES if (df := read_gold(t)) is not None}
    silver = {t: df for t in silver_cfgs if (df := read_silver(t)) is not None}
    print("  running checks...", flush=True)
    results = run_checks(selected, gold, silver, stats)

    report = build_report("gold", run_id, started, env, root, list(stats.values()), results)
    if catalog and not report["totals"]["hard_failures"] and "dim_products" in gold:
        path, n = export_catalog(gold.get, root)
        report["catalog"] = {"path": path, "products": n}
        print(f"  catalog: {n:,} products -> {path}", flush=True)
    elif catalog:
        print("  catalog: not refreshed (HARD failures, or no gold/dim_products)", flush=True)
    for df in gold.values():
        df.unpersist()

    report["report_path"] = write_report(report, root)
    print_summary(report)
    print(f"report: {report['report_path']}")
    return report


def main(argv: list[str] | None = None) -> int:
    load_env()
    try:
        args = parse_args(argv)
        tables = None if args.all else args.table
        report = run(tables, args.env, args.lake_root, args.run_id, catalog=not args.no_catalog)
    except (SparkSetupError, MissingInputError) as e:
        print(f"setup error: {e}", file=sys.stderr)
        return 2
    return 1 if report["totals"]["hard_failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
