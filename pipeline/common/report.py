"""Run reports: <lake>/_reports/<layer>_<timestamp>.json plus a summary table on stdout."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .dq import CheckResult
from .paths import is_remote, lake_path


@dataclass
class TableStats:
    table: str
    bronze_rows: int = 0
    silver_rows: int = 0
    rejected_rows: int = 0
    reject_reasons: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0
    output: str = ""
    rejects_output: str = ""


@dataclass
class GoldTableStats:
    table: str
    kind: str  # dim | fact | agg
    rows: int = 0
    seconds: float = 0.0
    output: str = ""


def _row_totals(tables: list[TableStats] | list[GoldTableStats]) -> dict[str, int]:
    if all(isinstance(t, GoldTableStats) for t in tables) and tables:
        return {"rows": sum(t.rows for t in tables)}
    return {
        "bronze_rows": sum(t.bronze_rows for t in tables),
        "silver_rows": sum(t.silver_rows for t in tables),
        "rejected_rows": sum(t.rejected_rows for t in tables),
    }


def build_report(
    layer: str,
    run_id: str,
    started_at: datetime,
    env: str,
    root: str,
    tables: list[TableStats] | list[GoldTableStats],
    checks: list[CheckResult],
) -> dict[str, Any]:
    hard = [c for c in checks if c.is_hard_failure]
    warns = [c for c in checks if c.is_warning]
    return {
        "layer": layer,
        "run_id": run_id,
        "env": env,
        "lake_root": root,
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "status": "failed" if hard else "passed",
        "totals": {
            **_row_totals(tables),
            "checks": len(checks),
            "hard_failures": len(hard),
            "warnings": len(warns),
            "skipped": sum(1 for c in checks if c.status.value == "skipped"),
        },
        "tables": [asdict(t) for t in tables],
        "checks": [c.to_dict() for c in checks],
    }


def write_report(report: dict[str, Any], root: str | None = None) -> str:
    """Write the report JSON next to the lake (local folder or S3) and return where it went."""
    stamp = datetime.fromisoformat(report["started_at"]).strftime("%Y%m%dT%H%M%SZ")
    target = f"{lake_path('_reports', root=root)}/{report['layer']}_{stamp}.json"
    body = json.dumps(report, indent=2, default=str)
    if is_remote(target):
        import boto3

        bucket, _, key = target.split("://", 1)[1].partition("/")
        # Glue doesn't always set AWS_REGION; fall back so the client never fails to build.
        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "ap-south-1"
        boto3.client("s3", region_name=region).put_object(
            Bucket=bucket, Key=key, Body=body.encode(), ContentType="application/json"
        )
    else:
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_text(body, encoding="utf-8")
    return target


def _table(headers: list[str], rows: Iterable[list[Any]], right: set[int]) -> str:
    rows = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]

    def fmt(cells: list[str]) -> str:
        return "  ".join(
            c.rjust(w) if i in right else c.ljust(w) for i, (c, w) in enumerate(zip(cells, widths, strict=True))
        )

    line = "  ".join("-" * w for w in widths)
    return "\n".join([fmt(headers), line, *(fmt(r) for r in rows)])


def print_summary(report: dict[str, Any]) -> None:
    checks = report["checks"]
    by_table: dict[str, dict[str, int]] = {}
    for c in checks:
        t = by_table.setdefault(c["table"], {"hard": 0, "warn": 0})
        if c["status"] == "fail":
            t["hard" if c["severity"] == "HARD" else "warn"] += 1

    tot = report["totals"]
    print()
    if "rows" in tot:  # gold
        rows = [
            [
                t["table"],
                t["kind"],
                f"{t['rows']:,}",
                by_table.get(t["table"], {}).get("hard", 0),
                by_table.get(t["table"], {}).get("warn", 0),
                f"{t['seconds']:.1f}",
            ]
            for t in report["tables"]
        ]
        rows.append(["TOTAL", "", f"{tot['rows']:,}", tot["hard_failures"], tot["warnings"], ""])
        print(_table(["table", "kind", "rows", "hard fails", "warns", "seconds"], rows, {2, 3, 4, 5}))
    else:
        _print_silver_tables(report, by_table)
    _print_checks(report)


def _print_silver_tables(report: dict[str, Any], by_table: dict[str, dict[str, int]]) -> None:
    rows = [
        [
            t["table"],
            f"{t['bronze_rows']:,}",
            f"{t['silver_rows']:,}",
            f"{t['rejected_rows']:,}",
            by_table.get(t["table"], {}).get("hard", 0),
            by_table.get(t["table"], {}).get("warn", 0),
            f"{t['seconds']:.1f}",
        ]
        for t in report["tables"]
    ]
    tot = report["totals"]
    rows.append(
        [
            "TOTAL",
            f"{tot['bronze_rows']:,}",
            f"{tot['silver_rows']:,}",
            f"{tot['rejected_rows']:,}",
            tot["hard_failures"],
            tot["warnings"],
            "",
        ]
    )
    print(_table(["table", "bronze", "silver", "rejects", "hard fails", "warns", "seconds"], rows, {1, 2, 3, 4, 5, 6}))


def _print_checks(report: dict[str, Any]) -> None:
    checks, tot = report["checks"], report["totals"]
    flagged = [c for c in checks if c["status"] == "fail"]
    if flagged:
        print()
        print(
            _table(
                ["severity", "table", "check", "rows", "rule"],
                [
                    [c["severity"], c["table"], c["name"], f"{c['failed_rows']:,}", c["description"]]
                    for c in sorted(flagged, key=lambda c: (c["severity"] != "HARD", c["table"], c["name"]))
                ],
                {3},
            )
        )
    notes = [f"{c['table']}.{c['name']}: {c['details']['info']}" for c in checks if c["details"].get("info")]
    if notes:
        print("\n" + "\n".join(notes))
    skipped = [c for c in checks if c["status"] == "skipped"]
    if skipped:
        print(f"\n{len(skipped)} check(s) skipped: " + ", ".join(f"{c['table']}.{c['name']}" for c in skipped))
    print(
        f"\n{report['layer']} run {report['run_id']}: {report['status'].upper()} "
        f"({tot['checks']} checks, {tot['hard_failures']} hard failures, {tot['warnings']} warnings)"
    )
