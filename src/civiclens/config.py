"""Frozen configuration loading and project paths."""
from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config" / "analysis.yaml"

DATA_RAW = PROJECT_ROOT / "data" / "raw"
DATA_PROCESSED = PROJECT_ROOT / "data" / "processed"
PRIVATE = PROJECT_ROOT / "artifacts" / "private"
REPORTS = PROJECT_ROOT / "reports"
TABLES = REPORTS / "tables"
FIGURES = REPORTS / "figures"
SQL_DIR = PROJECT_ROOT / "sql"


@lru_cache(maxsize=1)
def load_config(path: str | None = None) -> dict:
    p = Path(path) if path else CONFIG_PATH
    with open(p) as f:
        return yaml.safe_load(f)


def config_sha256(path: str | None = None) -> str:
    p = Path(path) if path else CONFIG_PATH
    return hashlib.sha256(p.read_bytes()).hexdigest()


def java_home() -> str:
    """JDK 17 used for local Spark (validated by civiclens.smoke)."""
    env = os.environ.get("CIVICLENS_JAVA_HOME")
    if env:
        return env
    brew = Path("/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home")
    if brew.exists():
        return str(brew)
    return os.environ.get("JAVA_HOME", "")


def spark_env() -> None:
    """Pin JDK 17 and the venv interpreter for Spark driver and workers.

    Smoke-test finding (2026-10-10): without PYSPARK_PYTHON, local workers
    resolved Anaconda Python 3.11 while the driver ran 3.12, which PySpark
    rejects (PYTHON_VERSION_MISMATCH).
    """
    import sys
    os.environ["JAVA_HOME"] = java_home()
    os.environ["PYSPARK_PYTHON"] = sys.executable
    os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
