"""Lake locations. LAKE_ROOT is ./datas locally and s3://<bucket> in Glue; the layout under it is the same."""

from __future__ import annotations

import os
from pathlib import Path

LAYERS = ("bronze", "silver", "gold", "_reports")
REPO_ROOT = Path(__file__).resolve().parents[2]


def load_env() -> None:
    """Load .env from the repo root for local runs. Real environment variables win; Glue doesn't need the file."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # python-dotenv is a local convenience, not needed in Glue
        return
    load_dotenv(REPO_ROOT / ".env", override=False)


def is_remote(root: str) -> bool:
    return root.startswith(("s3://", "s3a://", "s3n://"))


def lake_root(root: str | None = None) -> str:
    """The configured lake root: an s3:// URI, or a local directory made absolute (relative to the repo root)."""
    root = root or os.environ.get("LAKE_ROOT") or "./datas"
    if is_remote(root):
        return root.rstrip("/")
    p = Path(root).expanduser()
    return (p if p.is_absolute() else REPO_ROOT / p).resolve().as_posix()


def lake_path(layer: str, table: str | None = None, root: str | None = None) -> str:
    """lake_path("silver", "orders") -> <root>/silver/orders. Use a layer like "silver/_rejects" for sub-areas."""
    if layer.split("/")[0] not in LAYERS:
        raise ValueError(f"unknown layer {layer!r}; expected one of {LAYERS}")
    parts = [lake_root(root), layer.strip("/")] + ([table] if table else [])
    return "/".join(parts)


def path_exists(spark, path: str) -> bool:
    """True if a local or S3 path exists, checked through Hadoop so it works for both."""
    jvm = spark._jvm
    hpath = jvm.org.apache.hadoop.fs.Path(path)
    fs = hpath.getFileSystem(spark._jsc.hadoopConfiguration())
    return bool(fs.exists(hpath))
