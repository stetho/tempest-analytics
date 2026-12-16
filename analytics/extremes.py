"""
extremes.py — Day-scale and window-scale extremes for the records cards.

Pure functions: a list of observation dicts in (each with at least
`timestamp` plus the fields used), a dict out. No DB access.

Days are local days (Europe/London by default), so a BST evening
counts towards the right date. Days with poor coverage and the day
still in progress are left out, so a half-logged day can't set a
"biggest range" or "coldest day" record.

Functions:
    daily_summaries       — Per-day min/max/mean of one field, coverage-filtered
    daily_totals          — Per-day value of a running daily total (rain, rain minutes)
    spell_runs            — Longest and current run of consecutive matching days
    window_changes        — Change in a field over a fixed time window
    temperature_extremes  — Daily range, warmest night, coldest day, 1h drop/rise
    pressure_extremes     — 3h fall/rise, longest run above a threshold
    rain_extremes         — Wettest hour, most rain minutes, longest wet spell
    wind_extremes         — Calmest day
    seasonal_records      — First and latest air frost, first warm day, frost-free run
"""

from datetime import datetime, date
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Europe/London"
DEFAULT_POLL_INTERVAL = 600     # seconds, matches tempest-logger
MIN_DAY_COVERAGE = 0.8          # a day needs 80% of its expected observations
HIGH_PRESSURE_MB = 1020.0


def _local(ts: int, tz: ZoneInfo) -> datetime:
    return datetime.fromtimestamp(ts, tz)


def _fmt(ts: int, tz: ZoneInfo) -> str:
    return _local(ts, tz).strftime("%Y-%m-%d %H:%M %Z")


def daily_summaries(
    obs: list[dict],
    field: str,
    tz: str = DEFAULT_TZ,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    now: datetime | None = None,
    min_coverage: float = MIN_DAY_COVERAGE,
    include_today: bool = False,
) -> list[dict]:
    """
    Group observations by local date and return min/max/mean of `field`.

    Args:
        obs: Observations, any order. Rows where `field` is None are skipped.
        field: Column to summarise, e.g. "air_temperature".
        tz: IANA timezone for the local day boundary.
        poll_interval: Seconds between observations, used for coverage.
        now: Treat this moment's local date as in progress and drop it.
            Defaults to the current time.
        min_coverage: Fraction of expected observations a day needs.
        include_today: Keep the day in progress (and skip its coverage check).

    Returns:
        List of dicts sorted by date, one per qualifying day:
        date, min, min_ts, max, max_ts, mean, count.
    """
    zone = ZoneInfo(tz)
    today = (now or datetime.now(zone)).astimezone(zone).date()
    expected = 86400 / poll_interval

    days: dict[date, dict] = {}
    for o in obs:
        value = o.get(field)
        if value is None:
            continue
        d = _local(o["timestamp"], zone).date()
        day = days.get(d)
        if day is None:
            days[d] = {"min": value, "min_ts": o["timestamp"],
                       "max": value, "max_ts": o["timestamp"], "count": 1, "sum": value}
            continue
        day["count"] += 1
        day["sum"] += value
        if value < day["min"]:
            day["min"], day["min_ts"] = value, o["timestamp"]
        if value > day["max"]:
            day["max"], day["max_ts"] = value, o["timestamp"]

    out = []
    for d, v in sorted(days.items()):
        if d == today and include_today:
            pass
        elif d == today or v["count"] < expected * min_coverage:
            continue
        total = v.pop("sum")
        out.append({"date": d.isoformat(), **v, "mean": round(total / v["count"], 2)})
    return out


def window_changes(
    obs: list[dict],
    field: str,
    window: int,
    tolerance: int = 300,
) -> list[dict]:
    """
    Change in `field` over `window` seconds, ending at each observation.

    For each observation, find the earlier observation closest to
    `window` seconds before it (within `tolerance`). Gaps in logging
    simply produce no pair, so a logger outage can't fake a big change.

    Returns:
        List of dicts: start_ts, end_ts, start, end, change (end - start).
    """
    rows = sorted(
        (o for o in obs if o.get(field) is not None),
        key=lambda o: o["timestamp"],
    )
    out = []
    j = 0
    for o in rows:
        target = o["timestamp"] - window
        # advance j to the first row at or after target - tolerance
        while j < len(rows) and rows[j]["timestamp"] < target - tolerance:
            j += 1
        best = None
        k = j
        while k < len(rows) and rows[k]["timestamp"] <= target + tolerance:
            if best is None or abs(rows[k]["timestamp"] - target) < abs(best["timestamp"] - target):
                best = rows[k]
            k += 1
        if best is None or best["timestamp"] >= o["timestamp"]:
            continue
        out.append({
            "start_ts": best["timestamp"],
            "end_ts": o["timestamp"],
            "start": best[field],
            "end": o[field],
            "change": round(o[field] - best[field], 2),
        })
    return out


def _day_record(day: dict | None, value: float, unit: str, description: str, **extra) -> dict | None:
    if day is None:
        return None
    return {"value": round(value, 1), "unit": unit, "date": day["date"],
            "description": description, **extra}


def _window_record(change: dict | None, value: float, unit: str, description: str, zone: ZoneInfo) -> dict | None:
    if change is None:
        return None
    return {
        "value": round(value, 1),
        "unit": unit,
        "description": description,
        "from": change["start"],
        "to": change["end"],
        "start_ts": change["start_ts"],
        "end_ts": change["end_ts"],
        "date": _local(change["end_ts"], zone).date().isoformat(),
        "datetime": _fmt(change["end_ts"], zone),
    }


def temperature_extremes(
    obs: list[dict],
    tz: str = DEFAULT_TZ,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    now: datetime | None = None,
) -> dict:
    """
    Temperature records from observations with `air_temperature`.

    Returns:
        dict with biggest_daily_range, warmest_night (highest daily
        minimum), coldest_day (lowest daily maximum), biggest_hourly_drop
        and biggest_hourly_rise. Each is None until there's enough data.
    """
    zone = ZoneInfo(tz)
    days = daily_summaries(obs, "air_temperature", tz, poll_interval, now)

    widest = max(days, key=lambda d: d["max"] - d["min"], default=None)
    warm_night = max(days, key=lambda d: d["min"], default=None)
    cold_day = min(days, key=lambda d: d["max"], default=None)

    hourly = window_changes(obs, "air_temperature", 3600)
    drop = min(hourly, key=lambda c: c["change"], default=None)
    rise = max(hourly, key=lambda c: c["change"], default=None)
    if drop is not None and drop["change"] >= 0:
        drop = None
    if rise is not None and rise["change"] <= 0:
        rise = None

    return {
        "biggest_daily_range": _day_record(
            widest, widest["max"] - widest["min"] if widest else 0,
            "°C", "Biggest daily range",
            high=widest["max"] if widest else None,
            low=widest["min"] if widest else None,
        ),
        "warmest_night": _day_record(
            warm_night, warm_night["min"] if warm_night else 0,
            "°C", "Warmest night",
            datetime=_fmt(warm_night["min_ts"], zone) if warm_night else None,
        ),
        "coldest_day": _day_record(
            cold_day, cold_day["max"] if cold_day else 0,
            "°C", "Coldest day",
            datetime=_fmt(cold_day["max_ts"], zone) if cold_day else None,
        ),
        "biggest_hourly_drop": _window_record(
            drop, -drop["change"] if drop else 0, "°C", "Biggest 1-hour drop", zone),
        "biggest_hourly_rise": _window_record(
            rise, rise["change"] if rise else 0, "°C", "Biggest 1-hour rise", zone),
    }


def _longest_run(obs: list[dict], field: str, threshold: float, max_gap: int) -> dict | None:
    rows = sorted((o for o in obs if o.get(field) is not None), key=lambda o: o["timestamp"])
    best = None
    start = prev = None
    for o in rows:
        above = o[field] >= threshold
        if above and start is not None and o["timestamp"] - prev <= max_gap:
            prev = o["timestamp"]
        elif above:
            start = prev = o["timestamp"]
        else:
            start = prev = None
        if start is not None and (best is None or prev - start > best[1] - best[0]):
            best = (start, prev)
    if best is None:
        return None
    last = rows[-1]["timestamp"]
    return {"start_ts": best[0], "end_ts": best[1], "ongoing": best[1] == last and start == best[0]}


def pressure_extremes(
    obs: list[dict],
    tz: str = DEFAULT_TZ,
    threshold: float = HIGH_PRESSURE_MB,
    max_gap: int = 1800,
) -> dict:
    """
    Pressure records from observations with `sea_level_pressure`.

    Args:
        threshold: Pressure (mb) that counts as "high" for the run record.
        max_gap: Longest logging gap (s) that doesn't break a run.

    Returns:
        dict with biggest_3h_fall, biggest_3h_rise and
        longest_high_pressure_run. Each is None until there's data.
    """
    zone = ZoneInfo(tz)
    changes = window_changes(obs, "sea_level_pressure", 3 * 3600)
    fall = min(changes, key=lambda c: c["change"], default=None)
    rise = max(changes, key=lambda c: c["change"], default=None)
    if fall is not None and fall["change"] >= 0:
        fall = None
    if rise is not None and rise["change"] <= 0:
        rise = None

    run = _longest_run(obs, "sea_level_pressure", threshold, max_gap)
    run_record = None
    if run is not None:
        run_record = {
            "value": round((run["end_ts"] - run["start_ts"]) / 3600, 1),
            "unit": "hours",
            "description": f"Longest run above {threshold:g} mb",
            "start": _fmt(run["start_ts"], zone),
            "end": _fmt(run["end_ts"], zone),
            "start_date": _local(run["start_ts"], zone).date().isoformat(),
            "end_date": _local(run["end_ts"], zone).date().isoformat(),
            "is_ongoing": run["ongoing"],
        }

    return {
        "biggest_3h_fall": _window_record(
            fall, -fall["change"] if fall else 0, "mb", "Biggest 3-hour fall", zone),
        "biggest_3h_rise": _window_record(
            rise, rise["change"] if rise else 0, "mb", "Biggest 3-hour rise", zone),
        "longest_high_pressure_run": run_record,
    }


def daily_totals(obs: list[dict], field: str, tz: str = DEFAULT_TZ) -> list[dict]:
    """
    Per local day, the largest value of a running daily total that resets
    at local midnight, such as precip_accum_local_day. Includes today.

    Returns:
        List of dicts sorted by date: date, total.
    """
    zone = ZoneInfo(tz)
    days: dict[date, float] = {}
    for o in obs:
        value = o.get(field)
        if value is None:
            continue
        d = _local(o["timestamp"], zone).date()
        if d not in days or value > days[d]:
            days[d] = value
    return [{"date": d.isoformat(), "total": v} for d, v in sorted(days.items())]


def spell_runs(daily: list[dict], in_spell) -> dict:
    """
    Longest and current run of consecutive days where in_spell(day) is true.

    Days missing from `daily` (logger outages) don't break a run; the
    days either side are treated as consecutive.

    Returns:
        dict: longest, start_date, end_date, current, current_start.
    """
    longest, start, end = 0, None, None
    run, run_start = 0, None
    for day in daily:
        if in_spell(day):
            if run == 0:
                run_start = day["date"]
            run += 1
            if run > longest:
                longest, start, end = run, run_start, day["date"]
        else:
            run, run_start = 0, None
    return {"longest": longest, "start_date": start, "end_date": end,
            "current": run, "current_start": run_start}


def rain_extremes(
    obs: list[dict],
    tz: str = DEFAULT_TZ,
    wet_threshold: float = 0.2,
) -> dict:
    """
    Rain records from observations with precip_accum_last_1hr,
    precip_minutes_local_day and precip_accum_local_day.

    Args:
        wet_threshold: mm in a day that counts as a wet day (0.2 mm, the
            same as analytics.rain.spell_tracker and the dry spell record).

    Returns:
        dict with wettest_hour, most_rain_minutes and longest_wet_spell.
        Each is None until there's been some rain.
    """
    zone = ZoneInfo(tz)

    hours = [o for o in obs if o.get("precip_accum_last_1hr")]
    wettest = max(hours, key=lambda o: o["precip_accum_last_1hr"], default=None)
    wettest_hour = None
    if wettest is not None:
        wettest_hour = {
            "value": round(wettest["precip_accum_last_1hr"], 1),
            "unit": "mm",
            "description": "Wettest hour",
            "date": _local(wettest["timestamp"], zone).date().isoformat(),
            "datetime": _fmt(wettest["timestamp"], zone),
        }

    minutes = daily_totals(obs, "precip_minutes_local_day", tz)
    most = max(minutes, key=lambda d: d["total"], default=None)
    most_minutes = None
    if most is not None and most["total"] > 0:
        most_minutes = {
            "value": int(most["total"]),
            "unit": "minutes",
            "description": "Most rain minutes in a day",
            "date": most["date"],
        }

    rain = daily_totals(obs, "precip_accum_local_day", tz)
    runs = spell_runs(rain, lambda d: d["total"] >= wet_threshold)
    wet_spell = None
    if runs["longest"] > 0:
        wet_spell = {
            "value": runs["longest"],
            "unit": "days",
            "description": "Longest wet spell",
            "start_date": runs["start_date"],
            "end_date": runs["end_date"],
            "current_streak_days": runs["current"],
            "current_streak_start": runs["current_start"],
            "is_ongoing_record": runs["current"] > 0 and runs["current"] >= runs["longest"],
        }

    return {
        "wettest_hour": wettest_hour,
        "most_rain_minutes": most_minutes,
        "longest_wet_spell": wet_spell,
    }


def wind_extremes(
    obs: list[dict],
    tz: str = DEFAULT_TZ,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    now: datetime | None = None,
) -> dict:
    """
    Wind records from observations with wind_avg (mph).

    Returns:
        dict with calmest_day: the lowest daily mean wind of a well-logged
        day, with that day's highest 10-minute average. None until there's a full day.
    """
    days = daily_summaries(obs, "wind_avg", tz, poll_interval, now)
    calm = min(days, key=lambda d: d["mean"], default=None)
    calmest = None
    if calm is not None:
        calmest = {
            "value": round(calm["mean"], 1),
            "unit": "mph",
            "description": "Calmest day",
            "date": calm["date"],
            "max_avg": calm["max"],
        }
    return {"calmest_day": calmest}


def frost_season(day: date) -> tuple[date, str]:
    """
    The frost season a date belongs to: 1 July to 30 June, matching the
    Home Assistant frost log, so one autumn-to-spring winter is one season.

    Returns:
        (season start date, label such as "2026-27")
    """
    year = day.year if day.month >= 7 else day.year - 1
    return date(year, 7, 1), f"{year}-{str(year + 1)[-2:]}"


def seasonal_records(
    obs: list[dict],
    tz: str = DEFAULT_TZ,
    now: datetime | None = None,
    frost_at: float = 0.0,
    warm_at: float = 20.0,
) -> dict:
    """
    Seasonal firsts from observations with air_temperature (°C).

    Air frost is a reading at or below `frost_at` (0.0 °C, the same as the
    HA frost log). The warm day is the calendar year's first day reaching
    `warm_at`. A season or year is flagged partial when logging began
    after it started, so "first" may not really be first.

    Returns:
        dict with frost_season, records_began, first_air_frost,
        latest_air_frost, air_frost_days, first_warm_day and
        longest_frost_free_run. Records are None until they happen.
    """
    zone = ZoneInfo(tz)
    today = (now or datetime.now(zone)).astimezone(zone).date()
    days = daily_summaries(obs, "air_temperature", tz, min_coverage=0,
                           include_today=True, now=now)
    if not days:
        return {"frost_season": frost_season(today)[1], "records_began": None,
                "first_air_frost": None, "latest_air_frost": None, "air_frost_days": 0,
                "first_warm_day": None, "longest_frost_free_run": None}

    began = date.fromisoformat(days[0]["date"])
    season_start, season_label = frost_season(today)

    frosts = [d for d in days
              if d["min"] <= frost_at and date.fromisoformat(d["date"]) >= season_start]

    def frost_record(d, description):
        return {"value": d["min"], "unit": "°C", "description": description,
                "date": d["date"], "datetime": _fmt(d["min_ts"], zone),
                "partial": began > season_start}

    year_start = date(today.year, 1, 1)
    warm = next((d for d in days
                 if d["max"] >= warm_at and date.fromisoformat(d["date"]) >= year_start), None)
    first_warm = None
    if warm is not None:
        first_warm = {"value": warm["max"], "unit": "°C", "threshold": warm_at,
                      "description": "First warm day", "date": warm["date"],
                      "year": today.year, "partial": began > year_start}

    runs = spell_runs(days, lambda d: d["min"] > frost_at)
    frost_free = None
    if runs["longest"] > 0:
        frost_free = {
            "value": runs["longest"], "unit": "days",
            "description": "Longest frost-free run",
            "start_date": runs["start_date"], "end_date": runs["end_date"],
            "is_ongoing": runs["current"] > 0 and runs["current"] >= runs["longest"],
            # A run that starts on the first day of logging may have begun earlier
            "partial": runs["start_date"] == days[0]["date"],
        }

    return {
        "frost_season": season_label,
        "records_began": began.isoformat(),
        "first_air_frost": frost_record(frosts[0], "First air frost") if frosts else None,
        "latest_air_frost": frost_record(frosts[-1], "Latest air frost") if frosts else None,
        "air_frost_days": len(frosts),
        "first_warm_day": first_warm,
        "longest_frost_free_run": frost_free,
    }
