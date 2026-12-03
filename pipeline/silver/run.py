"""Silver job CLI.

    python -m pipeline.silver.run --all
    python -m pipeline.silver.run --table orders [--table payments] [--env local|glue] [--lake-root s3://bucket]

Exit codes: 0 = no HARD failures, 1 = at least one HARD check failed, 2 = setup problem (Java, Hadoop, config).
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

from ..common.paths import lake_path, lake_root, load_env, path_exists
from ..common.report import build_report, print_summary, write_report
from ..common.spark import ENVS, SparkSetupError, get_spark
from .checks import run_checks
from .config import TableConfig, load_config
from .transform import run_table


def parse_args(argv: list[str] | None, table_names: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m pipeline.silver.run", description="Build Silver from Bronze.")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--all", action="store_true", help="every table in tables.yaml")
    which.add_argument(
        "--table",
        action="append",
        choices=table_names,
        metavar="TABLE",
        help=f"one table (repeatable): {', '.join(table_names)}",
    )
    p.add_argument("--env", choices=ENVS, default=os.environ.get("PIPELINE_ENV", "local"))
    p.add_argument(
        "--lake-root",
        "--lake_root",
        dest="lake_root",
        default=None,
        help="overrides LAKE_ROOT, e.g. ./datas or s3://<bucket>",
    )
    p.add_argument("--run-id", default=None)
    return p.parse_args(argv)


def run(
    tables: list[str] | None,
    env: str = "local",
    root: str | None = None,
    run_id: str | None = None,
    spark=None,
    cfgs: dict[str, TableConfig] | None = None,
) -> dict[str, Any]:
    """Build the given tables (None = all), run their checks, write the report. Returns the report dict."""
    cfgs = cfgs or load_config()
    selected = [t for t in cfgs if tables is None or t in tables]
    root = lake_root(root)
    spark = spark or get_spark(env, app_name="pricepulse-silver")
    started = datetime.now(UTC)
    run_id = run_id or f"silver_{started:%Y%m%dT%H%M%SZ}_{uuid.uuid4().hex[:6]}"
    business_tz = os.environ.get("BUSINESS_TZ", "Asia/Kolkata")

    print(f"Silver run {run_id}  env={env}  lake={root}  tables={len(selected)}  tz={business_tz}", flush=True)
    stats = {}
    for t in selected:
        print(f"  {t:<22}", end="", flush=True)
        s = run_table(spark, cfgs[t], root, run_id, started, business_tz)
        stats[t] = s
        print(f"{s.bronze_rows:>9,} bronze -> {s.silver_rows:>9,} silver, ", end="")
        print(f"{s.rejected_rows:,} rejected  ({s.seconds:.1f}s)", flush=True)

    # Checks read Silver back from Parquet: they validate what was written, and can use tables from earlier runs.
    frames = {}
    for t in cfgs:
        path = lake_path("silver", t, root)
        if path_exists(spark, path):
            frames[t] = spark.read.parquet(path).cache()
    print("  running checks...", flush=True)
    results = run_checks(selected, frames, cfgs, stats, started)
    for df in frames.values():
        df.unpersist()

    report = build_report("silver", run_id, started, env, root, list(stats.values()), results)
    report["report_path"] = write_report(report, root)
    print_summary(report)
    print(f"report: {report['report_path']}")
    return report


def main(argv: list[str] | None = None) -> int:
    load_env()
    try:
        cfgs = load_config()
        args = parse_args(argv, list(cfgs))
        report = run(None if args.all else args.table, args.env, args.lake_root, args.run_id)
    except SparkSetupError as e:
        print(f"setup error: {e}", file=sys.stderr)
        return 2
    return 1 if report["totals"]["hard_failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
