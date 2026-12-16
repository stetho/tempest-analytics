"""Tests for extremes.py"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from analytics.extremes import (
    daily_summaries,
    pressure_extremes,
    rain_extremes,
    seasonal_records,
    spell_runs,
    temperature_extremes,
    wind_extremes,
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


class TestRainExtremes:

    def rain_day(self, y, m, d, total, minutes=0, peak_hour=0.0):
        # Running daily total climbs to `total`; one reading carries the hour peak
        obs = day_of_obs(2026, m, d, lambda i: 5.0) if y == 2026 else []
        for i, o in enumerate(obs):
            o["precip_accum_local_day"] = round(total * i / 143, 2)
            o["precip_minutes_local_day"] = int(minutes * i / 143)
            o["precip_accum_last_1hr"] = peak_hour if i == 100 else 0.0
        return obs

    def test_wettest_hour_uses_rolling_hour_total(self):
        obs = self.rain_day(2026, 12, 1, 6.0, 40, peak_hour=4.2) + self.rain_day(2026, 12, 2, 1.0, 10, peak_hour=0.8)
        r = rain_extremes(obs)["wettest_hour"]
        assert r["value"] == 4.2
        assert r["date"] == "2026-12-01"

    def test_most_rain_minutes(self):
        obs = self.rain_day(2026, 12, 1, 6.0, 40) + self.rain_day(2026, 12, 2, 1.0, 95)
        r = rain_extremes(obs)["most_rain_minutes"]
        assert r["value"] == 95
        assert r["date"] == "2026-12-02"

    def test_longest_wet_spell(self):
        totals = [3.0, 0.5, 0.0, 1.0, 2.0, 0.3, 0.1]
        obs = [o for d, t in enumerate(totals, start=1) for o in self.rain_day(2026, 12, d, t)]
        r = rain_extremes(obs)["longest_wet_spell"]
        assert r["value"] == 3
        assert (r["start_date"], r["end_date"]) == ("2026-12-04", "2026-12-06")
        assert r["current_streak_days"] == 0

    def test_no_rain_gives_none(self):
        obs = self.rain_day(2026, 12, 1, 0.0)
        assert all(v is None for v in rain_extremes(obs).values())


class TestWindExtremes:

    def test_calmest_day_is_lowest_mean(self):
        obs = day_of_obs(2026, 12, 1, lambda i: 5.0) + day_of_obs(2026, 12, 2, lambda i: 5.0)
        for i, o in enumerate(obs):
            o["wind_avg"] = 8.0 if i < 144 else (1.0 if i % 2 else 3.0)
        r = wind_extremes(obs, now=NOW)["calmest_day"]
        assert r["date"] == "2026-12-02"
        assert r["value"] == 2.0
        assert r["max_avg"] == 3.0

    def test_partial_day_cannot_be_calmest(self):
        obs = day_of_obs(2026, 12, 1, lambda i: 5.0)
        for o in obs:
            o["wind_avg"] = 6.0
        calm_morning = day_of_obs(2026, 12, 2, lambda i: 5.0)[:40]
        for o in calm_morning:
            o["wind_avg"] = 0.0
        r = wind_extremes(obs + calm_morning, now=NOW)["calmest_day"]
        assert r["date"] == "2026-12-01"


class TestSpellRuns:

    def test_current_run_reported(self):
        daily = [{"date": f"2026-12-0{i}", "total": t} for i, t in enumerate([1, 0, 0, 1, 1], start=1)]
        r = spell_runs(daily, lambda d: d["total"] > 0)
        assert r["longest"] == 2
        assert r["current"] == 2
        assert r["current_start"] == "2026-12-04"


class TestSeasonalRecords:

    @pytest.fixture
    def autumn(self):
        # 14 Jun logging start, mild summer, frosts on 20 Nov and 3 Dec,
        # warm day on 1 Jul
        days = []
        for d in range(14, 31):
            days += day_of_obs(2026, 6, d, lambda i: 12.0)
        days += day_of_obs(2026, 7, 1, lambda i: 21.5 if i == 80 else 15.0)
        days += day_of_obs(2026, 11, 19, lambda i: 4.0)
        days += day_of_obs(2026, 11, 20, lambda i: -1.2 if i == 30 else 3.0)
        days += day_of_obs(2026, 12, 3, lambda i: -0.4 if i == 40 else 2.0)
        days += day_of_obs(2026, 12, 4, lambda i: 5.0)
        return days

    def test_first_and_latest_frost_this_season(self, autumn):
        r = seasonal_records(autumn, now=NOW)
        assert r["frost_season"] == "2026-27"
        assert r["first_air_frost"]["date"] == "2026-11-20"
        assert r["first_air_frost"]["value"] == -1.2
        assert r["latest_air_frost"]["date"] == "2026-12-03"
        assert r["air_frost_days"] == 2
        assert r["first_air_frost"]["partial"] is False

    def test_first_warm_day_flagged_partial(self, autumn):
        r = seasonal_records(autumn, now=NOW)["first_warm_day"]
        assert r["date"] == "2026-07-01"
        assert r["partial"] is True

    def test_frost_free_run_starts_at_logging_start(self, autumn):
        r = seasonal_records(autumn, now=NOW)["longest_frost_free_run"]
        assert (r["start_date"], r["end_date"]) == ("2026-06-14", "2026-11-19")
        assert r["partial"] is True
        assert r["is_ongoing"] is False

    def test_frost_in_june_belongs_to_previous_season(self):
        obs = day_of_obs(2026, 6, 20, lambda i: -0.5 if i == 10 else 5.0)
        r = seasonal_records(obs, now=NOW)
        assert r["first_air_frost"] is None
        assert r["air_frost_days"] == 0

    def test_no_data(self):
        r = seasonal_records([], now=NOW)
        assert r["first_air_frost"] is None and r["records_began"] is None
