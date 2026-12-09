from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Sequence

from app.services.risk import IncomingStockLot, StockBatchLot


@dataclass(frozen=True)
class ProcurementCalculationResult:
    """Deterministic purchase recommendation for one (facility, medicine) pair."""

    quantity: int
    order_by: date
    is_overdue: bool
    order_by_label: str
    usable_stock: int
    incoming_orders_qty: int
    approved_inbound_qty: int
    expired_unused_qty: int


def _sum_demand_over_days(daily_demand: Sequence[float], total_days: int) -> float:
    """Sum forecast demand over `total_days`, extrapolating with trailing 7d mean if needed."""
    if total_days <= 0 or not daily_demand:
        return 0.0
    if total_days <= len(daily_demand):
        return sum(max(0.0, float(v)) for v in daily_demand[:total_days])

    base_sum = sum(max(0.0, float(v)) for v in daily_demand)
    tail = [max(0.0, float(v)) for v in daily_demand[-7:]]
    tail_avg = sum(tail) / len(tail) if tail else 0.0
    return base_sum + (total_days - len(daily_demand)) * tail_avg


def calculate_procurement_recommendation(
    batches: Sequence[StockBatchLot],
    daily_demand: Sequence[float],
    reference_today: date,
    *,
    lead_time_days: int,
    pack_size: int,
    stockout_date: date | None,
    incoming_orders: Sequence[IncomingStockLot] = (),
    approved_inbound_transfers: Sequence[IncomingStockLot] = (),
    review_days: int = 14,
    safety_days: int = 7,
) -> ProcurementCalculationResult:
    """Calculate purchase order quantity and order-by date per PRD rules.

    Order quantity = demand over (lead_time + review_days) + safety_stock
                     - usable_stock - incoming_orders - approved_inbound_transfers,
    ignoring stock that expires unused, clamped >= 0, and rounded up to `pack_size`.
    """
    if pack_size < 1:
        raise ValueError("pack_size must be >= 1")

    horizon_days = max(1, lead_time_days + review_days + safety_days)
    total_required = _sum_demand_over_days(daily_demand, horizon_days)
    window_end = reference_today + timedelta(days=horizon_days - 1)

    # Track source tags so we can report usable vs incoming vs approved breakdown
    # Tag: ("batch" | "order" | "transfer")
    lots: list[list] = [
        [lot.expiry_date, float(lot.usable_quantity), "batch"]
        for lot in batches
        if lot.usable_quantity > 0
    ]
    lots.sort(key=lambda entry: entry[0])

    usable_stock = int(
        round(sum(lot.usable_quantity for lot in batches if lot.usable_quantity > 0 and lot.expiry_date > reference_today))
    )

    default_inc_expiry = reference_today + timedelta(days=365)
    incoming_by_day: dict[date, list[tuple[date, float, str]]] = {}

    incoming_orders_qty = 0
    for inc in incoming_orders:
        if inc.quantity <= 0 or inc.expected_date > window_end:
            continue
        arrival = max(inc.expected_date, reference_today)
        incoming_orders_qty += int(round(inc.quantity))
        incoming_by_day.setdefault(arrival, []).append(
            (inc.expiry_date or default_inc_expiry, float(inc.quantity), "order")
        )

    approved_inbound_qty = 0
    for tr in approved_inbound_transfers:
        if tr.quantity <= 0 or tr.expected_date > window_end:
            continue
        arrival = max(tr.expected_date, reference_today)
        approved_inbound_qty += int(round(tr.quantity))
        incoming_by_day.setdefault(arrival, []).append(
            (tr.expiry_date or default_inc_expiry, float(tr.quantity), "transfer")
        )

    expired_unused = 0.0
    consumed_total = 0.0

    for day_offset in range(horizon_days):
        current_date = reference_today + timedelta(days=day_offset)

        if current_date in incoming_by_day:
            for exp, qty, tag in incoming_by_day[current_date]:
                lots.append([exp, qty, tag])
            lots.sort(key=lambda entry: entry[0])

        # Expire unusable stock on expiry_date (ignored for future demand)
        remaining_lots: list[list] = []
        for exp, qty, tag in lots:
            if qty <= 1e-9:
                continue
            if exp <= current_date:
                expired_unused += qty
            else:
                remaining_lots.append([exp, qty, tag])
        lots = remaining_lots

        demand = (
            max(0.0, float(daily_demand[day_offset]))
            if day_offset < len(daily_demand)
            else (sum(max(0.0, float(v)) for v in daily_demand[-7:]) / min(7, len(daily_demand)) if daily_demand else 0.0)
        )
        needed = demand
        for entry in lots:
            if needed <= 1e-9:
                break
            take = min(entry[1], needed)
            entry[1] -= take
            needed -= take
            consumed_total += take

    # Remaining non-expired stock at end of horizon_days is still usable supply
    ending_date = reference_today + timedelta(days=horizon_days)
    ending_usable = sum(qty for exp, qty, _ in lots if qty > 1e-9 and exp > ending_date)

    effective_supply = consumed_total + ending_usable
    deficit = total_required - effective_supply

    if deficit <= 1e-9:
        order_qty = 0
    else:
        order_qty = int(math.ceil(deficit / pack_size)) * pack_size

    if stockout_date is not None:
        order_by = stockout_date - timedelta(days=lead_time_days)
    else:
        order_by = reference_today + timedelta(days=review_days)

    is_overdue = order_by <= reference_today
    order_by_label = "Order now" if is_overdue else order_by.isoformat()

    return ProcurementCalculationResult(
        quantity=order_qty,
        order_by=order_by,
        is_overdue=is_overdue,
        order_by_label=order_by_label,
        usable_stock=usable_stock,
        incoming_orders_qty=incoming_orders_qty,
        approved_inbound_qty=approved_inbound_qty,
        expired_unused_qty=int(round(expired_unused)),
    )
