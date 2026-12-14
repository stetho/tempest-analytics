"""Tests for extremes.py"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from analytics.extremes import (
    daily_summaries,
    pressure_extremes,
    temperature_extremes,
    window_changes,
)

LONDON = ZoneInfo("Europe/London")
STEP = 600  # 10-minute logging


def ts(y, m, d, hh=0, mm=0):
    """Unix timestamp for a London local time."""
    return int(datetime(y, m, d, hh, mm, tzinfo=LONDON).timestamp())


def day_of_obs(y, m, d, temp_fn, pressure_fn=lambda i: 1015.0):
    """144 observations for one local day; temp_fn(i) gives the reading."""
    start = ts(y, m, d)
    return [
        {"timestamp": start + i * STEP,
         "air_temperature": temp_fn(i),
         "sea_level_pressure": pressure_fn(i)}
        for i in range(144)
    ]


NOW = datetime(2026, 12, 14, 12, 0, tzinfo=LONDON)


class TestDailySummaries:

    def test_groups_by_local_day(self):
        obs = day_of_obs(2026, 12, 1, lambda i: 5.0) + day_of_obs(2026, 12, 2, lambda i: 6.0)
        days = daily_summaries(obs, "air_temperature", now=NOW)
        assert [d["date"] for d in days] == ["2026-12-01", "2026-12-02"]

    def test_bst_evening_counts_towards_local_date(self):
        # 23:30 BST on 1 July is 22:30 UTC: still 1 July locally
        obs = day_of_obs(2026, 7, 1, lambda i: 15.0)
        days = daily_summaries(obs, "air_temperature", now=NOW)
        assert len(days) == 1
        assert days[0]["date"] == "2026-07-01"
        assert days[0]["count"] == 144

    def test_drops_poorly_covered_day(self):
        obs = day_of_obs(2026, 12, 1, lambda i: 5.0)[:60]
        assert daily_summaries(obs, "air_temperature", now=NOW) == []

    def test_drops_day_in_progress(self):
        obs = day_of_obs(2026, 12, 14, lambda i: 5.0)
        assert daily_summaries(obs, "air_temperature", now=NOW) == []

    def test_skips_none_values(self):
        obs = day_of_obs(2026, 12, 1, lambda i: None if i == 0 else 5.0)
        days = daily_summaries(obs, "air_temperature", now=NOW)
        assert days[0]["count"] == 143


class TestWindowChanges:

    def test_hourly_change(self):
        obs = [{"timestamp": i * STEP, "t": float(i)} for i in range(7)]
        changes = window_changes(obs, "t", 3600)
        assert len(changes) == 1
        assert changes[0]["change"] == 6.0

    def test_gap_produces_no_pair(self):
        obs = [{"timestamp": 0, "t": 10.0}, {"timestamp": 3 * 3600, "t": 0.0}]
        assert window_changes(obs, "t", 3600) == []

    def test_picks_closest_within_tolerance(self):
        obs = [
            {"timestamp": 0, "t": 1.0},
            {"timestamp": 200, "t": 2.0},
            {"timestamp": 3600 + 150, "t": 9.0},
        ]
        changes = window_changes(obs, "t", 3600)
        assert changes[0]["start"] == 2.0


class TestTemperatureExtremes:

    @pytest.fixture
    def obs(self):
        # 1 Dec: 12 falling to 2, range 10. 2 Dec: 4 to 6, range 2, coldest max.
        # 3 Dec: 9 to 11, warmest min, with a 5° crash at noon.
        def dec3(i):
            return 6.0 if 72 <= i < 80 else 9.0 + (i % 3)
        return (
            day_of_obs(2026, 12, 1, lambda i: 12.0 - 10.0 * (i / 143))
            + day_of_obs(2026, 12, 2, lambda i: 4.0 + 2.0 * (i / 143))
            + day_of_obs(2026, 12, 3, dec3)
        )

    def test_biggest_daily_range(self, obs):
        r = temperature_extremes(obs, now=NOW)["biggest_daily_range"]
        assert r["value"] == 10.0
        assert r["date"] == "2026-12-01"
        assert r["high"] == 12.0 and r["low"] == 2.0

    def test_warmest_night(self, obs):
        r = temperature_extremes(obs, now=NOW)["warmest_night"]
        assert r["date"] == "2026-12-03"

    def test_coldest_day(self, obs):
        r = temperature_extremes(obs, now=NOW)["coldest_day"]
        assert r["value"] == 6.0
        assert r["date"] == "2026-12-02"

    def test_hourly_drop_is_positive_magnitude(self, obs):
        r = temperature_extremes(obs, now=NOW)["biggest_hourly_drop"]
        assert r["value"] > 0
        assert r["to"] < r["from"]
        assert r["date"] == "2026-12-03"

    def test_empty_input_gives_none(self):
        r = temperature_extremes([], now=NOW)
        assert all(v is None for v in r.values())

    def test_flat_temperature_has_no_drop_or_rise(self):
        r = temperature_extremes(day_of_obs(2026, 12, 1, lambda i: 5.0), now=NOW)
        assert r["biggest_hourly_drop"] is None
        assert r["biggest_hourly_rise"] is None


class TestPressureExtremes:

    def test_three_hour_fall_and_rise(self):
        # Falls 1 mb per 10 min for 3h from obs 36 (18 mb), then recovers 0.5 mb per 10 min
        def p(i):
            if i < 36:
                return 1010.0
            if i < 54:
                return 1010.0 - (i - 36)
            return min(992.0 + (i - 54) * 0.5, 1010.0)
        obs = day_of_obs(2026, 12, 1, lambda i: 5.0, p)
        r = pressure_extremes(obs)
        assert r["biggest_3h_fall"]["value"] == 18.0
        assert r["biggest_3h_rise"]["value"] == 9.0

    def test_longest_high_pressure_run(self):
        # Above 1020 from obs 10 to 39 (30 obs, 290 minutes), then a
        # shorter run from 100 to 109
        def p(i):
            return 1025.0 if 10 <= i < 40 or 100 <= i < 110 else 1010.0
        obs = day_of_obs(2026, 12, 1, lambda i: 5.0, p)
        r = pressure_extremes(obs)["longest_high_pressure_run"]
        assert r["value"] == round(29 * STEP / 3600, 1)
        assert r["start_date"] == "2026-12-01"
        assert r["is_ongoing"] is False

    def test_run_broken_by_logging_gap(self):
        obs = [
            {"timestamp": 0, "sea_level_pressure": 1025.0},
            {"timestamp": 600, "sea_level_pressure": 1025.0},
            {"timestamp": 600 + 7200, "sea_level_pressure": 1025.0},
        ]
        r = pressure_extremes(obs)["longest_high_pressure_run"]
        assert r["value"] == round(600 / 3600, 1)

    def test_ongoing_run_flagged(self):
        obs = day_of_obs(2026, 12, 1, lambda i: 5.0, lambda i: 1030.0 if i > 100 else 1000.0)
        r = pressure_extremes(obs)["longest_high_pressure_run"]
        assert r["is_ongoing"] is True

    def test_no_high_pressure(self):
        obs = day_of_obs(2026, 12, 1, lambda i: 5.0, lambda i: 1000.0)
        assert pressure_extremes(obs)["longest_high_pressure_run"] is None
