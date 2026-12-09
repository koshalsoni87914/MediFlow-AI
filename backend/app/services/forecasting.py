from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Mapping, Sequence

import numpy as np
import xgboost as xgb

FORECAST_HORIZON_DAYS = 60
BASELINE_WINDOW_DAYS = 28
EVALUATION_WINDOW_DAYS = 30
MIN_TRAIN_NON_OOS_BEFORE_EVAL = 35
MIN_EVAL_NON_OOS_DAYS = 5
LAGS = (1, 7, 14, 28)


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


@dataclass(frozen=True)
class ForecastResult:
    """Final selected forecast (baseline or XGBoost) with both comparison errors."""

    daily_values: list[float]
    model: str
    error: float
    baseline_error: float
    xgboost_error: float | None = None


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
    non_oos_points: Sequence[DailyConsumptionPoint],
    as_of_day: date,
    window_days: int = BASELINE_WINDOW_DAYS,
) -> float:
    """Compute mean demand over non-stocked-out days in [as_of_day - window_days, as_of_day - 1]."""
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
    """Forecast daily demand using a 28-day moving average excluding stocked-out days."""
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

    eval_start = reference_today - timedelta(days=eval_days)
    eval_points = [p for p in non_oos if p.day >= eval_start]
    actuals: list[float] = []
    predictions: list[float] = []
    for pt in eval_points:
        pred = _moving_average_before(non_oos, pt.day, window_days)
        if any(p.day < pt.day for p in non_oos):
            actuals.append(pt.quantity)
            predictions.append(pred)

    wape = compute_wape(actuals, predictions) if actuals else 0.0

    return BaselineForecastResult(
        daily_values=[forecast_rate] * horizon_days,
        model="moving_average_28d",
        wape=wape,
    )


@dataclass
class _SeriesPrep:
    pair_key: tuple[str, str]
    fac_idx: int
    med_idx: int
    start_day: date
    eval_idx: int
    total_days: int
    actuals: list[float | None]
    is_oos: list[bool]
    clean_hist: list[float]
    non_oos_records: list[DailyConsumptionPoint]
    eval_non_oos_indices: list[int]
    baseline_eval_wape: float


def _build_feature_row(
    hist: Sequence[float],
    idx: int,
    day: date,
    fac_idx: int,
    med_idx: int,
) -> list[float]:
    """Build leak-free feature vector for day index `idx` using only `hist[:idx]`."""
    lag_1 = hist[idx - 1]
    lag_7 = hist[idx - 7]
    lag_14 = hist[idx - 14]
    lag_28 = hist[idx - 28]
    roll_7 = sum(hist[idx - 7 : idx]) / 7.0
    roll_28 = sum(hist[idx - 28 : idx]) / 28.0
    return [
        lag_1,
        lag_7,
        lag_14,
        lag_28,
        roll_7,
        roll_28,
        float(day.weekday()),
        float(day.month),
        float(fac_idx),
        float(med_idx),
    ]


def _train_xgb_booster(x_train: np.ndarray, y_train: np.ndarray, seed: int = 42) -> xgb.Booster:
    """Train an XGBoost regression booster using the native DMatrix API."""
    dtrain = xgb.DMatrix(x_train, label=y_train)
    params = {
        "objective": "reg:squarederror",
        "max_depth": 5,
        "learning_rate": 0.08,
        "subsample": 0.9,
        "colsample_bytree": 0.9,
        "tree_method": "hist",
        "seed": seed,
        "nthread": -1,
    }
    return xgb.train(params, dtrain, num_boost_round=120)


def _prepare_series(
    pair_key: tuple[str, str],
    records: Sequence[DailyConsumptionPoint],
    reference_today: date,
    fac_idx: int,
    med_idx: int,
    eval_days: int,
) -> _SeriesPrep | None:
    """Prepare contiguous causal arrays and check minimum history for XGBoost."""
    prior = sorted((r for r in records if r.day < reference_today), key=lambda r: r.day)
    non_oos = [r for r in prior if not r.stocked_out]
    eval_start = reference_today - timedelta(days=eval_days)

    non_oos_before_eval = [r for r in non_oos if r.day < eval_start]
    non_oos_in_eval = [r for r in non_oos if r.day >= eval_start]
    if len(non_oos_before_eval) < MIN_TRAIN_NON_OOS_BEFORE_EVAL:
        return None
    if len(non_oos_in_eval) < MIN_EVAL_NON_OOS_DAYS:
        return None
    if sum(r.quantity for r in non_oos_in_eval) <= 0.0:
        return None

    start_day = prior[0].day
    eval_idx = (eval_start - start_day).days
    total_days = (reference_today - start_day).days
    if eval_idx <= BASELINE_WINDOW_DAYS:
        return None

    by_day = {r.day: r for r in prior}
    actuals: list[float | None] = [None] * total_days
    is_oos: list[bool] = [True] * total_days
    clean_hist: list[float] = [0.0] * total_days
    trailing_non_oos: list[float] = []

    for i in range(total_days):
        d = start_day + timedelta(days=i)
        rec = by_day.get(d)
        if rec is not None and not rec.stocked_out:
            qty = max(0.0, float(rec.quantity))
            actuals[i] = qty
            is_oos[i] = False
            clean_hist[i] = qty
            trailing_non_oos.append(qty)
        else:
            actuals[i] = 0.0 if rec is not None else None
            is_oos[i] = True
            # Causal imputation from past non-OOS days only
            clean_hist[i] = (
                sum(trailing_non_oos[-7:]) / len(trailing_non_oos[-7:])
                if trailing_non_oos
                else 0.0
            )

    eval_non_oos_indices = [
        i for i in range(eval_idx, total_days) if not is_oos[i] and actuals[i] is not None
    ]
    if len(eval_non_oos_indices) < MIN_EVAL_NON_OOS_DAYS:
        return None

    # Baseline multi-day forecast over [eval_start .. reference_today - 1] using only data < eval_start
    base_eval_pred = _moving_average_before(non_oos, eval_start, BASELINE_WINDOW_DAYS)
    eval_actuals = [float(actuals[i]) for i in eval_non_oos_indices]
    base_eval_wape = compute_wape(eval_actuals, [base_eval_pred] * len(eval_actuals))

    return _SeriesPrep(
        pair_key=pair_key,
        fac_idx=fac_idx,
        med_idx=med_idx,
        start_day=start_day,
        eval_idx=eval_idx,
        total_days=total_days,
        actuals=actuals,
        is_oos=is_oos,
        clean_hist=clean_hist,
        non_oos_records=non_oos,
        eval_non_oos_indices=eval_non_oos_indices,
        baseline_eval_wape=base_eval_wape,
    )


def forecast_series_batch(
    records_by_pair: Mapping[tuple[str, str], Sequence[DailyConsumptionPoint]],
    reference_today: date,
    *,
    horizon_days: int = FORECAST_HORIZON_DAYS,
    eval_days: int = EVALUATION_WINDOW_DAYS,
    enable_xgboost: bool = True,
) -> dict[tuple[str, str], ForecastResult]:
    """Forecast all (facility, medicine) series, selecting XGBoost only where it beats baseline WAPE."""
    sorted_keys = sorted(records_by_pair.keys())
    fac_ids = sorted({fid for fid, _ in sorted_keys})
    med_ids = sorted({mid for _, mid in sorted_keys})
    fac_to_idx = {fid: idx for idx, fid in enumerate(fac_ids)}
    med_to_idx = {mid: idx for idx, mid in enumerate(med_ids)}

    results: dict[tuple[str, str], ForecastResult] = {}
    prepped: list[_SeriesPrep] = []

    for pair_key in sorted_keys:
        recs = records_by_pair[pair_key]
        prep = (
            _prepare_series(
                pair_key,
                recs,
                reference_today,
                fac_to_idx[pair_key[0]],
                med_to_idx[pair_key[1]],
                eval_days,
            )
            if enable_xgboost
            else None
        )
        if prep is None:
            base = baseline_moving_average_forecast(
                recs, reference_today, horizon_days=horizon_days, eval_days=eval_days
            )
            results[pair_key] = ForecastResult(
                daily_values=base.daily_values,
                model="moving_average_28d",
                error=base.wape,
                baseline_error=base.wape,
                xgboost_error=None,
            )
        else:
            prepped.append(prep)

    if not prepped:
        return results

    # 1. Build training matrix STRICTLY from < eval_start (excluding stocked-out days)
    x_train_eval: list[list[float]] = []
    y_train_eval: list[float] = []
    for p in prepped:
        for i in range(BASELINE_WINDOW_DAYS, p.eval_idx):
            if p.is_oos[i] or p.actuals[i] is None:
                continue
            d = p.start_day + timedelta(days=i)
            x_train_eval.append(
                _build_feature_row(p.clean_hist, i, d, p.fac_idx, p.med_idx)
            )
            y_train_eval.append(float(p.actuals[i]))

    if len(x_train_eval) < 20:
        for p in prepped:
            base = baseline_moving_average_forecast(
                p.non_oos_records, reference_today, horizon_days=horizon_days, eval_days=eval_days
            )
            results[p.pair_key] = ForecastResult(
                daily_values=base.daily_values,
                model="moving_average_28d",
                error=p.baseline_eval_wape,
                baseline_error=p.baseline_eval_wape,
                xgboost_error=None,
            )
        return results

    xgb_eval = _train_xgb_booster(
        np.asarray(x_train_eval, dtype=np.float32),
        np.asarray(y_train_eval, dtype=np.float32),
    )

    # 2. Multi-day recursive evaluation over [eval_start .. reference_today - 1]
    eval_buffers = [list(p.clean_hist[: p.eval_idx]) for p in prepped]
    eval_preds_by_series: list[list[float]] = [[] for _ in prepped]
    eval_start = reference_today - timedelta(days=eval_days)

    for step in range(eval_days):
        d = eval_start + timedelta(days=step)
        x_step = np.asarray(
            [
                _build_feature_row(
                    eval_buffers[s], len(eval_buffers[s]), d, prepped[s].fac_idx, prepped[s].med_idx
                )
                for s in range(len(prepped))
            ],
            dtype=np.float32,
        )
        preds = np.maximum(0.0, xgb_eval.predict(xgb.DMatrix(x_step)))
        for s, pred_val in enumerate(preds):
            val = float(pred_val)
            eval_buffers[s].append(val)
            eval_preds_by_series[s].append(val)

    xgb_wapes: list[float] = []
    xgb_winners: list[int] = []
    for s, p in enumerate(prepped):
        actual_vals = [float(p.actuals[i]) for i in p.eval_non_oos_indices]
        pred_vals = [eval_preds_by_series[s][i - p.eval_idx] for i in p.eval_non_oos_indices]
        xgb_wape = compute_wape(actual_vals, pred_vals)
        xgb_wapes.append(xgb_wape)
        if xgb_wape < p.baseline_eval_wape:
            xgb_winners.append(s)

    # 3. Retrain on all non-OOS history < reference_today ONLY if at least one series won
    winner_forecasts: dict[int, list[float]] = {}
    if xgb_winners:
        x_train_full: list[list[float]] = []
        y_train_full: list[float] = []
        for p in prepped:
            for i in range(BASELINE_WINDOW_DAYS, p.total_days):
                if p.is_oos[i] or p.actuals[i] is None:
                    continue
                d = p.start_day + timedelta(days=i)
                x_train_full.append(
                    _build_feature_row(p.clean_hist, i, d, p.fac_idx, p.med_idx)
                )
                y_train_full.append(float(p.actuals[i]))

        xgb_full = _train_xgb_booster(
            np.asarray(x_train_full, dtype=np.float32),
            np.asarray(y_train_full, dtype=np.float32),
        )

        win_buffers = [list(prepped[s].clean_hist) for s in xgb_winners]
        win_outputs: list[list[float]] = [[] for _ in xgb_winners]

        for step in range(horizon_days):
            d = reference_today + timedelta(days=step)
            x_step = np.asarray(
                [
                    _build_feature_row(
                        win_buffers[idx],
                        len(win_buffers[idx]),
                        d,
                        prepped[s].fac_idx,
                        prepped[s].med_idx,
                    )
                    for idx, s in enumerate(xgb_winners)
                ],
                dtype=np.float32,
            )
            preds = np.maximum(0.0, xgb_full.predict(xgb.DMatrix(x_step)))
            for idx, pred_val in enumerate(preds):
                val = round(float(pred_val), 6)
                win_buffers[idx].append(val)
                win_outputs[idx].append(val)

        for idx, s in enumerate(xgb_winners):
            winner_forecasts[s] = win_outputs[idx]

    # 4. Assemble final chosen ForecastResult per series
    for s, p in enumerate(prepped):
        xgb_w = round(xgb_wapes[s], 6)
        base_w = round(p.baseline_eval_wape, 6)
        if s in winner_forecasts:
            results[p.pair_key] = ForecastResult(
                daily_values=winner_forecasts[s],
                model="xgboost",
                error=xgb_w,
                baseline_error=base_w,
                xgboost_error=xgb_w,
            )
        else:
            rate = round(_moving_average_before(p.non_oos_records, reference_today, BASELINE_WINDOW_DAYS), 6)
            results[p.pair_key] = ForecastResult(
                daily_values=[rate] * horizon_days,
                model="moving_average_28d",
                error=base_w,
                baseline_error=base_w,
                xgboost_error=xgb_w,
            )

    return results
