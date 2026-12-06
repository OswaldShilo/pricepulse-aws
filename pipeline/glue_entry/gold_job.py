"""AWS Glue 5.0 entry point for the Gold job. The only kind of file that touches awsglue.

Job parameters:
    --table       a Gold table name (dim_*, fact_*, agg_daily_sales), or "all"
    --lake_root   s3://<bucket>   (Silver is read from <lake_root>/silver/<table>/)

Ship the pipeline package with --extra-py-files (see README > Running in AWS).
"""

import sys

from awsglue.utils import getResolvedOptions

from pipeline.gold.run import main


def glue_main() -> None:
    args = getResolvedOptions(sys.argv, ["table", "lake_root"])
    print(f"Gold job: table={args['table']} lake_root={args['lake_root']}", flush=True)
    which = ["--all"] if args["table"] in ("all", "*") else ["--table", args["table"]]
    try:
        code = main([*which, "--env", "glue", "--lake-root", args["lake_root"]])
    except Exception as e:
        print(f"Gold job FAILED: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        raise  # an uncaught exception is what marks the Glue run FAILED
    if code:
        # Fail the Glue run; the report JSON in <lake_root>/_reports/ has the details.
        raise RuntimeError(f"Gold job failed with exit code {code}; see <lake_root>/_reports/gold_*.json")


if __name__ == "__main__":
    glue_main()
