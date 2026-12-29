"""
database.py — Opens the observation database, with rain corrected if asked.

The Tempest senses rain by vibration and can read consistently high or
low. Set the RAIN_CORRECTION environment variable to the number that
rain amounts should be multiplied by, such as 0.45 for a station that
reads 2.2 times too much. Unset means no correction.

The stored readings are never changed. A temporary view, private to the
connection, stands in front of the observations table, so every query
sees corrected rain without knowing about it.

Functions:
    rain_correction — The factor in use
    connect         — Open the database
"""

import math
import os
import sqlite3
from pathlib import Path

RAIN_COLUMNS = {"precip", "precip_accum_last_1hr", "precip_accum_local_day", "precip_accum_local_yesterday"}


def rain_correction() -> float:
    """
    The factor from RAIN_CORRECTION, or 1.0 if unset.

    Raises:
        ValueError: If it isn't a positive number.
    """
    text = os.getenv("RAIN_CORRECTION", "").strip()
    if not text:
        return 1.0
    try:
        factor = float(text)
    except ValueError:
        factor = 0.0
    if not (math.isfinite(factor) and factor > 0):
        raise ValueError(f"RAIN_CORRECTION must be a positive number, not {text!r}")
    return factor


def connect(db_path: Path | str, factor: float | None = None) -> sqlite3.Connection:
    """
    Open the database with rows that work like dicts.

    Args:
        db_path: Path to the SQLite database file.
        factor: Rain correction. Defaults to RAIN_CORRECTION; pass 1.0
            for the readings as stored.
    """
    factor = rain_correction() if factor is None else factor
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    if factor != 1.0:
        names = [row["name"] for row in conn.execute("PRAGMA main.table_info(observations)")]
        if names:
            columns = ", ".join(
                f"{name} * {factor!r} AS {name}" if name in RAIN_COLUMNS else name for name in names)
            conn.execute(f"CREATE TEMP VIEW observations AS SELECT {columns} FROM main.observations")
    return conn
