"""Automated test suite for PuneBus AI (Gemini + controlled backend tools + validator + fallback)."""

from __future__ import annotations

import os
import sys

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "server"))
sys.path.insert(0, os.path.join(ROOT, "server", "eta_stage"))

import serve_pune  # noqa: E402
from backend.app.ai.intent_parser import fallback_parse_intent  # noqa: E402
from backend.app.ai.journey_assistant import PuneJourneyAssistant  # noqa: E402
from backend.app.ai.journey_recommender import rank_and_label_journeys  # noqa: E402
from backend.app.ai.response_validator import (  # noqa: E402
    GeminiRecommendationSchema,
    RecommendationAlternative,
    ValidatedIntentSummary,
    validate_gemini_recommendation,
)


@pytest.fixture()
def offline_env(monkeypatch):
    """Force deterministic NLP + recommendation path without calling external Gemini API."""
    monkeypatch.setenv("PUNEBUS_DISABLE_GEMINI", "1")
    yield


def test_ai_health_and_tools_no_secret_exposure():
    client = TestClient(serve_pune.app)
    r_health = client.get("/api/ai/health")
    assert r_health.status_code == 200
    h = r_health.json()
    assert h["ok"] is True
    assert set(h["tools_registered"]) == set(PuneJourneyAssistant.ALLOWED_TOOLS)
    assert len(h["tools_registered"]) == 9

    # Never expose actual API key string in HTTP response or web JS
    secret = os.environ.get("GEMINI_API_KEY", "").strip()
    if secret:
        assert secret not in r_health.text
        for rel in ("web/pune_ai.js", "web/pune_features.js", "web/index.html", "web/live.js"):
            txt = open(os.path.join(ROOT, rel), encoding="utf-8").read()
            assert secret not in txt

    r_tools = client.get("/api/ai/tools")
    assert r_tools.status_code == 200
    tool_names = r_tools.json()["tools"]
    assert set(tool_names) == set(PuneJourneyAssistant.ALLOWED_TOOLS)


def test_controlled_tools_whitelist_and_pune_bounds():
    asst = serve_pune.app.state.ai_assistant
    # Disallowed arbitrary tool must fail safely
    bad = asst.execute_tool("delete_database", {"confirm": True})
    assert "error" in bad and "Disallowed" in bad["error"]

    # Out-of-bounds Chennai coordinates rejected cleanly
    oob = asst.execute_tool("find_nearby_stops", {"lat": 13.0827, "lon": 80.2707})
    assert "error" in oob and "Pune" in oob["error"]

    # Valid Pune Station lookup & Metro station proximity
    loc = asst.execute_tool("resolve_location", {"query": "Pune Station"})
    assert loc.get("place") and 18.4 < loc["place"]["lat"] < 18.7

    nb_metro = asst.execute_tool("find_nearby_metro_stations", {"lat": 18.5289, "lon": 73.8744})
    assert nb_metro.get("metro_stations")

    bus_fare = asst.execute_tool("calculate_verified_fare", {"mode": "BUS", "distance_km": 8.4})
    assert bus_fare["status"] == "VERIFIED" and bus_fare["fare"] == 20

    metro_fare = asst.execute_tool(
        "calculate_verified_fare",
        {"mode": "METRO", "from_station": "Vanaz", "to_station": "Swargate"},
    )
    assert metro_fare["status"] == "VERIFIED" and metro_fare["fare"] >= 10

    live_st = asst.execute_tool("get_live_vehicle_status", {})
    assert live_st["status"] in ("online", "partial", "delayed", "offline")

    alerts = asst.execute_tool("get_service_alerts", {})
    assert "alerts_count" in alerts and isinstance(alerts["alerts"], list)


def test_deterministic_nlp_intent_extraction_examples():
    i1 = fallback_parse_intent("Find the cheapest way to reach Infosys Hinjawadi from Pune Station.")
    assert i1.origin_text and "pune station" in i1.origin_text.lower()
    assert i1.destination_text and "infosys" in i1.destination_text.lower()
    assert i1.preference == "cheapest"

    i2 = fallback_parse_intent("I want to travel using metro wherever possible from Vanaz to Swargate.")
    assert i2.preference == "max_metro"
    assert "METRO" in i2.modes

    i3 = fallback_parse_intent("Find a route with minimum walking from Kothrud to Pune Station.")
    assert i3.preference == "least_walking"
    assert i3.max_walk_distance <= 800

    i4 = fallback_parse_intent("I don't want more than one transfer from Shivajinagar to Katraj.")
    assert i4.max_transfers == 1
    assert i4.preference == "fewest_transfers"

    i5 = fallback_parse_intent("Show only AC buses from Shivajinagar to Hadapsar.")
    assert i5.ac_only is True

    i6 = fallback_parse_intent("I want to avoid long waiting times from Swargate to Pune Station.")
    assert i6.preference == "avoid_long_wait"

    i7 = fallback_parse_intent("Find the fastest route to Swargate.")
    assert i7.destination_text and "swargate" in i7.destination_text.lower()
    assert i7.origin_text is None
    assert i7.clarification_needed


def test_ranking_preferences_and_honesty_warnings():
    sample = [
        {
            "type": "BUS_ONLY",
            "total_minutes": 42,
            "transfers": 0,
            "walk_meters": 600,
            "fare_status": "VERIFIED",
            "total_fare_inr": 25,
            "legs": [{"mode": "BUS", "short_name": "100", "from_name": "A", "to_name": "B", "dep_hhmm": "09:00", "arr_hhmm": "09:42", "stops_count": 12, "fare": {"status": "VERIFIED", "fare": 25}}],
        },
        {
            "type": "METRO_BUS_MULTIMODAL",
            "total_minutes": 28,
            "transfers": 1,
            "walk_meters": 320,
            "fare_status": "VERIFIED",
            "total_fare_inr": 35,
            "legs": [
                {"mode": "METRO", "short_name": "Aqua Line", "from_name": "Vanaz", "to_name": "Civil Court", "dep_hhmm": "09:05", "arr_hhmm": "09:20", "distance_km": 7.5, "stops_count": 7, "fare": {"status": "VERIFIED", "fare": 25}},
                {"mode": "BUS", "short_name": "2", "from_name": "Civil Court", "to_name": "Swargate", "dep_hhmm": "09:24", "arr_hhmm": "09:33", "distance_km": 3.0, "stops_count": 4, "fare": {"status": "VERIFIED", "fare": 10}},
            ],
        },
    ]

    ranked_fast, hl_fast, warn = rank_and_label_journeys(
        sample, preference="fastest", ac_only=True, accessibility_needed=True, live_status={"status": "offline", "error": "feed offline"}
    )
    assert ranked_fast[0]["journey_id"] == "itin_01"
    assert ranked_fast[0]["type"] == "METRO_BUS_MULTIMODAL"
    assert hl_fast["cheapest_id"] == "itin_02"
    assert any("OFFLINE" in w for w in warn)
    assert any("AC-only" in w for w in warn)
    assert any("wheelchair" in w.lower() or "step-free" in w.lower() for w in warn)

    ranked_cheap, _, _ = rank_and_label_journeys(sample, preference="cheapest")
    assert ranked_cheap[0]["total_fare_inr"] == 25
    assert ranked_cheap[0]["type"] == "BUS_ONLY"


def test_response_validator_rejects_hallucinated_journey_and_unverified_fare():
    journeys = [
        {"journey_id": "itin_01", "total_fare_inr": 25, "total_bus_fare_inr": 25, "total_metro_fare_inr": 0, "legs": []},
        {"journey_id": "itin_02", "total_fare_inr": 35, "total_bus_fare_inr": 10, "total_metro_fare_inr": 25, "legs": []},
    ]
    hallucinated = GeminiRecommendationSchema(
        intent=ValidatedIntentSummary(origin="Pune Station", destination="Swargate", preference="cheapest"),
        recommended_journey_id="itin_999",
        reason="Take itin_999 for ₹999.",
        alternatives=[
            RecommendationAlternative(journey_id="itin_888", reason="Fake alt"),
            RecommendationAlternative(journey_id="itin_02", reason="Valid alt ₹35"),
        ],
        warnings=[],
    )
    validated = validate_gemini_recommendation(hallucinated, journeys, "Pune Station", "Swargate", "cheapest", [])
    assert validated["recommended_journey_id"] == "itin_01"
    assert [a["journey_id"] for a in validated["alternatives"]] == ["itin_02"]
    assert any("unverified AI journey reference" in w for w in validated["warnings"])
    assert any("Verify shown card fares" in w for w in validated["warnings"])


def test_multiturn_chat_api_and_clarification_fallback(offline_env):
    client = TestClient(serve_pune.app)

    # Missing origin triggers honest clarification instead of guessing
    r_clar = client.post("/api/ai/chat", json={"query": "Find the fastest route to Swargate."})
    assert r_clar.status_code == 200
    d_clar = r_clar.json()
    assert d_clar["clarification_needed"]
    assert d_clar["journeys"] == []

    # Full multimodal query
    r1 = client.post(
        "/api/ai/chat",
        json={"query": "Find a route from Pune Station to Swargate."},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    cid = d1["conversation_id"]
    assert d1["origin"] and d1["destination"]
    assert len(d1["journeys"]) >= 1
    valid_ids = {j["journey_id"] for j in d1["journeys"]}
    assert d1["recommendation"]["recommended_journey_id"] in valid_ids

    # Follow-up: "cheaper"
    r2 = client.post("/api/ai/chat", json={"query": "cheaper", "conversation_id": cid})
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["parsed_intent"]["preference"] == "cheapest"
    assert d2["recommendation"]["recommended_journey_id"] in {j["journey_id"] for j in d2["journeys"]}

    # Follow-up: "I don't want to walk much"
    r3 = client.post("/api/ai/chat", json={"query": "I don't want to walk much", "conversation_id": cid})
    assert r3.status_code == 200
    assert r3.json()["parsed_intent"]["preference"] == "least_walking"

    # Follow-up: explain why
    r4 = client.post("/api/ai/chat", json={"query": "why did you recommend this one?", "conversation_id": cid})
    assert r4.status_code == 200
    assert r4.json()["parsed_intent"]["follow_up_action"] == "explain"


def test_rate_limiting_enforced_per_client():
    asst = PuneJourneyAssistant(
        places_router=serve_pune.app.state.places,
        collector=serve_pune.app.state.collector,
        live_dir=serve_pune.LIVE_DIR,
    )
    for _ in range(30):
        asst._check_rate_limit("10.10.10.99")
    with pytest.raises(PermissionError):
        asst._check_rate_limit("10.10.10.99")


def test_live_gemini_or_graceful_failover_real_endpoint():
    """Exercise /api/ai/chat with configured environment model + fallback chain."""
    client = TestClient(serve_pune.app)
    r = client.post(
        "/api/ai/chat",
        json={"query": "Find the cheapest way to reach Infosys Hinjawadi from Pune Station at 9 am."},
    )
    assert r.status_code == 200
    d = r.json()
    assert d["ai_status"] in ("gemini", "fallback_deterministic")
    assert d["origin"] and d["destination"]
    assert len(d["journeys"]) >= 1
    valid_ids = {j["journey_id"] for j in d["journeys"]}
    assert d["recommendation"]["recommended_journey_id"] in valid_ids
    secret = os.environ.get("GEMINI_API_KEY", "").strip()
    if secret:
        assert secret not in r.text


def test_audit_ai_fixes_external_rejection_budget_and_metro_hours(offline_env):
    """Verify out-of-Pune rejection ('London'), budget cap extraction ('below Rs 50'), and Metro hours warning."""
    client = TestClient(serve_pune.app)

    # 1. Out-of-region destination rejected cleanly (never routed to 'The London Bridge')
    r_london = client.post("/api/ai/chat", json={"query": "How do I take a bus from Pune to London?"})
    assert r_london.status_code == 200
    d_lon = r_london.json()
    assert d_lon["clarification_needed"]
    assert d_lon["journeys"] == []

    # 2. Budget extraction 'below Rs 50'
    i_budget = fallback_parse_intent("From Pune Station to Infosys Hinjawadi, keep my fare below Rs 50.")
    assert i_budget.max_fare_inr == 50
    assert i_budget.preference == "cheapest"

    # 3. Late-night Metro preference emits clear 06:00-23:00 operating hours warning instead of claiming no line exists
    _, _, w_late = rank_and_label_journeys(
        [{"journey_id": "itin_01", "type": "BUS_DIRECT", "total_minutes": 40, "transfers": 0, "walk_meters": 400, "fare_status": "VERIFIED", "total_fare_inr": 20, "legs": [{"mode": "BUS"}]}],
        preference="max_metro",
        metro_requested=True,
        query_hour=0,
    )
    assert any("06:00" in w and "23:00" in w for w in w_late)


def test_gemini_function_calling_smoke():
    """Verify live Gemini function calling path (`generate_with_tools`) with strict tool whitelist."""
    from backend.app.ai.journey_assistant import build_tool_declarations

    asst = serve_pune.app.state.ai_assistant
    if not asst.gemini.is_enabled():
        pytest.skip("Gemini disabled")
    decls = build_tool_declarations()
    txt, trace, meta = asst.gemini.generate_with_tools(
        prompt="What is the verified Pune Metro token fare from Vanaz (VNZ) to Ramwadi (RAW)? Call calculate_verified_fare tool first.",
        system_instruction="Use the provided tools and reply concisely with the INR fare only.",
        declarations=decls,
        tool_executor=lambda n, a: asst.execute_tool(n, a),
        max_rounds=3,
    )
    if meta.get("ok"):
        assert any(t["tool"] == "calculate_verified_fare" and t["ok"] for t in trace)
        assert "30" in (txt or "")


def test_audit_gemini_503_cooldown_and_out_of_pune_gps(offline_env):
    """Verify GeminiClient places 503/timeout models in cooldown and out-of-Pune GPS returns clarification."""
    from backend.app.ai.gemini_client import GeminiClient

    cli = GeminiClient(
        api_key="dummy-key-for-unit-test",
        model="gemini-3.8-flash",
        fallback_models=["gemini-3.7-flash", "gemini-3.5-flash-lite"],
        timeout_ms=8000,
    )
    assert cli.timeout_ms == 8000
    cli._record_model_failure("gemini-3.8-flash", RuntimeError("503 UNAVAILABLE"))
    assert cli._model_candidates() == ["gemini-3.7-flash", "gemini-3.5-flash-lite"]
    cli._record_model_failure("gemini-3.7-flash", TimeoutError("Request timed out"))
    assert cli._model_candidates() == ["gemini-3.5-flash-lite"]

    client = TestClient(serve_pune.app)
    r_oop = client.post(
        "/api/ai/chat",
        json={
            "query": "How do I go from my location to Swargate?",
            "user_location": {"lat": 51.5074, "lon": -0.1278},
        },
    )
    assert r_oop.status_code == 200
    d_oop = r_oop.json()
    assert d_oop.get("clarification_needed")
    assert "outside" in d_oop["clarification_needed"].lower()
    assert d_oop["journeys"] == []

