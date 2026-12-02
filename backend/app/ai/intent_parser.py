"""Natural-language travel intent parsing for PuneBus (Gemini structured + deterministic NLP fallback)."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from backend.app.ai.gemini_client import GeminiClient
from backend.app.ai.prompts import INTENT_SYSTEM_PROMPT

ModeType = Literal["WALK", "BUS", "METRO"]
PrefType = Literal[
    "fastest",
    "cheapest",
    "least_walking",
    "fewest_transfers",
    "max_metro",
    "min_bus_changes",
    "accessible",
    "avoid_long_wait",
]
PaxType = Literal["adult", "child", "senior_citizen", "student"]


class ParsedTravelIntent(BaseModel):
    origin_text: Optional[str] = Field(default=None, description="Starting place/stop/station mentioned by user")
    destination_text: Optional[str] = Field(default=None, description="Destination place/stop/station mentioned by user")
    departure_time: Optional[str] = Field(default=None, description="HH:MM 24h IST if mentioned")
    arrive_by: bool = False
    modes: List[ModeType] = Field(default_factory=lambda: ["WALK", "BUS", "METRO"])
    max_walk_distance: int = 1500
    max_transfers: int = 2
    max_fare_inr: Optional[int] = Field(default=None, description="Maximum ticket budget in INR if mentioned")
    preference: PrefType = "fastest"
    ac_only: bool = False
    accessibility_needed: bool = False
    passenger_category: PaxType = "adult"
    is_follow_up: bool = False
    follow_up_action: Optional[Literal["re_rank", "re_plan", "explain", "live_status", "fare_check", "station_info"]] = None
    clarification_needed: Optional[str] = None


def _clean_place_phrase(txt: str) -> str:
    t = re.sub(r"\s+", " ", txt or "").strip(" .,!?\t\n")
    # Remove trailing constraint clauses
    t = re.split(
        r"\b(?:with|using|via|by|without|under|within|less|minimum|minimal|at|before|after|cheapest|fastest|ac\s+bus)\b",
        t,
        maxsplit=1,
        flags=re.I,
    )[0].strip(" .,!?")
    return t[:120]


def _parse_time_hhmm(q: str) -> tuple[Optional[str], bool]:
    ql = q.lower()
    arrive_by = bool(re.search(r"\b(?:reach|arrive|by|before)\s+\d", ql))
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", ql)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2) or 0)
        ampm = m.group(3)
        if ampm == "pm" and hh < 12:
            hh += 12
        elif ampm == "am" and hh == 12:
            hh = 0
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}", arrive_by
    m2 = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", ql)
    if m2:
        return f"{int(m2.group(1)):02d}:{int(m2.group(2)):02d}", arrive_by
    return None, arrive_by


_EXTERNAL_CITIES = (
    "london", "new york", "paris", "tokyo", "dubai", "singapore",
    "mumbai", "delhi", "new delhi", "bengaluru", "bangalore", "chennai",
    "hyderabad", "kolkata", "ahmedabad", "surat", "goa", "nagpur", "nashik",
)


def is_external_region_phrase(txt: Optional[str]) -> bool:
    """Return True when phrase clearly names a non-Pune city rather than a local Pune road/landmark."""
    tl = re.sub(r"\s+", " ", (txt or "").lower()).strip()
    if not tl:
        return False
    if any(k in tl for k in ("pune", "pcmc", "road", "marg", "chowk", "highway", "expressway", "bridge", "nagar", "peth", "wadi", "stop", "station")):
        return False
    return any(re.search(rf"\b{re.escape(c)}\b", tl) for c in _EXTERNAL_CITIES)


def _extract_max_fare(ql: str) -> Optional[int]:
    m = re.search(
        r"(?:below|under|within|less\s+than|max(?:imum)?(?:\s+fare)?|at\s+most|up\s*to)\s*(?:rs\.?|inr|₹)?\s*(\d{1,3})\b"
        r"|(?:rs\.?|inr|₹)\s*(\d{1,3})\s*(?:or\s+less|max|budget|limit)",
        ql,
    )
    if not m:
        return None
    val = int(m.group(1) or m.group(2))
    return val if 5 <= val <= 500 else None


def fallback_parse_intent(query: str, session_ctx: Optional[Dict[str, Any]] = None) -> ParsedTravelIntent:
    """Deterministic fallback intent extraction when Gemini API is unavailable."""
    q = (query or "").strip()
    ql = q.lower()
    prev_intent = (session_ctx or {}).get("last_intent") or {}
    has_prev = bool((session_ctx or {}).get("origin") and (session_ctx or {}).get("destination"))

    # Follow-up detection
    is_explain = bool(re.search(r"\b(why|explain|reason|compare|tell me more|how much|breakdown)\b", ql))
    is_live_q = bool(re.search(r"\b(live|bus position|running late|delayed|gps|status|tracking)\b", ql))

    origin_txt: Optional[str] = None
    dest_txt: Optional[str] = None

    # Pattern 1: "... reach <DEST> from <ORIGIN>"
    m1 = re.search(r"(?:reach|go\s+to|get\s+to|travel\s+to)\s+(.+?)\s+from\s+(.+)", q, re.I)
    if m1:
        dest_txt = _clean_place_phrase(m1.group(1))
        origin_txt = _clean_place_phrase(m1.group(2))
    else:
        # Pattern 2: "... from <ORIGIN> to <DEST>"
        m2 = re.search(r"\bfrom\s+(.+?)\s+to\s+(.+)", q, re.I)
        if m2:
            origin_txt = _clean_place_phrase(m2.group(1))
            dest_txt = _clean_place_phrase(m2.group(2))
        else:
            # Pattern 3: "... to <DEST>" without explicit origin
            m3 = re.search(r"(?:\broute|\bway|\btravel|\bgo|\breach|\bbus|\bmetro)?\s+to\s+(.+)", q, re.I)
            if m3 and len(_clean_place_phrase(m3.group(1))) >= 3:
                dest_txt = _clean_place_phrase(m3.group(1))

    # Preferences & constraints
    pref: PrefType = prev_intent.get("preference", "fastest") if (has_prev and not (origin_txt or dest_txt)) else "fastest"
    modes: List[ModeType] = list(prev_intent.get("modes") or ["WALK", "BUS", "METRO"])
    max_walk = int(prev_intent.get("max_walk_distance") or 1500)
    max_xfers = int(prev_intent.get("max_transfers") if prev_intent.get("max_transfers") is not None else 2)

    if any(k in ql for k in ["cheapest", "cheaper", "cheap", "low cost", "lowest fare", "save money"]):
        pref = "cheapest"
    elif any(k in ql for k in ["minimum walk", "min walk", "least walk", "walk much", "less walk", "shortest walk", "don't want to walk", "dont want to walk"]):
        pref = "least_walking"
        max_walk = min(max_walk, 750)
    elif any(k in ql for k in ["metro wherever", "using metro", "prefer metro", "maximum metro", "metro only", "by metro"]):
        pref = "max_metro"
        if "only metro" in ql or "metro only" in ql:
            modes = ["WALK", "METRO"]
    elif any(k in ql for k in ["direct", "no transfer", "zero transfer", "0 transfer"]):
        pref = "fewest_transfers"
        max_xfers = 0
    elif any(k in ql for k in ["no more than one transfer", "at most one transfer", "1 transfer", "one transfer", "minimum bus change", "fewest transfer"]):
        pref = "fewest_transfers"
        max_xfers = min(max_xfers, 1)
    elif any(k in ql for k in ["avoid long wait", "less wait", "short wait", "no waiting"]):
        pref = "avoid_long_wait"
    elif any(k in ql for k in ["fastest", "quickest", "faster"]):
        pref = "fastest"

    if any(k in ql for k in ["wheelchair", "accessible", "step free", "step-free", "elevator", "lift"]):
        pref = "accessible"

    ac_only = bool(re.search(r"\b(ac\s+bus|only\s+ac|air\s+conditioned)\b", ql))
    acc_needed = pref == "accessible"
    if "bus only" in ql or "only buses" in ql or ac_only:
        modes = ["WALK", "BUS"]
    elif "walk only" in ql or "walking only" in ql:
        modes = ["WALK"]

    pax: PaxType = "adult"
    if "senior" in ql:
        pax = "senior_citizen"
    elif "child" in ql:
        pax = "child"
    elif "student" in ql:
        pax = "student"

    dep_t, arr_by = _parse_time_hhmm(q)
    max_fare = _extract_max_fare(ql)
    if max_fare is not None and pref == "fastest":
        pref = "cheapest"
    is_follow = has_prev and (not origin_txt and not dest_txt)
    if is_follow:
        origin_txt = prev_intent.get("origin_text") or (session_ctx["origin"].get("name") if session_ctx else None)
        dest_txt = prev_intent.get("destination_text") or (session_ctx["destination"].get("name") if session_ctx else None)
        if max_fare is None:
            max_fare = prev_intent.get("max_fare_inr")

    follow_act = None
    if is_follow:
        if is_explain:
            follow_act = "explain"
        elif is_live_q:
            follow_act = "live_status"
        elif max_walk != prev_intent.get("max_walk_distance") or max_xfers != prev_intent.get("max_transfers") or modes != prev_intent.get("modes"):
            follow_act = "re_plan"
        else:
            follow_act = "re_rank"
    elif is_live_q and not origin_txt and not dest_txt:
        follow_act = "live_status"

    clarify = None
    if is_external_region_phrase(origin_txt) or is_external_region_phrase(dest_txt):
        bad_place = origin_txt if is_external_region_phrase(origin_txt) else dest_txt
        clarify = f"PuneBus operates strictly within Pune and Pimpri-Chinchwad (PCMC). '{bad_place}' is outside the Pune transit network."
    elif not origin_txt and dest_txt and not has_prev:
        clarify = f"Where in Pune/PCMC would you like to start your trip to {dest_txt}? (Provide a starting stop, station, landmark, or share your location.)"
    elif not origin_txt and not dest_txt and not has_prev and not is_live_q:
        clarify = "Please specify both your starting location and destination in Pune or Pimpri-Chinchwad (e.g., 'Pune Station to Infosys Hinjawadi')."

    return ParsedTravelIntent(
        origin_text=origin_txt,
        destination_text=dest_txt,
        departure_time=dep_t or (prev_intent.get("departure_time") if is_follow else None),
        arrive_by=arr_by,
        modes=modes,
        max_walk_distance=max(300, min(4000, max_walk)),
        max_transfers=max(0, min(3, max_xfers)),
        max_fare_inr=max_fare,
        preference=pref,
        ac_only=ac_only,
        accessibility_needed=acc_needed,
        passenger_category=pax,
        is_follow_up=is_follow,
        follow_up_action=follow_act,
        clarification_needed=clarify,
    )


def parse_travel_intent(
    query: str,
    gemini_client: GeminiClient,
    session_ctx: Optional[Dict[str, Any]] = None,
) -> tuple[ParsedTravelIntent, Dict[str, Any]]:
    """Parse user travel request using Gemini structured output with clean fallback to deterministic NLP."""
    ctx_summary = {}
    if session_ctx:
        ctx_summary = {
            "previous_origin": (session_ctx.get("origin") or {}).get("name"),
            "previous_destination": (session_ctx.get("destination") or {}).get("name"),
            "previous_intent": session_ctx.get("last_intent"),
        }

    prompt = (
        f"User query: {query}\n"
        f"Conversation context JSON: {json.dumps(ctx_summary, ensure_ascii=False)}\n"
        "Extract the structured travel intent JSON now."
    )
    parsed, meta = gemini_client.generate_structured(
        prompt=prompt,
        system_instruction=INTENT_SYSTEM_PROMPT,
        schema=ParsedTravelIntent,
        task_name="intent_parse",
        temperature=0.05,
    )
    if isinstance(parsed, ParsedTravelIntent):
        # Sanitize bounds & preserve prior context on follow-up omissions
        ql = query.lower()
        explicit_direct = bool(re.search(r"\b(direct|no transfer|zero transfer|0 transfer|non-?stop)\b", ql))
        parsed.max_walk_distance = max(300, min(4000, int(parsed.max_walk_distance or 1500)))
        if parsed.max_transfers is None:
            parsed.max_transfers = 2
        else:
            parsed.max_transfers = max(0, min(3, int(parsed.max_transfers)))
            if parsed.max_transfers == 0 and not explicit_direct:
                prev_xf = ((session_ctx or {}).get("last_intent") or {}).get("max_transfers")
                parsed.max_transfers = prev_xf if (prev_xf is not None and not explicit_direct) else 2
        if not parsed.modes:
            parsed.modes = ["WALK", "BUS", "METRO"]
        if (not parsed.origin_text and not parsed.destination_text) and session_ctx and session_ctx.get("origin") and session_ctx.get("destination"):
            parsed.origin_text = session_ctx["origin"].get("name")
            parsed.destination_text = session_ctx["destination"].get("name")
            parsed.is_follow_up = True
            if not parsed.follow_up_action:
                parsed.follow_up_action = "re_plan"
        # Enforce AC & walk constraints consistently
        if any(k in ql for k in ["minimum walk", "min walk", "least walk", "don't want to walk much", "walk much"]) and parsed.max_walk_distance > 800:
            parsed.max_walk_distance = 750
        if "no more than one transfer" in ql or "at most one transfer" in ql:
            parsed.max_transfers = min(parsed.max_transfers, 1)
        if re.search(r"\b(ac\s+bus|only\s+ac)\b", ql):
            parsed.ac_only = True
        if parsed.max_fare_inr is None:
            parsed.max_fare_inr = _extract_max_fare(ql)
        if parsed.max_fare_inr is not None and parsed.preference == "fastest":
            parsed.preference = "cheapest"
        if is_external_region_phrase(parsed.origin_text) or is_external_region_phrase(parsed.destination_text):
            bad_place = parsed.origin_text if is_external_region_phrase(parsed.origin_text) else parsed.destination_text
            parsed.clarification_needed = parsed.clarification_needed or (
                f"PuneBus operates strictly within Pune and Pimpri-Chinchwad (PCMC). '{bad_place}' is outside the Pune transit network."
            )
        return parsed, {"parser": "gemini", **meta}

    fb = fallback_parse_intent(query, session_ctx=session_ctx)
    return fb, {"parser": "deterministic_fallback", **meta}
