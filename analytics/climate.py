"""
climate.py — Compare station days and months with the local climate.

A station with months of data can't say what is normal for the time of
year. The ERA5 archive can: it covers every day since 1940. This module
compares the station with two 30-year climates from that archive,
1961-1990 and 1991-2020.

ERA5 describes a grid cell about 25 km across, so it runs warmer or
cooler than any one garden. The days both have measured show by how
much, and the archive's temperatures are shifted by that amount before
comparing. Rain gauges over- or under-read by a proportion, so the
archive's rain is scaled the same way. That makes months comparable; it
doesn't say which of the two is right.

Everything except fetch_archive is a pure function.

Functions:
    fetch_archive       — Daily ERA5 temperature and rain from Open-Meteo
    parse_archive       — Open-Meteo's response as a list of days
    station_days        — Station observations as a list of days
    station_offset      — How much warmer or cooler the station runs than ERA5
    rain_ratio          — Station rain as a multiple of ERA5 rain
    percentile_rank     — Where a value sits within a list of values
    describe_percentile — Percentile as plain English
    compare_history     — Latest day, months and daily series against both climates
"""

from datetime import date, datetime, timedelta
from statistics import mean, median

import requests

from analytics.extremes import DEFAULT_POLL_INTERVAL, DEFAULT_TZ, daily_summaries, daily_totals

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ARCHIVE_DELAY_DAYS = 6          # ERA5 is published about 5 days behind
BASELINES = {"1961-1990": (1961, 1990), "1991-2020": (1991, 2020)}
CURRENT_BASELINE = "1991-2020"
WINDOW_DAYS = 7                 # "this time of year" is the date, plus or minus a week
OFFSET_WINDOW_DAYS = 45
MIN_OFFSET_DAYS = 20            # shared days needed before trusting an offset
MIN_RATIO_RAIN = 20.0           # mm of archive rain on shared days before trusting a ratio
MIN_MONTH_DAYS = 10             # station days needed before a month is listed
TEMPERATURES = ("max", "min", "mean")


def fetch_archive(latitude: float, longitude: float, start: str, end: str, tz: str = DEFAULT_TZ) -> list[dict]:
    """
    Fetch daily ERA5 data from Open-Meteo.

    ERA5 is requested by name. The API's default mixes in newer, sharper
    models for recent years, which would look like a change in climate.

    Args:
        latitude, longitude: Location in decimal degrees.
        start, end: First and last date, YYYY-MM-DD.
        tz: IANA timezone for day boundaries.

    Returns:
        List of day dicts, see parse_archive.

    Raises:
        requests.RequestException: If the request fails.
    """
    response = requests.get(ARCHIVE_URL, params={
        "latitude": latitude,
        "longitude": longitude,
        "start_date": start,
        "end_date": end,
        "daily": "temperature_2m_max,temperature_2m_min,temperature_2m_mean,precipitation_sum",
        "timezone": tz,
        "models": "era5",
    }, timeout=60)
    response.raise_for_status()
    return parse_archive(response.json())


def parse_archive(payload: dict) -> list[dict]:
    """Turn an Open-Meteo archive response into days: date, max, min, mean, rain. Incomplete days are dropped."""
    daily = payload["daily"]
    rows = zip(daily["time"], daily["temperature_2m_max"], daily["temperature_2m_min"],
               daily["temperature_2m_mean"], daily["precipitation_sum"])
    return [
        {"date": d, "max": high, "min": low, "mean": avg, "rain": rain}
        for d, high, low, avg, rain in rows
        if None not in (high, low, avg, rain)
    ]


def station_days(
    obs: list[dict],
    tz: str = DEFAULT_TZ,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    now: datetime | None = None,
) -> list[dict]:
    """Complete local days from observations: date, max, min, mean, rain. Today and patchy days are left out."""
    rain = {d["date"]: d["total"] for d in daily_totals(obs, "precip_accum_local_day", tz)}
    return [
        {"date": d["date"], "max": d["max"], "min": d["min"], "mean": d["mean"], "rain": rain.get(d["date"])}
        for d in daily_summaries(obs, "air_temperature", tz, poll_interval, now)
    ]


def station_offset(station: list[dict], archive: list[dict], field: str, around: str | None = None) -> dict | None:
    """
    Median of station minus archive, over days both have.

    Uses days within OFFSET_WINDOW_DAYS of `around`, because a station's
    bias changes with the season. Falls back to every shared day if there
    are too few nearby.

    Returns:
        dict with offset and days (how many it's based on), or None if
        there are fewer than MIN_OFFSET_DAYS shared days.
    """
    by_date = {d["date"]: d[field] for d in archive}
    pairs = [(d["date"], d[field] - by_date[d["date"]]) for d in station if d["date"] in by_date]
    if around is not None:
        centre = date.fromisoformat(around)
        near = [p for p in pairs if abs((date.fromisoformat(p[0]) - centre).days) <= OFFSET_WINDOW_DAYS]
        if len(near) >= MIN_OFFSET_DAYS:
            pairs = near
    if len(pairs) < MIN_OFFSET_DAYS:
        return None
    return {"offset": round(median(p[1] for p in pairs), 2), "days": len(pairs)}


def rain_ratio(station: list[dict], archive: list[dict]) -> dict | None:
    """
    Station rain divided by archive rain, over days both have.

    Returns:
        dict with ratio and days, or None if there are fewer than
        MIN_OFFSET_DAYS shared days or too little rain on them.
    """
    by_date = {d["date"]: d["rain"] for d in archive}
    pairs = [(d["rain"], by_date[d["date"]]) for d in station if d["rain"] is not None and d["date"] in by_date]
    ours, theirs = sum(p[0] for p in pairs), sum(p[1] for p in pairs)
    if len(pairs) < MIN_OFFSET_DAYS or theirs < MIN_RATIO_RAIN or ours <= 0:
        return None
    return {"ratio": round(ours / theirs, 2), "days": len(pairs)}


def percentile_rank(value: float, values: list[float]) -> int:
    """Percentage of `values` below `value`, counting ties as half. 0 to 100."""
    below = sum(v < value for v in values)
    ties = sum(v == value for v in values)
    return round(100 * (below + ties / 2) / len(values))


def describe_percentile(percentile: int, high: str = "warm", low: str = "cold") -> str:
    """Percentile as plain English, such as 'Unusually warm'."""
    if percentile >= 98: return f"Exceptionally {high}"
    if percentile >= 90: return f"Unusually {high}"
    if percentile >= 70: return f"On the {high} side"
    if percentile > 30: return "Typical"
    if percentile > 10: return f"On the {low} side"
    if percentile > 2: return f"Unusually {low}"
    return f"Exceptionally {low}"


def _quantile(ordered: list[float], q: float) -> float:
    position = (len(ordered) - 1) * q
    i = int(position)
    j = min(i + 1, len(ordered) - 1)
    return ordered[i] + (ordered[j] - ordered[i]) * (position - i)


class _Baseline:
    """One 30-year climate, looked up by calendar day."""

    def __init__(self, archive: list[dict], years: tuple[int, int]):
        self.days: dict[tuple[int, int], list[dict]] = {}
        for d in archive:
            year, month, day = (int(p) for p in d["date"].split("-"))
            if years[0] <= year <= years[1]:
                self.days.setdefault((month, day), []).append(d)

    def around(self, iso: str) -> list[dict]:
        centre = date.fromisoformat(iso)
        out = []
        for k in range(-WINDOW_DAYS, WINDOW_DAYS + 1):
            d = centre + timedelta(days=k)
            out += self.days.get((d.month, d.day), [])
        return out


def _compare_day(day: dict, station: list[dict], archive: list[dict], baselines: dict) -> dict | None:
    out = {"date": day["date"], "temperatures": {}}
    for field in TEMPERATURES:
        offset = station_offset(station, archive, field, day["date"])
        if offset is None:
            return None
        climates = {}
        for name, baseline in baselines.items():
            values = [d[field] + offset["offset"] for d in baseline.around(day["date"])]
            normal = mean(values)
            percentile = percentile_rank(day[field], values)
            climates[name] = {
                "normal": round(normal, 1),
                "difference": round(day[field] - normal, 1),
                "percentile": percentile,
                "description": describe_percentile(percentile),
            }
        out["temperatures"][field] = {"value": round(day[field], 1), "climates": climates}
    return out


def _compare_month(month: str, days: list[dict], station: list[dict], archive: list[dict],
                   baselines: dict, ratio: dict | None) -> dict:
    """Station month against the same calendar days in each climate, so gaps in logging don't skew it."""
    rain_days = [d for d in days if d["rain"] is not None]
    year, number = (int(p) for p in month.split("-"))
    length = ((date(year, number, 28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
    offset = station_offset(station, archive, "mean", f"{month}-15")
    avg = mean(d["mean"] for d in days)
    rain = sum(d["rain"] for d in rain_days)

    climates = {}
    for name, baseline in baselines.items():
        def normal(subset, field):
            return [mean(b[field] for b in baseline.days[_calendar_day(d)]) for d in subset]
        entry = {"mean": None, "difference": None, "rain": None, "rain_percent": None}
        if offset is not None:
            usual = mean(normal(days, "mean")) + offset["offset"]
            entry["mean"] = round(usual, 1)
            entry["difference"] = round(avg - usual, 1)
        if rain_days and ratio is not None:
            usual_rain = sum(normal(rain_days, "rain")) * ratio["ratio"]
            entry["rain"] = round(usual_rain, 1)
            entry["rain_percent"] = round(100 * rain / usual_rain) if usual_rain else None
        climates[name] = entry

    return {
        "month": month,
        "days": len(days),
        "complete": len(days) == length,
        "mean": round(avg, 1),
        "max": round(max(d["max"] for d in days), 1),
        "min": round(min(d["min"] for d in days), 1),
        "rain": round(rain, 1) if rain_days else None,
        "climates": climates,
    }


def _calendar_day(day: dict) -> tuple[int, int]:
    _, month, number = day["date"].split("-")
    return int(month), int(number)


def compare_history(station: list[dict], archive: list[dict], series_days: int = 365) -> dict:
    """
    Compare the station's days with both climates.

    Args:
        station: Days from station_days.
        archive: Days from fetch_archive, covering 1961-2020 and as much
            of the station's own period as is available.
        series_days: How many recent days to include in `series`.

    Returns:
        dict with:
            latest  — latest complete day: each temperature with its normal,
                      difference, percentile and description per climate.
                      None until there are enough shared days for an offset
            months  — one entry per station month, against the same calendar
                      days in each climate
            series  — daily mean with the usual range (10th to 90th
                      percentile) and median for 1991-2020
            offset  — how much warmer the station runs than ERA5 overall
            rain_ratio — station rain as a multiple of ERA5 rain
            warming — 1991-2020 minus 1961-1990 annual mean for this location

    Raises:
        ValueError: If the archive doesn't cover both baselines.
    """
    baselines = {name: _Baseline(archive, years) for name, years in BASELINES.items()}
    for name, baseline in baselines.items():
        if len(baseline.days) < 366:
            raise ValueError(f"Archive does not cover {name}")

    by_month: dict[str, list[dict]] = {}
    for d in station:
        by_month.setdefault(d["date"][:7], []).append(d)

    ratio = rain_ratio(station, archive)

    series = []
    for d in station[-series_days:]:
        offset = station_offset(station, archive, "mean", d["date"])
        if offset is None:
            break
        usual = sorted(b["mean"] + offset["offset"] for b in baselines[CURRENT_BASELINE].around(d["date"]))
        series.append({
            "date": d["date"],
            "mean": round(d["mean"], 1),
            "low": round(_quantile(usual, 0.1), 1),
            "median": round(_quantile(usual, 0.5), 1),
            "high": round(_quantile(usual, 0.9), 1),
        })

    annual = {
        name: mean(d["mean"] for days in baseline.days.values() for d in days)
        for name, baseline in baselines.items()
    }

    return {
        "latest": _compare_day(station[-1], station, archive, baselines) if station else None,
        "months": [
            _compare_month(month, days, station, archive, baselines, ratio)
            for month, days in sorted(by_month.items())
            if len(days) >= MIN_MONTH_DAYS
        ],
        "series": series,
        "offset": station_offset(station, archive, "mean"),
        "rain_ratio": ratio,
        "warming": round(annual["1991-2020"] - annual["1961-1990"], 2),
    }
