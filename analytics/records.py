"""
records.py — All-time and daily records from the observation database.

Functions:
    get_all_time_records    — All-time highs and lows across all observations
    get_daily_records       — Best and worst values aggregated by day
    get_station_info        — Basic station statistics and data coverage
"""

import sqlite3
import datetime
from pathlib import Path
from analytics.extremes import (
    daily_summaries,
    daily_totals,
    pressure_extremes,
    rain_extremes,
    seasonal_records,
    spell_runs,
    temperature_extremes,
    wind_extremes,
)

LOCAL_TZ = "Europe/London"


def _get_connection(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def get_all_time_records(db_path: Path) -> dict:
    """
    Query the database for all-time records across all observations.

    Args:
        db_path: Path to the SQLite database file.

    Returns:
        dict of record categories, each with value, unit,
        description, timestamp, and formatted datetime.
    """
    queries = {
        "hottest": (
            "SELECT MAX(air_temperature), timestamp FROM observations",
            "°C", "Hottest temperature"
        ),
        "coldest": (
            "SELECT MIN(air_temperature), timestamp FROM observations",
            "°C", "Coldest temperature"
        ),
        "highest_pressure": (
            "SELECT MAX(sea_level_pressure), timestamp FROM observations",
            "mb", "Highest pressure"
        ),
        "lowest_pressure": (
            "SELECT MIN(sea_level_pressure), timestamp FROM observations",
            "mb", "Lowest pressure"
        ),
        "strongest_gust": (
            "SELECT MAX(wind_gust), timestamp FROM observations",
            "mph", "Strongest gust"
        ),
        "highest_wind_avg": (
            "SELECT MAX(wind_avg), timestamp FROM observations",
            "mph", "Highest average wind"
        ),
        "highest_uv": (
            "SELECT MAX(uv), timestamp FROM observations",
            "", "Highest UV index"
        ),
        "highest_solar": (
            "SELECT MAX(solar_radiation), timestamp FROM observations",
            "W/m²", "Highest solar radiation"
        ),
        "wettest_hour": (
            # Rolling 60-minute total from the API. (precip is a single
            # minute's rain, so MAX(precip) was never an hour.)
            "SELECT MAX(precip_accum_last_1hr), timestamp FROM observations",
            "mm", "Wettest hour"
        ),
        "most_lightning": (
            "SELECT MAX(lightning_strike_count), timestamp FROM observations",
            "", "Most lightning strikes"
        ),
    }

    records = {}

    with _get_connection(db_path) as conn:
        for key, (query, unit, description) in queries.items():
            row = conn.execute(query).fetchone()
            value = row[0]
            timestamp = row[1]
            dt = (
                datetime.datetime.fromtimestamp(timestamp, datetime.UTC).strftime("%Y-%m-%d %H:%M UTC")
                if value is not None else None
            )

            records[key] = {
                "value": value,
                "unit": unit,
                "description": description,
                "timestamp": timestamp if value is not None else None,
                "datetime": dt,
            }

    return records


def get_daily_records(db_path: Path, tz: str = LOCAL_TZ) -> dict:
    """
    Daily records, grouped by local day (so a BST evening counts towards
    the right date). Today is included, as it always has been.

    Args:
        db_path: Path to the SQLite database file.
        tz: IANA timezone for local day boundaries.

    Returns:
        dict with wettest, hottest, coldest and windiest day records.
    """
    with _get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT timestamp, air_temperature, wind_gust, precip_accum_local_day
            FROM observations
            ORDER BY timestamp ASC
        """).fetchall()
    obs = [dict(row) for row in rows]

    every_day = dict(min_coverage=0, include_today=True)
    temps = daily_summaries(obs, "air_temperature", tz, **every_day)
    gusts = daily_summaries(obs, "wind_gust", tz, **every_day)
    rain = daily_totals(obs, "precip_accum_local_day", tz)

    wettest = max(rain, key=lambda d: d["total"])
    hottest = max(temps, key=lambda d: d["max"])
    coldest = min(temps, key=lambda d: d["min"])
    windiest = max(gusts, key=lambda d: d["max"])

    return {
        "wettest_day": {
            "value": round(wettest["total"], 2),
            "unit": "mm",
            "date": wettest["date"],
            "description": "Wettest day",
        },
        "hottest_day": {
            "value": hottest["max"],
            "unit": "°C",
            "date": hottest["date"],
            "description": "Hottest day",
        },
        "coldest_night": {
            "value": coldest["min"],
            "unit": "°C",
            "date": coldest["date"],
            "description": "Coldest night",
        },
        "windiest_day": {
            "value": windiest["max"],
            "unit": "mph",
            "date": windiest["date"],
            "description": "Windiest day",
        },
    }


def get_station_info(db_path: Path) -> dict:
    """
    Return basic station statistics — first observation date,
    total observations, and days of data.

    Args:
        db_path: Path to the SQLite database file.

    Returns:
        dict with station statistics.
    """
    with _get_connection(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM observations"
        ).fetchone()[0]

        first_ts = conn.execute(
            "SELECT MIN(timestamp) FROM observations"
        ).fetchone()[0]

        last_ts = conn.execute(
            "SELECT MAX(timestamp) FROM observations"
        ).fetchone()[0]

    first_dt = datetime.datetime.fromtimestamp(first_ts, datetime.UTC)
    last_dt = datetime.datetime.fromtimestamp(last_ts, datetime.UTC)
    days = (last_dt - first_dt).days + 1

    return {
        "first_observation": first_dt.strftime("%Y-%m-%d"),
        "latest_observation": last_dt.strftime("%Y-%m-%d %H:%M UTC"),
        "total_observations": count,
        "days_of_data": days,
        "observations_per_day": round(count / days),
    }

def get_longest_dry_spell(db_path: Path, trace_threshold: float = 0.2, tz: str = LOCAL_TZ) -> dict:
    """
    Find the longest dry spell (consecutive local days with less than
    trace_threshold mm rainfall) across the full observation history,
    and report whether a dry spell is currently in progress.

    Args:
        db_path: Path to the SQLite database file.
        trace_threshold: Minimum mm to count as a wet day (default 0.2mm,
            matches the threshold used in analytics.rain.spell_tracker).
        tz: IANA timezone for local day boundaries.

    Returns:
        dict with the record spell's length and date range, plus the
        current ongoing streak.
    """
    with _get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT timestamp, precip_accum_local_day
            FROM observations
            ORDER BY timestamp ASC
        """).fetchall()

    daily = daily_totals([dict(row) for row in rows], "precip_accum_local_day", tz)
    runs = spell_runs(daily, lambda d: (d["total"] or 0) < trace_threshold)

    return {
        "value": runs["longest"],
        "unit": "days",
        "description": "Longest dry spell",
        "start_date": runs["start_date"],
        "end_date": runs["end_date"],
        "current_streak_days": runs["current"],
        "current_streak_start": runs["current_start"],
        "is_ongoing_record": runs["current"] > 0 and runs["current"] >= runs["longest"],
    }

def get_extreme_records(db_path: Path, tz: str = LOCAL_TZ, poll_interval: int = 600) -> dict:
    """Temperature and pressure extremes for the records cards (local days, partial days excluded)."""
    with _get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT timestamp, air_temperature, sea_level_pressure, wind_avg,
                   precip_accum_last_1hr, precip_minutes_local_day,
                   precip_accum_local_day
            FROM observations
            ORDER BY timestamp ASC
        """).fetchall()
    obs = [dict(row) for row in rows]
    return {
        "temperature": temperature_extremes(obs, tz=tz, poll_interval=poll_interval),
        "pressure": pressure_extremes(obs, tz=tz),
        "rain": rain_extremes(obs, tz=tz),
        "wind": wind_extremes(obs, tz=tz, poll_interval=poll_interval),
        "seasonal": seasonal_records(obs, tz=tz),
    }
