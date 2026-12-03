"""SparkSession factory for local runs and AWS Glue 5.0 (Spark 3.5, Python 3.11)."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from pyspark.sql import SparkSession

ENVS = ("local", "glue")


class SparkSetupError(RuntimeError):
    """The local machine is missing something Spark needs. The message says what to fix."""


def _check_local_prereqs() -> None:
    java_home = os.environ.get("JAVA_HOME")
    if not java_home:
        raise SparkSetupError(
            "JAVA_HOME is not set. Spark 3.5 needs Java 17: install a JDK 17 and point JAVA_HOME at it "
            "(see README > Setup)."
        )
    java = Path(java_home, "bin", "java.exe" if os.name == "nt" else "java")
    if not java.exists():
        raise SparkSetupError(f"JAVA_HOME={java_home} has no {java.relative_to(java_home)}. Point it at a JDK 17.")

    if os.name == "nt":
        hadoop_home = os.environ.get("HADOOP_HOME")
        if not hadoop_home:
            raise SparkSetupError(
                "Native Windows needs HADOOP_HOME with bin\\winutils.exe and bin\\hadoop.dll (Hadoop 3.3) so Spark "
                "can write files. Set it up (README > Setup > Native Windows) or run from WSL2 instead."
            )
        missing = [f for f in ("winutils.exe", "hadoop.dll") if not Path(hadoop_home, "bin", f).exists()]
        if missing:
            files = " and ".join(str(Path("bin", f)) for f in missing)
            raise SparkSetupError(f"HADOOP_HOME={hadoop_home} is missing {files}.")
        hadoop_bin = str(Path(hadoop_home, "bin"))
        if hadoop_bin.lower() not in os.environ.get("PATH", "").lower():
            os.environ["PATH"] = hadoop_bin + os.pathsep + os.environ.get("PATH", "")

    # Driver and workers must run the same interpreter (this venv), or Python UDF/worker startup fails.
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)
    # Single-machine run: bind to loopback (avoids WSL's "hostname resolves to a loopback address" warning).
    os.environ.setdefault("SPARK_LOCAL_IP", "127.0.0.1")


def get_spark(env: str = "local", app_name: str = "pricepulse") -> SparkSession:
    """Return a SparkSession.

    local: master local[*], UTC session time zone, few shuffle partitions (the data is ~63 MB).
    glue:  reuse the session Glue already started; only session-level settings are applied.
    """
    if env not in ENVS:
        raise ValueError(f"env must be one of {ENVS}, got {env!r}")

    if env == "glue":
        spark = SparkSession.builder.appName(app_name).getOrCreate()
    else:
        _check_local_prereqs()
        utc = "-Duser.timezone=UTC"
        spark = (
            SparkSession.builder.master(os.environ.get("SPARK_MASTER", "local[*]"))
            .appName(app_name)
            .config("spark.driver.memory", os.environ.get("SPARK_DRIVER_MEMORY", "2g"))
            .config("spark.driver.extraJavaOptions", utc)
            .config("spark.executor.extraJavaOptions", utc)
            .config("spark.ui.enabled", "false")
            .config("spark.ui.showConsoleProgress", "false")
            .config("spark.sql.debug.maxToStringFields", "200")
            .config("spark.sql.warehouse.dir", str(Path(tempfile.gettempdir(), "pricepulse-spark-warehouse")))
            .getOrCreate()
        )
        spark.sparkContext.setLogLevel("WARN")

    conf = spark.conf
    conf.set("spark.sql.session.timeZone", "UTC")
    conf.set(
        "spark.sql.shuffle.partitions", os.environ.get("SPARK_SHUFFLE_PARTITIONS", "8" if env == "local" else "64")
    )
    conf.set("spark.sql.parquet.compression.codec", "snappy")
    # Casting relies on try_cast returning NULL, so keep the Spark 3.5 / Glue 5.0 default explicit.
    conf.set("spark.sql.ansi.enabled", "false")
    conf.set("spark.sql.legacy.timeParserPolicy", "CORRECTED")
    return spark
