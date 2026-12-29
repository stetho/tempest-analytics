"""
contest.py — Machine learning models competing to predict rain.

Each one sees the same 19 facts about the weather at the time, including
how much it has rained in the last 1 and 3 hours, and gives a chance of
rain in the next 3. scoreboard.py scores them. Losers stay in.

Settings were chosen once, before scoring, and not tuned to the results.
Tuning them against the scoreboard would make it flatter whoever was
tuned hardest.

Needs scikit-learn.

Functions:
    contest_scoreboard — Every entrant scored on weather it hadn't seen
    train_all          — Every entrant trained on the whole history
    predict_now        — What each trained entrant says about the next 3 hours
"""

from pathlib import Path

from sklearn.ensemble import BaggingClassifier, HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier
from threadpoolctl import threadpool_limits

from analytics.scoreboard import FEATURES, MODELS, latest_conditions, rain_dataset, scoreboard


class _Entrant:
    kind = "model"

    def build(self):
        raise NotImplementedError

    def fit(self, df):
        self.model = self.build().fit(df[list(FEATURES)], df["rain_next_3h"].astype(bool))

    def predict(self, df):
        return self.model.predict_proba(df[list(FEATURES)])[:, 1]


class NearestNeighbours(_Entrant):
    """Finds the 50 most similar past hours and counts how many were followed by rain."""
    name = "KNN"

    def build(self):
        return make_pipeline(StandardScaler(), KNeighborsClassifier(min(50, self.rows)))

    def fit(self, df):
        self.rows = len(df)
        super().fit(df)


class BaggedTrees(_Entrant):
    """50 decision trees, each grown on a random draw of the past, take a vote."""
    name = "Bagged trees"

    def build(self):
        return BaggingClassifier(DecisionTreeClassifier(min_samples_leaf=20), n_estimators=50, random_state=0)


class RandomForest(_Entrant):
    """Bagged trees that also see a random few facts at each split, so they disagree more usefully."""
    name = "Random forest"

    def build(self):
        return RandomForestClassifier(100, min_samples_leaf=10, random_state=0)


class BoostedTrees(_Entrant):
    """Small trees grown one after another, each fixing the mistakes of the last."""
    name = "Boosted trees"

    def build(self):
        return HistGradientBoostingClassifier(
            max_iter=60, learning_rate=0.05, max_leaf_nodes=8, min_samples_leaf=30, random_state=0)


class Logistic(_Entrant):
    """A weighted sum of the facts, squashed into a chance."""
    name = "Logistic regression"

    def build(self):
        return make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))


ENTRANTS = (NearestNeighbours, BaggedTrees, RandomForest, BoostedTrees, Logistic, *MODELS)


def contest_scoreboard(db_path: Path) -> dict:
    """See scoreboard.scoreboard. Takes 20 seconds or so for 6 months of history, and grows with it."""
    # One thread is quicker for data this small, and leaves the rest of a small server alone.
    with threadpool_limits(1):
        return scoreboard(db_path, ENTRANTS)


def train_all(db_path: Path, entrants=ENTRANTS) -> list:
    """Every entrant trained on the whole history. Empty until it has seen both rain and dry."""
    df = rain_dataset(db_path)
    if df["rain_next_3h"].nunique() < 2:
        return []
    trained = [entrant() for entrant in entrants]
    with threadpool_limits(1):
        for model in trained:
            model.fit(df)
    return trained


def predict_now(db_path: Path, trained: list) -> dict[str, int]:
    """Percentage chance of rain in the next 3 hours from each trained model, by name."""
    now = latest_conditions(db_path)
    if now.empty:
        return {}
    return {model.name: round(100 * float(model.predict(now)[0])) for model in trained}
