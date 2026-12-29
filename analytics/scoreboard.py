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
(returning a probability per row) to MODELS.

Functions:
    rain_dataset — One row per hour: what was known, and whether it rained next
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


def rain_dataset(db_path: Path, tz: str = LOCAL_TZ) -> pd.DataFrame:
    """
    One row per hour with the readings at that time and the outcome.

    Rain is measured from the running daily total. The `precip` column
    only covers the minute of each reading, so it misses most showers.
    Hours without a reading near enough at both ends are dropped.

    Returns:
        DataFrame: timestamp, relative_humidity, pressure_trend,
        humidity_cat, humidity_rising, rain_last_3h (mm), rain_next_3h.
    """
    with connect(db_path) as conn:
        rows = conn.execute("""
            SELECT timestamp, relative_humidity, pressure_trend, precip_accum_local_day
            FROM observations
            WHERE relative_humidity IS NOT NULL AND precip_accum_local_day IS NOT NULL
            ORDER BY timestamp ASC
        """).fetchall()
    obs = pd.DataFrame([dict(r) for r in rows],
                       columns=["timestamp", "relative_humidity", "pressure_trend", "precip_accum_local_day"])
    if obs.empty:
        return obs.assign(humidity_cat=[], humidity_rising=[], rain_last_3h=[], rain_next_3h=[])

    # The station revises its daily total slightly downwards now and then, so only
    # a new local day counts as a reset. Whatever it then shows is new rain.
    total = obs["precip_accum_local_day"]
    day = pd.to_datetime(obs["timestamp"], unit="s", utc=True).dt.tz_convert(tz).dt.date
    obs["fallen"] = total.diff().where(day == day.shift(), total).cumsum()

    hourly = obs.groupby(obs["timestamp"] // HOUR, as_index=False).first()

    def reading(offset: int, column: str) -> np.ndarray:
        wanted = pd.DataFrame({"timestamp": hourly["timestamp"] + offset})
        return pd.merge_asof(wanted, obs[["timestamp", column]], on="timestamp",
                             direction="nearest", tolerance=TOLERANCE)[column].to_numpy()

    humidity_before = reading(-HOUR, "relative_humidity")
    fallen_before = reading(-LOOKAHEAD, "fallen")
    fallen_after = reading(LOOKAHEAD, "fallen")

    hourly["humidity_cat"] = hourly["relative_humidity"].map(categorise_humidity)
    hourly["humidity_rising"] = hourly["relative_humidity"] > humidity_before
    hourly["rain_last_3h"] = (hourly["fallen"] - fallen_before).clip(lower=0)
    hourly["rain_next_3h"] = fallen_after - hourly["fallen"] >= WET_MM - 1e-9

    known = ~(np.isnan(humidity_before) | np.isnan(fallen_before) | np.isnan(fallen_after))
    return hourly[known].drop(columns=["precip_accum_local_day", "fallen"]).reset_index(drop=True)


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
        and models, best first. hours is 0 until there's enough history.
    """
    results = replay(rain_dataset(db_path), models)
    if results.empty:
        return {"hours": 0, "wet_percent": None, "first": None, "last": None, "models": []}
    rained = results["rained"].to_numpy(bool)
    table = [
        {"name": m.name, "kind": m.kind,
         **score(results[m.name], rained, results[UsualChance.name])}
        for m in models
    ]
    return {
        "hours": len(results),
        "wet_percent": round(float(100 * rained.mean()), 1),
        "first": int(results["timestamp"].iloc[0]),
        "last": int(results["timestamp"].iloc[-1]),
        "models": sorted(table, key=lambda m: m["brier"]),
    }
