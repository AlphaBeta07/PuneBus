# PuneBus — Pre-Fix Codebase, Backend, Data & Security Audit Report

**Audit Date:** 2026-12-07 IST  
**Workspace:** `d:\PuneBus\pune-adaptation`  
**Status:** Baseline audited BEFORE applying remediation fixes.

---

## 1. Architecture & Component Inventory

### Active Production Runtime
- **Entry Point & FastAPI App:** `server/serve_pune.py`
  - Mounts `/`, `/web/` -> `web/` (SPA + static GTFS GeoJSON/JSON + PWA shell) and `/assets/` -> `assets/` (`BUSMAP` shared library).
  - Live telemetry collector: `server/pune_live_collector.py` using modular providers in `backend/app/providers/` (`ApliPMPMLProvider`, `ChartrProvider`, `ChartrLiveProvider`, `ReclaimProvider`, `FallbackProvider`) + `server/eta_stage/nowcast_pune.py` + `server/pune_live_speeds.py`.
  - Routing, geocoding & pedestrian subsystem: `server/pune_places_router.py`, `server/pune_gtfs_raptor.py`, `server/otp_client.py`.
  - Fares subsystem: `server/pune_fares.py`, `server/pune_metro_fares.py`, `web/data/pmpml_fares_official.json`.
  - AI Assistant: `backend/app/ai/gemini_client.py`, `journey_assistant.py`, `intent_parser.py`, `journey_recommender.py`, `response_validator.py`, `prompts.py`.
- **Frontend UI & Maps:** `web/index.html`, `web/punebus_ui.css`, `web/ui_components.js`, `web/app.js`, `web/live.js`, `web/buses.js`, `web/iso.js`, `web/traffic.js`, `web/pune_features.js`, `web/pune_ai.js`, `web/sw.js`, `web/manifest.webmanifest`, `assets/busmap/{busmap.js,busmap.css,cables.js,delta.js,selfx.js}`.
- **Datasets & Pipelines:** `data/bus.zip` (3.74 MB, 689 PMPML routes / 9,738 trips / 403,618 stop_times), `data/pune_metro_gtfs.zip` (56.2 KB, 28 stations, Purple + Aqua Lines), `data/pune_transit.db` (32.7 MB SQLite index rebuilt during Docker image build via `pipeline/adapt_pune_gtfs.py`), `web/data/*.geojson|json`.
- **Infra:** `Dockerfile`, `render.yaml`, `requirements.txt`, `.dockerignore`, `.gitignore`, `.env.example`, `routing/docker-compose.yml` (local OTP 2.11 + Valhalla sidecars).

---

## 2. Baseline Verification Snapshot (Pre-Fix)

- **Pytest baseline (`D:\PuneBus\.venv\Scripts\python.exe -m pytest -v tests/test_pune_adaptation.py tests/test_pune_ai.py`):** **30 passed, 0 failed** in **306.32s (5m 06s)**.
- **Live upstream feeds probed (2026-12-07 12:11 IST):**
  - `ChartrLiveProvider` (`chartr_live_web`): `HTTP 200`, `668.6 ms`, `1585` buses (`1290` fresh, `295` delayed, `0` stale).
  - `ReclaimProvider` (`reclaim_pmpml_live`): `HTTP 200`, `2874.0 ms`, `1336` buses (`1040` fresh, `296` delayed, `0` stale).
  - `ApliPMPMLProvider` & `ChartrProvider`: unconfigured (`requires_auth: true`).
- **All 8 multimodal corridors (`09:00 IST`, walk ≤ 1500 m, ≤ 2 transfers, `BUS+METRO+WALK`):** All 8 returned `8` verified itineraries with `VERIFIED` fares (`3.3s–5.6s` warm, `9.7s` cold).

---

## 3. Issues Identified (Prioritized by Severity)

### Critical / High (API Correctness, Reliability, Security)
1. **`500 Internal Server Error` on `NaN` / non-finite coordinates & missing coordinate bounds checks (`server/serve_pune.py`):**
   - `GET /api/places/nearby-stops?lat=nan&lon=73.86` -> **500 Internal Server Error**.
   - `GET /api/walk/route?from_lat=nan&from_lon=73.86&to_lat=18.5&to_lon=73.86` -> **500 Internal Server Error**.
   - `GET /api/places/nearby-stops?lat=999&lon=999` and `GET /api/walk/route?from_lat=99&from_lon=73.86&to_lat=18.5&to_lon=73.86` return HTTP `200` with meaningless `11,457 km` walk calculations or bogus `lat: 999.0`.
   - **`POST /api/tiles/traffic/{z}/{x}/{y}` vs `_traffic_summary()` mismatch:** `_traffic_summary()` sets `external_live_provider_configured = True` and exposes `/api/tiles/traffic/{z}/{x}/{y}` when `HERE_API_KEY` is configured, yet `proxy_traffic_tile()` omits `HERE_API_KEY` handling and returns `404`. Also `_proxy_tile()` only checks `x < 0 or y < 0`, not `x >= (1 << z)` / `y >= (1 << z)`.
2. **Silent background telemetry death if `rebuild_speeds()` raises (`server/serve_pune.py` L155-167):**
   - `bg_loop()` invokes `collector.poll_once()` and `pune_live_speeds.rebuild_speeds(...)` inside a daemon thread without `try/except`. Any transient exception terminates `bg_loop` permanently for the container's lifetime.
3. **Stale primary live provider clobbered by offline fallback (`backend/app/providers/chartr_live_provider.py`, `server/pune_live_collector.py`):**
   - `ChartrLiveProvider.get_vehicle_positions()` sets `self.active = len(observations) > 0` even when 100% of records are `STALE`.
   - `PuneLiveCollector.poll_once()` tries subsequent providers when provider #1 is `stale`; if subsequent providers return `None`, it overwrites `self.last_status` with `"offline"` instead of preserving the honest `"stale"` upstream classification.
4. **Public exposure of legacy Chennai `"MTC, measured"` page at `/db/` (`web/db/index.html`):**
   - Because `serve_pune.py` mounts `WEB_DIR` at `/`, `GET /db/` returns `HTTP 200` serving an 85 KB legacy Chennai MTC dashboard (`mtc.reclaimchennai.city/db/`).
5. **Docker build context exposes `.env` & transfers >320 MB of unused datasets (`.dockerignore`):**
   - `.env`, `.git/`, `routing/` (`osm/`, `otp/graph.obj`, `valhalla/valhalla_tiles.tar`), `docs/`, `pipeline/*.py` intermediates, and legacy Chennai `server/` scripts are missing from `.dockerignore`. While `Dockerfile` uses explicit `COPY`, sending `.env` and `routing/` in every build context risks accidental inclusion and bloats Docker builds.
6. **DOM HTML injection hazard in `web/app.js`:**
   - Route names, stop names, and working terminals (`e.source`, `e.dest`, `f.properties['Stop Name']`, `t.label`) are interpolated unescaped into `innerHTML` across `selectRoute`, `renderWorkings`, `openStop`, `openTerminus`, `openMetroStation`, and `results`.
7. **Native blocking `alert()` calls on geolocation errors (`assets/busmap/busmap.js` L240/247):**
   - Clicking `#loc-btn` when geolocation fails or is denied calls synchronous browser `alert()`, blocking UI interaction cleanly replaceable with toast feedback (`#lv-toast`).

### Medium (Performance, Memory Leaks, PWA, UX)
8. **Slow cold-start & linear trip scans in `PuneGtfsRaptor` (`server/pune_gtfs_raptor.py`):**
   - Every `PunePlacesRouter` / `create_app()` rebuilds the 403,618-row stop_times & spatial-transfer index (~6–10s per instance, pushing pytest runtime over 5 minutes).
   - `_earliest_trip_at()` linearly scans `pat['trips']` instead of binary-searching pre-indexed departure arrays via `bisect_left`, causing ~3.3–5.6s per multimodal plan query instead of sub-second latency.
9. **Double `create_app()` instantiation at import + `--offline` startup (`server/serve_pune.py` L616-628):**
   - Importing `serve_pune` unconditionally executes `create_app()` before `--offline` CLI flags are parsed, constructing all collector/router/assistant objects twice on `--offline` runs.
10. **Gemini `503 UNAVAILABLE` failover latency (`backend/app/ai/gemini_client.py`):**
    - `_record_model_failure()` cools down `404` (3600s) and `429` (180s), but sets `ttl = 0.0` on `503 UNAVAILABLE`, causing every consecutive request to repeatedly wait ~3–5s on an overloaded primary model before falling back (evidenced in `data/reports/ai-usage-2026-12-03.jsonl`).
11. **Duplicate 1.5 MB `route_stops.json` download (`web/pune_features.js` L1419 vs `web/app.js`):**
    - Route fare stop calculator fetches `route_stops.json?v=20261130` separately instead of reusing `window.ROUTE_STOPS` / `DATA_V`.
12. **Unclosed `open(...)` handles & unbounded memory maps:**
    - Bare `json.load(open(...))` in `serve_pune.py` (L342, L510), `pune_live_collector.py` (L91, L102, L444), `pune_live_speeds.py` (L45), `nowcast_pune.py` (L51, L65, L79), `pune_places_router.py` (L135, L164, L221), `journey_assistant.py` (L230), and `pipeline/adapt_pune_gtfs.py` (L518).
    - Unbounded dicts/caches: `rate_hits` (`serve_pune.py`), `_rate_hits` (`journey_assistant.py`), `_geo_cache`/`_walk_cache` (`pune_places_router.py`), `self.last_obs` (`pune_live_collector.py`), plus uncleaned `setInterval` timers in `web/live.js` on `pagehide`.
13. **Rate-limit gaps & unencoded redirect paths (`server/serve_pune.py`):**
    - `POST /api/live/refresh` has no per-client throttling guard beyond global 15s poll cooldown; `/r/{sn}`, `/s/{coord}`, `/b/{reg}`, `/pune-bus/{reg}` build `RedirectResponse` strings without `urllib.parse.quote(...)`.
14. **Duplicate / Legacy Chennai code & stale references:**
    - `web/delta.js` duplicates `assets/busmap/delta.js`.
    - `web/db/index.html` is a legacy Chennai dashboard (`mtc.reclaimchennai.city`).
    - Legacy Chennai Python/systemd/shell files in `server/` (`api.py`, `mtcits_collector.py`, `mtcits_depots.py`, `live_collector.py`, `chalo_collector.py`, `chalo_poller.py`, `chalo_routes.json`, `backtest.py`, `bus_build.py`, `bus_types.py`, `daily_harvest.py`, `db_build.py`, `fare_harvest.py`, `harvest_fast.py`, `live_speeds.py`, `live_sweep.py`, `report_api.py`, `share_api.py`, `travel_model.py`, `nowcast.py`, `share.Dockerfile`, `systemd/mtc-*`, `mtc-reports.sh`, `mtc-share.sh`) are unreferenced by `serve_pune.py`.
15. **Render / `.env.example` / `sw.js` housekeeping:**
    - `.env.example` omits optional runtime variables (`PUNEBUS_OFFLINE`, `PUNEBUS_OTP_URL`, `PUNEBUS_VALHALLA_URL`, `PUNEBUS_DISABLE_OTP`, `PUNEBUS_DISABLE_VALHALLA`, `PUNEBUS_ALLOWED_ORIGINS`).
    - `sw.js` (`SHELL`) precaches unversioned scripts while `index.html` requests `?v=...`, storing duplicate copies in CacheStorage (though offline fallback catches it).

---

## 4. Planned Fix & Verification Sequence
1. Run baseline Playwright audit across desktop, tablet, and 5 mobile viewports (`360x800`, `375x812`, `390x844`, `412x915`, `430x932`), map layers/styles/animation, Explore/Live/Saved/AI tabs, and PWA checks.
2. Implement targeted fixes for all Critical/High/Medium items above while strictly preserving architecture, design, datasets, and test contracts.
3. Build Docker image (`docker build`) and verify fresh container startup, `/health`, logs, and API contracts.
4. Execute full regression tests, live/stale/offline telemetry tests, multimodal corridor & sort tests, Playwright checks, and deliver `PRODUCTION_READINESS_REPORT.md`.
