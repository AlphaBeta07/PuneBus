"""Deterministic multimodal journey ranking & comparison engine for PuneBus AI.

Assigns canonical `itin_01`, `itin_02` IDs to real OTP/fallback journeys, computes ground-truth
comparisons, applies AC/Metro/walk/transfer preferences objectively, and generates deterministic
factual summaries when Gemini is offline or rate-limited.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def _bus_legs_count(j: Dict[str, Any]) -> int:
    return sum(1 for l in (j.get("legs") or []) if l.get("mode") == "BUS")


def _metro_meters(j: Dict[str, Any]) -> float:
    return sum(float(l.get("distance_km") or 0.0) * 1000.0 for l in (j.get("legs") or []) if l.get("mode") == "METRO")


def _first_wait_penalty(j: Dict[str, Any]) -> int:
    # Approximate wait penalty using transfers & first leg duration slack
    return int(j.get("transfers") or 0) * 10 + int(j.get("total_minutes") or 0)


def rank_and_label_journeys(
    raw_journeys: List[Dict[str, Any]],
    preference: str = "fastest",
    ac_only: bool = False,
    accessibility_needed: bool = False,
    live_status: Optional[Dict[str, Any]] = None,
    max_fare_inr: Optional[int] = None,
    metro_requested: bool = False,
    query_hour: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[str]]:
    """Assign deterministic journey_ids, rank by verified preference, and collect factual warnings."""
    warnings: List[str] = []
    ls = live_status or {}
    st_val = str(ls.get("status") or "offline").lower()

    if st_val == "offline":
        warnings.append(
            f"Live PMPML bus GPS telemetry is currently OFFLINE ({ls.get('error') or 'no live feed available'}); "
            "itineraries use published GTFS bus schedules and Maha Metro official timings."
        )
    elif st_val == "delayed":
        warnings.append(
            f"Live PMPML telemetry is DELAYED ({ls.get('feed_age_seconds')}s old); stale GPS fixes are frozen and departures reflect GTFS schedules."
        )

    if ac_only:
        warnings.append(
            "AC-only bus guarantee cannot be verified from static GTFS timetables alone (PMPML assigns electric/AC coaches dynamically on fleet routes; verified AC flag telemetry requires an active live feed)."
        )
    if accessibility_needed:
        warnings.append(
            "Pune Metro stations provide lift/escalator step-free access, whereas low-floor wheelchair ramp allocation per individual PMPML bus departure is unverified statically."
        )

    items = [dict(j) for j in (raw_journeys or [])]
    if not items:
        return [], {}, warnings

    sort_fns = {
        "fastest": lambda j: (j.get("total_minutes", 9999), j.get("transfers", 99), j.get("walk_meters", 99999)),
        "cheapest": lambda j: (
            0 if j.get("fare_status") == "VERIFIED" and j.get("total_fare_inr") is not None else 1,
            j.get("total_fare_inr") if j.get("total_fare_inr") is not None else 999999,
            j.get("total_minutes", 9999),
        ),
        "least_walking": lambda j: (j.get("walk_meters", 99999), j.get("total_minutes", 9999)),
        "fewest_transfers": lambda j: (j.get("transfers", 99), j.get("total_minutes", 9999), j.get("walk_meters", 99999)),
        "max_metro": lambda j: (
            0 if any(l.get("mode") == "METRO" for l in (j.get("legs") or [])) else 1,
            -_metro_meters(j),
            j.get("total_minutes", 9999),
        ),
        "min_bus_changes": lambda j: (_bus_legs_count(j), j.get("transfers", 99), j.get("total_minutes", 9999)),
        "accessible": lambda j: (
            0 if any(l.get("mode") == "METRO" for l in (j.get("legs") or [])) else 1,
            j.get("transfers", 99),
            j.get("walk_meters", 99999),
            j.get("total_minutes", 9999),
        ),
        "avoid_long_wait": lambda j: (_first_wait_penalty(j), j.get("walk_meters", 99999)),
    }
    base_key = sort_fns.get(preference, sort_fns["fastest"])
    if max_fare_inr is not None:
        within_budget = [
            j for j in items
            if j.get("fare_status") == "VERIFIED" and j.get("total_fare_inr") is not None and int(j["total_fare_inr"]) <= max_fare_inr
        ]
        if within_budget:
            items.sort(key=lambda j: (
                0 if (j.get("fare_status") == "VERIFIED" and j.get("total_fare_inr") is not None and int(j["total_fare_inr"]) <= max_fare_inr) else 1,
                base_key(j),
            ))
        else:
            items.sort(key=sort_fns["cheapest"])
            warnings.append(f"No verified itinerary fits at or below ₹{max_fare_inr}; lowest verified fares are shown.")
    else:
        items.sort(key=base_key)

    for idx, it in enumerate(items, start=1):
        it["journey_id"] = f"itin_{idx:02d}"

    fastest = min(items, key=sort_fns["fastest"])
    verified_priced = [j for j in items if j.get("fare_status") == "VERIFIED" and j.get("total_fare_inr") is not None]
    cheapest = min(verified_priced, key=sort_fns["cheapest"]) if verified_priced else None
    least_walk = min(items, key=sort_fns["least_walking"])
    fewest_xfer = min(items, key=sort_fns["fewest_transfers"])
    metro_cands = [j for j in items if any(l.get("mode") == "METRO" for l in (j.get("legs") or []))]
    best_metro = min(metro_cands, key=sort_fns["max_metro"]) if metro_cands else None

    for it in items:
        badges = []
        if it["journey_id"] == fastest["journey_id"]:
            badges.append("Fastest")
        if cheapest and it["journey_id"] == cheapest["journey_id"]:
            badges.append("Cheapest")
        if it["journey_id"] == least_walk["journey_id"]:
            badges.append("Least Walking")
        if it["journey_id"] == fewest_xfer["journey_id"]:
            badges.append("Fewest Transfers")
        if best_metro and it["journey_id"] == best_metro["journey_id"]:
            badges.append("Metro Option")
        it["badges"] = badges

    if any(j.get("exceeds_max_walk") for j in items):
        warnings.append("Closest transit connections require more walking than your target limit; showing lowest-walk verified options available.")

    if (metro_requested or preference == "max_metro") and not metro_cands and query_hour is not None and (query_hour < 6 or query_hour >= 23):
        warnings.append(
            "Pune Metro operates 06:00–23:00 daily; no Metro trains operate at this hour (specify a 06:00–23:00 departure time to include Purple & Aqua Line options)."
        )

    if any(j.get("transfer_fare_policy") for j in items):
        warnings.append("Combined PMPML Bus + Pune Metro trips require separate tickets (no free bus-metro transfer).")

    highlights = {
        "fastest_id": fastest["journey_id"],
        "cheapest_id": cheapest["journey_id"] if cheapest else None,
        "least_walking_id": least_walk["journey_id"],
        "fewest_transfers_id": fewest_xfer["journey_id"],
        "best_metro_id": best_metro["journey_id"] if best_metro else None,
    }
    return items, highlights, warnings


def describe_journey_facts(j: Dict[str, Any]) -> str:
    """Summarize verified facts for one journey cleanly for display or fallback response."""
    legs = []
    for l in j.get("legs") or []:
        if l["mode"] == "WALK":
            if (l.get("distance_m") or 0) >= 20:
                legs.append(f"Walk {l['distance_m']} m ({l.get('duration_min', 1)} min)")
        elif l["mode"] == "METRO":
            legs.append(f"Pune Metro {l.get('short_name')} ({l.get('from_name')} -> {l.get('to_name')})")
        elif l["mode"] == "BUS":
            legs.append(f"PMPML Bus {l.get('short_name')} ({l.get('from_name')} -> {l.get('to_name')})")
    fare_str = f"₹{j['total_fare_inr']}" if j.get("total_fare_inr") is not None else "Fare unverified"
    xfers = "Direct" if (j.get("transfers") or 0) == 0 else f"{j['transfers']} transfer(s)"
    return f"{j['total_minutes']} min, {fare_str}, {xfers}, {j.get('walk_meters', 0)} m walk: " + " → ".join(legs)


def build_deterministic_recommendation(
    origin_name: str,
    dest_name: str,
    preference: str,
    journeys: List[Dict[str, Any]],
    warnings: List[str],
) -> Dict[str, Any]:
    """Produce deterministic structured recommendation matching schema when Gemini is unavailable."""
    top = journeys[0]
    alts = [
        {"journey_id": j["journey_id"], "reason": describe_journey_facts(j)}
        for j in journeys[1:4]
    ]
    return {
        "intent": {"origin": origin_name, "destination": dest_name, "preference": preference},
        "recommended_journey_id": top["journey_id"],
        "reason": f"Selected {top['journey_id']} for '{preference}' from {origin_name} to {dest_name}: {describe_journey_facts(top)}.",
        "alternatives": alts,
        "warnings": warnings,
    }
