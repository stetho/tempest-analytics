"""
drying.py — Washing line drying prediction.

Functions:
    vapour_pressure_deficit  — Air's evaporative "thirst" from temperature and dew point
    wind_drying_factor       — Wind speed boost to evaporation rate
    solar_drying_bonus       — Solar radiation boost to evaporation rate
    frost_drying_penalty     — Reduction in drying below near-freezing temperatures
    hourly_drying_potential  — Combined per-hour drying rate
    washing_forecast         — Accumulate hourly potential forward in time to predict
                                when washing will be dry, or if rain arrives first
    fetch_drying_forecast    — Fetch hourly forecast data from Open-Meteo, shaped
                                for washing_forecast()
"""

import math

# Accumulated drying potential needed before a load counts as dry.
# Heavier/more absorbent loads need more accumulated potential.
LOAD_THRESHOLDS = {
    "light": 6.0,   # t-shirts, underwear
    "medium": 9.0,  # mixed load
    "heavy": 13.0,  # towels, jeans
}


def vapour_pressure_deficit(air_temperature: float, dew_point: float) -> dict:
    """
    Calculate vapour pressure deficit (VPD) — the gap between how much
    moisture the air could hold at its current temperature and how much
    it actually holds. Higher VPD means faster evaporation.

    Uses the same Magnus formula and kPa units as the saturation vapour
    pressure calculation in evapotranspiration.py, evaluated at both air
    temperature and dew point rather than air temperature and humidity.

    Args:
        air_temperature: Air temperature in °C
        dew_point: Dew point temperature in °C

    Returns:
        dict with 'vpd_kpa', 'saturation_vapour_pressure',
        'actual_vapour_pressure', and 'description'
    """
    def saturation_vp(temp_c: float) -> float:
        return 0.6108 * math.exp(17.27 * temp_c / (temp_c + 237.3))

    sat_vp = saturation_vp(air_temperature)
    actual_vp = saturation_vp(dew_point)
    vpd = max(sat_vp - actual_vp, 0.0)

    if vpd < 0.2:
        description = "Very low evaporative capacity — near-saturated air"
    elif vpd < 0.6:
        description = "Low evaporative capacity"
    elif vpd < 1.2:
        description = "Moderate evaporative capacity"
    elif vpd < 2.0:
        description = "High evaporative capacity"
    else:
        description = "Very high evaporative capacity"

    return {
        "vpd_kpa": round(vpd, 3),
        "saturation_vapour_pressure": round(sat_vp, 3),
        "actual_vapour_pressure": round(actual_vp, 3),
        "description": description,
    }


def wind_drying_factor(wind_avg: float, v0: float = 5.0, k: float = 1.5) -> dict:
    """
    Calculate the wind speed multiplier to evaporation rate.

    Wind sweeps away the saturated air layer at the fabric surface,
    exposing fresh drier air. The effect has strongly diminishing
    returns — going from still air to a light breeze matters far more
    than going from a stiff breeze to a gale.

    Args:
        wind_avg: Average wind speed in mph
        v0: Characteristic speed where the curve is half-saturated (mph)
        k: Maximum multiplier bonus above 1.0

    Returns:
        dict with 'multiplier' and 'description'
    """
    multiplier = 1 + k * (1 - math.exp(-wind_avg / v0))

    if multiplier < 1.3:
        description = "Still or light air — minimal drying boost from wind"
    elif multiplier < 2.0:
        description = "Moderate breeze — helpful drying boost"
    else:
        description = "Strong wind — significant drying boost"

    return {
        "multiplier": round(multiplier, 2),
        "description": description,
    }


def solar_drying_bonus(solar_radiation: float, r_max: float = 800.0, c: float = 0.4) -> dict:
    """
    Calculate the solar radiation multiplier to evaporation rate.

    Direct sunlight heats the fabric surface (and the thin air layer
    around it) above ambient temperature, effectively raising local VPD
    beyond what the thermometer reads.

    Args:
        solar_radiation: Solar radiation in W/m²
        r_max: Reference "strong sun" radiation, W/m²
        c: Maximum bonus fraction at r_max

    Returns:
        dict with 'multiplier' and 'description'
    """
    fraction = max(0.0, min(solar_radiation / r_max, 1.0))
    multiplier = 1 + c * fraction

    if solar_radiation <= 0:
        description = "No sun — no solar drying bonus"
    elif fraction < 0.3:
        description = "Weak sun — small solar drying bonus"
    elif fraction < 0.7:
        description = "Moderate sun — useful solar drying bonus"
    else:
        description = "Strong sun — significant solar drying bonus"

    return {
        "multiplier": round(multiplier, 2),
        "description": description,
    }


def frost_drying_penalty(air_temperature: float, threshold: float = 2.0) -> dict:
    """
    Calculate the freezing-temperature penalty to evaporation rate.

    Below around 2°C, evaporation from wet fabric slows dramatically,
    and if the water actually freezes you get slow sublimation instead.
    Rather than let VPD/wind/solar handle this smoothly, this applies a
    hard floor: below threshold, drying potential is forced toward zero.

    Args:
        air_temperature: Air temperature in °C
        threshold: Temperature below which drying is heavily penalised, °C

    Returns:
        dict with 'factor' (0-1) and 'description'
    """
    factor = max(0.0, min((air_temperature - (threshold - 3)) / 3, 1.0))

    if factor >= 0.95:
        description = "Above frost risk — no drying penalty"
    elif factor <= 0.05:
        description = "Too cold — drying essentially stalled"
    else:
        description = "Near freezing — drying significantly slowed"

    return {
        "factor": round(factor, 2),
        "description": description,
    }


def hourly_drying_potential(
    air_temperature: float,
    dew_point: float,
    wind_avg: float,
    solar_radiation: float,
) -> dict:
    """
    Calculate the combined drying potential for a single hour, from
    vapour pressure deficit scaled by wind, solar and freezing effects.

    Args:
        air_temperature: Air temperature in °C
        dew_point: Dew point temperature in °C
        wind_avg: Average wind speed in mph
        solar_radiation: Solar radiation in W/m²

    Returns:
        dict with 'potential' and 'description'
    """
    vpd = vapour_pressure_deficit(air_temperature, dew_point)["vpd_kpa"]
    wind = wind_drying_factor(wind_avg)["multiplier"]
    solar = solar_drying_bonus(solar_radiation)["multiplier"]
    frost = frost_drying_penalty(air_temperature)["factor"]

    potential = vpd * wind * solar * frost

    if potential < 0.1:
        description = "Poor drying conditions this hour"
    elif potential < 0.3:
        description = "Fair drying conditions this hour"
    elif potential < 0.6:
        description = "Good drying conditions this hour"
    else:
        description = "Excellent drying conditions this hour"

    return {
        "potential": round(potential, 3),
        "description": description,
    }


def washing_forecast(
    hourly_data: list[dict],
    load_type: str = "medium",
    rain_threshold_mm: float = 0.2,
) -> dict:
    """
    Predict whether and when washing hung out now will dry, given an
    hourly forecast.

    Accumulates hourly drying potential forward in time until it crosses
    the threshold for the given load type. If precipitation above
    rain_threshold_mm arrives before the threshold is crossed, the
    washing is considered rained on rather than slow-drying.

    Args:
        hourly_data: List of dicts ordered oldest (now) to latest, each
            with 'timestamp' (unix seconds), 'air_temperature' (°C),
            'dew_point' (°C), 'wind_avg' (mph), 'solar_radiation' (W/m²),
            and 'precip' (mm for that hour)
        load_type: One of 'light', 'medium', 'heavy' — heavier loads
            need more accumulated potential to count as dry
        rain_threshold_mm: Precipitation in an hour above which the load
            is considered rained on rather than just slow-drying

    Returns:
        dict with 'outcome' ('dry' | 'rained_on' | 'not_dry_in_window'),
        'dry_by_timestamp' (or None), 'hours_needed' (or None), and
        'description'

    Raises:
        ValueError: If load_type is unrecognised or hourly_data is empty
    """
    if load_type not in LOAD_THRESHOLDS:
        raise ValueError(
            f"Unknown load_type '{load_type}', expected one of {list(LOAD_THRESHOLDS)}"
        )
    if not hourly_data:
        raise ValueError("Need at least one hour of forecast data")

    threshold = LOAD_THRESHOLDS[load_type]
    accumulated = 0.0
    start_timestamp = hourly_data[0]["timestamp"]

    for hour in hourly_data:
        precip = hour.get("precip") or 0.0
        if precip > rain_threshold_mm:
            hours_in = (hour["timestamp"] - start_timestamp) / 3600
            return {
                "outcome": "rained_on",
                "dry_by_timestamp": None,
                "hours_needed": round(hours_in, 1),
                "load_type": load_type,
                "description": (
                    f"Rain expected after about {hours_in:.1f}h — washing "
                    "would get rained on before drying"
                ),
            }

        accumulated += hourly_drying_potential(
            hour["air_temperature"],
            hour["dew_point"],
            hour["wind_avg"],
            hour["solar_radiation"],
        )["potential"]

        if accumulated >= threshold:
            hours_taken = (hour["timestamp"] - start_timestamp) / 3600
            return {
                "outcome": "dry",
                "dry_by_timestamp": hour["timestamp"],
                "hours_needed": round(hours_taken, 1),
                "load_type": load_type,
                "description": f"Should be dry in about {hours_taken:.1f}h",
            }

    hours_in_window = (hourly_data[-1]["timestamp"] - start_timestamp) / 3600
    return {
        "outcome": "not_dry_in_window",
        "dry_by_timestamp": None,
        "hours_needed": None,
        "load_type": load_type,
        "description": (
            f"Won't fully dry within the {hours_in_window:.1f}h forecast window"
        ),
    }


def fetch_drying_forecast(
    latitude: float,
    longitude: float,
    forecast_hours: int = 24,
) -> list[dict]:
    """
    Fetch hourly forecast data from Open-Meteo, shaped for washing_forecast().

    Uses the same free, no-key-required Open-Meteo endpoint as
    microclimate.fetch_open_meteo(), but pulls the hourly forecast rather
    than current conditions, since washing_forecast() needs a forward
    window rather than a single reading.

    Args:
        latitude: Location latitude in decimal degrees
        longitude: Location longitude in decimal degrees
        forecast_hours: How many hours ahead to fetch (default 24)

    Returns:
        List of dicts ordered chronologically from now, each with
        'timestamp' (unix seconds), 'air_temperature', 'dew_point',
        'wind_avg' (mph), 'solar_radiation', and 'precip' (mm) —
        the exact shape washing_forecast() expects.

    Raises:
        requests.HTTPError: If the API request fails
    """
    import datetime
    import requests

    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "hourly": [
            "temperature_2m",
            "dew_point_2m",
            "wind_speed_10m",
            "shortwave_radiation",
            "precipitation",
        ],
        "timezone": "Europe/London",
        "wind_speed_unit": "mph",
        "forecast_hours": forecast_hours,
    }
    response = requests.get(url, params=params, timeout=10)
    response.raise_for_status()
    hourly = response.json()["hourly"]

    timestamps = [
        int(datetime.datetime.fromisoformat(t).timestamp()) for t in hourly["time"]
    ]

    return [
        {
            "timestamp": timestamps[i],
            "air_temperature": hourly["temperature_2m"][i],
            "dew_point": hourly["dew_point_2m"][i],
            "wind_avg": hourly["wind_speed_10m"][i],
            "solar_radiation": hourly["shortwave_radiation"][i],
            "precip": hourly["precipitation"][i],
        }
        for i in range(len(timestamps))
    ]
