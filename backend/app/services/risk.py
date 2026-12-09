from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Sequence

from app.models.common import RiskLevel


@dataclass
class StockBatchLot:
    """Usable batch lot for day-by-day FEFO stock simulation."""

    batch_no: str
    usable_quantity: float
    expiry_date: date


@dataclass(frozen=True)
class IncomingStockLot:
    """Confirmed incoming stock arriving on `expected_date`."""

    quantity: float
    expected_date: date
    expiry_date: date | None = None


@dataclass(frozen=True)
class RiskSimulationResult:
    """Result of the day-by-day FEFO stockout and expiry simulation."""

    level: RiskLevel
    stockout_date: date | None
    expiry_units: int
    days_of_cover: float
    usable_stock: int


def classify_risk_level(
    stockout_date: date | None,
    reference_today: date,
    *,
    lead_time_days: int,
    critical_days: int = 7,
    watch_buffer_days: int = 14,
) -> RiskLevel:
    """Classify risk level using the PRD first-match threshold table."""
    if stockout_date is None:
        return RiskLevel.OK

    days_until_stockout = (stockout_date - reference_today).days
    if days_until_stockout <= critical_days:
        return RiskLevel.CRITICAL
    if days_until_stockout <= lead_time_days:
        return RiskLevel.HIGH
    if days_until_stockout <= lead_time_days + watch_buffer_days:
        return RiskLevel.WATCH
    return RiskLevel.OK


def simulate_fefo_risk(
    batches: Sequence[StockBatchLot],
    daily_demand: Sequence[float],
    reference_today: date,
    *,
    lead_time_days: int,
    incoming_lots: Sequence[IncomingStockLot] = (),
    critical_days: int = 7,
    watch_buffer_days: int = 14,
) -> RiskSimulationResult:
    """Simulate stock day-by-day using First-Expiry-First-Out (FEFO).

    - Consumes earliest-expiring usable batches first.
    - Adds confirmed incoming stock on its expected arrival date.
    - Expired stock (`expiry_date <= current_date`) is unusable and counted as expiry-risk units.
    - `stockout_date` is the first day forecast demand cannot be fully met.
    """
    # Active working lots sorted earliest expiry first
    active_lots: list[list] = [
        [lot.expiry_date, float(lot.usable_quantity)]
        for lot in batches
        if lot.usable_quantity > 0
    ]
    active_lots.sort(key=lambda entry: entry[0])

    total_usable = int(round(sum(entry[1] for entry in active_lots if entry[0] > reference_today)))

    # Group incoming lots by effective arrival day (>= reference_today)
    incoming_by_day: dict[date, list[tuple[date, float]]] = {}
    default_incoming_expiry = reference_today + timedelta(days=365)
    for inc in incoming_lots:
        if inc.quantity <= 0:
            continue
        arrival = max(inc.expected_date, reference_today)
        exp = inc.expiry_date or default_incoming_expiry
        incoming_by_day.setdefault(arrival, []).append((exp, float(inc.quantity)))

    expiry_risk_total = 0.0
    stockout_date: date | None = None
    horizon = len(daily_demand)

    for day_offset in range(horizon):
        current_date = reference_today + timedelta(days=day_offset)

        # 1. Add incoming stock arriving on `current_date`
        if current_date in incoming_by_day:
            for exp, qty in incoming_by_day[current_date]:
                active_lots.append([exp, qty])
            active_lots.sort(key=lambda entry: entry[0])

        # 2. Remove stock that has expired on or before `current_date`
        remaining_lots: list[list] = []
        for exp, qty in active_lots:
            if qty <= 1e-9:
                continue
            if exp <= current_date:
                expiry_risk_total += qty
            else:
                remaining_lots.append([exp, qty])
        active_lots = remaining_lots

        # 3. Satisfy today's demand in FEFO order
        demand = max(0.0, float(daily_demand[day_offset]))
        if demand <= 0:
            continue

        total_available_today = sum(entry[1] for entry in active_lots)
        if total_available_today + 1e-9 < demand:
            if stockout_date is None:
                stockout_date = current_date
            # Consume whatever partial stock remains so later expiries aren't double-counted
            for entry in active_lots:
                entry[1] = 0.0
            continue

        needed = demand
        for entry in active_lots:
            if needed <= 1e-9:
                break
            take = min(entry[1], needed)
            entry[1] -= take
            needed -= take

    level = classify_risk_level(
        stockout_date,
        reference_today,
        lead_time_days=lead_time_days,
        critical_days=critical_days,
        watch_buffer_days=watch_buffer_days,
    )

    if stockout_date is not None:
        days_of_cover = float((stockout_date - reference_today).days)
    else:
        avg_demand = (sum(daily_demand) / horizon) if horizon > 0 else 0.0
        if avg_demand > 0:
            days_of_cover = round(total_usable / avg_demand, 1)
        elif total_usable > 0:
            days_of_cover = float(horizon)
        else:
            days_of_cover = 0.0

    return RiskSimulationResult(
        level=level,
        stockout_date=stockout_date,
        expiry_units=int(round(expiry_risk_total)),
        days_of_cover=days_of_cover,
        usable_stock=total_usable,
    )
