from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest
from bson import ObjectId

from app.core.indexes import Collections
from app.models import RiskLevel, TransferStatus
from app.services.analysis_service import run_baseline_analysis
from app.services.redistribution import (
    FacilityMedicineState,
    FacilityMeta,
    MedicineMeta,
    generate_redistribution_proposals,
)
from app.services.risk import IncomingStockLot, StockBatchLot
from scripts.seed import build_acceptance_dataset


def _fac(fid: str, lat: float, lon: float, cold: bool = True) -> FacilityMeta:
    return FacilityMeta(
        facility_id=fid,
        name=f"Facility {fid}",
        latitude=lat,
        longitude=lon,
        has_cold_storage=cold,
    )


def _med(mid: str = "med-1", cold_chain: bool = False, lead_time: int = 10) -> MedicineMeta:
    return MedicineMeta(
        medicine_id=mid,
        name="Test Med",
        unit="units",
        cold_chain=cold_chain,
        lead_time_days=lead_time,
    )


def test_donor_protection_and_no_double_allocation() -> None:
    today = date(2026, 12, 10)
    med = _med(lead_time=10)

    # Donor has 60 usable units (total 80 with 20 reserved), demand 1/day.
    # Over 30 days, consumes 30 and must keep >= 7 units throughout days 0..29 ->
    # max safely removable = 60 - 37 = 23 units.
    donor = FacilityMedicineState(
        facility=_fac("donor", 28.6139, 77.2090),
        medicine=med,
        daily_demand=[1.0] * 60,
        batches=[StockBatchLot(batch_no="B-DON", usable_quantity=60, expiry_date=today + timedelta(days=180))],
        incoming_lots=[],
        risk_level=RiskLevel.OK,
        stockout_date=None,
        expiry_units=0,
        days_of_cover=60.0,
    )
    # Critical receiver needs 17; High receiver needs 17.
    # Donor can only give 23 total -> 17 to Critical, 6 to High (never > 23!).
    recv_crit = FacilityMedicineState(
        facility=_fac("crit", 28.7000, 77.2090),
        medicine=med,
        daily_demand=[1.0] * 60,
        batches=[],
        incoming_lots=[],
        risk_level=RiskLevel.CRITICAL,
        stockout_date=today,
        expiry_units=0,
        days_of_cover=0.0,
    )
    recv_high = FacilityMedicineState(
        facility=_fac("high", 28.6500, 77.2090),
        medicine=med,
        daily_demand=[1.5] * 60,
        batches=[StockBatchLot(batch_no="B-H", usable_quantity=9, expiry_date=today + timedelta(days=180))],
        incoming_lots=[],
        risk_level=RiskLevel.HIGH,
        stockout_date=today + timedelta(days=6),
        expiry_units=0,
        days_of_cover=6.0,
    )

    proposals = generate_redistribution_proposals([donor, recv_crit, recv_high], today)
    assert len(proposals) == 2
    assert proposals[0].to_id == "crit"
    assert proposals[0].quantity == 17
    assert proposals[1].to_id == "high"
    assert proposals[1].quantity == 6
    assert sum(p.quantity for p in proposals) == 23
    assert donor.batches[0].usable_quantity == 37


def test_shelf_life_on_arrival_and_usable_before_expiry() -> None:
    today = date(2026, 12, 10)
    med = _med(lead_time=10)

    # Donor has two batches:
    # - TOO_SHORT expires in 14 days -> on 1-day transit, 13 days left on arrival (< 14) -> skipped
    # - SHORT_USABLE expires in 18 days -> on 1-day transit, 17 days left on arrival (>= 14).
    #   Receiver has 0 stock and demand 1/day -> can only consume 17 units before day 18 expiry,
    #   even though Need = 17, wait let's set demand 1/day & expiry day 16 -> can consume 15 before expiry!
    donor = FacilityMedicineState(
        facility=_fac("donor", 28.6139, 77.2090),
        medicine=med,
        daily_demand=[0.0] * 60,
        batches=[
            StockBatchLot(batch_no="TOO_SHORT", usable_quantity=50, expiry_date=today + timedelta(days=14)),
            StockBatchLot(batch_no="CAP_BY_EXP", usable_quantity=50, expiry_date=today + timedelta(days=16)),
        ],
        incoming_lots=[],
        risk_level=RiskLevel.OK,
        stockout_date=None,
        expiry_units=100,
        days_of_cover=60.0,
    )
    receiver = FacilityMedicineState(
        facility=_fac("recv", 28.7000, 77.2090),
        medicine=med,
        daily_demand=[1.0] * 60,
        batches=[],
        incoming_lots=[],
        risk_level=RiskLevel.CRITICAL,
        stockout_date=today,
        expiry_units=0,
        days_of_cover=0.0,
    )

    proposals = generate_redistribution_proposals([donor, receiver], today)
    assert len(proposals) == 1
    assert [line.batch_no for line in proposals[0].batch_lines] == ["CAP_BY_EXP"]
    # Arrives day 1, expires day 16 -> 15 usable days (days 1..15) -> max 15 units usable before expiry
    assert proposals[0].quantity == 15


def test_distance_limit_transit_days_and_cold_chain() -> None:
    today = date(2026, 12, 10)

    # 1. Cold-chain rejection when donor lacks cold storage
    cold_med = _med(mid="cold", cold_chain=True, lead_time=10)
    donor_no_cold = FacilityMedicineState(
        facility=_fac("d-amb", 28.6139, 77.2090, cold=False),
        medicine=cold_med,
        daily_demand=[0.0] * 60,
        batches=[StockBatchLot(batch_no="B1", usable_quantity=50, expiry_date=today + timedelta(days=100))],
        incoming_lots=[],
        risk_level=RiskLevel.OK,
        stockout_date=None,
        expiry_units=0,
        days_of_cover=60.0,
    )
    recv_cold = FacilityMedicineState(
        facility=_fac("r-cold", 28.7000, 77.2090, cold=True),
        medicine=cold_med,
        daily_demand=[1.0] * 60,
        batches=[],
        incoming_lots=[],
        risk_level=RiskLevel.CRITICAL,
        stockout_date=today,
        expiry_units=0,
        days_of_cover=0.0,
    )
    assert generate_redistribution_proposals([donor_no_cold, recv_cold], today) == []

    # 2. Distance > 100 km excluded; 50 < km <= 100 gets 2-day transit + late arrival flag
    amb_med = _med(mid="amb", cold_chain=False, lead_time=10)
    far_donor = FacilityMedicineState(
        facility=_fac("d-far", 28.6139, 79.0000),  # ~175 km east -> excluded
        medicine=amb_med,
        daily_demand=[0.0] * 60,
        batches=[StockBatchLot(batch_no="B-FAR", usable_quantity=100, expiry_date=today + timedelta(days=200))],
        incoming_lots=[],
        risk_level=RiskLevel.OK,
        stockout_date=None,
        expiry_units=0,
        days_of_cover=60.0,
    )
    mid_donor = FacilityMedicineState(
        facility=_fac("d-mid", 28.6139, 77.9500),  # ~72 km east -> 2-day transit
        medicine=amb_med,
        daily_demand=[0.0] * 60,
        batches=[StockBatchLot(batch_no="B-MID", usable_quantity=100, expiry_date=today + timedelta(days=200))],
        incoming_lots=[],
        risk_level=RiskLevel.OK,
        stockout_date=None,
        expiry_units=0,
        days_of_cover=60.0,
    )
    recv_urgent = FacilityMedicineState(
        facility=_fac("r-urg", 28.6139, 77.2090),
        medicine=amb_med,
        daily_demand=[1.0] * 60,
        batches=[StockBatchLot(batch_no="B-R", usable_quantity=1, expiry_date=today + timedelta(days=200))],
        incoming_lots=[],
        risk_level=RiskLevel.CRITICAL,
        stockout_date=today + timedelta(days=1),
        expiry_units=0,
        days_of_cover=1.0,
    )

    proposals = generate_redistribution_proposals([far_donor, mid_donor, recv_urgent], today)
    assert len(proposals) == 1
    assert proposals[0].from_id == "d-mid"
    assert proposals[0].transit_days == 2
    assert proposals[0].arrival_date == today + timedelta(days=2)
    assert proposals[0].arrives_after_stockout is True


def test_split_donors_and_expiry_risk_preference() -> None:
    today = date(2026, 12, 10)
    med = _med(lead_time=10)

    # Receiver needs 17 + 10? With demand 2/day, 17 days = 34 units needed.
    # Closer donor (12 km) has NO expiry risk and 15 surplus.
    # Further donor (40 km) HAS expiry-risk stock and 25 surplus.
    # Engine must prefer expiry-risk donor first (25), then split remaining 9 from closer donor!
    donor_close = FacilityMedicineState(
        facility=_fac("d-close", 28.7218, 77.2090),  # ~12 km
        medicine=med,
        daily_demand=[0.0] * 60,
        batches=[StockBatchLot(batch_no="B-C", usable_quantity=15, expiry_date=today + timedelta(days=200))],
        incoming_lots=[],
        risk_level=RiskLevel.OK,
        stockout_date=None,
        expiry_units=0,
        days_of_cover=60.0,
    )
    donor_exp = FacilityMedicineState(
        facility=_fac("d-exp", 28.6139, 77.6182),  # ~40 km
        medicine=med,
        daily_demand=[0.0] * 60,
        batches=[StockBatchLot(batch_no="B-E", usable_quantity=25, expiry_date=today + timedelta(days=28))],
        incoming_lots=[],
        risk_level=RiskLevel.OK,
        stockout_date=None,
        expiry_units=25,
        days_of_cover=60.0,
    )
    receiver = FacilityMedicineState(
        facility=_fac("recv", 28.6139, 77.2090),
        medicine=med,
        daily_demand=[2.0] * 60,
        batches=[],
        incoming_lots=[],
        risk_level=RiskLevel.CRITICAL,
        stockout_date=today,
        expiry_units=0,
        days_of_cover=0.0,
    )

    proposals = generate_redistribution_proposals([donor_close, donor_exp, receiver], today)
    assert len(proposals) == 2
    assert proposals[0].from_id == "d-exp"
    assert proposals[0].quantity == 25
    assert proposals[1].from_id == "d-close"
    assert proposals[1].quantity == 9


class StubCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, spec: list[tuple[str, int]]) -> "StubCursor":
        for field, direction in reversed(spec):
            self._docs.sort(key=lambda d: (d.get(field) is not None, d.get(field)), reverse=(direction < 0))
        return self

    def limit(self, n: int) -> "StubCursor":
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        docs = self._docs if length is None else self._docs[:length]
        return [deepcopy(d) for d in docs]


class StubCollection:
    def __init__(self, docs: list[dict[str, Any]] | None = None) -> None:
        self.docs = []
        for d in docs or []:
            copy_d = deepcopy(d)
            if "_id" not in copy_d or copy_d["_id"] is None:
                copy_d["_id"] = str(ObjectId())
            self.docs.append(copy_d)

    @staticmethod
    def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
        for k, v in query.items():
            if doc.get(k) != v:
                return False
        return True

    def find(self, query: dict[str, Any] | None = None, projection: dict[str, int] | None = None) -> StubCursor:
        matched = [deepcopy(d) for d in self.docs if self._matches(d, query or {})]
        if projection:
            keys = {k for k, v in projection.items() if v} | {"_id"}
            matched = [{k: v for k, v in d.items() if k in keys} for d in matched]
        return StubCursor(matched)

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for d in self.docs:
            if self._matches(d, query):
                return deepcopy(d)
        return None

    async def insert_many(self, new_docs: list[dict[str, Any]], ordered: bool = False) -> None:
        for d in new_docs:
            copy_d = deepcopy(d)
            if "_id" not in copy_d or copy_d["_id"] is None:
                copy_d["_id"] = str(ObjectId())
            self.docs.append(copy_d)

    async def delete_many(self, query: dict[str, Any]) -> None:
        self.docs = [d for d in self.docs if not self._matches(d, query)]

    async def bulk_write(self, ops: list[Any], ordered: bool = False) -> None:
        for op in ops:
            filt = op._filter
            replacement = deepcopy(op._doc)
            replaced = False
            for idx, existing in enumerate(self.docs):
                if self._matches(existing, filt):
                    replacement["_id"] = existing["_id"]
                    self.docs[idx] = replacement
                    replaced = True
                    break
            if not replaced:
                if "_id" not in replacement or replacement["_id"] is None:
                    replacement["_id"] = str(ObjectId())
                self.docs.append(replacement)


class StubDB:
    def __init__(self, cols: dict[str, StubCollection]) -> None:
        self._cols = cols

    def __getitem__(self, name: str) -> StubCollection:
        return self._cols[name]


@pytest.mark.anyio
async def test_acceptance_seed_proposes_17_from_b_earlier_batch_and_preserves_approved() -> None:
    ref_today = date(2026, 12, 10)
    ds = build_acceptance_dataset(reference_today=ref_today)
    fac_a, fac_b, fac_c = ds.facilities
    med_x = ds.medicines[0]

    # Seed one stale 'proposed' transfer (must be replaced) and one 'approved' transfer (must stay untouched)
    stale_proposed = {
        "_id": "old-prop-1",
        "from_id": fac_c.id,
        "to_id": fac_a.id,
        "medicine_id": med_x.id,
        "batch_lines": [{"batch_no": "ACC-C-01", "quantity": 5}],
        "quantity": 5,
        "status": TransferStatus.PROPOSED.value,
        "reason": "Stale proposal",
        "history": [],
    }
    existing_approved = {
        "_id": "keep-appr-1",
        "from_id": fac_b.id,
        "to_id": fac_c.id,
        "medicine_id": med_x.id,
        "batch_lines": [{"batch_no": "ACC-B-02", "quantity": 2}],
        "quantity": 2,
        "status": TransferStatus.APPROVED.value,
        "reason": "Already approved",
        "arrival_date": datetime(ref_today.year, ref_today.month, ref_today.day + 1, tzinfo=timezone.utc),
        "history": [],
    }

    db = StubDB(
        {
            Collections.USERS: StubCollection([u.to_mongo() for u in ds.users]),
            Collections.FACILITIES: StubCollection([f.to_mongo() for f in ds.facilities]),
            Collections.MEDICINES: StubCollection([m.to_mongo() for m in ds.medicines]),
            Collections.BATCHES: StubCollection([b.to_mongo() for b in ds.batches]),
            Collections.CONSUMPTION: StubCollection([c.to_mongo() for c in ds.consumption]),
            Collections.INCOMING_ORDERS: StubCollection([]),
            Collections.FORECASTS: StubCollection([]),
            Collections.RISKS: StubCollection([]),
            Collections.TRANSFERS: StubCollection([stale_proposed, existing_approved]),
            Collections.PROCUREMENT: StubCollection([]),
            Collections.SETTINGS: StubCollection([ds.settings.to_mongo()]),
        }
    )

    summary = await run_baseline_analysis(db)
    assert summary.transfers_proposed == 1

    transfers = db[Collections.TRANSFERS].docs
    assert all(t["_id"] != "old-prop-1" for t in transfers)

    approved = [t for t in transfers if t["status"] == TransferStatus.APPROVED.value]
    assert len(approved) == 1
    assert approved[0]["_id"] == "keep-appr-1"

    proposed = [t for t in transfers if t["status"] == TransferStatus.PROPOSED.value]
    assert len(proposed) == 1
    prop = proposed[0]
    assert prop["from_id"] == fac_b.id
    assert prop["to_id"] == fac_a.id
    assert prop["medicine_id"] == med_x.id
    assert prop["quantity"] == 17
    assert len(prop["batch_lines"]) == 1
    assert prop["batch_lines"][0]["batch_no"] == "ACC-B-01"  # B's earlier (30-day) batch
    assert prop["batch_lines"][0]["quantity"] == 17
    assert prop["transit_days"] == 1
    assert prop["arrives_after_stockout"] is False

    # Re-running analysis again replaces the open proposal cleanly without duplicating
    await run_baseline_analysis(db)
    proposed_after_rerun = [
        t for t in db[Collections.TRANSFERS].docs if t["status"] == TransferStatus.PROPOSED.value
    ]
    assert len(proposed_after_rerun) == 1
    assert len([t for t in db[Collections.TRANSFERS].docs if t["status"] == TransferStatus.APPROVED.value]) == 1
