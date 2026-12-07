"""Controlled backend tools + conversational orchestrator for PuneBus AI."""

from __future__ import annotations

import collections
import json
import datetime as dt
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from google.genai import types

import pune_fares
import pune_metro_fares
from backend.app.ai.gemini_client import GeminiClient
from backend.app.ai.intent_parser import ParsedTravelIntent, parse_travel_intent
from backend.app.ai.journey_recommender import (
    build_deterministic_recommendation,
    describe_journey_facts,
    rank_and_label_journeys,
)
from backend.app.ai.prompts import RECOMMENDATION_PROMPT, SYSTEM_PROMPT
from backend.app.ai.response_validator import GeminiRecommendationSchema, validate_gemini_recommendation


def build_tool_declarations() -> List[types.FunctionDeclaration]:
    """Schema definitions for the 9 controlled transit tools exposed to Gemini."""
    return [
        types.FunctionDeclaration(
            name="search_places",
            description="Search Pune locations, landmarks, PMPML bus stops, and Pune Metro stations.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"query": types.Schema(type=types.Type.STRING), "limit": types.Schema(type=types.Type.INTEGER)},
                required=["query"],
            ),
        ),
        types.FunctionDeclaration(
            name="resolve_location",
            description="Resolve a location text string to coordinates in Pune/PCMC.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"query": types.Schema(type=types.Type.STRING)},
                required=["query"],
            ),
        ),
        types.FunctionDeclaration(
            name="find_nearby_stops",
            description="Find nearest PMPML bus stops around coordinates.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"lat": types.Schema(type=types.Type.NUMBER), "lon": types.Schema(type=types.Type.NUMBER), "limit": types.Schema(type=types.Type.INTEGER)},
                required=["lat", "lon"],
            ),
        ),
        types.FunctionDeclaration(
            name="find_nearby_metro_stations",
            description="Find nearest operational Pune Metro stations around coordinates.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"lat": types.Schema(type=types.Type.NUMBER), "lon": types.Schema(type=types.Type.NUMBER)},
                required=["lat", "lon"],
            ),
        ),
        types.FunctionDeclaration(
            name="plan_journey",
            description="Run OpenTripPlanner/GTFS multimodal journey planning for coordinates.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "origin_lat": types.Schema(type=types.Type.NUMBER),
                    "origin_lon": types.Schema(type=types.Type.NUMBER),
                    "dest_lat": types.Schema(type=types.Type.NUMBER),
                    "dest_lon": types.Schema(type=types.Type.NUMBER),
                    "departure_time": types.Schema(type=types.Type.STRING),
                    "arrive_by": types.Schema(type=types.Type.BOOLEAN),
                    "max_walk_distance": types.Schema(type=types.Type.INTEGER),
                    "max_transfers": types.Schema(type=types.Type.INTEGER),
                    "modes": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
                    "sort_by": types.Schema(type=types.Type.STRING),
                },
                required=["origin_lat", "origin_lon", "dest_lat", "dest_lon"],
            ),
        ),
        types.FunctionDeclaration(
            name="calculate_verified_fare",
            description="Compute verified ticket fare for PMPML Bus distance or Pune Metro station pair.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "mode": types.Schema(type=types.Type.STRING),
                    "distance_km": types.Schema(type=types.Type.NUMBER),
                    "from_station": types.Schema(type=types.Type.STRING),
                    "to_station": types.Schema(type=types.Type.STRING),
                    "passenger_category": types.Schema(type=types.Type.STRING),
                },
                required=["mode"],
            ),
        ),
        types.FunctionDeclaration(
            name="get_live_vehicle_status",
            description="Fetch verified PMPML live GPS feed health, vehicle counts, and freshness.",
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
        ),
        types.FunctionDeclaration(
            name="get_service_alerts",
            description="Fetch verified Pune road diversions, incidents, and live feed staleness alerts.",
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
        ),
        types.FunctionDeclaration(
            name="compare_journeys",
            description="Compare current session itineraries deterministically by fastest, cheapest, least_walking, fewest_transfers, or max_metro.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"preference": types.Schema(type=types.Type.STRING)},
                required=["preference"],
            ),
        ),
    ]


class PuneJourneyAssistant:
    """Orchestrates natural-language PuneBus AI planning with full backend validation."""

    ALLOWED_TOOLS = {
        "search_places",
        "resolve_location",
        "find_nearby_stops",
        "find_nearby_metro_stations",
        "plan_journey",
        "calculate_verified_fare",
        "get_live_vehicle_status",
        "get_service_alerts",
        "compare_journeys",
    }

    def __init__(self, places_router: Any, collector: Any, live_dir: str, gemini_client: Optional[GeminiClient] = None):
        self.places = places_router
        self.collector = collector
        self.live_dir = live_dir
        self.gemini = gemini_client or GeminiClient()
        self._lock = threading.Lock()
        self._sessions: "collections.OrderedDict[str, Dict[str, Any]]" = collections.OrderedDict()
        self._cache: "collections.OrderedDict[str, Tuple[float, Dict[str, Any]]]" = collections.OrderedDict()
        self._rate_hits: Dict[str, collections.deque] = collections.defaultdict(collections.deque)

    # ── Controlled Backend Tools ──
    def search_places(self, query: str, limit: int = 6) -> Dict[str, Any]:
        q = str(query or "").strip()[:100]
        return self.places.geocode(q, limit=max(1, min(10, int(limit or 6))))

    def resolve_location(self, query: str) -> Optional[Dict[str, Any]]:
        res = self.search_places(query, limit=1)
        hits = res.get("results") or []
        return hits[0] if hits else None

    def find_nearby_stops(self, lat: float, lon: float, limit: int = 6) -> Dict[str, Any]:
        if not (18.0 <= float(lat) <= 19.0 and 73.3 <= float(lon) <= 74.6):
            return {"error": "Coordinates outside Pune/PCMC bounds"}
        return self.places.nearby_stops(float(lat), float(lon), limit=max(1, min(12, int(limit or 6))))

    def find_nearby_metro_stations(self, lat: float, lon: float) -> Dict[str, Any]:
        nb = self.find_nearby_stops(lat, lon, limit=4)
        return {"metro_stations": nb.get("metro_stations") or []}

    def plan_journey(self, **kwargs: Any) -> Dict[str, Any]:
        return self.places.plan_journey(
            orig_lat=float(kwargs["origin_lat"]),
            orig_lon=float(kwargs["origin_lon"]),
            dest_lat=float(kwargs["dest_lat"]),
            dest_lon=float(kwargs["dest_lon"]),
            departure_time=kwargs.get("departure_time"),
            arrive_by=bool(kwargs.get("arrive_by", False)),
            max_walk_distance=max(250, min(4000, int(kwargs.get("max_walk_distance", 1500)))),
            max_transfers=max(0, min(3, int(kwargs.get("max_transfers", 2)))),
            modes=kwargs.get("modes") or ["WALK", "BUS", "METRO"],
            sort_by=str(kwargs.get("sort_by") or "fastest"),
            passenger_category=str(kwargs.get("passenger_category") or "adult"),
        )

    def calculate_verified_fare(
        self,
        mode: str,
        distance_km: Optional[float] = None,
        from_station: Optional[str] = None,
        to_station: Optional[str] = None,
        passenger_category: str = "adult",
    ) -> Dict[str, Any]:
        m = str(mode or "").upper()
        if m == "METRO":
            res = dict(pune_metro_fares.calculate_metro_fare(from_station, to_station))
            if "fare" not in res:
                res["fare"] = res.get("fare_inr")
            return res
        if m == "BUS" and distance_km is not None:
            res = dict(pune_fares.calculate_segment_fare(float(distance_km), passenger_category=passenger_category))
            if "fare_inr" not in res:
                res["fare_inr"] = res.get("fare")
            return res
        return {"status": "UNVERIFIED", "fare": None, "note": "Provide distance_km for BUS or stations for METRO."}

    def get_live_vehicle_status(self) -> Dict[str, Any]:
        st = self.collector.last_status or {}
        return {
            "provider": st.get("provider"),
            "status": st.get("status", "offline"),
            "last_successful_fetch": st.get("last_successful_fetch"),
            "last_vehicle_timestamp": st.get("last_vehicle_timestamp"),
            "records_received": st.get("records_received", st.get("vehicles_received", 0)),
            "fresh_vehicles": st.get("fresh_vehicles", 0),
            "delayed_vehicles": st.get("delayed_vehicles", 0),
            "stale_vehicles": st.get("stale_vehicles", 0),
            "unknown_freshness_vehicles": st.get("unknown_freshness_vehicles", 0),
            "rendered_vehicles": st.get("rendered_vehicles", 0),
            "vehicles_received": st.get("vehicles_received", 0),
            "vehicles_valid": st.get("vehicles_valid", 0),
            "vehicles_matched": st.get("vehicles_matched", 0),
            "feed_age_seconds": st.get("feed_age_seconds"),
            "error": st.get("error"),
        }

    def get_service_alerts(self) -> Dict[str, Any]:
        alerts: List[Dict[str, Any]] = []
        inc_path = os.path.join(self.live_dir, "incidents.json")
        if os.path.exists(inc_path):
            try:
                with open(inc_path, encoding="utf-8") as fh:
                    gj = json.load(fh)
                for feat in (gj.get("features") or [])[:12]:
                    p = feat.get("properties") or {}
                    alerts.append({
                        "type": p.get("type") or "diversion",
                        "severity": p.get("severity"),
                        "description": p.get("description") or p.get("title") or p.get("road") or "Traffic diversion",
                    })
            except Exception:
                pass
        st = self.get_live_vehicle_status()
        if st.get("status") != "online":
            alerts.append({"type": "live_telemetry", "description": st.get("error") or f"Live status is {st.get('status')}"})
        return {"alerts_count": len(alerts), "alerts": alerts}

    def compare_journeys(self, journeys: List[Dict[str, Any]], preference: str = "fastest") -> Dict[str, Any]:
        ranked, highlights, warnings = rank_and_label_journeys(journeys, preference=preference, live_status=self.get_live_vehicle_status())
        return {"highlights": highlights, "warnings": warnings, "summary": [describe_journey_facts(j) for j in ranked[:4]]}

    def execute_tool(self, tool_name: str, args: Dict[str, Any], session_journeys: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Strictly validate and execute a whitelisted backend tool."""
        if tool_name not in self.ALLOWED_TOOLS:
            return {"error": f"Disallowed or unknown tool: {tool_name}"}
        try:
            if tool_name == "search_places":
                return self.search_places(args.get("query", ""), args.get("limit", 6))
            if tool_name == "resolve_location":
                return {"place": self.resolve_location(args.get("query", ""))}
            if tool_name == "find_nearby_stops":
                return self.find_nearby_stops(args["lat"], args["lon"], args.get("limit", 6))
            if tool_name == "find_nearby_metro_stations":
                return self.find_nearby_metro_stations(args["lat"], args["lon"])
            if tool_name == "plan_journey":
                return self.plan_journey(**args)
            if tool_name == "calculate_verified_fare":
                return self.calculate_verified_fare(
                    mode=args.get("mode", ""),
                    distance_km=args.get("distance_km"),
                    from_station=args.get("from_station"),
                    to_station=args.get("to_station"),
                    passenger_category=args.get("passenger_category", "adult"),
                )
            if tool_name == "get_live_vehicle_status":
                return self.get_live_vehicle_status()
            if tool_name == "get_service_alerts":
                return self.get_service_alerts()
            if tool_name == "compare_journeys":
                return self.compare_journeys(session_journeys or [], preference=args.get("preference", "fastest"))
        except Exception as exc:
            return {"error": f"Invalid tool parameters: {exc}"}
        return {"error": "Unhandled tool"}

    # ── Session, Rate Limiting & Chat Orchestration ──
    def _check_rate_limit(self, client_ip: str) -> None:
        now = time.time()
        with self._lock:
            if len(self._rate_hits) > 256:
                stale_ips = [ip_k for ip_k, dq in self._rate_hits.items() if not dq or now - dq[-1] > 60]
                for ip_k in stale_ips:
                    self._rate_hits.pop(ip_k, None)
            q = self._rate_hits[client_ip]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= 30:
                raise PermissionError("AI rate limit exceeded (max 30 requests/minute)")
            q.append(now)

    def _get_session(self, conv_id: Optional[str]) -> Tuple[str, Dict[str, Any]]:
        with self._lock:
            if conv_id and conv_id in self._sessions:
                self._sessions.move_to_end(conv_id)
                return conv_id, self._sessions[conv_id]
            cid = conv_id or f"pbai_{uuid.uuid4().hex[:12]}"
            sess = {"origin": None, "destination": None, "last_intent": None, "journeys": [], "history": []}
            self._sessions[cid] = sess
            if len(self._sessions) > 200:
                self._sessions.popitem(last=False)
            return cid, sess

    def handle_chat(
        self,
        query: str,
        conversation_id: Optional[str] = None,
        user_location: Optional[Dict[str, float]] = None,
        client_ip: str = "127.0.0.1",
    ) -> Dict[str, Any]:
        q = (query or "").strip()
        if len(q) < 2 or len(q) > 600:
            raise ValueError("Query must be between 2 and 600 characters.")
        self._check_rate_limit(client_ip)

        cid, sess = self._get_session(conversation_id)
        cache_key = f"{cid}:{q.lower()}:{bool(user_location)}"
        now = time.time()
        with self._lock:
            hit = self._cache.get(cache_key)
            if hit and now - hit[0] < 45.0:
                return {**hit[1], "cached": True}

        intent, parse_meta = parse_travel_intent(q, self.gemini, session_ctx=sess)
        live_st = self.get_live_vehicle_status()
        alerts_info = self.get_service_alerts()

        # Pure live telemetry question
        if intent.follow_up_action == "live_status" and not sess.get("journeys") and not intent.destination_text:
            st_u = str(live_st.get("status") or "offline").upper()
            if st_u in ("ONLINE", "PARTIAL", "DELAYED"):
                summary_detail = (
                    f"{live_st.get('fresh_vehicles', 0)} fresh, {live_st.get('delayed_vehicles', 0)} delayed, "
                    f"{live_st.get('vehicles_matched', 0)} matched via {live_st.get('provider')}"
                )
            else:
                summary_detail = live_st.get("error") or "no active feed"
            msg = f"Live PMPML telemetry is currently **{st_u}** ({summary_detail}). Multimodal planning uses GTFS bus & Metro schedules."
            return {
                "conversation_id": cid,
                "ai_status": "fallback_deterministic" if not parse_meta.get("ok") else "gemini",
                "model": parse_meta.get("model"),
                "parsed_intent": intent.model_dump(),
                "origin": None,
                "destination": None,
                "live_status": live_st,
                "journeys": [],
                "recommendation": {
                    "intent": {"origin": "Pune", "destination": "Live Fleet", "preference": "live_status"},
                    "recommended_journey_id": None,
                    "reason": msg,
                    "alternatives": [],
                    "warnings": [] if st_u in ("ONLINE", "PARTIAL") else [live_st.get("error") or "No live vehicles reporting."],
                },
            }

        # Honor explicit clarification or out-of-Pune region rejection before geocoding landmarks
        if intent.clarification_needed and (
            not intent.origin_text
            or not intent.destination_text
            or "outside" in intent.clarification_needed.lower()
            or "strictly within pune" in intent.clarification_needed.lower()
            or "different continents" in intent.clarification_needed.lower()
            or "not available" in intent.clarification_needed.lower()
        ):
            return {
                "conversation_id": cid,
                "ai_status": "gemini" if parse_meta.get("ok") else "fallback_deterministic",
                "model": parse_meta.get("model"),
                "clarification_needed": intent.clarification_needed,
                "parsed_intent": intent.model_dump(),
                "origin": None,
                "destination": None,
                "live_status": live_st,
                "journeys": [],
                "recommendation": None,
            }

        # Resolve Origin & Destination using controlled backend geocode
        orig_place = sess.get("origin") if intent.is_follow_up else None
        dest_place = sess.get("destination") if intent.is_follow_up else None

        orig_raw_l = (intent.origin_text or "").strip().lower()
        wants_gps_orig = orig_raw_l in ("my location", "my current location", "current location", "here", "near me")

        if wants_gps_orig or (not intent.origin_text and not orig_place):
            if user_location and user_location.get("lat") is not None and user_location.get("lon") is not None:
                u_lat = float(user_location["lat"])
                u_lon = float(user_location["lon"])
                if not (18.0 <= u_lat <= 19.0 and 73.3 <= u_lon <= 74.6):
                    return {
                        "conversation_id": cid,
                        "ai_status": "gemini" if parse_meta.get("ok") else "fallback_deterministic",
                        "model": parse_meta.get("model"),
                        "clarification_needed": "Your current GPS location is outside the Pune / PCMC service area. Please enter a Pune origin such as Swargate or Pune Railway Station.",
                        "parsed_intent": intent.model_dump(),
                        "origin": None,
                        "destination": None,
                        "live_status": live_st,
                        "journeys": [],
                        "recommendation": None,
                    }
                orig_place = {"name": "My Current Location", "lat": u_lat, "lon": u_lon, "kind": "GPS"}
            elif wants_gps_orig:
                return {
                    "conversation_id": cid,
                    "ai_status": "gemini" if parse_meta.get("ok") else "fallback_deterministic",
                    "model": parse_meta.get("model"),
                    "clarification_needed": "Location access is not available for your current position. Please allow GPS or enter a Pune origin such as Swargate or Pune Railway Station.",
                    "parsed_intent": intent.model_dump(),
                    "origin": None,
                    "destination": None,
                    "live_status": live_st,
                    "journeys": [],
                    "recommendation": None,
                }
        elif intent.origin_text:
            orig_place = self.resolve_location(intent.origin_text) or orig_place

        if intent.destination_text:
            dest_place = self.resolve_location(intent.destination_text) or dest_place

        if not orig_place or not dest_place:
            clarify = intent.clarification_needed or (
                f"Could not resolve both locations in Pune (origin={intent.origin_text!r}, destination={intent.destination_text!r}). "
                "Try landmarks like Pune Railway Station, Infosys Hinjawadi, Swargate, Civil Court, or tap My Location."
            )
            return {
                "conversation_id": cid,
                "ai_status": "gemini" if parse_meta.get("ok") else "fallback_deterministic",
                "model": parse_meta.get("model"),
                "clarification_needed": clarify,
                "parsed_intent": intent.model_dump(),
                "origin": orig_place,
                "destination": dest_place,
                "live_status": live_st,
                "journeys": [],
                "recommendation": None,
            }

        # Reuse cached session journeys for pure "explain" follow-ups unless constraints changed
        reuse_only = (
            intent.follow_up_action == "explain"
            and sess.get("journeys")
            and sess.get("origin") == orig_place
            and sess.get("destination") == dest_place
        )

        if reuse_only:
            raw_journeys = sess["journeys"]
            routing_engine = sess.get("routing_engine", "opentripplanner_2.11")
        else:
            # Map AI preference cleanly to router sort key
            otp_sort = {
                "cheapest": "cheapest",
                "least_walking": "least_walking",
                "fewest_transfers": "fewest_transfers",
                "min_bus_changes": "fewest_transfers",
            }.get(intent.preference, "fastest")

            plan_res = self.plan_journey(
                origin_lat=orig_place["lat"],
                origin_lon=orig_place["lon"],
                dest_lat=dest_place["lat"],
                dest_lon=dest_place["lon"],
                departure_time=intent.departure_time,
                arrive_by=intent.arrive_by,
                max_walk_distance=intent.max_walk_distance,
                max_transfers=intent.max_transfers,
                modes=intent.modes,
                sort_by=otp_sort,
                passenger_category=intent.passenger_category,
            )
            raw_journeys = plan_res.get("journeys") or []
            routing_engine = plan_res.get("routing_engine", "unknown")

        query_hour: Optional[int] = None
        if intent.departure_time and ":" in intent.departure_time:
            try:
                query_hour = int(intent.departure_time.split(":", 1)[0])
            except Exception:
                query_hour = None
        if query_hour is None:
            query_hour = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).hour

        ranked_journeys, highlights, backend_warnings = rank_and_label_journeys(
            raw_journeys,
            preference=intent.preference,
            ac_only=intent.ac_only,
            accessibility_needed=intent.accessibility_needed,
            live_status=live_st,
            max_fare_inr=intent.max_fare_inr,
            metro_requested=("METRO" in intent.modes or intent.preference == "max_metro"),
            query_hour=query_hour,
        )

        if not ranked_journeys:
            rec_obj = {
                "intent": {"origin": orig_place["name"], "destination": dest_place["name"], "preference": intent.preference},
                "recommended_journey_id": None,
                "reason": f"No scheduled PMPML/Metro journeys matched between {orig_place['name']} and {dest_place['name']} under those walk/transfer limits.",
                "alternatives": [],
                "warnings": backend_warnings,
            }
            ai_mode = "fallback_deterministic"
            ai_meta: Dict[str, Any] = {"ok": False}
        else:
            # Build compact verified payload for Gemini explanation
            compact_journeys = [
                {
                    "journey_id": j["journey_id"],
                    "type": j.get("type"),
                    "badges": j.get("badges"),
                    "total_minutes": j.get("total_minutes"),
                    "start_hhmm": j.get("start_hhmm"),
                    "end_hhmm": j.get("end_hhmm"),
                    "transfers": j.get("transfers"),
                    "walk_meters": j.get("walk_meters"),
                    "total_fare_inr": j.get("total_fare_inr"),
                    "total_bus_fare_inr": j.get("total_bus_fare_inr"),
                    "total_metro_fare_inr": j.get("total_metro_fare_inr"),
                    "fare_status": j.get("fare_status"),
                    "transfer_fare_policy": j.get("transfer_fare_policy"),
                    "summary": describe_journey_facts(j),
                }
                for j in ranked_journeys[:6]
            ]

            rec_prompt = (
                f"USER_QUERY: {q}\n"
                f"RESOLVED_ORIGIN: {orig_place['name']}\n"
                f"RESOLVED_DESTINATION: {dest_place['name']}\n"
                f"PREFERENCE: {intent.preference}\n"
                f"DETERMINISTIC_HIGHLIGHTS: {json.dumps(highlights)}\n"
                f"LIVE_STATUS: {json.dumps({k: live_st[k] for k in ('status', 'provider', 'last_vehicle_timestamp', 'error')})}\n"
                f"SERVICE_ALERTS: {json.dumps(alerts_info['alerts'][:5])}\n"
                f"VERIFIED_JOURNEYS: {json.dumps(compact_journeys, ensure_ascii=False)}\n"
                f"CONVERSATION_HISTORY_RECENT: {json.dumps(sess.get('history', [])[-4:], ensure_ascii=False)}\n"
                f"{RECOMMENDATION_PROMPT}"
            )
            g_rec, ai_meta = self.gemini.generate_structured(
                prompt=rec_prompt,
                system_instruction=SYSTEM_PROMPT,
                schema=GeminiRecommendationSchema,
                task_name="recommend_journeys",
                temperature=0.15,
            )
            if isinstance(g_rec, GeminiRecommendationSchema):
                rec_obj = validate_gemini_recommendation(
                    g_rec,
                    valid_journeys=ranked_journeys,
                    origin_name=orig_place["name"],
                    dest_name=dest_place["name"],
                    preference=intent.preference,
                    backend_warnings=backend_warnings,
                )
                ai_mode = "gemini"
            else:
                rec_obj = build_deterministic_recommendation(
                    orig_place["name"],
                    dest_place["name"],
                    intent.preference,
                    ranked_journeys,
                    backend_warnings,
                )
                ai_mode = "fallback_deterministic"

        # Update session state cleanly
        with self._lock:
            sess["origin"] = orig_place
            sess["destination"] = dest_place
            sess["last_intent"] = intent.model_dump()
            sess["journeys"] = ranked_journeys
            sess["routing_engine"] = routing_engine
            sess["history"].append({"q": q, "pref": intent.preference, "rec": rec_obj.get("recommended_journey_id")})
            sess["history"] = sess["history"][-10:]

        out = {
            "conversation_id": cid,
            "ai_status": ai_mode,
            "model": ai_meta.get("model") or parse_meta.get("model"),
            "fallback_used": bool(ai_meta.get("fallback_used") or parse_meta.get("fallback_used")),
            "routing_engine": routing_engine,
            "parsed_intent": intent.model_dump(),
            "origin": orig_place,
            "destination": dest_place,
            "highlights": highlights,
            "live_status": live_st,
            "alerts": alerts_info["alerts"][:5],
            "journeys": ranked_journeys,
            "recommendation": rec_obj,
        }
        with self._lock:
            self._cache[cache_key] = (now, out)
            if len(self._cache) > 120:
                self._cache.popitem(last=False)
        return out
