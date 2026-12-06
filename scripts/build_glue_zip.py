"""
Package the pipeline for AWS Glue (standard library only).

    python scripts/build_glue_zip.py

Writes:
  dist/pipeline.zip    everything under pipeline/ with "pipeline/" at the zip root  -> --extra-py-files
  dist/silver_job.py   Glue script for the Silver job
  dist/gold_job.py     Glue script for the Gold job

Then self-tests the zip in a fresh `python -I -S` interpreter whose only source of the `pipeline` package is the
zip (no repo, no editable install): it imports the Silver and Gold entry modules and loads tables.yaml from
inside the zip, which is how Glue loads them. Third-party libraries (pyspark, yaml) come from this environment's
site-packages, as they come from the Glue runtime in AWS.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import sysconfig
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "pipeline"
DIST = REPO / "dist"
ZIP = DIST / "pipeline.zip"
GLUE_SCRIPTS = ["silver_job.py", "gold_job.py"]
REQUIRED = "pipeline/silver/tables.yaml"
EXPECTED_TABLES = 11
FIXED_TIME = (1980, 1, 1, 0, 0, 0)  # same bytes on every build for the same sources

SELF_TEST = r"""
import sys
zip_path, deps = sys.argv[1], sys.argv[2:]
sys.path[:] = [zip_path] + [p for p in sys.path if p] + deps

import pipeline
assert pipeline.__file__.startswith(zip_path), f"pipeline imported from {pipeline.__file__}, not the zip"
from pipeline.silver.config import load_config
tables = load_config()
assert len(tables) == {expected}, f"expected {expected} tables, got {len(tables)}"
import pipeline.silver.run
import pipeline.gold.run
print("pipeline imported from:", pipeline.__file__)
print("tables.yaml loaded from the zip:", len(tables), "tables:", ", ".join(tables))
print("pipeline.silver.run and pipeline.gold.run import OK")
""".replace("{expected}", str(EXPECTED_TABLES))


def included(path: Path) -> bool:
    return "__pycache__" not in path.parts and path.suffix != ".pyc" and path.name != ".DS_Store"


def build_zip() -> list[str]:
    DIST.mkdir(exist_ok=True)
    files = sorted(p for p in SRC.rglob("*") if p.is_file() and included(p))
    names = []
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            name = p.relative_to(REPO).as_posix()  # forward slashes, "pipeline/..." at the root
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, p.read_bytes())
            names.append(name)
    if REQUIRED not in names:
        raise SystemExit(f"{REQUIRED} is missing from {ZIP}")
    return names


def self_test() -> str:
    paths = sysconfig.get_paths()
    deps = list(dict.fromkeys([paths["purelib"], paths["platlib"]]))  # no .pth processing, so no editable install
    r = subprocess.run(
        [sys.executable, "-I", "-S", "-c", SELF_TEST, str(ZIP), *deps],
        capture_output=True,
        text=True,
        cwd=DIST,
    )
    if r.returncode:
        raise SystemExit(f"self-test FAILED:\n{r.stdout}{r.stderr}")
    return r.stdout


def main() -> None:
    names = build_zip()
    for script in GLUE_SCRIPTS:
        shutil.copyfile(SRC / "glue_entry" / script, DIST / script)
    print(f"{ZIP.relative_to(REPO).as_posix()}  {ZIP.stat().st_size:,} bytes, {len(names)} files")
    for n in names:
        print(f"  {n}")
    for script in GLUE_SCRIPTS:
        print(f"dist/{script}  {(DIST / script).stat().st_size:,} bytes")
    print("\nself-test (python -I -S, only the zip provides `pipeline`):")
    print("  " + self_test().strip().replace("\n", "\n  "))
    print(
        "\nUpload: dist/pipeline.zip -> code/pipeline.zip, " + ", ".join(f"dist/{s} -> code/{s}" for s in GLUE_SCRIPTS)
    )


if __name__ == "__main__":
    main()
