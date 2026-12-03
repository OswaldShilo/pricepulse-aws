"""AWS Glue 5.0 entry point for the Silver job. The only file that touches awsglue.

Job parameters:
    --table       a table name from tables.yaml, or "all"
    --lake_root   s3://<bucket>   (Bronze is read from <lake_root>/bronze/<table>/)

Ship the pipeline package with --extra-py-files (see README > Running in AWS Glue).
"""

import sys

from awsglue.utils import getResolvedOptions

from pipeline.silver.run import main


def glue_main() -> None:
    args = getResolvedOptions(sys.argv, ["table", "lake_root"])
    which = ["--all"] if args["table"] in ("all", "*") else ["--table", args["table"]]
    code = main([*which, "--env", "glue", "--lake-root", args["lake_root"]])
    if code:
        # Fail the Glue job run; the report JSON in <lake_root>/_reports/ has the details.
        raise SystemExit(f"Silver job failed with exit code {code}")


if __name__ == "__main__":
    glue_main()
