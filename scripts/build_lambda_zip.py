"""
Package the Lambdas (standard library only).

    python scripts/build_lambda_zip.py                  # both
    python scripts/build_lambda_zip.py transactions     # or: analytics

Writes dist/analytics_lambda.zip (backend/analytics: handler.py, queries.py) and dist/transactions_lambda.zip
(backend/transactions: handler.py), each with its files at the zip root (no folders, no __pycache__), so the Lambda
handler setting is `handler.lambda_handler`. boto3 is not bundled: the Python 3.12 Lambda runtime provides it.

Then self-tests each zip in a fresh `python -I -S` interpreter whose only source of code is the zip plus the standard
library (both handlers import boto3 lazily, on first use), and prints the route list.
"""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DIST = REPO / "dist"
# name -> files in backend/<name>/, all placed at the zip root
LAMBDAS = {
    "analytics": ["handler.py", "queries.py"],
    "transactions": ["handler.py"],
}
FIXED_TIME = (1980, 1, 1, 0, 0, 0)  # same bytes on every build for the same sources

SELF_TEST = r"""
import sys
zip_path = sys.argv[1]
sys.path[:] = [zip_path] + [p for p in sys.path if p]
import handler
assert handler.__file__.startswith(zip_path), f"handler imported from {handler.__file__}, not the zip"
assert callable(handler.lambda_handler)
r = handler.lambda_handler({"rawPath": "/health", "requestContext": {"http": {"method": "GET"}}}, None)
assert r["statusCode"] == 200, r
print("handler imported from:", handler.__file__)
print("GET /health ->", r["statusCode"], r["body"])
print("routes:")
for method, path, params in handler.ROUTES:
    print(f"  {method:<7} {path:<30} {params}")
"""


def zip_path(name: str) -> Path:
    return DIST / f"{name}_lambda.zip"


def build_zip(name: str) -> Path:
    src, files, zp = REPO / "backend" / name, LAMBDAS[name], zip_path(name)
    DIST.mkdir(exist_ok=True)
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            info = zipfile.ZipInfo(f, FIXED_TIME)  # at the root: no folder prefix
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, (src / f).read_bytes())
    with zipfile.ZipFile(zp) as z:
        names = z.namelist()
    if sorted(names) != sorted(files) or any("/" in n for n in names):
        raise SystemExit(f"unexpected zip contents: {names}")
    return zp


def self_test(zp: Path) -> str:
    r = subprocess.run([sys.executable, "-I", "-S", "-c", SELF_TEST, str(zp)], capture_output=True, text=True, cwd=DIST)
    if r.returncode:
        raise SystemExit(f"self-test FAILED:\n{r.stdout}{r.stderr}")
    return r.stdout


def main(argv: list[str] | None = None) -> None:
    names = (sys.argv[1:] if argv is None else argv) or list(LAMBDAS)
    unknown = [n for n in names if n not in LAMBDAS]
    if unknown:
        raise SystemExit(f"unknown Lambda {unknown}; expected one of {list(LAMBDAS)}")
    for name in names:
        zp = build_zip(name)
        rel = zp.relative_to(REPO).as_posix()
        print(f"{rel}  {zp.stat().st_size:,} bytes")
        with zipfile.ZipFile(zp) as z:
            for i in z.infolist():
                print(f"  {i.filename}  {i.file_size:,} bytes")
        print("\nself-test (python -I -S, only the zip and the standard library):")
        print("  " + self_test(zp).strip().replace("\n", "\n  "))
        print(f"\nUpload: {rel} as the function code (runtime Python 3.12, handler handler.lambda_handler)\n")


if __name__ == "__main__":
    main()
