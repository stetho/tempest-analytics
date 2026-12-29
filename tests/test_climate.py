"""Tests for climate.py. The archive here is made up, so the right answers are known."""

import math
from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from analytics.climate import (
    compare_history, describe_percentile, fetch_archive, parse_archive,
    percentile_rank, rain_ratio, station_days, station_offset,
)

LONDON = ZoneInfo("Europe/London")


def usual(d: date) -> float:
    return 11 - 7 * math.cos(2 * math.pi * (d.timetuple().tm_yday - 20) / 365)


def make_archive(warming=1.0, last=date(2026, 12, 20)):
    """1961 to `last`: a smooth year, a spread of -2 to +2 across years, and a step up in 1991."""
    out, d = [], date(1961, 1, 1)
    while d <= last:
        t = usual(d) + (d.year % 5 - 2) + (warming if d.year >= 1991 else 0)
        out.append({"date": d.isoformat(), "max": t + 4, "min": t - 4, "mean": t, "rain": 2.0})
        d += timedelta(days=1)
    return out


ARCHIVE = make_archive()
BY_DATE = {d["date"]: d for d in ARCHIVE}


def make_station(start, count, bias=1.5, rain=3.0):
    out = []
    for i in range(count):
        iso = (start + timedelta(days=i)).isoformat()
        a = BY_DATE[iso]
        out.append({"date": iso, "max": a["max"] + bias, "min": a["min"] + bias, "mean": a["mean"] + bias, "rain": rain})
    return out


class TestPercentile:

    def test_middle_and_ends(self):
        assert percentile_rank(5, [1, 2, 8, 9]) == 50
        assert percentile_rank(0, [1, 2]) == 0
        assert percentile_rank(10, [1, 2]) == 100

    def test_ties_count_half(self):
        assert percentile_rank(3, [3, 3, 3]) == 50

    @pytest.mark.parametrize("percentile,text", [
        (99, "Exceptionally warm"), (90, "Unusually warm"), (75, "On the warm side"),
        (50, "Typical"), (20, "On the cold side"), (5, "Unusually cold"), (1, "Exceptionally cold"),
    ])
    def test_descriptions(self, percentile, text):
        assert describe_percentile(percentile) == text


class TestArchive:

    PAYLOAD = {"daily": {
        "time": ["2026-06-14", "2026-06-15"],
        "temperature_2m_max": [21.0, None],
        "temperature_2m_min": [11.0, 10.0],
        "temperature_2m_mean": [16.0, 15.0],
        "precipitation_sum": [0.0, 1.0],
    }}

    def test_incomplete_days_dropped(self):
        assert parse_archive(self.PAYLOAD) == [
            {"date": "2026-06-14", "max": 21.0, "min": 11.0, "mean": 16.0, "rain": 0.0}]

    def test_fetch_asks_for_era5_only(self):
        with patch("analytics.climate.requests.get") as get:
            get.return_value.json.return_value = self.PAYLOAD
            assert len(fetch_archive(51.5, -0.1, "2026-06-14", "2026-06-15")) == 1
        assert get.call_args.kwargs["params"]["models"] == "era5"
        get.return_value.raise_for_status.assert_called_once()


class TestStationDays:

    def test_local_days_without_today(self):
        start = datetime(2026, 7, 1, tzinfo=LONDON)
        obs = [{"timestamp": int(start.timestamp()) + i * 600, "air_temperature": 15 + (i % 144) / 10,
                "precip_accum_local_day": (i % 144) * 0.01} for i in range(144 * 2 + 30)]
        days = station_days(obs, now=start + timedelta(days=2, hours=5))
        assert [d["date"] for d in days] == ["2026-07-01", "2026-07-02"]
        assert days[0]["min"] == 15 and days[0]["max"] == pytest.approx(29.3)
        assert days[0]["rain"] == pytest.approx(1.43)


class TestOffset:

    def test_finds_station_bias(self):
        got = station_offset(make_station(date(2026, 6, 14), 60), ARCHIVE, "mean")
        assert got == {"offset": 1.5, "days": 60}

    def test_too_few_days(self):
        assert station_offset(make_station(date(2026, 6, 14), 19), ARCHIVE, "mean") is None

    def test_prefers_nearby_days(self):
        station = make_station(date(2026, 6, 14), 60, bias=3.0) + make_station(date(2026, 10, 15), 60, bias=0.5)
        assert station_offset(station, ARCHIVE, "mean", "2026-12-01")["offset"] == 0.5


class TestRainRatio:

    def test_too_few_days_or_too_dry(self):
        assert rain_ratio(make_station(date(2026, 6, 14), 19), ARCHIVE) is None
        assert rain_ratio(make_station(date(2026, 6, 14), 60, rain=0.0), ARCHIVE) is None


class TestCompareHistory:

    def test_station_bias_does_not_change_percentile(self):
        a = compare_history(make_station(date(2026, 6, 14), 100, bias=0), ARCHIVE)
        b = compare_history(make_station(date(2026, 6, 14), 100, bias=4), ARCHIVE)
        pick = lambda r: [c["percentile"] for c in r["latest"]["temperatures"]["mean"]["climates"].values()]
        assert pick(a) == pick(b)

    def test_warmer_against_the_older_climate(self):
        result = compare_history(make_station(date(2026, 6, 14), 100), ARCHIVE)
        climates = result["latest"]["temperatures"]["mean"]["climates"]
        assert climates["1961-1990"]["difference"] == pytest.approx(climates["1991-2020"]["difference"] + 1, abs=0.11)
        assert result["warming"] == pytest.approx(1.0, abs=0.01)

    def test_hot_day_ranks_high(self):
        station = make_station(date(2026, 6, 14), 100)
        station[-1]["max"] += 15
        top = compare_history(station, ARCHIVE)["latest"]["temperatures"]["max"]["climates"]["1991-2020"]
        assert top["percentile"] == 100 and top["description"] == "Exceptionally warm"

    def test_months(self):
        months = compare_history(make_station(date(2026, 6, 14), 60), ARCHIVE)["months"]
        assert [(m["month"], m["days"], m["complete"]) for m in months] == [
            ("2026-06", 17, False), ("2026-07", 31, True), ("2026-08", 12, False)]

    def test_rain_is_scaled_to_the_station(self):
        # The gauge reads double, and August is twice as wet as July.
        station = make_station(date(2026, 7, 1), 31, rain=4.0) + make_station(date(2026, 8, 1), 31, rain=8.0)
        result = compare_history(station, ARCHIVE)
        assert result["rain_ratio"] == {"ratio": 3.0, "days": 62}
        july, august = (m["climates"]["1991-2020"] for m in result["months"])
        assert july["rain"] == 186.0
        assert (july["rain_percent"], august["rain_percent"]) == (67, 133)

    def test_month_missing_rain(self):
        months = compare_history(make_station(date(2026, 7, 1), 31, rain=None), ARCHIVE)["months"]
        assert months[0]["rain"] is None and months[0]["climates"]["1991-2020"]["rain"] is None

    def test_series_band_is_ordered(self):
        series = compare_history(make_station(date(2026, 6, 14), 100), ARCHIVE)["series"]
        assert len(series) == 100
        assert all(p["low"] <= p["median"] <= p["high"] for p in series)

    def test_new_station(self):
        result = compare_history(make_station(date(2026, 6, 14), 5), ARCHIVE)
        assert result["latest"] is None and result["series"] == [] and result["months"] == []
        assert compare_history([], ARCHIVE)["latest"] is None

    def test_leap_day(self):
        archive = make_archive(last=date(2028, 3, 10))
        by_date = {d["date"]: d for d in archive}
        station = [dict(by_date[(date(2028, 2, 1) + timedelta(days=i)).isoformat()]) for i in range(29)]
        assert compare_history(station, archive)["latest"]["date"] == "2028-02-29"

    def test_short_archive_is_an_error(self):
        with pytest.raises(ValueError):
            compare_history([], [d for d in ARCHIVE if d["date"] > "1990"])
