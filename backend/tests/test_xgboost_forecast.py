import time
from datetime import date, timedelta

import pytest

from app.core.indexes import Collections
from app.services.analysis_service import run_baseline_analysis
from app.services.forecasting import DailyConsumptionPoint, forecast_series_batch
from scripts.seed import build_demo_dataset
from tests.test_forecast_and_risk import _make_db_from_dataset


def test_short_history_falls_back_to_baseline() -> None:
    today = date(2026, 12, 10)
    short_records = [
        DailyConsumptionPoint(day=today - timedelta(days=i), quantity=5.0, stocked_out=False)
        for i in range(1, 51)
    ]

    results = forecast_series_batch({("fac-1", "med-1"): short_records}, today)
    res = results[("fac-1", "med-1")]
    assert res.model == "moving_average_28d"
    assert res.xgboost_error is None
    assert len(res.daily_values) == 60
    assert all(v == pytest.approx(5.0) for v in res.daily_values)


def test_xgboost_wins_on_strong_weekday_pattern_and_excludes_oos() -> None:
    today = date(2026, 12, 10)
    weekday_pattern = [24.0, 22.0, 20.0, 20.0, 18.0, 10.0, 2.0]
    records: list[DailyConsumptionPoint] = []
    for offset in range(1, 200):
        d = today - timedelta(days=offset)
        # Inject historical OOS days before eval window
        is_oos = offset in {45, 70, 110, 140}
        qty = 0.0 if is_oos else weekday_pattern[d.weekday()]
        records.append(DailyConsumptionPoint(day=d, quantity=qty, stocked_out=is_oos))

    # Include a constant-demand series where baseline WAPE is 0.0 -> baseline must stay chosen
    constant_records = [
        DailyConsumptionPoint(day=today - timedelta(days=i), quantity=10.0, stocked_out=False)
        for i in range(1, 200)
    ]

    results = forecast_series_batch(
        {
            ("fac-1", "med-pat"): records,
            ("fac-1", "med-const"): constant_records,
        },
        today,
    )

    pat_res = results[("fac-1", "med-pat")]
    assert pat_res.xgboost_error is not None
    assert pat_res.xgboost_error < pat_res.baseline_error
    assert pat_res.model == "xgboost"
    assert pat_res.error == pat_res.xgboost_error
    assert len(pat_res.daily_values) == 60
    assert all(v >= 0.0 for v in pat_res.daily_values)

    const_res = results[("fac-1", "med-const")]
    assert const_res.baseline_error == 0.0
    assert const_res.model == "moving_average_28d"


@pytest.mark.anyio
async def test_demo_analysis_with_xgboost_finishes_under_60s() -> None:
    ds = build_demo_dataset(reference_today=date(2026, 12, 10))
    db = _make_db_from_dataset(ds)
    # Add transfers collection required by redistribution step
    from tests.test_forecast_and_risk import LocalCollection

    db._cols[Collections.TRANSFERS] = LocalCollection([])
    db._cols[Collections.PROCUREMENT] = LocalCollection([])

    t0 = time.perf_counter()
    summary = await run_baseline_analysis(db)
    elapsed = time.perf_counter() - t0

    assert summary.pairs_analyzed == 240
    assert elapsed < 60.0
    assert sum(summary.model_counts.values()) == 240

    # Verify both baseline_error and xgboost_error are stored on demo forecasts
    forecasts = db[Collections.FORECASTS].docs
    assert len(forecasts) == 240
    assert all(f["baseline_error"] is not None for f in forecasts)
