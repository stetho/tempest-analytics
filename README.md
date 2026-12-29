# Tempest Analytics

A pure Python library of meteorological calculations built around data from the
[WeatherFlow Tempest](https://weatherflow.com/tempest-weather-system/) personal
weather station API.

Each module takes plain numbers in and returns structured results — no database
dependencies, no side effects (a handful of functions call out to the free
[Open-Meteo](https://open-meteo.com/) API for forecast/model data, noted where
relevant). Designed to be imported by the
[tempest-dashboard](https://github.com/stetho/tempest-dashboard) project, but
usable independently with any weather data source.

## Modules

### `pressure.py`
Pressure-based forecasting and trend analysis.

- **`pressure_change_rate`** — Rate of pressure change in mb/hour from a series
  of observations. Positive values indicate rising pressure, negative indicate falling.
- **`zambretti_forecast`** — The Zambretti Forecaster (1920): uses sea level pressure,
  trend, and season to produce a plain-English forecast. Seasonally adjusted for
  Northern Europe. Returns a forecast letter (A–Z) and description such as
  "Unsettled, rain later" or "Settled fine".
- **`storm_predictor`** — Rain probability over the next few hours from pressure
  change rate and current pressure level. Returns a probability, category, and
  plain-English advice.

### `wind.py`
Wind speed, direction and turbulence calculations.

- **`beaufort_scale`** — Converts wind speed in mph to the Beaufort scale force
  (0–12) with description and sea state.
- **`gust_factor`** — Ratio of gust speed to average wind speed. Values above 2.0
  indicate turbulent conditions, common in urban environments.
- **`wind_direction_compass`** — Converts degrees (0–360) to a 16-point compass
  direction with abbreviation and plain-English description.
- **`wind_run`** — Total distance wind has travelled past the station over a period,
  in miles and km. Used in evapotranspiration calculations.

### `solar.py`
Solar radiation and UV calculations.

- **`theoretical_solar_radiation`** — Calculates the theoretical maximum solar
  radiation (W/m²) for a given location, date, and time using the solar position
  algorithm. Accounts for UTC offset (GMT/BST).
- **`clear_sky_index`** — Ratio of actual to theoretical solar radiation. Values
  near 1.0 indicate clear sky; lower values indicate cloud cover. Returns a
  plain-English description from "Clear sky" to "Overcast".
- **`uv_dose_accumulator`** — Integrates UV index over time to calculate cumulative
  UV dose in Standard Erythemal Dose (SED) units, peak UV index, hours above UV
  index 3, and WHO burn risk category.
- **`solar_energy_potential`** — Integrates solar radiation over the day to
  estimate cumulative solar energy received, in kWh/m², with peak radiation and
  plain-English context against typical SE England values.

### `temperature.py`
Temperature, humidity and human comfort calculations.

- **`absolute_humidity`** — Actual mass of water vapour per cubic metre of air
  (g/m³), derived using the Magnus formula. More meaningful than relative humidity
  for assessing mould risk and comfort.
- **`frost_risk`** — Multi-factor frost risk assessment combining air temperature,
  dew point, wind speed, and time of day. Returns a risk level, score, plain-English
  description, and list of contributing factors.
- **`thermal_comfort`** — Simplified Universal Thermal Climate Index (UTCI) combining
  temperature, humidity, wind, and solar radiation into a single comfort temperature
  and stress category.
- **`thermal_stress`** — Heat stress risk from Wet Bulb Globe Temperature (WBGT),
  the standard measure used by the WHO, sports bodies and the military. Returns a
  risk level and activity advice.

### `rain.py`
Rainfall intensity and accumulation analysis.

- **`rain_intensity`** — Classifies precipitation rate (mm/hour) using the UK Met
  Office system: Trace, Light, Moderate, Heavy, or Violent.
- **`spell_tracker`** — Analyses daily rainfall totals to identify current dry or
  wet spell length, longest spells in the dataset, and total wet/dry day counts.
- **`antecedent_rainfall_index`** — Weighted sum of recent rainfall (ARI) where
  recent days count more than older days. Used in hydrology to estimate ground
  saturation and surface flood risk.

### `lightning.py`
Storm tracking and lightning safety.

- **`storm_approach_speed`** — Calculates storm approach or departure speed (mph)
  from a series of lightning strike distance readings. Identifies the storm's closest
  point and current direction of travel.
- **`lightning_safety`** — Safety risk assessment based on strike distance and
  hourly strike frequency. Implements the 30-30 rule with five risk levels from
  "Very Low" to "Extreme", with plain-English safety advice at each level.

### `fog.py`
Radiation fog risk assessment.

- **`current_fog_risk`** — Is fog present or imminent right now? Scores dew point
  spread, humidity, wind, time of day and solar radiation into a risk level with
  contributing factors.
- **`tonight_fog_forecast`** — Forecasts overnight/early-morning fog probability
  from current afternoon/evening conditions (humidity, dew point spread, pressure,
  wind, solar radiation).

### `comfort.py`
Outdoor comfort scoring.

- **`outdoor_comfort_score`** — Combines temperature, humidity, wind, UV index and
  pollen risk into a single 0–10 score for how pleasant conditions are outside.
  Tuned for temperate SE England conditions rather than Mediterranean norms.

### `pollen.py`
Pollen forecast from the Open-Meteo Air Quality API (Copernicus CAMS data).

- **`fetch_pollen`** — Fetches grass, birch and alder pollen levels for today,
  categorised against UK Met Office thresholds, with an overall hayfever risk
  driven by whichever in-season pollen is currently highest.

### `uv.py`
UV exposure and sunburn time estimation.

- **`calculate_uv_dose`** — Cumulative UV dose for today (SED units) from a series
  of observations, with minutes-to-burn estimates for skin Types I, II and III at
  current UV levels.
- **`fetch_uv_forecast`** — Fetches today's hourly UV index forecast from Open-Meteo.

### `heatwave.py`
UK Met Office heatwave detection.

- **`heatwave_status`** — A heatwave is 3+ consecutive completed days at or above
  a regional threshold (28°C for London/SE England). Returns status
  (`none`/`monitoring`/`heatwave`), streak length, and advice.

### `air_quality.py`
Pollution dispersion assessment.

- **`dispersion_index`** — How effectively current conditions are dispersing
  airborne pollutants, from wind speed, atmospheric stability (delta-T), pressure,
  and rain washout. Higher scores mean better dispersion.

### `microclimate.py`
Compares Tempest station readings against the Open-Meteo regional model to
quantify local microclimate effects (urban heat island, rooftop wind exposure).

- **`fetch_open_meteo`** — Fetches current conditions from Open-Meteo for a
  location.
- **`compare_microclimate`** — Deltas and plain-English interpretation between
  Tempest readings and the regional model for temperature, humidity, wind and UV.
  Pressure is excluded (different reference levels); UV comparison is suppressed
  at night.
- **`is_daytime`** — Whether an hour (UTC) counts as daytime. Used to
  suppress the UV comparison.

### `evapotranspiration.py`
Reference evapotranspiration using the FAO-56 Penman-Monteith equation.

- **`penman_monteith_et`** — Daily ET₀ (mm) from a full day of observations —
  temperature, humidity, wind, solar radiation and pressure. Multiply by a crop
  coefficient (≈1.0 grass, ≈0.85 trees/shrubs) for actual plant water needs.

### `drying.py`
Washing line drying prediction.

- **`vapour_pressure_deficit`** — The air's evaporative "thirst" from temperature
  and dew point.
- **`wind_drying_factor`** / **`solar_drying_bonus`** / **`frost_drying_penalty`** —
  Multipliers/penalties to evaporation rate from wind, sun and near-freezing
  temperatures.
- **`hourly_drying_potential`** — Combines the above into a single per-hour drying
  rate.
- **`washing_forecast`** — Accumulates hourly drying potential forward in time
  against a load-type threshold (light/medium/heavy) to predict whether and when
  washing will dry, or if rain arrives first.
- **`fetch_drying_forecast`** — Fetches an hourly Open-Meteo forecast shaped for
  `washing_forecast()`.

### `ml.py`
Machine learning and probabilistic weather prediction.

- **`NaiveBayesRainPredictor`** — Naive Bayes classifier predicting rain in the
  next 3 hours from humidity category, pressure trend, and whether humidity is
  rising. Laplace-smoothed for small training sets.
- **`categorise_humidity`** — Bins relative humidity into named categories used
  as a model feature.
- **`build_training_dataframe`** — Builds a labelled training set directly from
  the observations database.
- **`predict_from_observation`** — Generates a prediction with plain-English
  explanation from live current/previous observations.

### `scoreboard.py`
Scores rain predictions on weather they hadn't seen. Each week every model learns
from the weeks before, then predicts the next 3 hours, once an hour.

- **`scoreboard`** — Every model's score, next to two simple guesses: the usual
  chance of rain, and the same as now.
- **`rain_dataset`** — Hourly readings with whether 0.2 mm or more fell in the next
  3 hours.
- **`latest_conditions`** — The same for the latest reading, to predict from.
- **`replay`** — The weekly train-then-predict loop.
- **`score`** — Brier score, improvement on the usual chance, and calibration.

### `contest.py`
Machine learning models competing on that scoreboard: K-nearest neighbours, bagged
trees, random forest, boosted trees and logistic regression. Needs
[scikit-learn](https://scikit-learn.org), which the other modules don't.

- **`contest_scoreboard`** — Everyone's score, overall and month by month. Takes
  20 seconds or so for 6 months of history.
- **`train_all`** / **`predict_now`** — Train everyone on the whole history, then ask
  each for the chance of rain in the next 3 hours.

To enter a model, add a class with `name`, `kind`, `fit` and `predict` to `ENTRANTS`.

### `climate.py`
How the station's days and months compare with the local climate, using daily
[ERA5](https://open-meteo.com/en/docs/historical-weather-api) data from
Open-Meteo.

- **`fetch_archive`** — Fetches daily temperature and rain. Always asks for ERA5
  alone, so changes of weather model can't pass for a change in climate.
- **`station_days`** — Groups observations into complete local days.
- **`station_offset`** — How much warmer or cooler the station runs than ERA5,
  from the days both have. Needs 20 shared days.
- **`rain_ratio`** — Station rain as a multiple of ERA5 rain, used to scale the
  usual monthly rainfall.
- **`percentile_rank`** / **`describe_percentile`** — Where a value sits among
  past values, as a number and in plain English ("Unusually warm").
- **`compare_history`** — The latest complete day, every month and a daily series
  against the 1961-1990 and 1991-2020 climates, plus how much the location warmed
  between them.

### `database.py`
Opens the observation database. Set `RAIN_CORRECTION` if your station reads
consistently high or low against nearby official gauges.

- **`connect`** — Opens the database with rain amounts multiplied by
  `RAIN_CORRECTION`. The stored readings are never changed.
- **`rain_correction`** — The factor at a given time, 1.0 if unset.

If the station is recalibrated, set `RAIN_CORRECTION_UNTIL` to the first full
day of good readings, such as `2027-01-15`. Rain from 00:00 UTC that day is left
alone, and earlier rain is still corrected.

### `records.py`
All-time and daily records from the observation database.

- **`get_all_time_records`** — All-time highs and lows (temperature, pressure,
  wind, UV, solar, lightning) across all observations.
- **`get_daily_records`** — Best/worst values aggregated by day (wettest,
  hottest, coldest night, windiest).
- **`get_longest_dry_spell`** — Longest run of consecutive dry days (<0.2mm)
  across the full observation history, with its date range, plus whether a dry
  spell is currently in progress and on track to break the record.
- **`get_extreme_records`** — Runs every `extremes.py` function over the full
  observation history: temperature, pressure, rain, wind and seasonal records.
- **`get_station_info`** — Basic coverage stats: first/latest observation, total
  count, days of data.

### `extremes.py`
Day-scale and window-scale records. Takes a list of observation dicts, with no
database access. Uses local days (Europe/London by default). Records based on
whole days skip today and any poorly logged day.

- **`temperature_extremes`** — Biggest daily range, warmest night, coldest day, and
  biggest 1-hour drop and rise.
- **`pressure_extremes`** — Biggest 3-hour fall and rise, and longest run at or
  above 1020 mb.
- **`rain_extremes`** — Wettest hour, most rain minutes in a day, and longest wet
  spell.
- **`wind_extremes`** — Calmest day by mean wind speed.
- **`seasonal_records`** — First and latest air frost, air frost days, first warm
  day (20°C), and longest frost-free run.
- **`daily_summaries`** / **`daily_totals`** / **`window_changes`** /
  **`spell_runs`** / **`frost_season`** — The building blocks behind these.

## Installation

```bash
git clone https://github.com/stetho/tempest-analytics.git
cd tempest-analytics
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

All functions accept plain Python numbers and return dictionaries:

```python
from analytics.pressure import zambretti_forecast
from analytics.wind import beaufort_scale, wind_direction_compass
from analytics.lightning import lightning_safety

# Zambretti forecast from current station reading
forecast = zambretti_forecast(
    sea_level_pressure=1019.7,
    pressure_trend="steady",
    month=7
)
print(forecast["forecast"])  # "Fine, possible showers"

# Wind conditions
wind = beaufort_scale(wind_avg_mph=12.4)
print(f"Force {wind['force']} — {wind['description']}")  # "Force 3 — Gentle breeze"

direction = wind_direction_compass(degrees=265)
print(direction["compass"])  # "West"

# Lightning safety check
safety = lightning_safety(distance_miles=8, strike_count_last_hour=6)
print(safety["advice"])  # "Move indoors or to a hard-topped vehicle..."
```

A handful of modules (`records.py`, `ml.py`, `scoreboard.py`) take a `db_path` and query the
observations database directly, rather than plain numbers, since their job is
to summarise history rather than transform a single reading:

```python
from pathlib import Path
from analytics.records import get_longest_dry_spell

dry_spell = get_longest_dry_spell(Path("tempest.db"))
print(dry_spell["description"], dry_spell["value"], dry_spell["unit"])
# "Longest dry spell" 24 "days"
```

## Running the Tests

```bash
pytest -v
```

271 tests across 15 modules, all passing. `fog.py`, `comfort.py`, `pollen.py`,
`heatwave.py`, `air_quality.py` and `uv.py` don't have dedicated test files yet.

## Part of a Larger Project

This library is Phase 2 of a multi-part personal weather station project built
around a Tempest station mounted on a house in South London.

| Phase | Repo | Description | Status |
|---|---|---|---|
| 1 | `tempest-logger` | Data collection service | ✅ Complete |
| 2 | `tempest-analytics` | Derived calculations library | ✅ Complete |
| 3 | `tempest-dashboard` | Web visualisation | ✅ Complete |
| 4 | `tempest-camera` | Camera integration | ✅ Complete |
| 5 | `tempest-alerts` | Threshold alerting service (Go) | 📋 Planned |

## License

MIT
