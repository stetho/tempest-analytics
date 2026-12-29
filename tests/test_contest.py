"""Tests for contest.py"""

import pytest

from analytics.contest import ENTRANTS, predict_now, train_all
from analytics.scoreboard import FEATURES, UsualChance, latest_conditions, rain_dataset, replay, score
from tests.test_scoreboard import HOUR, day_of, make_db


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    """45 days. Every third day is wet from midday, and humidity gives it away 3 hours early."""
    rows = []
    for d in range(45):
        wet = d % 3 == 0
        for t, _, r in day_of(12 if wet else 30, step=1800):
            rows.append((d * 86400 + t, 95 if wet and 9 * HOUR <= t < 12 * HOUR else 60, r))
    return make_db(tmp_path_factory.mktemp("contest") / "a.db", rows)


@pytest.mark.parametrize("entrant", [e for e in ENTRANTS if e is not UsualChance], ids=lambda e: e.name)
def test_every_entrant_gives_chances(entrant, db):
    results = replay(rain_dataset(db), (entrant, UsualChance))
    assert results[entrant.name].between(0, 1).all()
    if entrant.kind == "model":
        assert score(results[entrant.name], results["rained"], results[UsualChance.name])["skill"] > 20


def test_features_do_not_contain_the_answer(db):
    df = rain_dataset(db)
    assert "rain_next_3h" not in FEATURES and set(FEATURES) <= set(df.columns)


def test_latest_matches_the_dataset(db):
    """Live predictions must be made from the same facts the models learned from."""
    now = latest_conditions(db)
    assert len(now) == 1 and list(now.columns) == [c for c in rain_dataset(db).columns if c != "rain_next_3h"]


def test_predict_now(db):
    said = predict_now(db, train_all(db))
    assert set(said) == {e.name for e in ENTRANTS} and all(0 <= v <= 100 for v in said.values())


def test_no_history(tmp_path):
    empty = make_db(tmp_path / "a.db", [])
    assert train_all(empty) == [] and predict_now(empty, []) == {}
