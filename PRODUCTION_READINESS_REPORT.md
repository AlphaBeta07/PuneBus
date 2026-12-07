# PuneBus — Production Readiness & End-to-End Audit Report

**Audit & Remediation Date:** 2026-12-07 IST  
**Workspace Audited:** `d:\PuneBus\pune-adaptation`  
**Overall Readiness Verdict:** **READY FOR PRODUCTION** *(pending explicit user sign-off to commit/push and trigger Render deploy)*  

---

## 1. Executive Summary

PuneBus (`PuneBus — Intelligent Multimodal Public Transportation Journey Planner`) underwent a 12-phase end-to-end engineering audit, live telemetry probe, targeted remediation, Docker container build/smoke verification, and full automated + Chromium Playwright regression suite.

All **7 Critical/High** and **8 Medium** findings identified in the pre-fix [AUDIT_REPORT.md](file:///d:/PuneBus/pune-adaptation/AUDIT_REPORT.md) were resolved without breaking existing architecture, UI design, datasets, or API contracts. Post-fix verification shows:
- **34/34 `pytest` integration and unit tests passing** in `165.03s` (down from `306.32s` baseline for `30` tests after `PuneGtfsRaptor` caching & `bisect_left` optimization).
- **Zero console errors, zero uncaught page errors, zero failed local requests** across desktop (`1440x900`), tablet (`768x1024`), and 5 mobile viewports (`360x800`, `375x812`, `390x844`, `412x915`, `430x932`) in Chromium Playwright verification.
- **Live upstream PMPML GPS feeds active:** `chartr_live_web` (`1,564` normalized buses; `1,354` fresh, `210` delayed) and `reclaim_pmpml_live` (`1,308` normalized buses; `1,115` fresh, `193` delayed).
- **Docker production image built & verified (`punebus:audit`, `406 MB`)** running as non-root `appuser` with built-in `/health` `HEALTHCHECK`.

---

## 2. Architecture & Active Component Inventory

- **Backend Entry Point & HTTP API:** [serve_pune.py](file:///d:/PuneBus/pune-adaptation/server/serve_pune.py) (FastAPI + single-worker Uvicorn, lightweight `/health`, `/ping`, `/api/health`, CORS + security headers, tile proxies, deep links, static SPA mounts).
- **Live Telemetry & ETA Pipeline:** [pune_live_collector.py](file:///d:/PuneBus/pune-adaptation/server/pune_live_collector.py), [pune_live_speeds.py](file:///d:/PuneBus/pune-adaptation/server/pune_live_speeds.py), [nowcast_pune.py](file:///d:/PuneBus/pune-adaptation/server/eta_stage/nowcast_pune.py), and modular providers in `backend/app/providers/` ([chartr_live_provider.py](file:///d:/PuneBus/pune-adaptation/backend/app/providers/chartr_live_provider.py), [reclaim_provider.py](file:///d:/PuneBus/pune-adaptation/backend/app/providers/reclaim_provider.py), [aplipmpml_provider.py](file:///d:/PuneBus/pune-adaptation/backend/app/providers/aplipmpml_provider.py), [chartr_provider.py](file:///d:/PuneBus/pune-adaptation/backend/app/providers/chartr_provider.py), [fallback_provider.py](file:///d:/PuneBus/pune-adaptation/backend/app/providers/fallback_provider.py)).
- **Multimodal Routing & Geocoding:** [pune_places_router.py](file:///d:/PuneBus/pune-adaptation/server/pune_places_router.py), [pune_gtfs_raptor.py](file:///d:/PuneBus/pune-adaptation/server/pune_gtfs_raptor.py), [otp_client.py](file:///d:/PuneBus/pune-adaptation/server/otp_client.py).
- **Official Fares Engine:** [pune_fares.py](file:///d:/PuneBus/pune-adaptation/server/pune_fares.py) (PMPML 2025 stage fares + Nov 2026 senior rule) & [pune_metro_fares.py](file:///d:/PuneBus/pune-adaptation/server/pune_metro_fares.py) (Maha Metro Purple & Aqua).
- **Grounded AI Assistant:** [gemini_client.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/gemini_client.py), [journey_assistant.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/journey_assistant.py), [intent_parser.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/intent_parser.py), [journey_recommender.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/journey_recommender.py), [response_validator.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/response_validator.py).
- **Frontend SPA, WebGL2 & PWA:** [index.html](file:///d:/PuneBus/pune-adaptation/web/index.html), [app.js](file:///d:/PuneBus/pune-adaptation/web/app.js), [live.js](file:///d:/PuneBus/pune-adaptation/web/live.js), [pune_features.js](file:///d:/PuneBus/pune-adaptation/web/pune_features.js), [pune_ai.js](file:///d:/PuneBus/pune-adaptation/web/pune_ai.js), [ui_components.js](file:///d:/PuneBus/pune-adaptation/web/ui_components.js), [busmap.js](file:///d:/PuneBus/pune-adaptation/assets/busmap/busmap.js), [sw.js](file:///d:/PuneBus/pune-adaptation/web/sw.js), [manifest.webmanifest](file:///d:/PuneBus/pune-adaptation/web/manifest.webmanifest).
- **Deployment & Build Config:** [Dockerfile](file:///d:/PuneBus/pune-adaptation/Dockerfile), [.dockerignore](file:///d:/PuneBus/pune-adaptation/.dockerignore), [render.yaml](file:///d:/PuneBus/pune-adaptation/render.yaml), [.env.example](file:///d:/PuneBus/pune-adaptation/.env.example).

---

## 3. Issues Fixed During Audit Remediation

### Critical / High Fixes
1. **Input Validation (`500` -> `400` Bad Request) & Tile Bounds ([serve_pune.py](file:///d:/PuneBus/pune-adaptation/server/serve_pune.py)):**
   - Added `_validate_coord()` checking `math.isfinite()` and WGS-84 range `[-90, 90] / [-180, 180]` across `/api/places/nearby-stops`, `/api/walk/route`, `/api/journey/plan`, and `/api/ai/chat`.
   - Fixed `/api/tiles/*` via `_validate_tile_xyz()` enforcing `0 <= x, y < (1 << z)`, and wired `HERE_API_KEY` into `proxy_traffic_tile()` to match `_traffic_summary()`.
2. **Background Poller Fault Tolerance ([serve_pune.py](file:///d:/PuneBus/pune-adaptation/server/serve_pune.py)):**
   - Wrapped initial `collector.poll_once()`, loop iterations, and `pune_live_speeds.rebuild_speeds()` inside `try/except` blocks so transient network/disk errors log warnings without killing the background collector thread.
3. **Honest Stale-Feed Preservation ([chartr_live_provider.py](file:///d:/PuneBus/pune-adaptation/backend/app/providers/chartr_live_provider.py), [pune_live_collector.py](file:///d:/PuneBus/pune-adaptation/server/pune_live_collector.py)):**
   - `ChartrLiveProvider.get_vehicle_positions()` now requires `(now - max_fix_ts) <= FRESH_FEED_S` for `self.active = True`.
   - `PuneLiveCollector.poll_once()` preserves a valid `'stale'` primary provider snapshot if secondary configured providers fail instead of overwriting `status` with `'offline'`.
4. **Legacy Chennai Dashboard Removal ([serve_pune.py](file:///d:/PuneBus/pune-adaptation/server/serve_pune.py)):**
   - Deleted legacy `web/db/index.html` (`"MTC, measured"`) and duplicate `web/delta.js` (retained shared `assets/busmap/delta.js`). Added explicit `GET /db` and `GET /db/` `307` redirects to `/#live`.
5. **Docker Secret Isolation & Non-Root Container ([.dockerignore](file:///d:/PuneBus/pune-adaptation/.dockerignore), [Dockerfile](file:///d:/PuneBus/pune-adaptation/Dockerfile)):**
   - Added `.env`, `.env.*` (`!.env.example`), `.git/`, `.venv/`, `routing/`, `docs/`, `AUDIT_REPORT.md`, `PRODUCTION_READINESS_REPORT.md` to `.dockerignore` (trimming context to ~`16.4 MB` fresh / `<0.5 MB` incremental).
   - Added non-root `appuser` and container `HEALTHCHECK` polling `GET /health`.
6. **DOM XSS Escaping & Geolocation UX ([app.js](file:///d:/PuneBus/pune-adaptation/web/app.js), [busmap.js](file:///d:/PuneBus/pune-adaptation/assets/busmap/busmap.js)):**
   - Added shared `esc()` HTML escaping across route cards, working lists, stop cards, Metro cards, and search results in `web/app.js`.
   - Replaced blocking browser `alert()` geolocation errors in `assets/busmap/busmap.js` with non-blocking `#lv-toast` notifications.

### Medium / Performance / Resource Fixes
7. **RAPTOR Index Caching & Binary-Search Lookup ([pune_gtfs_raptor.py](file:///d:/PuneBus/pune-adaptation/server/pune_gtfs_raptor.py)):**
   - Added thread-safe `_RAPTOR_GRAPH_CACHE` keyed by `(root_dir, db_path, file signatures)` and precomputed per-stop sorted `dep_cols` arrays for $O(\log T)$ `bisect_left` in `_earliest_trip_at()`.
8. **Gemini Failover Cooldown & Out-of-Pune GPS Guard ([gemini_client.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/gemini_client.py), [journey_assistant.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/journey_assistant.py)):**
   - Added `120s` model cooldown for `503`/`502`/`504`/`500`/`UNAVAILABLE`/timeout failures and reduced default attempt timeout from `12s` to `8s` (observed browser E2E AI latency dropped from `51.5s` to `16.3s`).
   - Handled `"my location"` / `"here"` intents explicitly against `user_location` and returned clear out-of-Pune clarification when coordinates lie outside `18.0–19.0, 73.3–74.6`.
9. **WebGL2 Layer Readiness & Timer Lifecycle ([live.js](file:///d:/PuneBus/pune-adaptation/web/live.js), [pune_features.js](file:///d:/PuneBus/pune-adaptation/web/pune_features.js), [index.html](file:///d:/PuneBus/pune-adaptation/web/index.html)):**
   - Fixed `addLayers()` readiness guard (`!map.getStyle() && !map.getSource('routes')` + `try/catch` + `styledata` retry) so `live-gl` attaches immediately without throwing `"Style is not done loading."` even while vector tiles stream.
   - Tracked `pillT`/`railT` interval IDs for `pagehide` cleanup; deduplicated `route_stops.json` fetches via `window.__loadRouteStops()`.
10. **Bounded Caches, File Handle Cleanup & PWA Housekeeping:**
    - Closed all bare `json.load(open(...))` calls with `with open(...)` in `serve_pune.py`, `pune_live_collector.py`, `pune_live_speeds.py`, `fallback_provider.py`, `nowcast_pune.py`, `journey_assistant.py`, `pune_places_router.py`, and `pune_gtfs_raptor.py`.
    - Added pruning on `rate_hits` (`serve_pune.py`), `_rate_hits` (`journey_assistant.py`), `self.last_obs` + 14-day archive retention (`pune_live_collector.py`), and 1024-entry LRU-style eviction on `_geo_cache`/`_walk_cache` (`pune_places_router.py`).
    - Unified `manifest.webmanifest` `#E91E4D`, bumped `sw.js` to `pmpml-v15`, documented exact env vars (`PUNEBUS_*`, `GEMINI_*`, `TOMTOM_*`/`HERE_*`, `MAPTILER_*`, `PUNEBUS_ALLOWED_ORIGINS`) in `.env.example`, and added `GEMINI_API_KEY` (`sync: false`) in `render.yaml`.

---

## 4. Verification Matrix & Observed Test Results

| Area / Check | Command / Script | Result & Key Observed Metrics | Verdict |
| :--- | :--- | :--- | :---: |
| **Full Backend + AI Test Suite** | `D:\PuneBus\.venv\Scripts\python.exe -m pytest -v d:\PuneBus\pune-adaptation\tests\test_pune_adaptation.py d:\PuneBus\pune-adaptation\tests\test_pune_ai.py` | **34 passed, 0 failed in 165.03s** *(down from 306.32s baseline; includes 4 new regression tests)* | **PASS** |
| **New Audit Regression Unit Checks** | `pytest -v tests/test_pune_adaptation.py -k "audit_"` | **4 passed in 11.25s** (`NaN`/bounds `400`, `/db/` `307`, Chartr stale + collector preservation, RAPTOR cache + bisect) | **PASS** |
| **Live PMPML Providers Probe** | `audit_baseline_probe.py` (post-fix) | `chartr_live_web`: `HTTP 200`, `1081.9 ms`, `1564` buses (`1354` fresh, `210` delayed); `reclaim_pmpml_live`: `HTTP 200`, `2286.5 ms`, `1308` buses (`1115` fresh, `193` delayed) | **PASS** |
| **Auth-Gated / External Traffic Keys** | `aplipmpml_gtfs_rt`, `chartr_pmpml`, `/api/tiles/traffic` (without live paid keys) | Correctly marked `configured: false` / `requires_auth: true`; `/api/tiles/traffic` returns `404` when unconfigured; invalid coords return `400` | **NOT TESTED** *(no paid upstream keys configured)* |
| **API Edge & Security Validation** | `audit_baseline_probe.py` (post-fix) | `/health` -> `200` (`79B`), `nearby-stops?lat=nan` -> `400`, `?lat=999` -> `400`, `walk/route?from_lat=nan` -> `400`, `/db/` -> `307`, `/r/xss_probe` -> `307` | **PASS** |
| **8 Multimodal Pune Corridors** | `audit_baseline_probe.py` (`09:00 IST`, walk ≤ 1.5 km, ≤ 2 xfers) | All **8/8** returned `8` verified itineraries (`3.4s–8.4s`), `VERIFIED` INR fares, zero false constraint relaxations | **PASS** |
| **JS Syntax Validation** | `node --check` on all 10 frontend & `BUSMAP` scripts | Zero syntax errors across all scripts including [live.js](file:///d:/PuneBus/pune-adaptation/web/live.js) (`?v=70`) | **PASS** |
| **Full Playwright UI + PWA + 7 Viewports** | `audit_full_browser.py` (`1440x900` + `360..768`) | `console_errors: []`, `page_errors: []`, `failed_local_requests: []`; `hasRoutes`/`hasMetro`/`hasLiveGl: true` across `default`, `satellite`, `transit`, `traffic`; `routeAnimatedCount: 917`; 5 sorts + swap + Explore + Live + Fares + AI (`16.3s`); PWA `pmpml-v15`, `4/4` icons `200`, `cachedDynamicApis: []`; `overflowPx: 0` across all 7 viewports; mobile keyboard opens AC cleanly & hides `#pb-bnav` | **PASS** |
| **Route Selection Map Isolation E2E** | `verify_route_selection_isolation.py` | Clicking each sort/card isolates single journey overlays cleanly (`selectedCardsCount: 1`, `sel: 0`) on desktop & mobile | **PASS** |
| **Mobile Keyboard & Autocomplete E2E** | `verify_mobile_keyboard.py` | `console_errors: []`, `mobile_console_errors: []`, dropdown cleanly positioned above sheet & within viewport (`Place`/`Stop`/`Metro`) | **PASS** |
| **Multimodal Planner E2E Recovery** | `verify_multimodal_planner_e2e.py` | `console_errors: []`, `page_errors: []`; `Swargate -> Sunbeam` `6` cards on desktop & mobile (`overflow: 0`), `Metro-only` empty-state + `Try Bus + Metro + Walk` action verified | **PASS** |
| **Secret Scan Across Source** | `Select-String` (`AIza`, `ghp_`, `sk-`) on code/web | Zero embedded secrets found | **PASS** |
| **Docker Build & Container Smoke** | `docker build -t punebus:audit` + `docker run --rm` | Image `406 MB`; `Built Pune GTFS artifacts cleanly -> /app/web/data (689 routes, 4214 stops)`; runs as non-root `appuser`; `live.js?v=70` verified inside container; `/health` `200`, `lat=nan` `400`, `/db/` `307`, `/api/live/status` `partial chartr_live_web (1342)` | **PASS** |
| **OTP / Valhalla Sidecars** | `routing/docker-compose.yml` | Not started in local audit; router gracefully degrades to `pune_gtfs_raptor` + `1.28x` pedestrian estimate with honest labeling | **NOT TESTED** *(optional sidecars not running)* |
| **Git Push / Live Render Deploy** | `git push` / `https://punebus.onrender.com/` | Intentionally withheld pending explicit user approval | **BLOCKED** *(awaiting user approval)* |

---

## 5. Modified & Removed Workspace Files

`25` files changed (`518 insertions, 954 deletions`):
- **Backend / Providers / AI:** [serve_pune.py](file:///d:/PuneBus/pune-adaptation/server/serve_pune.py), [pune_gtfs_raptor.py](file:///d:/PuneBus/pune-adaptation/server/pune_gtfs_raptor.py), [pune_live_collector.py](file:///d:/PuneBus/pune-adaptation/server/pune_live_collector.py), [pune_live_speeds.py](file:///d:/PuneBus/pune-adaptation/server/pune_live_speeds.py), [pune_places_router.py](file:///d:/PuneBus/pune-adaptation/server/pune_places_router.py), [nowcast_pune.py](file:///d:/PuneBus/pune-adaptation/server/eta_stage/nowcast_pune.py), [chartr_live_provider.py](file:///d:/PuneBus/pune-adaptation/backend/app/providers/chartr_live_provider.py), [fallback_provider.py](file:///d:/PuneBus/pune-adaptation/backend/app/providers/fallback_provider.py), [gemini_client.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/gemini_client.py), [journey_assistant.py](file:///d:/PuneBus/pune-adaptation/backend/app/ai/journey_assistant.py).
- **Frontend / PWA:** [index.html](file:///d:/PuneBus/pune-adaptation/web/index.html), [app.js](file:///d:/PuneBus/pune-adaptation/web/app.js), [live.js](file:///d:/PuneBus/pune-adaptation/web/live.js), [pune_features.js](file:///d:/PuneBus/pune-adaptation/web/pune_features.js), [manifest.webmanifest](file:///d:/PuneBus/pune-adaptation/web/manifest.webmanifest), [sw.js](file:///d:/PuneBus/pune-adaptation/web/sw.js), [busmap.js](file:///d:/PuneBus/pune-adaptation/assets/busmap/busmap.js).
- **Removed Dead Legacy Chennai Files:** `web/db/index.html`, `web/delta.js`.
- **Tests & Infra:** [test_pune_adaptation.py](file:///d:/PuneBus/pune-adaptation/tests/test_pune_adaptation.py), [test_pune_ai.py](file:///d:/PuneBus/pune-adaptation/tests/test_pune_ai.py), [Dockerfile](file:///d:/PuneBus/pune-adaptation/Dockerfile), [.dockerignore](file:///d:/PuneBus/pune-adaptation/.dockerignore), [.env.example](file:///d:/PuneBus/pune-adaptation/.env.example), [render.yaml](file:///d:/PuneBus/pune-adaptation/render.yaml).
- **Audit Artifacts Written:** [AUDIT_REPORT.md](file:///d:/PuneBus/pune-adaptation/AUDIT_REPORT.md), [PRODUCTION_READINESS_REPORT.md](file:///d:/PuneBus/pune-adaptation/PRODUCTION_READINESS_REPORT.md).
