"""Tests for database.py"""

import sqlite3

import pytest

from analytics.database import connect, rain_correction
from analytics.records import get_daily_records


@pytest.fixture(autouse=True)
def no_end_date(monkeypatch):
    monkeypatch.delenv("RAIN_CORRECTION_UNTIL", raising=False)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "tempest.db"
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TABLE observations (
            id INTEGER PRIMARY KEY, timestamp INTEGER UNIQUE, air_temperature REAL, wind_gust REAL, precip REAL,
            precip_accum_last_1hr REAL, precip_accum_local_day REAL, precip_accum_local_yesterday REAL,
            precip_minutes_local_day INTEGER)""")
        conn.execute("INSERT INTO observations VALUES (1, 1781416800, 20, 5, 1, 2, 10, NULL, 30)")
    return path


def test_no_correction_by_default(db, monkeypatch):
    monkeypatch.delenv("RAIN_CORRECTION", raising=False)
    assert connect(db).execute("SELECT * FROM observations").fetchone()["precip_accum_local_day"] == 10


def test_scales_rain_amounts_only(db, monkeypatch):
    monkeypatch.setenv("RAIN_CORRECTION", "0.45")
    row = dict(connect(db).execute("SELECT * FROM observations").fetchone())
    assert row["precip"] == pytest.approx(0.45)
    assert row["precip_accum_last_1hr"] == pytest.approx(0.9)
    assert row["precip_accum_local_day"] == pytest.approx(4.5)
    assert row["precip_accum_local_yesterday"] is None
    assert row["precip_minutes_local_day"] == 30 and row["air_temperature"] == 20


def test_stored_readings_are_untouched(db, monkeypatch):
    monkeypatch.setenv("RAIN_CORRECTION", "0.45")
    connect(db).close()
    assert connect(db, factor=1.0).execute("SELECT precip FROM observations").fetchone()[0] == 1


def test_records_use_it(db, monkeypatch):
    monkeypatch.setenv("RAIN_CORRECTION", "0.5")
    assert get_daily_records(db)["wettest_day"]["value"] == 5


@pytest.mark.parametrize("text", ["0", "-1", "high", "nan", "inf"])
def test_rejects_nonsense(text, monkeypatch):
    monkeypatch.setenv("RAIN_CORRECTION", text)
    with pytest.raises(ValueError):
        rain_correction()


def test_stops_at_the_end_date(db, monkeypatch):
    monkeypatch.setenv("RAIN_CORRECTION", "0.5")
    monkeypatch.setenv("RAIN_CORRECTION_UNTIL", "2026-06-16")
    midnight = 1781568000       # 2026-06-16 00:00 UTC
    with sqlite3.connect(db) as conn:
        conn.executemany("INSERT INTO observations (timestamp, precip, precip_accum_local_day, "
                         "precip_accum_local_yesterday) VALUES (?, 1, 10, 10)",
                         [(midnight - 1,), (midnight,), (midnight + 86400,)])
    rows = connect(db).execute("SELECT * FROM observations WHERE id > 1 ORDER BY timestamp").fetchall()
    assert [r["precip"] for r in rows] == [0.5, 1, 1]
    assert [r["precip_accum_local_day"] for r in rows] == [5, 10, 10]
    assert [r["precip_accum_local_yesterday"] for r in rows] == [5, 5, 10]
    assert rain_correction(midnight - 1) == 0.5 and rain_correction(midnight) == 1.0


def test_end_date_alone_does_nothing(db, monkeypatch):
    monkeypatch.delenv("RAIN_CORRECTION", raising=False)
    monkeypatch.setenv("RAIN_CORRECTION_UNTIL", "2099-01-01")
    assert rain_correction() == 1.0
    assert connect(db).execute("SELECT precip FROM observations").fetchone()[0] == 1


@pytest.mark.parametrize("text", ["soon", "15/01/2027", "2027-13-01"])
def test_rejects_bad_end_date(text, monkeypatch):
    monkeypatch.setenv("RAIN_CORRECTION_UNTIL", text)
    with pytest.raises(ValueError):
        rain_correction()
