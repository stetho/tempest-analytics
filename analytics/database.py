"""
database.py — Opens the observation database, with rain corrected if asked.

The Tempest senses rain by vibration and can read consistently high or
low. Set the RAIN_CORRECTION environment variable to the number that
rain amounts should be multiplied by, such as 0.45 for a station that
reads 2.2 times too much. Unset means no correction.

If the station is later recalibrated, set RAIN_CORRECTION_UNTIL to the
first full day of good readings, such as 2027-01-15. Rain before 00:00
UTC that day is still corrected, and rain after it is left alone.

The stored readings are never changed. A temporary view, private to the
connection, stands in front of the observations table, so every query
sees corrected rain without knowing about it.

Functions:
    rain_correction — The factor at a given time
    connect         — Open the database
"""

import math
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

RAIN_COLUMNS = {"precip", "precip_accum_last_1hr", "precip_accum_local_day", "precip_accum_local_yesterday"}


DAY = 86400


def _factor() -> float:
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


def _until() -> int | None:
    text = os.getenv("RAIN_CORRECTION_UNTIL", "").strip()
    if not text:
        return None
    try:
        return int(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        raise ValueError(f"RAIN_CORRECTION_UNTIL must be a date like 2027-01-15, not {text!r}") from None


def rain_correction(timestamp: float | None = None) -> float:
    """
    What to multiply rain read at a Unix timestamp by. Defaults to now.

    Raises:
        ValueError: If RAIN_CORRECTION isn't a positive number, or
            RAIN_CORRECTION_UNTIL isn't a date.
    """
    factor, until = _factor(), _until()
    when = time.time() if timestamp is None else timestamp
    return factor if until is None or when < until else 1.0


def connect(db_path: Path | str, factor: float | None = None) -> sqlite3.Connection:
    """
    Open the database with rows that work like dicts.

    Args:
        db_path: Path to the SQLite database file.
        factor: Correct every reading by this instead of using the
            environment. Pass 1.0 for the readings as stored.
    """
    factor, until = (_factor(), _until()) if factor is None else (factor, None)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    if factor != 1.0:
        def corrected(name):
            if until is None:
                return f"{name} * {factor!r} AS {name}"
            # Yesterday's total is still an old reading for a day after the change.
            end = until + DAY if name == "precip_accum_local_yesterday" else until
            return f"{name} * CASE WHEN timestamp < {end} THEN {factor!r} ELSE 1.0 END AS {name}"

        names = [row["name"] for row in conn.execute("PRAGMA main.table_info(observations)")]
        if names:
            columns = ", ".join(corrected(name) if name in RAIN_COLUMNS else name for name in names)
            conn.execute(f"CREATE TEMP VIEW observations AS SELECT {columns} FROM main.observations")
    return conn
