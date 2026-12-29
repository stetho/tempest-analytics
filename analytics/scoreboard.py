"""
scoreboard.py — How good are the rain predictions, really?

Replays history. Each week, every model learns from the weeks before it
and predicts rain in the next 3 hours, once an hour. The score comes only
from weather the model hadn't seen, just as it would live.

Each model is scored next to simple guesses. A model that can't beat
"it rains 8% of the time" hasn't learned anything.

The score is the Brier score: the average squared gap between the
probability given and what happened. 0 is perfect. `skill` turns it into
a percentage improvement on always giving the usual chance of rain, so
above 0 is better than that guess and below 0 is worse.

To enter a model, add a class with `name`, `fit(df)` and `predict(df)`
(returning a probability per row). The machine learning entrants are in
contest.py.

Functions:
    rain_dataset — One row per hour: what was known, and whether it rained next
    latest_conditions — The same for the latest reading, to predict from
    replay       — Weekly train-then-predict over the whole history
    score        — Brier score, skill and calibration
    scoreboard   — Everything the dashboard shows
"""

from pathlib import Path

import numpy as np
import pandas as pd

from analytics.database import connect
from analytics.ml import NaiveBayesRainPredictor, categorise_humidity
from analytics.records import LOCAL_TZ

HOUR = 3600
LOOKAHEAD = 3 * HOUR
WET_MM = 0.2                    # one tip of a standard rain gauge
TOLERANCE = 900                 # how far from the exact time a reading can be
WARM_UP_DAYS = 28
STEP_DAYS = 7


READINGS = ("air_temperature", "dew_point", "relative_humidity", "sea_level_pressure", "pressure_trend",
            "wind_avg", "wind_gust", "wind_direction", "solar_radiation", "precip_accum_local_day")

# What the contest models are shown. Everything is known at the time of the prediction.
FEATURES = ("temperature", "humidity", "pressure", "wind", "gust", "wind_east", "wind_north", "sunshine",
            "dew_point_gap", "humidity_1h", "humidity_3h", "pressure_1h", "pressure_3h",
            "temperature_1h", "temperature_3h", "log_rain_1h", "log_rain_3h", "hour_sin", "hour_cos")


def _readings(db_path: Path, tz: str = LOCAL_TZ) -> pd.DataFrame:
    with connect(db_path) as conn:
        rows = conn.execute(f"SELECT timestamp, {', '.join(READINGS)} FROM observations ORDER BY timestamp").fetchall()
    obs = pd.DataFrame([dict(r) for r in rows], columns=["timestamp", *READINGS])
    obs = obs.astype({"timestamp": "int64", **{c: float for c in READINGS if c != "pressure_trend"}})
    obs = obs.dropna(subset=["relative_humidity", "precip_accum_local_day"]).reset_index(drop=True)
    # The station revises its daily total slightly downwards now and then, so only
    # a new local day counts as a reset. Whatever it then shows is new rain.
    total = obs["precip_accum_local_day"].astype(float)
    day = pd.to_datetime(obs["timestamp"], unit="s", utc=True).dt.tz_convert(tz).dt.date
    obs["fallen"] = total.diff().where(day == day.shift(), total).cumsum()
    return obs


def _reading_at(obs: pd.DataFrame, times: pd.Series, column: str) -> np.ndarray:
    """The reading nearest each time, or NaN if there's none within TOLERANCE."""
    return pd.merge_asof(pd.DataFrame({"timestamp": times.to_numpy()}), obs[["timestamp", column]],
                         on="timestamp", direction="nearest", tolerance=TOLERANCE)[column].to_numpy(float)


def _describe(obs: pd.DataFrame, now: pd.DataFrame) -> pd.DataFrame:
    """What was known at each row of `now`, which holds some of the rows of `obs`."""
    times = now["timestamp"]
    before = {(column, hours): _reading_at(obs, times - hours * HOUR, column)
              for column in ("relative_humidity", "sea_level_pressure", "air_temperature", "fallen")
              for hours in (1, 3)}
    value = {c: now[c].to_numpy(float) for c in READINGS if c != "pressure_trend"}
    fallen = now["fallen"].to_numpy(float)
    direction = np.radians(value["wind_direction"])
    hour = 2 * np.pi * (times.to_numpy() % 86400) / 86400
    rain_1h, rain_3h = (np.maximum(fallen - before["fallen", h], 0) for h in (1, 3))
    humidity_1h = value["relative_humidity"] - before["relative_humidity", 1]
    return pd.DataFrame({
        "timestamp": times.to_numpy(),
        "pressure_trend": now["pressure_trend"].to_numpy(),
        "humidity_cat": [categorise_humidity(h) for h in value["relative_humidity"]],
        "humidity_rising": humidity_1h > 0,
        "rain_last_3h": rain_3h,
        "temperature": value["air_temperature"],
        "humidity": value["relative_humidity"],
        "pressure": value["sea_level_pressure"],
        "wind": value["wind_avg"],
        "gust": value["wind_gust"],
        "wind_east": np.sin(direction),
        "wind_north": np.cos(direction),
        "sunshine": value["solar_radiation"],
        "dew_point_gap": value["air_temperature"] - value["dew_point"],
        "humidity_1h": humidity_1h,
        "humidity_3h": value["relative_humidity"] - before["relative_humidity", 3],
        "pressure_1h": value["sea_level_pressure"] - before["sea_level_pressure", 1],
        "pressure_3h": value["sea_level_pressure"] - before["sea_level_pressure", 3],
        "temperature_1h": value["air_temperature"] - before["air_temperature", 1],
        "temperature_3h": value["air_temperature"] - before["air_temperature", 3],
        "log_rain_1h": np.log1p(rain_1h),
        "log_rain_3h": np.log1p(rain_3h),
        "hour_sin": np.sin(hour),
        "hour_cos": np.cos(hour),
    })


def rain_dataset(db_path: Path) -> pd.DataFrame:
    """
    One row per hour: what was known then, and whether it rained next.

    Rain is measured from the running daily total. The `precip` column
    only covers the minute of each reading, so it misses most showers.
    Hours missing any reading, or without one 3 hours later, are dropped.

    Returns:
        DataFrame: timestamp, pressure_trend, humidity_cat,
        humidity_rising, rain_last_3h (mm), FEATURES and rain_next_3h.
    """
    obs = _readings(db_path)
    hourly = obs.groupby(obs["timestamp"] // HOUR).first().reset_index(drop=True)
    df = _describe(obs, hourly)
    rain = _reading_at(obs, hourly["timestamp"] + LOOKAHEAD, "fallen") - hourly["fallen"].to_numpy(float)
    df["rain_next_3h"] = rain >= WET_MM - 1e-9
    return df[~np.isnan(rain)].dropna().reset_index(drop=True)


def latest_conditions(db_path: Path) -> pd.DataFrame:
    """The latest reading as a one-row dataset without the outcome. Empty if anything it needs is missing."""
    obs = _readings(db_path)
    return _describe(obs, obs.tail(1)).dropna()


class UsualChance:
    """Always gives the share of past hours that were followed by rain."""
    name = "Usual chance"
    kind = "guess"

    def fit(self, df):
        self.chance = df["rain_next_3h"].mean()

    def predict(self, df):
        return np.full(len(df), self.chance)


class SameAsNow:
    """If it rained in the last 3 hours, how often did it rain in the next 3? And if it didn't?"""
    name = "Same as now"
    kind = "guess"

    def fit(self, df):
        wet = df["rain_last_3h"] >= WET_MM
        self.after = {}
        for state in (True, False):
            seen = df.loc[wet == state, "rain_next_3h"]
            self.after[state] = (seen.sum() + 1) / (len(seen) + 2)

    def predict(self, df):
        return np.where(df["rain_last_3h"] >= WET_MM, self.after[True], self.after[False])


class NaiveBayes:
    """The dashboard's rain model."""
    name = "Naive Bayes"
    kind = "model"

    def fit(self, df):
        self.model = NaiveBayesRainPredictor().fit(df)
        self.known = {}

    def predict(self, df):
        def one(key):
            if key not in self.known:
                self.known[key] = self.model.predict_proba(*key)["rain_probability"]
            return self.known[key]
        return np.array([one(k) for k in zip(df["humidity_cat"], df["pressure_trend"], df["humidity_rising"])])


MODELS = (NaiveBayes, SameAsNow, UsualChance)


def replay(df: pd.DataFrame, models=MODELS) -> pd.DataFrame:
    """
    Predict every hour after the warm-up, learning only from the past.

    Training stops 3 hours before each test week starts, because the
    outcome of a later hour wouldn't have been known yet.

    Returns:
        DataFrame: timestamp, rained, and one probability column per model.
    """
    parts = []
    if not df.empty:
        start = df["timestamp"].iloc[0] + WARM_UP_DAYS * 86400
        while start <= df["timestamp"].iloc[-1]:
            end = start + STEP_DAYS * 86400
            train = df[df["timestamp"] < start - LOOKAHEAD]
            test = df[(df["timestamp"] >= start) & (df["timestamp"] < end)]
            start = end
            # A model needs to have seen both outcomes.
            if test.empty or train["rain_next_3h"].nunique() < 2:
                continue
            part = pd.DataFrame({"timestamp": test["timestamp"], "rained": test["rain_next_3h"].astype(bool)})
            for model in models:
                entry = model()
                entry.fit(train)
                part[model.name] = entry.predict(test)
            parts.append(part)
    if not parts:
        return pd.DataFrame(columns=["timestamp", "rained", *(m.name for m in models)])
    return pd.concat(parts, ignore_index=True)


def score(chance: np.ndarray, rained: np.ndarray, usual: np.ndarray) -> dict:
    """
    Score one model's probabilities.

    Args:
        chance: Probability of rain given for each hour.
        rained: Whether it rained.
        usual: What UsualChance gave for the same hours, for `skill`.

    Returns:
        dict: brier, skill (% better than usual) and calibration (what
        happened when the model gave each range of chances).
    """
    chance, rained = np.asarray(chance, float), np.asarray(rained, bool)
    brier = np.mean((chance - rained) ** 2)
    reference = np.mean((np.asarray(usual, float) - rained) ** 2)
    calibration = []
    for low in range(0, 100, 20):
        inside = (chance >= low / 100) & ((chance < (low + 20) / 100) | (low == 80))
        if inside.any():
            calibration.append({"from": low, "to": low + 20, "hours": int(inside.sum()),
                                "said": round(float(100 * chance[inside].mean())),
                                "happened": round(float(100 * rained[inside].mean()))})
    return {
        "brier": round(float(brier), 4),
        "skill": round(float(100 * (1 - brier / reference)), 1) if reference else None,
        "calibration": calibration,
    }


def scoreboard(db_path: Path, models=MODELS) -> dict:
    """
    Score every model on the station's history.

    Returns:
        dict: hours scored, wet_percent, first and last timestamp scored,
        months (YYYY-MM, UTC) and models, best first, each with skill
        overall and in by_month. hours is 0 until there's enough history.
    """
    # UsualChance is what the others are measured against, so it always runs.
    runners = models if UsualChance in models else (*models, UsualChance)
    results = replay(rain_dataset(db_path), runners)
    if results.empty:
        return {"hours": 0, "wet_percent": None, "first": None, "last": None, "months": [], "models": []}
    rained = results["rained"].to_numpy(bool)
    month = pd.to_datetime(results["timestamp"], unit="s").dt.strftime("%Y-%m")
    months = sorted(month.unique())
    table = []
    for m in models:
        entry = {"name": m.name, "kind": m.kind, **score(results[m.name], rained, results[UsualChance.name])}
        entry["by_month"] = [
            score(part[m.name], part["rained"], part[UsualChance.name])["skill"]
            for part in (results[month == name] for name in months)]
        table.append(entry)
    return {
        "hours": len(results),
        "wet_percent": round(float(100 * rained.mean()), 1),
        "first": int(results["timestamp"].iloc[0]),
        "last": int(results["timestamp"].iloc[-1]),
        "months": months,
        "models": sorted(table, key=lambda m: m["brier"]),
    }
