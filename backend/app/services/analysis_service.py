from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, status

from app.api.deps import facility_scope_filter, transfer_scope_filter
from app.core.database import DatabaseSession
from app.core.indexes import Tables, generate_id
from app.models import (
    BatchDocument,
    ForecastDocument,
    IncomingOrderStatus,
    ProcurementDocument,
    RiskDocument,
    RiskLevel,
    SettingsDocument,
    TransferBatchLine,
    TransferDocument,
    TransferHistoryEntry,
    TransferStatus,
    UserDocument,
)
from app.schemas.analytics import (
    AnalysisRunResponse,
    BatchResponse,
    ConsumptionHistoryPoint,
    DashboardActionItem,
    DashboardResponse,
    ForecastDetailResponse,
    ForecastPoint,
    ForecastResponse,
    ProcurementItemResponse,
    RiskItemResponse,
    RiskResponse,
)
from app.services.common import find_row_by_id
from app.services.explanations import generate_explanation
from app.services.forecasting import (
    DailyConsumptionPoint,
    ForecastResult,
    forecast_series_batch,
)
from app.services.procurement import calculate_procurement_recommendation
from app.services.redistribution import (
    FacilityMedicineState,
    FacilityMeta,
    MedicineMeta,
    generate_redistribution_proposals,
)
from app.services.risk import IncomingStockLot, StockBatchLot, simulate_fefo_risk

RISK_SEVERITY_ORDER: dict[str, int] = {
    RiskLevel.CRITICAL.value: 0,
    RiskLevel.HIGH.value: 1,
    RiskLevel.WATCH.value: 2,
    RiskLevel.OK.value: 3,
}


def _to_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return date.fromisoformat(value[:10])
    return value


def _build_risk_facts(
    *,
    facility_name: str,
    medicine_name: str,
    medicine_unit: str,
    level: RiskLevel,
    usable_stock: int,
    days_of_cover: float,
    stockout_date: date | None,
    expiry_units: int,
) -> dict[str, Any]:
    return {
        "facility": facility_name,
        "medicine": medicine_name,
        "unit": medicine_unit,
        "risk_level": level.value,
        "usable_stock": usable_stock,
        "days_of_cover": round(days_of_cover, 1),
        "stockout_date": stockout_date.isoformat() if stockout_date else None,
        "expiry_units": expiry_units,
    }


async def get_reference_today(db: DatabaseSession) -> date:
    """Return the app's 'today' as the day after the latest consumption record (or date.today())."""
    latest = await db.fetch_one(f"SELECT date FROM {Tables.CONSUMPTION} ORDER BY date DESC LIMIT 1")
    if not latest:
        return date.today()
    return _to_date(latest["date"]) + timedelta(days=1)


async def run_baseline_analysis(db: DatabaseSession) -> AnalysisRunResponse:
    """Run baseline 28-day moving average forecasts and FEFO risk simulation across all pairs."""
    started = time.perf_counter()

    facilities = await db.fetch_all(f"SELECT * FROM {Tables.FACILITIES}")
    medicines = await db.fetch_all(f"SELECT * FROM {Tables.MEDICINES}")
    if not facilities or not medicines:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot run analysis without facilities and medicines",
        )

    settings_doc = await db.fetch_one(f"SELECT * FROM {Tables.SETTINGS} LIMIT 1")
    cfg = SettingsDocument.model_validate(settings_doc) if settings_doc else SettingsDocument()

    consumption_docs = await db.fetch_all(
        f"SELECT facility_id, medicine_id, date, quantity, stocked_out FROM {Tables.CONSUMPTION}"
    )

    max_cons_date: date | None = None
    cons_by_pair: dict[tuple[str, str], list[DailyConsumptionPoint]] = {}
    for doc in consumption_docs:
        d = _to_date(doc["date"])
        if max_cons_date is None or d > max_cons_date:
            max_cons_date = d
        key = (str(doc["facility_id"]), str(doc["medicine_id"]))
        cons_by_pair.setdefault(key, []).append(
            DailyConsumptionPoint(
                day=d,
                quantity=float(doc["quantity"]),
                stocked_out=bool(doc.get("stocked_out", False)),
            )
        )

    reference_today = (max_cons_date + timedelta(days=1)) if max_cons_date else date.today()

    batch_docs = await db.fetch_all(f"SELECT * FROM {Tables.BATCHES}")
    batches_by_pair: dict[tuple[str, str], list[StockBatchLot]] = {}
    batch_id_lookup: dict[tuple[str, str, str], str] = {}
    for doc in batch_docs:
        usable = max(0, int(doc["quantity"]) - int(doc.get("reserved", 0)))
        fid_s = str(doc["facility_id"])
        mid_s = str(doc["medicine_id"])
        bno = str(doc["batch_no"])
        batch_id_lookup[(fid_s, mid_s, bno)] = str(doc["id"])
        batches_by_pair.setdefault((fid_s, mid_s), []).append(
            StockBatchLot(
                batch_no=bno,
                usable_quantity=float(usable),
                expiry_date=_to_date(doc["expiry_date"]),
            )
        )

    active_order_statuses = {
        IncomingOrderStatus.PENDING.value,
        IncomingOrderStatus.IN_TRANSIT.value,
    }
    order_docs = await db.fetch_all(f"SELECT * FROM {Tables.INCOMING_ORDERS}")
    orders_by_pair: dict[tuple[str, str], list[IncomingStockLot]] = {}
    for doc in order_docs:
        if doc.get("status") not in active_order_statuses:
            continue
        key = (str(doc["facility_id"]), str(doc["medicine_id"]))
        orders_by_pair.setdefault(key, []).append(
            IncomingStockLot(
                quantity=float(doc["quantity"]),
                expected_date=_to_date(doc["expected_date"]),
            )
        )

    # Confirmed inbound transfers (approved or dispatched) count as incoming stock at receiver
    active_transfer_statuses = {
        TransferStatus.APPROVED.value,
        TransferStatus.DISPATCHED.value,
    }
    existing_transfers = await db.fetch_all(f"SELECT * FROM {Tables.TRANSFERS}")
    inbound_transfers_by_pair: dict[tuple[str, str], list[IncomingStockLot]] = {}
    for tr in existing_transfers:
        if tr.get("status") not in active_transfer_statuses:
            continue
        key = (str(tr["to_id"]), str(tr["medicine_id"]))
        arr_raw = tr.get("arrival_date")
        arr_date = _to_date(arr_raw) if arr_raw else (reference_today + timedelta(days=1))
        lines = tr.get("batch_lines") or []
        if lines:
            for line in lines:
                exp_raw = line.get("expiry_date")
                inbound_transfers_by_pair.setdefault(key, []).append(
                    IncomingStockLot(
                        quantity=float(line["quantity"]),
                        expected_date=arr_date,
                        expiry_date=_to_date(exp_raw) if exp_raw else None,
                    )
                )
        else:
            inbound_transfers_by_pair.setdefault(key, []).append(
                IncomingStockLot(
                    quantity=float(tr["quantity"]),
                    expected_date=arr_date,
                )
            )

    analyzed_at = datetime.now(timezone.utc)
    run_id = f"run-{analyzed_at.strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:6]}"

    all_pair_records: dict[tuple[str, str], list[DailyConsumptionPoint]] = {}
    for fac in facilities:
        fid = str(fac["_id"])
        for med in medicines:
            mid = str(med["_id"])
            all_pair_records[(fid, mid)] = cons_by_pair.get((fid, mid), [])

    forecasts_by_pair: dict[tuple[str, str], ForecastResult] = forecast_series_batch(
        all_pair_records,
        reference_today,
    )

    forecast_inserts: list[dict[str, Any]] = []
    risk_models: list[tuple[str, str, RiskDocument, dict[str, Any], bool]] = []
    procurement_models: list[tuple[ProcurementDocument, dict[str, Any]]] = []
    states: list[FacilityMedicineState] = []
    fac_name_by_id = {str(f["_id"]): str(f["name"]) for f in facilities}
    med_by_id = {str(m["_id"]): m for m in medicines}
    risk_counts = {
        RiskLevel.CRITICAL.value: 0,
        RiskLevel.HIGH.value: 0,
        RiskLevel.WATCH.value: 0,
        RiskLevel.OK.value: 0,
    }
    model_counts: dict[str, int] = {"moving_average_28d": 0, "xgboost": 0}
    total_expiry_risk_units = 0

    for fac in facilities:
        fid = str(fac["_id"])
        fac_meta = FacilityMeta(
            facility_id=fid,
            name=str(fac["name"]),
            latitude=float(fac["latitude"]),
            longitude=float(fac["longitude"]),
            has_cold_storage=bool(fac.get("has_cold_storage", False)),
        )
        for med in medicines:
            mid = str(med["_id"])
            med_meta = MedicineMeta(
                medicine_id=mid,
                name=str(med["name"]),
                unit=str(med["unit"]),
                cold_chain=bool(med.get("cold_chain", False)),
                lead_time_days=int(med["lead_time_days"]),
            )
            pair_key = (fid, mid)

            lots = batches_by_pair.get(pair_key, [])
            incoming_orders = orders_by_pair.get(pair_key, [])
            inbound_confirmed = inbound_transfers_by_pair.get(pair_key, [])

            forecast_res = forecasts_by_pair[pair_key]
            model_counts[forecast_res.model] = model_counts.get(forecast_res.model, 0) + 1
            risk_res = simulate_fefo_risk(
                lots,
                forecast_res.daily_values,
                reference_today,
                lead_time_days=med_meta.lead_time_days,
                incoming_lots=[*incoming_orders, *inbound_confirmed],
                critical_days=cfg.critical_days,
                watch_buffer_days=cfg.watch_buffer_days,
            )

            states.append(
                FacilityMedicineState(
                    facility=fac_meta,
                    medicine=med_meta,
                    daily_demand=list(forecast_res.daily_values),
                    batches=[
                        StockBatchLot(
                            batch_no=b.batch_no,
                            usable_quantity=b.usable_quantity,
                            expiry_date=b.expiry_date,
                        )
                        for b in lots
                    ],
                    incoming_lots=list(incoming_orders),
                    risk_level=risk_res.level,
                    stockout_date=risk_res.stockout_date,
                    expiry_units=risk_res.expiry_units,
                    days_of_cover=risk_res.days_of_cover,
                    inbound_transfers=list(inbound_confirmed),
                )
            )

            f_doc = ForecastDocument(
                _id=generate_id(),
                facility_id=fid,
                medicine_id=mid,
                run_id=run_id,
                daily_values=forecast_res.daily_values,
                model=forecast_res.model,
                error=forecast_res.error,
                baseline_error=forecast_res.baseline_error,
                xgboost_error=forecast_res.xgboost_error,
            )
            forecast_inserts.append(f_doc.to_record(exclude_none=False, json_mode=True))

            r_doc = RiskDocument(
                _id=generate_id(),
                facility_id=fid,
                medicine_id=mid,
                level=risk_res.level,
                stockout_date=risk_res.stockout_date,
                expiry_units=risk_res.expiry_units,
                run_id=run_id,
                days_of_cover=risk_res.days_of_cover,
                analyzed_at=analyzed_at,
            )
            risk_facts = _build_risk_facts(
                facility_name=fac_meta.name,
                medicine_name=med_meta.name,
                medicine_unit=med_meta.unit,
                level=risk_res.level,
                usable_stock=risk_res.usable_stock,
                days_of_cover=risk_res.days_of_cover,
                stockout_date=risk_res.stockout_date,
                expiry_units=risk_res.expiry_units,
            )
            use_gemini_for_risk = risk_res.level != RiskLevel.OK or risk_res.expiry_units > 0
            risk_models.append((fid, mid, r_doc, risk_facts, use_gemini_for_risk))

            risk_counts[risk_res.level.value] += 1
            total_expiry_risk_units += risk_res.expiry_units

            proc_res = calculate_procurement_recommendation(
                lots,
                forecast_res.daily_values,
                reference_today,
                lead_time_days=med_meta.lead_time_days,
                pack_size=int(med["pack_size"]),
                stockout_date=risk_res.stockout_date,
                incoming_orders=incoming_orders,
                approved_inbound_transfers=inbound_confirmed,
                review_days=cfg.review_days,
                safety_days=cfg.safety_days,
            )
            if proc_res.quantity > 0:
                p_doc = ProcurementDocument(
                    _id=generate_id(),
                    facility_id=fid,
                    medicine_id=mid,
                    quantity=proc_res.quantity,
                    order_by=proc_res.order_by,
                    run_id=run_id,
                    usable_stock=proc_res.usable_stock,
                    incoming_orders_qty=proc_res.incoming_orders_qty,
                    approved_inbound_qty=proc_res.approved_inbound_qty,
                )
                proc_facts = {
                    "facility": fac_meta.name,
                    "medicine": med_meta.name,
                    "unit": med_meta.unit,
                    "quantity": proc_res.quantity,
                    "pack_size": int(med["pack_size"]),
                    "lead_time_days": med_meta.lead_time_days,
                    "usable_stock": proc_res.usable_stock,
                    "incoming_orders_qty": proc_res.incoming_orders_qty,
                    "approved_inbound_qty": proc_res.approved_inbound_qty,
                    "order_by": proc_res.order_by.isoformat(),
                    "is_overdue": proc_res.is_overdue,
                }
                procurement_models.append((p_doc, proc_facts))

    proposals = generate_redistribution_proposals(
        states,
        reference_today,
        safety_days=cfg.safety_days,
        max_distance_km=cfg.max_distance_km,
        min_shelf_life_days=cfg.min_shelf_life_days,
        donor_surplus_horizon_days=cfg.donor_surplus_horizon_days,
    )

    state_by_pair = {(st.facility.facility_id, st.medicine.medicine_id): st for st in states}
    sem = asyncio.Semaphore(5)

    async def _explain_limited(kind: str, facts: dict[str, Any], use_gemini: bool) -> str:
        async with sem:
            text, _ = await generate_explanation(kind, facts, use_gemini=use_gemini)
            return text

    risk_explanations = await asyncio.gather(
        *[_explain_limited("risk", facts, use_gem) for _, _, _, facts, use_gem in risk_models]
    )
    risk_rows: list[tuple[Any, ...]] = []
    for (fid, mid, r_doc, _, _), exp_text in zip(risk_models, risk_explanations):
        r_doc.explanation = exp_text
        risk_rows.append(
            (
                r_doc.id,
                fid,
                mid,
                r_doc.level,
                r_doc.stockout_date,
                r_doc.expiry_units,
                r_doc.run_id,
                r_doc.days_of_cover,
                r_doc.analyzed_at,
                r_doc.explanation,
            )
        )

    proc_explanations = await asyncio.gather(
        *[_explain_limited("procurement", facts, True) for _, facts in procurement_models]
    )
    procurement_rows: list[tuple[Any, ...]] = []
    for (p_doc, _), exp_text in zip(procurement_models, proc_explanations):
        p_doc.explanation = exp_text
        procurement_rows.append(
            (
                p_doc.id,
                p_doc.facility_id,
                p_doc.medicine_id,
                p_doc.quantity,
                p_doc.order_by,
                p_doc.run_id,
                p_doc.usable_stock,
                p_doc.incoming_orders_qty,
                p_doc.approved_inbound_qty,
                p_doc.explanation,
            )
        )

    transfer_facts_list: list[dict[str, Any]] = []
    for prop in proposals:
        med_doc = med_by_id[prop.medicine_id]
        recv_state = state_by_pair.get((prop.to_id, prop.medicine_id))
        transfer_facts_list.append(
            {
                "from_facility": fac_name_by_id.get(prop.from_id, prop.from_id),
                "to_facility": fac_name_by_id.get(prop.to_id, prop.to_id),
                "medicine": str(med_doc["name"]),
                "unit": str(med_doc["unit"]),
                "quantity": prop.quantity,
                "distance_km": prop.distance_km,
                "transit_days": prop.transit_days,
                "arrival_date": prop.arrival_date.isoformat(),
                "arrives_after_stockout": prop.arrives_after_stockout,
                "receiver_stockout_date": (
                    recv_state.stockout_date.isoformat()
                    if recv_state and recv_state.stockout_date
                    else None
                ),
                "uses_expiry_risk_stock": prop.uses_expiry_risk_stock,
                "batches": [
                    {"batch_no": line.batch_no, "quantity": line.quantity}
                    for line in prop.batch_lines
                ],
            }
        )

    transfer_explanations = await asyncio.gather(
        *[_explain_limited("transfer", facts, True) for facts in transfer_facts_list]
    )

    transfer_rows: list[tuple[Any, ...]] = []
    for prop, exp_text in zip(proposals, transfer_explanations):
        t_doc = TransferDocument(
            _id=generate_id(),
            from_id=prop.from_id,
            to_id=prop.to_id,
            medicine_id=prop.medicine_id,
            batch_lines=[
                TransferBatchLine(
                    batch_id=batch_id_lookup.get((prop.from_id, prop.medicine_id, line.batch_no)),
                    batch_no=line.batch_no,
                    quantity=line.quantity,
                    expiry_date=line.expiry_date,
                )
                for line in prop.batch_lines
            ],
            quantity=prop.quantity,
            status=TransferStatus.PROPOSED,
            reason=prop.reason,
            explanation=exp_text,
            history=[
                TransferHistoryEntry(
                    status=TransferStatus.PROPOSED,
                    note="Generated by analysis run",
                    timestamp=analyzed_at,
                )
            ],
            run_id=run_id,
            distance_km=prop.distance_km,
            transit_days=prop.transit_days,
            arrival_date=prop.arrival_date,
            arrives_after_stockout=prop.arrives_after_stockout,
        )
        transfer_rows.append(
            (
                t_doc.id,
                t_doc.from_id,
                t_doc.to_id,
                t_doc.medicine_id,
                [bl.model_dump(mode="json") for bl in t_doc.batch_lines],
                t_doc.quantity,
                t_doc.status,
                t_doc.reason,
                [h.model_dump(mode="json") for h in t_doc.history],
                t_doc.run_id,
                t_doc.distance_km,
                t_doc.transit_days,
                t_doc.arrival_date,
                t_doc.arrives_after_stockout,
                t_doc.explanation,
            )
        )

    async with db.transaction():
        if forecast_inserts:
            await db.execute_many(
                f"""
                INSERT INTO {Tables.FORECASTS} (
                    id, facility_id, medicine_id, run_id,
                    daily_values, model, error, baseline_error, xgboost_error
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        f["id"],
                        f["facility_id"],
                        f["medicine_id"],
                        f["run_id"],
                        f["daily_values"],
                        f["model"],
                        f["error"],
                        f.get("baseline_error"),
                        f.get("xgboost_error"),
                    )
                    for f in forecast_inserts
                ],
            )
        if risk_rows:
            await db.execute_many(
                f"""
                INSERT INTO {Tables.RISKS} (
                    id, facility_id, medicine_id, level, stockout_date,
                    expiry_units, run_id, days_of_cover, analyzed_at, explanation
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (facility_id, medicine_id)
                DO UPDATE SET
                    level = EXCLUDED.level,
                    stockout_date = EXCLUDED.stockout_date,
                    expiry_units = EXCLUDED.expiry_units,
                    run_id = EXCLUDED.run_id,
                    days_of_cover = EXCLUDED.days_of_cover,
                    analyzed_at = EXCLUDED.analyzed_at,
                    explanation = EXCLUDED.explanation
                """,
                risk_rows,
            )

        # Re-running analysis replaces ONLY open proposals without touching approved/dispatched/etc.
        await db.execute(
            f"DELETE FROM {Tables.TRANSFERS} WHERE status = %s",
            (TransferStatus.PROPOSED.value,),
        )
        if transfer_rows:
            await db.execute_many(
                f"""
                INSERT INTO {Tables.TRANSFERS} (
                    id, from_id, to_id, medicine_id, batch_lines, quantity,
                    status, reason, history, run_id, distance_km, transit_days,
                    arrival_date, arrives_after_stockout, explanation
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                transfer_rows,
            )

        await db.execute(f"DELETE FROM {Tables.PROCUREMENT}")
        if procurement_rows:
            await db.execute_many(
                f"""
                INSERT INTO {Tables.PROCUREMENT} (
                    id, facility_id, medicine_id, quantity, order_by, run_id,
                    usable_stock, incoming_orders_qty, approved_inbound_qty, explanation
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                procurement_rows,
            )

    duration_ms = int((time.perf_counter() - started) * 1000)
    return AnalysisRunResponse(
        run_id=run_id,
        reference_today=reference_today,
        analyzed_at=analyzed_at,
        pairs_analyzed=len(forecast_inserts),
        risk_counts=risk_counts,
        model_counts=model_counts,
        total_expiry_risk_units=total_expiry_risk_units,
        transfers_proposed=len(transfer_rows),
        procurement_recommended=len(procurement_rows),
        duration_ms=duration_ms,
    )


async def list_enriched_risks(
    db: DatabaseSession,
    scope_filter: dict[str, Any],
    *,
    medicine_id: str | None = None,
    level: RiskLevel | None = None,
    expiry_risk_only: bool = False,
    search: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[RiskItemResponse], int, int]:
    """Query risks enriched with facility, medicine, and usable stock, sorted by severity."""
    clauses: list[str] = []
    params: list[Any] = []
    batch_clauses: list[str] = []
    batch_params: list[Any] = []

    if "facility_id" in scope_filter:
        clauses.append("facility_id = %s")
        params.append(scope_filter["facility_id"])
        batch_clauses.append("facility_id = %s")
        batch_params.append(scope_filter["facility_id"])
    if medicine_id and medicine_id.strip():
        clauses.append("medicine_id = %s")
        params.append(medicine_id.strip())
    if level is not None:
        clauses.append("level = %s")
        params.append(level.value)
    if expiry_risk_only:
        clauses.append("expiry_units > 0")

    facilities = await db.fetch_all(f"SELECT id, name FROM {Tables.FACILITIES}")
    medicines = await db.fetch_all(
        f"SELECT id, name, unit, lead_time_days, cold_chain FROM {Tables.MEDICINES}"
    )
    fac_names = {str(f["id"]): str(f["name"]) for f in facilities}
    med_info = {str(m["id"]): m for m in medicines}

    if search and search.strip():
        lowered = search.strip().lower()
        fac_matches = [fid for fid, name in fac_names.items() if lowered in name.lower()]
        med_matches = [
            mid for mid, med in med_info.items() if lowered in str(med.get("name", "")).lower()
        ]
        or_parts: list[str] = []
        if fac_matches:
            ph = ", ".join(["%s"] * len(fac_matches))
            or_parts.append(f"facility_id IN ({ph})")
            params.extend(fac_matches)
        if med_matches:
            ph = ", ".join(["%s"] * len(med_matches))
            or_parts.append(f"medicine_id IN ({ph})")
            params.extend(med_matches)
        if not or_parts:
            return [], 0, 0
        clauses.append(f"({' OR '.join(or_parts)})")

    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    risk_docs = await db.fetch_all(f"SELECT * FROM {Tables.RISKS}{where_sql}", params)

    batch_where_sql = f" WHERE {' AND '.join(batch_clauses)}" if batch_clauses else ""
    batch_docs = await db.fetch_all(
        f"SELECT facility_id, medicine_id, quantity, reserved FROM {Tables.BATCHES}{batch_where_sql}",
        batch_params,
    )
    usable_by_pair: dict[tuple[str, str], int] = {}
    for b in batch_docs:
        key = (str(b["facility_id"]), str(b["medicine_id"]))
        usable_by_pair[key] = usable_by_pair.get(key, 0) + max(
            0, int(b["quantity"]) - int(b.get("reserved", 0))
        )

    def sort_key(doc: dict[str, Any]) -> tuple[int, date, int]:
        lvl_rank = RISK_SEVERITY_ORDER.get(str(doc.get("level")), 99)
        s_date = _to_date(doc["stockout_date"]) if doc.get("stockout_date") else date.max
        exp_units = -int(doc.get("expiry_units", 0))
        return (lvl_rank, s_date, exp_units)

    risk_docs.sort(key=sort_key)

    total = len(risk_docs)
    pages = (total + page_size - 1) // page_size if total > 0 else 0
    start = (page - 1) * page_size
    sliced = risk_docs[start : start + page_size]

    items: list[RiskItemResponse] = []
    for doc in sliced:
        risk_model = RiskDocument.model_validate(doc)
        med = med_info.get(risk_model.medicine_id, {})
        items.append(
            RiskItemResponse(
                _id=risk_model.id or "",
                facility_id=risk_model.facility_id,
                medicine_id=risk_model.medicine_id,
                level=risk_model.level,
                stockout_date=risk_model.stockout_date,
                expiry_units=risk_model.expiry_units,
                run_id=risk_model.run_id,
                days_of_cover=risk_model.days_of_cover,
                explanation=risk_model.explanation,
                facility_name=fac_names.get(risk_model.facility_id),
                medicine_name=med.get("name"),
                medicine_unit=med.get("unit"),
                lead_time_days=med.get("lead_time_days"),
                cold_chain=bool(med.get("cold_chain", False)),
                usable_stock=usable_by_pair.get((risk_model.facility_id, risk_model.medicine_id), 0),
            )
        )

    return items, total, pages


async def get_forecast_detail(
    db: DatabaseSession,
    facility_id: str,
    medicine_id: str,
) -> ForecastDetailResponse:
    """Return latest forecast, consumption history, and current risk for (facility, medicine)."""
    fac_doc = await find_row_by_id(db, Tables.FACILITIES, facility_id)
    if fac_doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Facility not found")

    med_doc = await find_row_by_id(db, Tables.MEDICINES, medicine_id)
    if med_doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found")

    fid = str(fac_doc["id"])
    mid = str(med_doc["id"])

    latest_forecast = await db.fetch_one(
        f"""
        SELECT * FROM {Tables.FORECASTS}
        WHERE facility_id = %s AND medicine_id = %s
        ORDER BY run_id DESC
        LIMIT 1
        """,
        (fid, mid),
    )
    if latest_forecast is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No forecast found for this facility and medicine. Run analysis first.",
        )

    forecast_doc = ForecastDocument.model_validate(latest_forecast)
    risk_raw = await db.fetch_one(
        f"SELECT * FROM {Tables.RISKS} WHERE facility_id = %s AND medicine_id = %s",
        (fid, mid),
    )
    risk_resp = RiskResponse.model_validate(risk_raw) if risk_raw else None

    history_docs = await db.fetch_all(
        f"""
        SELECT * FROM {Tables.CONSUMPTION}
        WHERE facility_id = %s AND medicine_id = %s
        ORDER BY date DESC
        LIMIT 90
        """,
        (fid, mid),
    )
    history_docs.reverse()

    reference_today = await get_reference_today(db)
    batch_docs = await db.fetch_all(
        f"""
        SELECT * FROM {Tables.BATCHES}
        WHERE facility_id = %s AND medicine_id = %s
        ORDER BY expiry_date ASC
        """,
        (fid, mid),
    )
    batches = [
        BatchResponse.model_validate(BatchDocument.model_validate(b).model_dump(by_alias=True))
        for b in batch_docs
    ]
    usable_stock = sum(max(0, b.quantity - b.reserved) for b in batches if b.expiry_date > reference_today)

    forecast_points = [
        ForecastPoint(date=reference_today + timedelta(days=idx), demand=val)
        for idx, val in enumerate(forecast_doc.daily_values)
    ]
    history_points = [
        ConsumptionHistoryPoint(
            date=_to_date(doc["date"]),
            quantity=float(doc["quantity"]),
            stocked_out=bool(doc.get("stocked_out", False)),
        )
        for doc in history_docs
    ]

    return ForecastDetailResponse(
        facility_id=fid,
        facility_name=str(fac_doc["name"]),
        medicine_id=mid,
        medicine_name=str(med_doc["name"]),
        medicine_unit=str(med_doc["unit"]),
        cold_chain=bool(med_doc.get("cold_chain", False)),
        lead_time_days=int(med_doc["lead_time_days"]),
        reference_today=reference_today,
        usable_stock=usable_stock,
        forecast=ForecastResponse.model_validate(forecast_doc.model_dump(by_alias=True)),
        forecast_points=forecast_points,
        risk=risk_resp,
        history=history_points,
        batches=batches,
    )


async def get_dashboard_summary(
    db: DatabaseSession,
    current_user: UserDocument,
    *,
    action_limit: int = 50,
) -> DashboardResponse:
    """Return role-scoped summary counts, last analysis run metadata, and ranked actions."""
    risk_scope = facility_scope_filter(current_user)
    transfer_scope = transfer_scope_filter(current_user)

    items, total, _ = await list_enriched_risks(
        db,
        risk_scope,
        page=1,
        page_size=500,
    )

    critical_shortages = sum(1 for item in items if item.level == RiskLevel.CRITICAL.value)
    high_risks = sum(1 for item in items if item.level == RiskLevel.HIGH.value)
    watch_risks = sum(1 for item in items if item.level == RiskLevel.WATCH.value)
    units_at_expiry_risk = sum(item.expiry_units for item in items)

    t_clauses = ["status = %s"]
    t_params: list[Any] = [TransferStatus.PROPOSED.value]
    if "$or" in transfer_scope and current_user.facility_id:
        t_clauses.append("(from_id = %s OR to_id = %s)")
        t_params.extend([current_user.facility_id, current_user.facility_id])
    pending_row = await db.fetch_one(
        f"SELECT COUNT(*) AS cnt FROM {Tables.TRANSFERS} WHERE {' AND '.join(t_clauses)}",
        t_params,
    )
    pending_approvals = int(pending_row["cnt"]) if pending_row else 0

    r_clauses: list[str] = []
    r_params: list[Any] = []
    if "facility_id" in risk_scope:
        r_clauses.append("facility_id = %s")
        r_params.append(risk_scope["facility_id"])
    r_where = f" WHERE {' AND '.join(r_clauses)}" if r_clauses else ""
    latest_risk = await db.fetch_one(
        f"SELECT run_id, analyzed_at FROM {Tables.RISKS}{r_where} ORDER BY analyzed_at DESC, run_id DESC LIMIT 1",
        r_params,
    )
    last_run_id = latest_risk.get("run_id") if latest_risk else None
    last_run_at = latest_risk.get("analyzed_at") if latest_risk else None
    reference_today = (await get_reference_today(db)) if items else None

    actionable = [
        item
        for item in items
        if item.level in (RiskLevel.CRITICAL.value, RiskLevel.HIGH.value, RiskLevel.WATCH.value)
        or item.expiry_units > 0
    ]

    ranked_actions: list[DashboardActionItem] = []
    for idx, item in enumerate(actionable[:action_limit], start=1):
        has_shortage = item.level in (
            RiskLevel.CRITICAL.value,
            RiskLevel.HIGH.value,
            RiskLevel.WATCH.value,
        )
        has_expiry = item.expiry_units > 0

        if has_shortage and has_expiry:
            action_type = "Shortage & Expiry"
        elif has_shortage:
            action_type = "Shortage Risk"
        else:
            action_type = "Expiry Risk"

        unit = item.medicine_unit or "units"
        parts: list[str] = []
        if has_shortage:
            cover_str = f"{item.days_of_cover:.1f}d cover" if item.days_of_cover is not None else "low cover"
            parts.append(f"{item.level}: {cover_str} ({item.usable_stock} {unit} usable)")
        if has_expiry:
            parts.append(f"{item.expiry_units} {unit} at expiry risk")

        ranked_actions.append(
            DashboardActionItem(
                rank=idx,
                facility_id=item.facility_id,
                facility_name=item.facility_name or item.facility_id,
                medicine_id=item.medicine_id,
                medicine_name=item.medicine_name or item.medicine_id,
                medicine_unit=unit,
                cold_chain=item.cold_chain,
                lead_time_days=item.lead_time_days or 0,
                level=item.level,
                stockout_date=item.stockout_date,
                days_of_cover=item.days_of_cover,
                expiry_units=item.expiry_units,
                usable_stock=item.usable_stock,
                action_type=action_type,
                summary=" · ".join(parts),
                explanation=item.explanation,
            )
        )

    return DashboardResponse(
        critical_shortages=critical_shortages,
        high_risks=high_risks,
        watch_risks=watch_risks,
        units_at_expiry_risk=units_at_expiry_risk,
        pending_approvals=pending_approvals,
        total_pairs_monitored=total,
        last_run_id=last_run_id,
        last_run_at=last_run_at,
        reference_today=reference_today,
        ranked_actions=ranked_actions,
    )


async def recalculate_risk_for_pair(
    db: DatabaseSession,
    facility_id: str,
    medicine_id: str,
) -> RiskDocument | None:
    """Recalculate stockout and expiry risk for one (facility, medicine) pair after receipt."""
    med_doc = await find_row_by_id(db, Tables.MEDICINES, medicine_id)
    if med_doc is None:
        return None

    latest_forecast = await db.fetch_one(
        f"""
        SELECT * FROM {Tables.FORECASTS}
        WHERE facility_id = %s AND medicine_id = %s
        ORDER BY run_id DESC
        LIMIT 1
        """,
        (facility_id, medicine_id),
    )
    if latest_forecast is None:
        return None

    forecast_doc = ForecastDocument.model_validate(latest_forecast)
    settings_doc = await db.fetch_one(f"SELECT * FROM {Tables.SETTINGS} LIMIT 1")
    cfg = SettingsDocument.model_validate(settings_doc) if settings_doc else SettingsDocument()
    reference_today = await get_reference_today(db)

    batch_docs = await db.fetch_all(
        f"SELECT * FROM {Tables.BATCHES} WHERE facility_id = %s AND medicine_id = %s",
        (facility_id, medicine_id),
    )
    lots = [
        StockBatchLot(
            batch_no=str(b["batch_no"]),
            usable_quantity=float(max(0, int(b["quantity"]) - int(b.get("reserved", 0)))),
            expiry_date=_to_date(b["expiry_date"]),
        )
        for b in batch_docs
    ]

    active_order_statuses = {
        IncomingOrderStatus.PENDING.value,
        IncomingOrderStatus.IN_TRANSIT.value,
    }
    order_docs = await db.fetch_all(
        f"SELECT * FROM {Tables.INCOMING_ORDERS} WHERE facility_id = %s AND medicine_id = %s",
        (facility_id, medicine_id),
    )
    incoming_lots: list[IncomingStockLot] = [
        IncomingStockLot(
            quantity=float(o["quantity"]),
            expected_date=_to_date(o["expected_date"]),
        )
        for o in order_docs
        if o.get("status") in active_order_statuses
    ]

    active_transfer_statuses = {
        TransferStatus.APPROVED.value,
        TransferStatus.DISPATCHED.value,
    }
    inbound_docs = await db.fetch_all(
        f"SELECT * FROM {Tables.TRANSFERS} WHERE to_id = %s AND medicine_id = %s",
        (facility_id, medicine_id),
    )
    for tr in inbound_docs:
        if tr.get("status") not in active_transfer_statuses:
            continue
        arr_raw = tr.get("arrival_date")
        arr_date = _to_date(arr_raw) if arr_raw else (reference_today + timedelta(days=1))
        incoming_lots.append(
            IncomingStockLot(quantity=float(tr["quantity"]), expected_date=arr_date)
        )

    risk_res = simulate_fefo_risk(
        lots,
        forecast_doc.daily_values,
        reference_today,
        lead_time_days=int(med_doc["lead_time_days"]),
        incoming_lots=incoming_lots,
        critical_days=cfg.critical_days,
        watch_buffer_days=cfg.watch_buffer_days,
    )

    analyzed_at = datetime.now(timezone.utc)
    fac_doc = await find_row_by_id(db, Tables.FACILITIES, facility_id)
    fac_name = str(fac_doc["name"]) if fac_doc else facility_id
    risk_exp, _ = await generate_explanation(
        "risk",
        _build_risk_facts(
            facility_name=fac_name,
            medicine_name=str(med_doc["name"]),
            medicine_unit=str(med_doc["unit"]),
            level=risk_res.level,
            usable_stock=risk_res.usable_stock,
            days_of_cover=risk_res.days_of_cover,
            stockout_date=risk_res.stockout_date,
            expiry_units=risk_res.expiry_units,
        ),
        use_gemini=(risk_res.level != RiskLevel.OK or risk_res.expiry_units > 0),
    )

    updated_risk = RiskDocument(
        _id=generate_id(),
        facility_id=facility_id,
        medicine_id=medicine_id,
        level=risk_res.level,
        stockout_date=risk_res.stockout_date,
        expiry_units=risk_res.expiry_units,
        run_id=forecast_doc.run_id,
        days_of_cover=risk_res.days_of_cover,
        analyzed_at=analyzed_at,
        explanation=risk_exp,
    )
    await db.execute(
        f"""
        INSERT INTO {Tables.RISKS} (
            id, facility_id, medicine_id, level, stockout_date,
            expiry_units, run_id, days_of_cover, analyzed_at, explanation
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (facility_id, medicine_id)
        DO UPDATE SET
            level = EXCLUDED.level,
            stockout_date = EXCLUDED.stockout_date,
            expiry_units = EXCLUDED.expiry_units,
            run_id = EXCLUDED.run_id,
            days_of_cover = EXCLUDED.days_of_cover,
            analyzed_at = EXCLUDED.analyzed_at,
            explanation = EXCLUDED.explanation
        """,
        (
            updated_risk.id,
            updated_risk.facility_id,
            updated_risk.medicine_id,
            updated_risk.level,
            updated_risk.stockout_date,
            updated_risk.expiry_units,
            updated_risk.run_id,
            updated_risk.days_of_cover,
            updated_risk.analyzed_at,
            updated_risk.explanation,
        ),
    )
    return updated_risk


async def recalculate_procurement_for_pair(
    db: DatabaseSession,
    facility_id: str,
    medicine_id: str,
) -> ProcurementDocument | None:
    """Recalculate procurement recommendation for one (facility, medicine) pair."""
    med_doc = await find_row_by_id(db, Tables.MEDICINES, medicine_id)
    if med_doc is None:
        return None

    latest_forecast = await db.fetch_one(
        f"""
        SELECT * FROM {Tables.FORECASTS}
        WHERE facility_id = %s AND medicine_id = %s
        ORDER BY run_id DESC
        LIMIT 1
        """,
        (facility_id, medicine_id),
    )
    if latest_forecast is None:
        return None

    forecast_doc = ForecastDocument.model_validate(latest_forecast)
    settings_doc = await db.fetch_one(f"SELECT * FROM {Tables.SETTINGS} LIMIT 1")
    cfg = SettingsDocument.model_validate(settings_doc) if settings_doc else SettingsDocument()
    reference_today = await get_reference_today(db)

    risk_doc = await db.fetch_one(
        f"SELECT * FROM {Tables.RISKS} WHERE facility_id = %s AND medicine_id = %s",
        (facility_id, medicine_id),
    )
    stockout_date = (
        _to_date(risk_doc["stockout_date"])
        if risk_doc and risk_doc.get("stockout_date")
        else None
    )

    batch_docs = await db.fetch_all(
        f"SELECT * FROM {Tables.BATCHES} WHERE facility_id = %s AND medicine_id = %s",
        (facility_id, medicine_id),
    )
    lots = [
        StockBatchLot(
            batch_no=str(b["batch_no"]),
            usable_quantity=float(max(0, int(b["quantity"]) - int(b.get("reserved", 0)))),
            expiry_date=_to_date(b["expiry_date"]),
        )
        for b in batch_docs
    ]

    active_order_statuses = {
        IncomingOrderStatus.PENDING.value,
        IncomingOrderStatus.IN_TRANSIT.value,
    }
    order_docs = await db.fetch_all(
        f"SELECT * FROM {Tables.INCOMING_ORDERS} WHERE facility_id = %s AND medicine_id = %s",
        (facility_id, medicine_id),
    )
    incoming_orders = [
        IncomingStockLot(
            quantity=float(o["quantity"]),
            expected_date=_to_date(o["expected_date"]),
        )
        for o in order_docs
        if o.get("status") in active_order_statuses
    ]

    active_transfer_statuses = {
        TransferStatus.APPROVED.value,
        TransferStatus.DISPATCHED.value,
    }
    inbound_docs = await db.fetch_all(
        f"SELECT * FROM {Tables.TRANSFERS} WHERE to_id = %s AND medicine_id = %s",
        (facility_id, medicine_id),
    )
    approved_inbound: list[IncomingStockLot] = []
    for tr in inbound_docs:
        if tr.get("status") not in active_transfer_statuses:
            continue
        arr_raw = tr.get("arrival_date")
        arr_date = _to_date(arr_raw) if arr_raw else (reference_today + timedelta(days=1))
        approved_inbound.append(
            IncomingStockLot(quantity=float(tr["quantity"]), expected_date=arr_date)
        )

    proc_res = calculate_procurement_recommendation(
        lots,
        forecast_doc.daily_values,
        reference_today,
        lead_time_days=int(med_doc["lead_time_days"]),
        pack_size=int(med_doc["pack_size"]),
        stockout_date=stockout_date,
        incoming_orders=incoming_orders,
        approved_inbound_transfers=approved_inbound,
        review_days=cfg.review_days,
        safety_days=cfg.safety_days,
    )

    await db.execute(
        f"DELETE FROM {Tables.PROCUREMENT} WHERE facility_id = %s AND medicine_id = %s",
        (facility_id, medicine_id),
    )
    if proc_res.quantity <= 0:
        return None

    fac_doc = await find_row_by_id(db, Tables.FACILITIES, facility_id)
    fac_name = str(fac_doc["name"]) if fac_doc else facility_id
    proc_exp, _ = await generate_explanation(
        "procurement",
        {
            "facility": fac_name,
            "medicine": str(med_doc["name"]),
            "unit": str(med_doc["unit"]),
            "quantity": proc_res.quantity,
            "pack_size": int(med_doc["pack_size"]),
            "lead_time_days": int(med_doc["lead_time_days"]),
            "usable_stock": proc_res.usable_stock,
            "incoming_orders_qty": proc_res.incoming_orders_qty,
            "approved_inbound_qty": proc_res.approved_inbound_qty,
            "order_by": proc_res.order_by.isoformat(),
            "is_overdue": proc_res.is_overdue,
        },
        use_gemini=True,
    )

    new_doc = ProcurementDocument(
        _id=generate_id(),
        facility_id=facility_id,
        medicine_id=medicine_id,
        quantity=proc_res.quantity,
        order_by=proc_res.order_by,
        run_id=forecast_doc.run_id,
        usable_stock=proc_res.usable_stock,
        incoming_orders_qty=proc_res.incoming_orders_qty,
        approved_inbound_qty=proc_res.approved_inbound_qty,
        explanation=proc_exp,
    )
    await db.execute(
        f"""
        INSERT INTO {Tables.PROCUREMENT} (
            id, facility_id, medicine_id, quantity, order_by, run_id,
            usable_stock, incoming_orders_qty, approved_inbound_qty, explanation
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            new_doc.id,
            new_doc.facility_id,
            new_doc.medicine_id,
            new_doc.quantity,
            new_doc.order_by,
            new_doc.run_id,
            new_doc.usable_stock,
            new_doc.incoming_orders_qty,
            new_doc.approved_inbound_qty,
            new_doc.explanation,
        ),
    )
    return new_doc


async def list_procurement_plan(
    db: DatabaseSession,
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    overdue_only: bool = False,
    search: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[ProcurementItemResponse], int, int]:
    """Query procurement recommendations enriched with facility/medicine metadata."""
    clauses: list[str] = []
    params: list[Any] = []
    if facility_id and facility_id.strip():
        clauses.append("facility_id = %s")
        params.append(facility_id.strip())
    if medicine_id and medicine_id.strip():
        clauses.append("medicine_id = %s")
        params.append(medicine_id.strip())

    facilities = await db.fetch_all(f"SELECT id, name FROM {Tables.FACILITIES}")
    medicines = await db.fetch_all(
        f"SELECT id, name, unit, pack_size, lead_time_days, cold_chain FROM {Tables.MEDICINES}"
    )
    fac_names = {str(f["id"]): str(f["name"]) for f in facilities}
    med_info = {str(m["id"]): m for m in medicines}

    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    docs = await db.fetch_all(f"SELECT * FROM {Tables.PROCUREMENT}{where_sql}", params)
    reference_today = await get_reference_today(db)

    enriched: list[ProcurementItemResponse] = []
    for doc in docs:
        p = ProcurementDocument.model_validate(doc)
        med = med_info.get(p.medicine_id, {})
        fac_name = fac_names.get(p.facility_id, p.facility_id)
        med_name = str(med.get("name", p.medicine_id))
        is_overdue = p.order_by <= reference_today

        if overdue_only and not is_overdue:
            continue
        if search and search.strip():
            term = search.strip().lower()
            if term not in fac_name.lower() and term not in med_name.lower():
                continue

        enriched.append(
            ProcurementItemResponse(
                _id=p.id or "",
                facility_id=p.facility_id,
                medicine_id=p.medicine_id,
                quantity=p.quantity,
                order_by=p.order_by,
                run_id=p.run_id,
                usable_stock=p.usable_stock,
                incoming_orders_qty=p.incoming_orders_qty,
                approved_inbound_qty=p.approved_inbound_qty,
                explanation=p.explanation,
                facility_name=fac_name,
                medicine_name=med_name,
                medicine_unit=med.get("unit"),
                pack_size=med.get("pack_size"),
                lead_time_days=med.get("lead_time_days"),
                cold_chain=bool(med.get("cold_chain", False)),
                is_overdue=is_overdue,
                order_by_label="Order now" if is_overdue else p.order_by.isoformat(),
            )
        )

    enriched.sort(key=lambda item: (item.order_by, -item.quantity))

    total = len(enriched)
    pages = (total + page_size - 1) // page_size if total > 0 else 0
    start = (page - 1) * page_size
    return enriched[start : start + page_size], total, pages
