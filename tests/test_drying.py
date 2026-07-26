"""Tests for drying.py"""

import pytest
from analytics.drying import (
    vapour_pressure_deficit,
    wind_drying_factor,
    solar_drying_bonus,
    frost_drying_penalty,
    hourly_drying_potential,
    washing_forecast,
)


class TestVapourPressureDeficit:

    def test_saturated_air_gives_near_zero_vpd(self):
        # Air temperature equal to dew point means 100% RH — no capacity left
        result = vapour_pressure_deficit(10, 10)
        assert result["vpd_kpa"] < 0.05

    def test_warm_dry_air_gives_higher_vpd_than_mild_damp_air(self):
        warm_dry = vapour_pressure_deficit(20, 6)
        mild_damp = vapour_pressure_deficit(14, 12)
        assert warm_dry["vpd_kpa"] > mild_damp["vpd_kpa"]

    def test_returns_required_keys(self):
        result = vapour_pressure_deficit(15, 8)
        assert "vpd_kpa" in result
        assert "saturation_vapour_pressure" in result
        assert "actual_vapour_pressure" in result
        assert "description" in result


class TestWindDryingFactor:

    def test_still_air_gives_multiplier_of_one(self):
        result = wind_drying_factor(0)
        assert result["multiplier"] == 1.0

    def test_multiplier_increases_with_wind(self):
        light = wind_drying_factor(5)
        strong = wind_drying_factor(25)
        assert strong["multiplier"] > light["multiplier"]

    def test_diminishing_returns_at_high_wind(self):
        # Doubling wind speed from 20 to 40 should add much less than
        # doubling from 5 to 10 did — this is the diminishing-returns shape
        low_gain = wind_drying_factor(10)["multiplier"] - wind_drying_factor(5)["multiplier"]
        high_gain = wind_drying_factor(40)["multiplier"] - wind_drying_factor(20)["multiplier"]
        assert high_gain < low_gain


class TestSolarDryingBonus:

    def test_no_sun_gives_multiplier_of_one(self):
        result = solar_drying_bonus(0)
        assert result["multiplier"] == 1.0

    def test_strong_sun_gives_higher_multiplier(self):
        result = solar_drying_bonus(800)
        assert result["multiplier"] > 1.0

    def test_multiplier_capped_beyond_r_max(self):
        at_max = solar_drying_bonus(800)
        beyond_max = solar_drying_bonus(1200)
        assert at_max["multiplier"] == beyond_max["multiplier"]


class TestFrostDryingPenalty:

    def test_warm_day_has_no_penalty(self):
        result = frost_drying_penalty(15)
        assert result["factor"] == 1.0

    def test_hard_freeze_stalls_drying(self):
        result = frost_drying_penalty(-5)
        assert result["factor"] < 0.1

    def test_penalty_transitions_near_threshold(self):
        above = frost_drying_penalty(8)["factor"]
        below = frost_drying_penalty(1)["factor"]
        assert above > below


class TestHourlyDryingPotential:

    def test_warm_dry_windy_sunny_beats_cold_still_overcast(self):
        good = hourly_drying_potential(
            air_temperature=20, dew_point=6, wind_avg=15, solar_radiation=600
        )
        bad = hourly_drying_potential(
            air_temperature=3, dew_point=2.5, wind_avg=1, solar_radiation=20
        )
        assert good["potential"] > bad["potential"]

    def test_freezing_conditions_give_near_zero_potential(self):
        result = hourly_drying_potential(
            air_temperature=-2, dew_point=-3, wind_avg=5, solar_radiation=50
        )
        assert result["potential"] < 0.05


class TestWashingForecast:

    def _hours(self, n, **overrides):
        """Build n identical forecast hours an hour apart, starting now."""
        base = {
            "air_temperature": 18,
            "dew_point": 8,
            "wind_avg": 10,
            "solar_radiation": 400,
            "precip": 0.0,
        }
        base.update(overrides)
        return [
            {"timestamp": 1_700_000_000 + i * 3600, **base}
            for i in range(n)
        ]

    def test_good_conditions_eventually_dry(self):
        result = washing_forecast(self._hours(12), load_type="light")
        assert result["outcome"] == "dry"
        assert result["hours_needed"] is not None

    def test_rain_in_window_gives_rained_on(self):
        hours = self._hours(8)
        hours[2]["precip"] = 2.0  # a real shower a couple of hours in
        result = washing_forecast(hours, load_type="medium")
        assert result["outcome"] == "rained_on"

    def test_trace_precip_does_not_trigger_rained_on(self):
        hours = self._hours(8)
        hours[2]["precip"] = 0.05  # dew/drizzle noise, below threshold
        result = washing_forecast(hours, load_type="light")
        assert result["outcome"] != "rained_on"

    def test_poor_conditions_do_not_dry_in_window(self):
        hours = self._hours(
            4, air_temperature=1, dew_point=0.5, wind_avg=1, solar_radiation=10
        )
        result = washing_forecast(hours, load_type="heavy")
        assert result["outcome"] == "not_dry_in_window"

    def test_heavier_load_takes_longer_than_lighter_load(self):
        light = washing_forecast(self._hours(24), load_type="light")
        heavy = washing_forecast(self._hours(24), load_type="heavy")
        assert heavy["hours_needed"] > light["hours_needed"]

    def test_unknown_load_type_raises(self):
        with pytest.raises(ValueError):
            washing_forecast(self._hours(4), load_type="extra_large")

    def test_empty_data_raises(self):
        with pytest.raises(ValueError):
            washing_forecast([], load_type="medium")
