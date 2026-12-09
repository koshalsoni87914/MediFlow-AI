from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Sequence

FORECAST_HORIZON_DAYS = 60
BASELINE_WINDOW_DAYS = 28
EVALUATION_WINDOW_DAYS = 30


@dataclass(frozen=True)
class DailyConsumptionPoint:
    """Single day of consumption input for pure forecasting calculations."""

    day: date
    quantity: float
    stocked_out: bool = False


@dataclass(frozen=True)
class BaselineForecastResult:
    """Output of the 28-day moving average baseline forecaster."""

    daily_values: list[float]
    model: str
    wape: float


def compute_wape(actuals: Sequence[float], predictions: Sequence[float]) -> float:
    """Calculate Weighted Absolute Percentage Error (WAPE).

    Returns 0.0 when total actual demand is zero.
    """
    if len(actuals) != len(predictions):
        raise ValueError("actuals and predictions must have the same length")
    total_actual = sum(actuals)
    if total_actual <= 0:
        return 0.0
    total_abs_error = sum(abs(a - p) for a, p in zip(actuals, predictions))
    return total_abs_error / total_actual


def _moving_average_before(
    non_oos_points: list[DailyConsumptionPoint],
    as_of_day: date,
    window_days: int = BASELINE_WINDOW_DAYS,
) -> float:
    """Compute mean demand over non-stocked-out days in [as_of_day - window_days, as_of_day - 1].

    Falls back to the trailing `window_days` non-stocked-out observations if all days in
    the calendar window were stocked out, or 0.0 if there is no non-stocked-out history.
    """
    prior = [p for p in non_oos_points if p.day < as_of_day]
    if not prior:
        return 0.0

    window_start = as_of_day - timedelta(days=window_days)
    in_window = [p.quantity for p in prior if p.day >= window_start]
    if in_window:
        return sum(in_window) / len(in_window)

    trailing = [p.quantity for p in prior[-window_days:]]
    return sum(trailing) / len(trailing)


def baseline_moving_average_forecast(
    records: Sequence[DailyConsumptionPoint],
    reference_today: date,
    *,
    horizon_days: int = FORECAST_HORIZON_DAYS,
    window_days: int = BASELINE_WINDOW_DAYS,
    eval_days: int = EVALUATION_WINDOW_DAYS,
) -> BaselineForecastResult:
    """Forecast daily demand using a 28-day moving average excluding stocked-out days.

    Also computes causal WAPE over the last `eval_days` non-stocked-out days.
    """
    if horizon_days < 1:
        raise ValueError("horizon_days must be >= 1")

    non_oos = sorted(
        (r for r in records if not r.stocked_out and r.day < reference_today),
        key=lambda r: r.day,
    )

    if not non_oos:
        return BaselineForecastResult(
            daily_values=[0.0] * horizon_days,
            model="moving_average_28d",
            wape=0.0,
        )

    forecast_rate = round(_moving_average_before(non_oos, reference_today, window_days), 6)

    # Evaluate causal one-step-ahead WAPE on the last `eval_days` non-stocked-out observations
    eval_start = reference_today - timedelta(days=eval_days)
    eval_points = [p for p in non_oos if p.day >= eval_start]
    actuals: list[float] = []
    predictions: list[float] = []
    for pt in eval_points:
        pred = _moving_average_before(non_oos, pt.day, window_days)
        # Skip leading points that had zero prior history
        if any(p.day < pt.day for p in non_oos):
            actuals.append(pt.quantity)
            predictions.append(pred)

    wape = compute_wape(actuals, predictions) if actuals else 0.0

    return BaselineForecastResult(
        daily_values=[forecast_rate] * horizon_days,
        model="moving_average_28d",
        wape=wape,
    )
