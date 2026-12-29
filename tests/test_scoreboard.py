"""Tests for scoreboard.py"""

import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from analytics.scoreboard import HOUR, MODELS, SameAsNow, UsualChance, rain_dataset, replay, score, scoreboard

START = 1782000000 // 86400 * 86400 - 3600     # midnight in London, in summer


def make_db(path, rows):
    """rows: (seconds after START, humidity, running daily rain)"""
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TABLE observations (id INTEGER PRIMARY KEY, timestamp INTEGER UNIQUE,
            relative_humidity REAL, pressure_trend TEXT, precip_accum_local_day REAL, air_temperature REAL,
            dew_point REAL, sea_level_pressure REAL, wind_avg REAL, wind_gust REAL, wind_direction INTEGER,
            solar_radiation REAL)""")
        conn.executemany("INSERT INTO observations (timestamp, relative_humidity, pressure_trend, precip_accum_local_day, "
                         "air_temperature, dew_point, sea_level_pressure, wind_avg, wind_gust, wind_direction, "
                         "solar_radiation) VALUES (?, ?, 'steady', ?, 10, 6, 1010, 5, 9, 225, 0)",
                         [(START + t, h, r) for t, h, r in rows])
    return path


def day_of(rain_from, total=1.0, step=600, hours=24):
    """Dry until `rain_from` hours, then `total` mm at once."""
    return [(t, 80, total if t >= rain_from * HOUR else 0.0) for t in range(0, hours * HOUR, step)]


class TestDataset:

    def test_rain_is_seen_three_hours_ahead(self, tmp_path):
        df = rain_dataset(make_db(tmp_path / "a.db", day_of(12))).set_index("timestamp")
        wet = [(t - START) // HOUR for t in df.index[df["rain_next_3h"]]]
        assert wet == [9, 10, 11]
        assert df.loc[START + 13 * HOUR, "rain_last_3h"] == pytest.approx(1.0)

    def test_trace_does_not_count(self, tmp_path):
        assert not rain_dataset(make_db(tmp_path / "a.db", day_of(12, total=0.1)))["rain_next_3h"].any()

    def test_midnight_reset_is_not_rain(self, tmp_path):
        rows = [(t, 80, 5.0 if t < 24 * HOUR else 0.0) for t in range(12 * HOUR, 36 * HOUR, 600)]
        assert not rain_dataset(make_db(tmp_path / "a.db", rows))["rain_next_3h"].any()

    def test_small_downward_revision_is_not_rain(self, tmp_path):
        """The station sometimes lowers the day's total a little, long after the rain stopped."""
        rows = [(t, 80, 5.0 if t < 12 * HOUR else 4.9) for t in range(0, 24 * HOUR, 600)]
        df = rain_dataset(make_db(tmp_path / "a.db", rows))
        assert not df["rain_next_3h"].any() and df["rain_last_3h"].max() == 0

    def test_gaps_and_the_unknown_future_are_dropped(self, tmp_path):
        rows = [r for r in day_of(30) if not 10 * HOUR <= r[0] < 14 * HOUR]
        hours = {(t - START) // HOUR for t in rain_dataset(make_db(tmp_path / "a.db", rows))["timestamp"]}
        assert hours.isdisjoint({8, 9, 10, 11, 12, 13, 14, 15, 16, 22, 23}) and {5, 18} <= hours


def make_history(days=60):
    """Rain in blocks of 12 hours every other day, so 'same as now' has something to learn."""
    hours = np.arange(days * 24)
    wet = (hours % 48) < 12
    return pd.DataFrame({
        "timestamp": START + hours * HOUR, "relative_humidity": 80.0, "pressure_trend": "steady",
        "humidity_cat": np.where(wet, "very_humid", "dry"), "humidity_rising": False,
        "rain_last_3h": np.where(wet, 1.0, 0.0), "rain_next_3h": wet})


class TestReplay:

    def test_only_learns_from_the_past(self):
        seen = []

        class Spy(UsualChance):
            name = "Spy"

            def fit(self, df):
                super().fit(df)
                self.last = df["timestamp"].max()

            def predict(self, df):
                seen.append(df["timestamp"].min() - self.last)
                return super().predict(df)

        replay(make_history(), (Spy,))
        assert len(seen) == 5 and min(seen) > 3 * HOUR

    def test_too_little_history(self):
        assert replay(make_history(days=20)).empty


class TestScore:

    def test_perfect_and_usual(self):
        rained, usual = np.array([1, 0, 0, 0], bool), np.full(4, 0.25)
        assert score(rained.astype(float), rained, usual)["brier"] == 0
        assert score(rained.astype(float), rained, usual)["skill"] == 100
        assert score(usual, rained, usual)["skill"] == 0

    def test_calibration(self):
        got = score([0.1, 0.1, 1.0], [False, True, True], [0.5] * 3)["calibration"]
        assert got == [{"from": 0, "to": 20, "hours": 2, "said": 10, "happened": 50},
                       {"from": 80, "to": 100, "hours": 1, "said": 100, "happened": 100}]


class TestScoreboard:

    def test_persistent_rain_is_learned(self):
        results = replay(make_history())
        rained = results["rained"].to_numpy(bool)
        assert score(results[SameAsNow.name], rained, results[UsualChance.name])["skill"] > 90

    def test_end_to_end(self, tmp_path):
        rows = [(d * 86400 + t, h, r) for d in range(45) for t, h, r in day_of(12 if d % 3 == 0 else 30, step=1800)]
        board = scoreboard(make_db(tmp_path / "a.db", rows))
        assert board["hours"] > 300 and len(board["models"]) == len(MODELS)
        assert [m["brier"] for m in board["models"]] == sorted(m["brier"] for m in board["models"])
        assert all(len(m["by_month"]) == len(board["months"]) for m in board["models"])
        json.dumps(board)

    def test_empty_database(self, tmp_path):
        assert scoreboard(make_db(tmp_path / "a.db", []))["hours"] == 0
