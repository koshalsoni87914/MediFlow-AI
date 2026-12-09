from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections import OrderedDict
from typing import Any

from google import genai
from google.genai import types

from app.core.config import settings

logger = logging.getLogger(__name__)

_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_COMMA_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")
_CLINICAL_TERMS = (
    "prescribe",
    "prescription",
    "dosage",
    "dose",
    "diagnos",
    "clinical advice",
    "medical advice",
    "consult a doctor",
    "administer to patient",
    "side effect",
)

SYSTEM_INSTRUCTION = (
    "You are a supply chain assistant for MediFlow AI. "
    "Explain the provided JSON supply facts in 2 to 3 clear plain-language sentences. "
    "Use ONLY the exact numbers present in the JSON input; never invent, estimate, or alter any numbers. "
    "Never give clinical, prescribing, or patient advice."
)


class ExplanationCache:
    """Bounded in-memory LRU cache keyed by (kind, model, facts_hash)."""

    def __init__(self, max_entries: int = 2048) -> None:
        self._max_entries = max_entries
        self._store: OrderedDict[tuple[str, str, str], tuple[str, str]] = OrderedDict()

    def get(self, key: tuple[str, str, str]) -> tuple[str, str] | None:
        val = self._store.get(key)
        if val is not None:
            self._store.move_to_end(key)
        return val

    def set(self, key: tuple[str, str, str], value: tuple[str, str]) -> None:
        self._store[key] = value
        self._store.move_to_end(key)
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()

    def __len__(self) -> int:
        return len(self._store)


explanation_cache = ExplanationCache()


def compute_facts_hash(kind: str, facts: dict[str, Any]) -> str:
    """Compute a deterministic hash for a facts payload."""
    canonical = json.dumps({"kind": kind, "facts": facts}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def extract_numbers_from_text(text: str) -> list[float]:
    """Extract all unsigned numeric tokens from text, normalizing thousands commas."""
    cleaned = _COMMA_THOUSANDS_RE.sub("", text)
    return [float(match) for match in _NUMBER_RE.findall(cleaned)]


def collect_allowed_numbers(facts: Any) -> set[float]:
    """Collect every numeric value present anywhere in the structured input JSON."""
    allowed: set[float] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, (int, float)):
            allowed.add(float(node))
            return
        if isinstance(node, str):
            for num in extract_numbers_from_text(node):
                allowed.add(num)
            return
        if isinstance(node, dict):
            for v in node.values():
                _walk(v)
            return
        if isinstance(node, (list, tuple)):
            for item in node:
                _walk(item)
            return
        for num in extract_numbers_from_text(str(node)):
            allowed.add(num)

    _walk(facts)
    return allowed


def validate_gemini_reply(reply_text: str | None, facts: dict[str, Any]) -> tuple[bool, str | None]:
    """Ensure reply is non-empty, contains no new numbers, and contains no clinical advice."""
    if not reply_text or not reply_text.strip():
        return False, "Empty reply"

    text = " ".join(reply_text.strip().split())
    lowered = text.lower()
    if any(term in lowered for term in _CLINICAL_TERMS):
        return False, "Clinical terminology detected"

    allowed = collect_allowed_numbers(facts)
    reply_numbers = extract_numbers_from_text(text)
    for num in reply_numbers:
        if not any(abs(num - a) <= 1e-6 for a in allowed):
            return False, f"Reply introduced unverified number: {num}"

    return True, None


def build_risk_template(facts: dict[str, Any]) -> str:
    """Build deterministic 2-3 sentence risk explanation."""
    facility = facts["facility"]
    medicine = facts["medicine"]
    unit = facts["unit"]
    level = facts["risk_level"]
    usable = facts["usable_stock"]
    cover = facts["days_of_cover"]
    stockout_date = facts.get("stockout_date")
    expiry_units = facts["expiry_units"]

    s1 = (
        f"{facility} is at {level} risk for {medicine}, with {usable} {unit} of usable stock "
        f"covering {cover} days at forecast demand."
    )
    if stockout_date:
        s2 = f"Stockout is predicted on {stockout_date} unless additional supply arrives first."
    else:
        s2 = "No stockout is predicted within the 60-day forecast horizon."

    if expiry_units > 0:
        s3 = f"{expiry_units} {unit} are projected to expire unused and should be prioritized for redistribution."
    else:
        s3 = f"0 {unit} are currently projected to expire unused."

    return f"{s1} {s2} {s3}"


def build_transfer_template(facts: dict[str, Any]) -> str:
    """Build deterministic 2-3 sentence transfer explanation."""
    from_fac = facts["from_facility"]
    to_fac = facts["to_facility"]
    medicine = facts["medicine"]
    unit = facts["unit"]
    qty = facts["quantity"]
    distance_km = facts["distance_km"]
    transit_days = facts["transit_days"]
    arrival_date = facts.get("arrival_date")
    batches = ", ".join(f"{b['batch_no']} ({b['quantity']})" for b in facts.get("batches", []))

    s1 = (
        f"Proposes transferring {qty} {unit} of {medicine} from {from_fac} to {to_fac}"
        + (f" using batch(es) {batches}." if batches else ".")
    )
    s2 = (
        f"The {distance_km} km route takes {transit_days} day(s)"
        + (f" with expected arrival on {arrival_date}." if arrival_date else ".")
    )
    if facts.get("arrives_after_stockout"):
        s3 = f"Warning: arrival on {arrival_date} is after the receiver's predicted stockout on {facts.get('receiver_stockout_date')}."
        return f"{s1} {s2} {s3}"
    if facts.get("uses_expiry_risk_stock"):
        s3 = "This transfer prioritizes donor stock at expiry risk while preserving donor safety stock."
        return f"{s1} {s2} {s3}"
    return f"{s1} {s2}"


def build_procurement_template(facts: dict[str, Any]) -> str:
    """Build deterministic 2-3 sentence procurement explanation."""
    facility = facts["facility"]
    medicine = facts["medicine"]
    unit = facts["unit"]
    qty = facts["quantity"]
    pack_size = facts["pack_size"]
    lead_time = facts["lead_time_days"]
    usable = facts["usable_stock"]
    incoming = facts["incoming_orders_qty"]
    approved = facts["approved_inbound_qty"]
    order_by = facts["order_by"]

    s1 = (
        f"Recommend ordering {qty} {unit} of {medicine} (pack size {pack_size}, lead time {lead_time} days) "
        f"for {facility}."
    )
    s2 = (
        f"This accounts for {usable} {unit} usable stock, {incoming} {unit} in incoming orders, "
        f"and {approved} {unit} in approved inbound transfers."
    )
    if facts.get("is_overdue"):
        s3 = f"Order now, as the calculated order-by date ({order_by}) has passed."
    else:
        s3 = f"Place this purchase order by {order_by} to cover lead time, review, and safety buffer."
    return f"{s1} {s2} {s3}"


_TEMPLATE_BUILDERS = {
    "risk": build_risk_template,
    "transfer": build_transfer_template,
    "procurement": build_procurement_template,
}


def _create_genai_client(api_key: str) -> genai.Client:
    """Factory wrapper so unit tests can mock the Google GenAI client cleanly."""
    return genai.Client(api_key=api_key)


async def generate_explanation(
    kind: str,
    facts: dict[str, Any],
    *,
    use_gemini: bool = True,
) -> tuple[str, str]:
    """Generate a cached 2-3 sentence explanation via Gemini with strict numeric fallback.

    Returns (explanation_text, source) where source is 'gemini' or 'template'.
    """
    template_fn = _TEMPLATE_BUILDERS[kind]
    fallback_text = template_fn(facts)

    api_key = settings.GEMINI_API_KEY.strip()
    if not use_gemini or not api_key:
        return fallback_text, "template"

    model_name = settings.GEMINI_MODEL.strip() or "gemini-2.5-flash"
    facts_hash = compute_facts_hash(kind, facts)
    cache_key = (kind, model_name, facts_hash)

    cached = explanation_cache.get(cache_key)
    if cached is not None:
        return cached

    prompt = (
        f"Explain this {kind} record in 2 to 3 concise sentences using ONLY the numbers in this JSON:\n"
        f"{json.dumps(facts, sort_keys=True, default=str)}"
    )

    try:
        client = _create_genai_client(api_key)
        response = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_INSTRUCTION,
                    temperature=0.2,
                ),
            ),
            timeout=settings.GEMINI_TIMEOUT_SECONDS,
        )
        candidate = getattr(response, "text", None)
        valid, reason = validate_gemini_reply(candidate, facts)
        if valid and candidate:
            cleaned = " ".join(candidate.strip().split())
            result = (cleaned, "gemini")
            explanation_cache.set(cache_key, result)
            return result

        logger.warning("Rejected Gemini explanation for %s: %s", kind, reason)
        fallback_result = (fallback_text, "template")
        explanation_cache.set(cache_key, fallback_result)
        return fallback_result
    except Exception as exc:
        logger.warning("Gemini explanation fallback for %s (%s)", kind, type(exc).__name__)
        return fallback_text, "template"
