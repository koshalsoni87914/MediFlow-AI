from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Sequence

from app.models.common import RiskLevel
from app.services.risk import IncomingStockLot, StockBatchLot

RISK_PRIORITY: dict[str, int] = {
    RiskLevel.CRITICAL.value: 0,
    RiskLevel.HIGH.value: 1,
    RiskLevel.WATCH.value: 2,
    RiskLevel.OK.value: 3,
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate straight-line great-circle distance between two coordinates in km."""
    earth_radius_km = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2.0 * earth_radius_km * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


@dataclass(frozen=True)
class FacilityMeta:
    """Facility metadata needed for distance and cold-chain matching."""

    facility_id: str
    name: str
    latitude: float
    longitude: float
    has_cold_storage: bool


@dataclass(frozen=True)
class MedicineMeta:
    """Medicine metadata needed for redistribution."""

    medicine_id: str
    name: str
    unit: str
    cold_chain: bool
    lead_time_days: int


@dataclass
class FacilityMedicineState:
    """Mutable working state for one (facility, medicine) pair during redistribution."""

    facility: FacilityMeta
    medicine: MedicineMeta
    daily_demand: list[float]
    batches: list[StockBatchLot]
    incoming_lots: list[IncomingStockLot]
    risk_level: RiskLevel
    stockout_date: date | None
    expiry_units: int
    days_of_cover: float
    inbound_transfers: list[IncomingStockLot] = field(default_factory=list)


@dataclass(frozen=True)
class ProposedBatchLine:
    """Allocated batch slice inside a transfer proposal."""

    batch_no: str
    quantity: int
    expiry_date: date


@dataclass(frozen=True)
class ProposedTransfer:
    """Pure redistribution transfer proposal."""

    from_id: str
    to_id: str
    medicine_id: str
    batch_lines: list[ProposedBatchLine]
    quantity: int
    distance_km: float
    transit_days: int
    arrival_date: date
    arrives_after_stockout: bool
    uses_expiry_risk_stock: bool
    reason: str


def calculate_receiver_need(
    state: FacilityMedicineState,
    reference_today: date,
    *,
    safety_days: int = 7,
) -> int:
    """Calculate units needed over (lead_time + safety_days), rounded up."""
    window_days = state.medicine.lead_time_days + safety_days
    if window_days <= 0:
        return 0

    horizon_demand = sum(state.daily_demand[:window_days])
    usable_stock = sum(
        lot.usable_quantity
        for lot in state.batches
        if lot.usable_quantity > 0 and lot.expiry_date > reference_today
    )

    window_end = reference_today + timedelta(days=window_days - 1)
    incoming_in_window = sum(
        inc.quantity
        for inc in (*state.incoming_lots, *state.inbound_transfers)
        if inc.quantity > 0 and inc.expected_date <= window_end
    )

    deficit = horizon_demand - usable_stock - incoming_in_window
    if deficit <= 1e-9:
        return 0
    return int(math.ceil(deficit))


def _donor_stays_safe(
    batches: Sequence[StockBatchLot],
    daily_demand: Sequence[float],
    incoming_lots: Sequence[IncomingStockLot],
    reference_today: date,
    *,
    safety_days: int = 7,
    horizon_days: int = 30,
) -> bool:
    """Return True if donor keeps >= `safety_days` of demand in stock throughout `horizon_days`."""
    lots: list[list] = [
        [lot.expiry_date, float(lot.usable_quantity)]
        for lot in batches
        if lot.usable_quantity > 0
    ]
    lots.sort(key=lambda entry: entry[0])

    default_inc_expiry = reference_today + timedelta(days=365)
    incoming_by_day: dict[date, list[tuple[date, float]]] = {}
    for inc in incoming_lots:
        if inc.quantity <= 0:
            continue
        arrival = max(inc.expected_date, reference_today)
        incoming_by_day.setdefault(arrival, []).append(
            (inc.expiry_date or default_inc_expiry, float(inc.quantity))
        )

    for day_offset in range(horizon_days):
        current_date = reference_today + timedelta(days=day_offset)

        if current_date in incoming_by_day:
            for exp, qty in incoming_by_day[current_date]:
                lots.append([exp, qty])
            lots.sort(key=lambda entry: entry[0])

        # Remove expired stock before serving today's demand
        lots = [[exp, qty] for exp, qty in lots if qty > 1e-9 and exp > current_date]

        demand = max(0.0, float(daily_demand[day_offset])) if day_offset < len(daily_demand) else 0.0
        available = sum(entry[1] for entry in lots)
        if available + 1e-9 < demand:
            return False

        needed = demand
        for entry in lots:
            if needed <= 1e-9:
                break
            take = min(entry[1], needed)
            entry[1] -= take
            needed -= take

        # Remaining stock at end of day must cover the next `safety_days` of forecast demand
        safety_end = day_offset + 1 + safety_days
        safety_required = sum(
            max(0.0, float(daily_demand[i]))
            for i in range(day_offset + 1, min(safety_end, len(daily_demand)))
        )
        remaining_total = sum(entry[1] for entry in lots)
        if remaining_total + 1e-9 < safety_required:
            return False

    return True


def max_removable_from_batch(
    donor_state: FacilityMedicineState,
    batch_index: int,
    reference_today: date,
    *,
    safety_days: int = 7,
    horizon_days: int = 30,
) -> int:
    """Binary-search the maximum integer units removable from `batch_index` safely."""
    target_lot = donor_state.batches[batch_index]
    max_qty = int(math.floor(target_lot.usable_quantity))
    if max_qty <= 0 or target_lot.expiry_date <= reference_today:
        return 0

    all_incoming = [*donor_state.incoming_lots, *donor_state.inbound_transfers]

    def can_remove(k: int) -> bool:
        test_batches = [
            StockBatchLot(
                batch_no=lot.batch_no,
                usable_quantity=(lot.usable_quantity - k) if i == batch_index else lot.usable_quantity,
                expiry_date=lot.expiry_date,
            )
            for i, lot in enumerate(donor_state.batches)
        ]
        return _donor_stays_safe(
            test_batches,
            donor_state.daily_demand,
            all_incoming,
            reference_today,
            safety_days=safety_days,
            horizon_days=horizon_days,
        )

    if not can_remove(0):
        return 0
    if can_remove(max_qty):
        return max_qty

    lo, hi = 0, max_qty
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if can_remove(mid):
            lo = mid
        else:
            hi = mid - 1
    return lo


def max_usable_before_expiry(
    receiver_state: FacilityMedicineState,
    candidate_qty: int,
    arrival_date: date,
    batch_expiry: date,
    reference_today: date,
) -> int:
    """Compute how many units of a candidate batch the receiver can consume before `batch_expiry`."""
    if candidate_qty <= 0 or batch_expiry <= arrival_date:
        return 0

    sim_days = (batch_expiry - reference_today).days
    if sim_days <= 0:
        return 0

    lots: list[list] = [
        [lot.expiry_date, float(lot.usable_quantity), False]
        for lot in receiver_state.batches
        if lot.usable_quantity > 0 and lot.expiry_date > reference_today
    ]

    default_inc_expiry = reference_today + timedelta(days=365)
    incoming_by_day: dict[date, list[tuple[date, float, bool]]] = {}
    for inc in (*receiver_state.incoming_lots, *receiver_state.inbound_transfers):
        if inc.quantity <= 0:
            continue
        arrival = max(inc.expected_date, reference_today)
        incoming_by_day.setdefault(arrival, []).append(
            (inc.expiry_date or default_inc_expiry, float(inc.quantity), False)
        )

    effective_arrival = max(arrival_date, reference_today)
    incoming_by_day.setdefault(effective_arrival, []).append(
        (batch_expiry, float(candidate_qty), True)
    )
    lots.sort(key=lambda entry: entry[0])

    consumed_from_candidate = 0.0
    horizon_len = len(receiver_state.daily_demand)

    for day_offset in range(min(sim_days, horizon_len)):
        current_date = reference_today + timedelta(days=day_offset)

        if current_date in incoming_by_day:
            for exp, qty, is_cand in incoming_by_day[current_date]:
                lots.append([exp, qty, is_cand])
            # Tie-break non-candidate stock ahead of candidate on identical expiry so we don't overestimate
            lots.sort(key=lambda entry: (entry[0], entry[2]))

        lots = [entry for entry in lots if entry[1] > 1e-9 and entry[0] > current_date]

        needed = max(0.0, float(receiver_state.daily_demand[day_offset]))
        for entry in lots:
            if needed <= 1e-9:
                break
            take = min(entry[1], needed)
            entry[1] -= take
            needed -= take
            if entry[2]:
                consumed_from_candidate += take

    return min(candidate_qty, int(math.floor(consumed_from_candidate + 1e-9)))


def generate_redistribution_proposals(
    states: Sequence[FacilityMedicineState],
    reference_today: date,
    *,
    safety_days: int = 7,
    max_distance_km: float = 100.0,
    min_shelf_life_days: int = 14,
    donor_surplus_horizon_days: int = 30,
) -> list[ProposedTransfer]:
    """Generate deterministic, donor-safe inter-facility transfer proposals."""
    by_medicine: dict[str, list[FacilityMedicineState]] = {}
    for st in states:
        # Sort donor batches FEFO so earliest-expiring eligible stock is evaluated first
        st.batches.sort(key=lambda b: b.expiry_date)
        by_medicine.setdefault(st.medicine.medicine_id, []).append(st)

    proposals: list[ProposedTransfer] = []

    for med_states in by_medicine.values():
        if not med_states:
            continue
        medicine = med_states[0].medicine

        # Identify receivers with Need > 0 and rank by risk level then earliest stockout
        receivers: list[tuple[FacilityMedicineState, int]] = []
        for st in med_states:
            if medicine.cold_chain and not st.facility.has_cold_storage:
                continue
            need = calculate_receiver_need(st, reference_today, safety_days=safety_days)
            if need > 0:
                receivers.append((st, need))

        receivers.sort(
            key=lambda item: (
                RISK_PRIORITY.get(item[0].risk_level.value, 99),
                item[0].stockout_date or date.max,
                -item[1],
            )
        )

        for receiver, initial_need in receivers:
            remaining_need = initial_need

            # Candidate donors within max distance and cold-chain compatibility
            candidate_donors: list[tuple[bool, float, int, FacilityMedicineState]] = []
            for donor in med_states:
                if donor.facility.facility_id == receiver.facility.facility_id:
                    continue
                if medicine.cold_chain and not donor.facility.has_cold_storage:
                    continue

                dist_km = round(
                    haversine_km(
                        donor.facility.latitude,
                        donor.facility.longitude,
                        receiver.facility.latitude,
                        receiver.facility.longitude,
                    ),
                    2,
                )
                if dist_km > max_distance_km:
                    continue

                transit_days = 1 if dist_km <= 50.0 else 2
                arrival_date = reference_today + timedelta(days=transit_days)

                has_eligible_batch = any(
                    lot.usable_quantity >= 1
                    and (lot.expiry_date - arrival_date).days >= min_shelf_life_days
                    for lot in donor.batches
                )
                if not has_eligible_batch:
                    continue

                has_expiry_risk = donor.expiry_units > 0
                candidate_donors.append((has_expiry_risk, dist_km, transit_days, donor))

            # Prefer donors with expiry-risk stock, then shortest distance
            candidate_donors.sort(key=lambda item: (not item[0], item[1]))

            for has_expiry_risk, dist_km, transit_days, donor in candidate_donors:
                if remaining_need <= 0:
                    break

                arrival_date = reference_today + timedelta(days=transit_days)
                batch_lines: list[ProposedBatchLine] = []

                for b_idx, batch in enumerate(donor.batches):
                    if remaining_need <= 0:
                        break
                    if batch.usable_quantity < 1:
                        continue
                    if (batch.expiry_date - arrival_date).days < min_shelf_life_days:
                        continue

                    safe_removable = max_removable_from_batch(
                        donor,
                        b_idx,
                        reference_today,
                        safety_days=safety_days,
                        horizon_days=donor_surplus_horizon_days,
                    )
                    if safe_removable <= 0:
                        continue

                    candidate_take = min(remaining_need, safe_removable)
                    usable_take = max_usable_before_expiry(
                        receiver,
                        candidate_take,
                        arrival_date,
                        batch.expiry_date,
                        reference_today,
                    )
                    if usable_take <= 0:
                        continue

                    # Deduct immediately so subsequent proposals never reuse the same units
                    donor.batches[b_idx] = StockBatchLot(
                        batch_no=batch.batch_no,
                        usable_quantity=batch.usable_quantity - usable_take,
                        expiry_date=batch.expiry_date,
                    )
                    # Record inbound transfer on receiver so later donors account for it
                    receiver.inbound_transfers.append(
                        IncomingStockLot(
                            quantity=float(usable_take),
                            expected_date=arrival_date,
                            expiry_date=batch.expiry_date,
                        )
                    )

                    batch_lines.append(
                        ProposedBatchLine(
                            batch_no=batch.batch_no,
                            quantity=usable_take,
                            expiry_date=batch.expiry_date,
                        )
                    )
                    remaining_need -= usable_take

                if not batch_lines:
                    continue

                total_qty = sum(line.quantity for line in batch_lines)
                arrives_late = bool(
                    receiver.stockout_date is not None and arrival_date > receiver.stockout_date
                )
                batches_summary = ", ".join(
                    f"{line.quantity} from {line.batch_no}" for line in batch_lines
                )
                reason_parts = [
                    (
                        f"Cover {receiver.risk_level.value} shortage at {receiver.facility.name} "
                        f"({receiver.days_of_cover:.1f}d cover)"
                    ),
                    f"transferring {total_qty} {medicine.unit} ({batches_summary}) from {donor.facility.name} ({dist_km:.1f} km)",
                ]
                if has_expiry_risk:
                    reason_parts.append("prioritizes expiry-risk stock")
                if arrives_late:
                    reason_parts.append(
                        f"Warning: arrives {arrival_date.isoformat()} after predicted stockout {receiver.stockout_date.isoformat()}"
                    )

                proposals.append(
                    ProposedTransfer(
                        from_id=donor.facility.facility_id,
                        to_id=receiver.facility.facility_id,
                        medicine_id=medicine.medicine_id,
                        batch_lines=batch_lines,
                        quantity=total_qty,
                        distance_km=dist_km,
                        transit_days=transit_days,
                        arrival_date=arrival_date,
                        arrives_after_stockout=arrives_late,
                        uses_expiry_risk_stock=has_expiry_risk,
                        reason="; ".join(reason_parts),
                    )
                )

    return proposals
