"""Parquet readers for individual files and Spark-style output directories."""

from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq


def read_parquet(path):
    """Read parquet files directly, avoiding dataset discovery for directories."""
    path = Path(path)
    files = sorted(path.rglob("*.parquet")) if path.is_dir() else [path]
    if not files:
        raise FileNotFoundError(f"No parquet files found at {path}")

    frames = [pq.ParquetFile(file).read().to_pandas() for file in files]
    return pd.concat(frames, ignore_index=True)
