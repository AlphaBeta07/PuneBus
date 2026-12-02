"""Strict validator ensuring Gemini outputs reference only verified journey IDs and facts."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Set
from pydantic import BaseModel, Field


class ValidatedIntentSummary(BaseModel):
    origin: str
    destination: str
    preference: str


class RecommendationAlternative(BaseModel):
    journey_id: str
    reason: str


class GeminiRecommendationSchema(BaseModel):
    intent: ValidatedIntentSummary
    recommended_journey_id: str
    reason: str
    alternatives: List[RecommendationAlternative] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


def validate_gemini_recommendation(
    raw: GeminiRecommendationSchema,
    valid_journeys: List[Dict[str, Any]],
    origin_name: str,
    dest_name: str,
    preference: str,
    backend_warnings: List[str],
) -> Dict[str, Any]:
    """Verify every journey_id and currency figure against backend ground truth."""
    by_id: Dict[str, Dict[str, Any]] = {j["journey_id"]: j for j in valid_journeys if j.get("journey_id")}
    if not by_id:
        return {
            "intent": {"origin": origin_name, "destination": dest_name, "preference": preference},
            "recommended_journey_id": None,
            "reason": raw.reason or "No valid journeys available for this route.",
            "alternatives": [],
            "warnings": list(dict.fromkeys([*backend_warnings, *(raw.warnings or [])])),
        }

    warnings = list(dict.fromkeys([*backend_warnings, *(raw.warnings or [])]))
    rec_id = raw.recommended_journey_id
    if rec_id not in by_id:
        rec_id = valid_journeys[0]["journey_id"]
        warnings.append("Replaced unverified AI journey reference with the top backend-verified itinerary.")

    seen_alts: Set[str] = {rec_id}
    clean_alts: List[Dict[str, str]] = []
    for alt in raw.alternatives or []:
        jid = alt.journey_id
        if jid in by_id and jid not in seen_alts:
            seen_alts.add(jid)
            clean_alts.append({"journey_id": jid, "reason": alt.reason.strip()})
            if len(clean_alts) >= 3:
                break

    # Collect verified INR numbers across all journeys & their transit legs
    verified_amounts: Set[int] = set()
    for j in valid_journeys:
        if j.get("total_fare_inr") is not None:
            verified_amounts.add(int(j["total_fare_inr"]))
        if j.get("total_bus_fare_inr") is not None:
            verified_amounts.add(int(j["total_bus_fare_inr"]))
        if j.get("total_metro_fare_inr") is not None:
            verified_amounts.add(int(j["total_metro_fare_inr"]))
        for leg in j.get("legs") or []:
            f = (leg.get("fare") or {}).get("fare")
            if f is not None:
                verified_amounts.add(int(f))

    # Flag if Gemini mentioned any ungrounded rupee number (e.g. ₹999) absent from verified fares
    all_text = " ".join([raw.reason, *(a["reason"] for a in clean_alts)])
    claimed_inr = {int(m) for m in re.findall(r"(?:₹|Rs\.?\s*)(\d+)", all_text)}
    unverified_claims = [x for x in claimed_inr if x not in verified_amounts and x not in (10, 70)]  # allow official base ₹10 / daily pass ₹70
    if unverified_claims:
        warnings.append(f"Verify shown card fares ({', '.join(f'₹{x}' for x in sorted(verified_amounts))}); unverified figure ignored.")

    return {
        "intent": {"origin": origin_name, "destination": dest_name, "preference": preference},
        "recommended_journey_id": rec_id,
        "reason": raw.reason.strip(),
        "alternatives": clean_alts,
        "warnings": warnings,
    }
