<div align="center">

# PuneBus

**Multimodal Public Transportation Journey Planner & Live PMPML Fleet Map for Pune**

Real-time **PMPML** bus telemetry, **Pune Metro** connectivity, **OpenStreetMap** pedestrian routing, verified statutory **stage & metro fares**, interactive **MapLibre GL JS + WebGL2** visualization, and a grounded **Gemini AI** journey assistant — served from a lightweight **FastAPI** backend and installable **Progressive Web App**.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![MapLibre GL JS](https://img.shields.io/badge/MapLibre%20GL-v4.7.1-396CB2?logo=maplibre&logoColor=white)](https://maplibre.org/)
[![WebGL2](https://img.shields.io/badge/WebGL2-3D%20Isometric%20Fleet-E91E4D)](web/live.js)
[![PWA Ready](https://img.shields.io/badge/PWA-Installable-5A0FC8)](web/manifest.webmanifest)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[**Live Application**](https://punebus.onrender.com/) · [**API Reference**](docs/API_REFERENCE.md) · [**Production Readiness Report**](PRODUCTION_READINESS_REPORT.md) · [**Performance Report**](MAP_PERFORMANCE_REPORT.md) · [**Report a Bug**](.github/ISSUE_TEMPLATE/bug_report.md)

</div>

---

## Interface Showcase

<table>
  <tr>
    <td width="50%" align="center">
      <a href="docs/screenshots/desktop-journey-planner.png"><img src="docs/screenshots/desktop-journey-planner.png" alt="PuneBus Desktop Multimodal Journey Planner" /></a>
      <br /><sub><b>Multimodal Journey Planner (Desktop)</b> — Swargate to Hinjawadi combining Purple Line Metro, PMPML Bus, walking segments, transfers, and verified INR fares.</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/screenshots/desktop-live-fleet.png"><img src="docs/screenshots/desktop-live-fleet.png" alt="PuneBus Live Fleet and Bus Details Card" /></a>
      <br /><sub><b>Live Fleet & Bus Inspector (Desktop)</b> — Custom WebGL2 isometric PMPML vehicles, live route trace, freshness chip, and verified stage fare lookup.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <a href="docs/screenshots/mobile-journey-planner.png"><img src="docs/screenshots/mobile-journey-planner.png" alt="PuneBus Mobile Responsive Journey Planner" height="440" /></a>
      <br /><sub><b>Mobile Bottom-Sheet Planner</b> — Keyboard-aware mobile navigation with 5 itinerary sort modes and per-leg transit timelines.</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/screenshots/mobile-satellite-3d.png"><img src="docs/screenshots/mobile-satellite-3d.png" alt="PuneBus Mobile Satellite Layer with 3D Isometric Buses" height="440" /></a>
      <br /><sub><b>Satellite Map & Isometric Fleet</b> — Multi-style layer switcher (Default, Satellite, Transit, Traffic) with live Civil Court interchange view.</sub>
    </td>
  </tr>
</table>

---

## Why PuneBus

Navigating public transit across **Pune** and **Pimpri-Chinchwad (PCMC)** typically means switching between fragmented bus PDFs, separate Metro timetable images, unverified third-party fare blogs, and live trackers that fail silently or freeze stale GPS pins without warning.

PuneBus consolidates these workflows under strict **data honesty and architectural principles**:

1. **Never fabricate live data:** Every GPS fix is bounded to Greater Pune and graded strictly (`online`, `partial`, `delayed`, `stale`, `offline`) using real fix timestamps — frozen records are never disguised as live tracking.
2. **Never guess tariffs:** Ticket prices strictly implement official PMPML circulars (June 2025 11-stage tariff and November 2026 senior concession) and Maha Metro fare tables; unverified airport/premium tiers explicitly return `UNVERIFIED`.
3. **Resilient with zero paid lock-in:** Runs end-to-end inside a single FastAPI container using an indexed SQLite + in-memory GTFS RAPTOR router (`< 512 MB` RAM friendly), while optionally connecting to external OpenTripPlanner 2.x, Valhalla, Gemini, and live tile providers.

---

## Core Capabilities

- **Multimodal Journey Planning (`BUS + METRO + WALK`)**
  - Scheduled routing across **689 directional PMPML bus routes** (346 unique services, **9,738 trips**, **403,618 stop times**) and **Pune Metro Purple & Aqua Lines** (**28 operational stations** with District Court `CVC` interchange).
  - Supports **0–3 transfers**, depart-at & arrive-by IST queries (`Asia/Kolkata`), mode toggles, 5 sort criteria (*Fastest*, *Cheapest*, *Least Walk*, *Fewest Transfers*, *Earliest*), progressive stop discovery, and clearly labeled constraint relaxation when strict preferences yield no trips.
  - Isolates only the clicked itinerary on the MapLibre canvas while keeping underlying base transit layers and Clear Map restoration clean.
- **Real-Time PMPML Fleet Tracking & ETA Nowcasting**
  - Pluggable provider adapters in `backend/app/providers/` (`ChartrLiveProvider`, `ReclaimProvider`, partner `ApliPMPMLProvider` & `ChartrProvider` gated on official credentials, and `FallbackProvider`).
  - Matches vehicles against active GTFS trips/shapes, detects duplicates, aggregates observed stop-to-stop segment speeds (`server/pune_live_speeds.py`), and runs lightweight stop-arrival nowcasting (`server/eta_stage/nowcast_pune.py`).
- **MapLibre GL JS + Custom WebGL2 Bus Layer**
  - Hardware-accelerated instanced 3D isometric bus sprites (`web/iso.js` + `web/live.js`) paired with directional GPU route/label buffers, viewport-sliced `stop-sides` (`0.02°` spatial grid), zoom-adaptive clustering, and `pb-map-busy` blur throttling for smooth panning and zooming.
  - Four map layers: **Default (Positron)**, **Satellite** (Esri World Imagery or proxied MapTiler), **Transit**, and **Traffic** (explicitly separating observed PMPML speeds from external car-traffic providers).
- **Official Verified Fare Calculator & Pass Comparison**
  - Stop-to-stop GTFS segment distance calculation across all 11 statutory PMPML stages (`0–80 km`), Adult / Child (50%) / Senior Citizen 60+ (`50%`, effective `2026-11-01`), Pune Metro Token & NCMC Smart Card (`10%` discount), plus daily/monthly pass guidance.
- **Grounded Gemini AI Journey Assistant**
  - Natural-language chat endpoint (`/api/ai/chat`) wired to a strict **9-tool read-only whitelist** (`backend/app/ai/journey_assistant.py`) so every route, stop, timetable, and fare cited by Gemini comes directly from backend GTFS/fare tools.
  - Automatic cooldown failover (`gemini-3.8-flash` → `gemini-3.7-flash` → `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite`) and deterministic offline NLP fallback (`PUNEBUS_DISABLE_GEMINI=1`).
- **Mobile-First UI & Installable PWA**
  - `window.visualViewport` keyboard-aware bottom sheet and floating bottom navigation (`#pb-bnav`), portal-mounted location autocomplete, dark/light themes, shareable deep links (`/r/{sn}`, `/s/{coord}`, `/b/{reg}`), and `sw.js` app-shell caching (live telemetry and `/api/` are never served stale).

---

## System Architecture

```mermaid
flowchart LR
    subgraph Client ["Frontend (No-Build Vanilla JS + MapLibre GL JS + WebGL2 + PWA)"]
        UI["web/index.html + ui_components.js + pune_features.js"]
        Map["web/app.js + assets/busmap/busmap.js"]
        LiveGL["web/live.js + web/iso.js (WebGL2 Fleet & Route Layer)"]
        SW["web/sw.js (App Shell Cache)"]
    end

    subgraph API ["FastAPI Backend (server/serve_pune.py)"]
        Health["/health · /ping · /api/health"]
        Live["PuneLiveCollector + Nowcast + Speeds"]
        Router["PunePlacesRouter + PuneGtfsRaptor"]
        Fares["pune_fares.py + pune_metro_fares.py"]
        AI["GeminiClient + PuneJourneyAssistant (9 Tools)"]
        Tiles["Proxied Satellite & Traffic Tiles + Security Middleware"]
    end

    subgraph Data ["Datasets & Storage"]
        GTFS["data/bus.zip + data/pune_metro_gtfs.zip"]
        DB["data/pune_transit.db (SQLite) + web/data/opt/*"]
        JSON["web/live/* + data/archive/* (14-day retention)"]
    end

    subgraph Upstream ["External & Optional Services"]
        Feeds["PMPML Live Feeds (Chartr Live / Reclaim / Partner GTFS-RT)"]
        Geo["OSM Photon / Nominatim / OSRM Foot"]
        Sidecars["Optional Docker: OTP 2.x (:18080) & Valhalla (:18002)"]
        Gemini["Google Gemini API + Optional MapTiler / TomTom / HERE"]
    end

    UI --> Health & Router & Fares & AI
    Map --> Tiles
    LiveGL --> Live
    Router --> DB & GTFS & Sidecars & Geo
    Live --> Feeds & JSON
    Fares --> DB
    AI --> Router & Fares & Gemini
```

---

## Technology Stack

| Layer | Technologies Used |
|---|---|
| **Backend & API** | Python 3.12, FastAPI, Uvicorn, Pydantic v2, SQLite (`sqlite3`), HTTPX, `gtfs-realtime-bindings`, `python-dotenv` |
| **Frontend & Mapping** | Vanilla JavaScript (ES6+), HTML5, CSS3, MapLibre GL JS `v4.7.1`, Custom WebGL2 Shaders (`VS`/`VS_INST`), Progressive Web App (`manifest.webmanifest`, Service Worker) |
| **Routing & Geospatial** | In-process Python Multimodal GTFS RAPTOR (`bisect_left` departure index), OpenStreetMap Photon / Nominatim / OSRM Foot, optional OpenTripPlanner 2.x & Valhalla sidecars |
| **AI Integration** | Google Gemini API (`google-genai`) with structured function calling, schema/factual response validator, and deterministic fallback |
| **Base Maps & Data** | OpenFreeMap (`positron` vector style), Esri World Imagery, PMPML GTFS (`croyla/pmpml-gtfs` / `India_GTFS`), Maha Metro timetables & fare tables |
| **Testing & Deployment** | `pytest`, FastAPI `TestClient`, Playwright + Chromium E2E, Docker (`python:3.12-slim` non-root), Render Web Service |

---

## Quick Start (Local Development)

### Prerequisites
- **Python 3.12+**
- **Node.js 18+** *(optional, only needed for `node --check` JS syntax verification)*
- **Docker Compose** *(optional, only needed if running local OTP 2.x / Valhalla containers)*

### 1. Clone & Set Up Environment

```bash
git clone https://github.com/AlphaBeta07/PuneBus.git
cd PuneBus

python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env   # Optional: add GEMINI_API_KEY or external tile keys
```

### 2. Build Indexed GTFS Assets & SQLite Database

`data/pune_transit.db` is ignored by Git and generated reproducibly from the tracked GTFS archives (`data/bus.zip` and `web/data/metro_lines.geojson`):

```bash
python pipeline/adapt_pune_gtfs.py \
  --gtfs data/bus.zip \
  --metro web/data/metro_lines.geojson \
  --out web/data \
  --db data/pune_transit.db \
  --report data/PUNE_GTFS_VALIDATION.md
```

### 3. Run the Application Server

```bash
# Full live mode (single-worker FastAPI + live PMPML poller + static SPA)
python server/serve_pune.py --host 127.0.0.1 --port 8010

# Deterministic offline mode (disables upstream live polling)
python server/serve_pune.py --host 127.0.0.1 --port 8010 --offline
```

Open **`http://127.0.0.1:8010`** in your browser, or view interactive API docs at **`http://127.0.0.1:8010/docs`**.

### Optional: Local OpenTripPlanner & Valhalla Routing Sidecars

For street-level Valhalla pedestrian geometry and full JVM OTP graph routing locally (requires Docker):

```bash
docker compose -f routing/docker-compose.yml up -d
```

When running without these sidecars (default standalone mode), PuneBus automatically uses the built-in GTFS RAPTOR router and transparently labels walking approximations in API responses.

---

## Docker & Render Deployment

### Local Docker Build & Run

[`Dockerfile`](Dockerfile) builds a non-root (`appuser`) `python:3.12-slim` image, compiles `data/pune_transit.db` inside the container, and exposes a `HEALTHCHECK` on `GET /health`:

```bash
docker build -t punebus:local .
docker run --rm -p 8010:8010 --env-file .env punebus:local
```

### Render Web Service (`render.yaml`)

[`render.yaml`](render.yaml) configures a Docker-based Render Web Service:
- **Health check path:** `GET /health` (lightweight JSON response with UTC timestamp; zero external calls, routing initialization, or heavy DB I/O).
- **Secrets:** Set `GEMINI_API_KEY` (and optional `MAPTILER_API_KEY`, `TOMTOM_API_KEY`, `HERE_API_KEY`, `PUNEBUS_ALLOWED_ORIGINS`) in Render Environment Variables rather than committing `.env`.
- **Free tier keep-alive note:** Render Free spins down web services after ~15 minutes without inbound HTTP requests. External uptime monitors (such as UptimeRobot or Better Stack) can safely poll `GET https://punebus.onrender.com/health` every 5–10 minutes without side effects or upstream API quota drain.

---

## Environment Variables

All secrets remain strictly server-side; see [`.env.example`](.env.example) for the complete template.

| Variable | Purpose | Default / Notes |
|---|---|---|
| `GEMINI_API_KEY` | Enables AI Journey Assistant via Google Gemini API | Optional; omitted runs offline NLP fallback |
| `GEMINI_MODEL` | Primary Gemini model ID | `gemini-3.8-flash` |
| `GEMINI_FALLBACK_MODELS` | Comma-separated fallback cascade | `gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite` |
| `PUNEBUS_DISABLE_GEMINI` | Force deterministic NLP fallback without Gemini calls | `0` (`1` disables Gemini) |
| `PUNEBUS_OFFLINE` | Disable live upstream fleet polling at startup | `0` |
| `PUNEBUS_FRESH_THRESHOLD_S` | Seconds a vehicle fix stays classified `FRESH` | `180` |
| `PUNEBUS_DELAYED_THRESHOLD_S` | Max seconds before a fix becomes `STALE` | `1800` |
| `PUNEBUS_CHARTR_LIVE_MIN_POLL_S` | Minimum poll interval (seconds) for Chartr live web adapter | `10` |
| `PUNEBUS_DISABLE_CHARTR_LIVE` | Disable `ChartrLiveProvider` | `0` |
| `PUNEBUS_GTFS_RT_VEHICLE_URL` / `TRIP_URL` / `HEADERS_JSON` | Optional authorized PMPML GTFS-Realtime partner feed | Unset |
| `PUNEBUS_CHARTR_BASE_URL` / `API_KEY` / `BEARER_TOKEN` | Optional authorized Chartr partner gateway credentials | Unset |
| `PUNEBUS_OTP_URL` / `PUNEBUS_DISABLE_OTP` | Optional OpenTripPlanner 2.x GraphQL endpoint | `http://127.0.0.1:18080/otp/gtfs/v1` / `0` |
| `PUNEBUS_VALHALLA_URL` / `PUNEBUS_DISABLE_VALHALLA` | Optional Valhalla OSM pedestrian routing endpoint | `http://127.0.0.1:18002` / `0` |
| `MAPTILER_API_KEY` / `SATELLITE_TILE_URL` | Optional proxied satellite imagery tiles via `/api/tiles/satellite/{z}/{x}/{y}` | Falls back to Esri World Imagery |
| `TOMTOM_API_KEY` / `HERE_API_KEY` / `TRAFFIC_FLOW_TILE_URL` | Optional proxied road-traffic tiles via `/api/tiles/traffic/{z}/{x}/{y}` | Disabled when unset |
| `PUNEBUS_ALLOWED_ORIGINS` | Comma-separated CORS allowed origins | `*` |

---

## API Overview

Full request/response documentation is in [`docs/API_REFERENCE.md`](docs/API_REFERENCE.md) (and live Swagger UI at `/docs`):

| Category | Key Endpoints |
|---|---|
| **Health & Readiness** | `GET /health`, `GET /ping`, `GET /api/health` |
| **Live Telemetry & Crowd Reports** | `GET /api/live/status`, `GET /api/live/vehicles`, `GET /api/live/trip-updates`, `POST /api/live/refresh`, `POST /api/watch`, `POST /api/report`, `GET /api/recent` |
| **Verified Fares & Metro** | `GET /api/fares`, `GET /api/fares/stages`, `GET /api/fares/route/{route_id}`, `POST /api/fares/calculate`, `GET /api/metro/stations`, `GET /api/metro/fares` |
| **Search & Multimodal Routing** | `GET /api/geocoding/search`, `GET /api/places/resolve`, `GET /api/places/nearby-stops`, `GET /api/walk/route`, `POST /api/journey/plan` |
| **Gemini AI Assistant** | `GET /api/ai/health`, `GET /api/ai/tools`, `POST /api/ai/chat` |
| **Map & Tile Proxies** | `GET /api/map/config`, `GET /api/map/traffic-status`, `GET /api/tiles/satellite/{z}/{x}/{y}`, `GET /api/tiles/traffic/{z}/{x}/{y}` |
| **Deep Links** | `GET /r/{sn}`, `GET /s/{coord}`, `GET /b/{reg}`, `GET /pune-bus/{reg}` |

---

## Repository Structure

```text
.
├── .github/
│   ├── ISSUE_TEMPLATE/             # Bug report & feature request templates
│   ├── workflows/ci.yml            # GitHub Actions CI (GTFS build, syntax checks, offline pytest)
│   └── pull_request_template.md
├── assets/busmap/                  # Shared map chrome, polling & delta utilities (busmap.js/css, delta.js, selfx.js)
├── backend/app/
│   ├── ai/                         # Gemini client, intent parser, 9-tool journey assistant & validator
│   └── providers/                  # Modular PMPML live adapters (chartr_live, reclaim, aplipmpml, chartr, fallback)
├── data/
│   ├── metro_official/             # Official Maha Metro fare charts, route maps & timetables
│   ├── bus.zip                     # PMPML static GTFS archive (689 route variants, 7,011 stop bays)
│   └── pune_metro_gtfs.zip         # Pune Metro static GTFS feed (Purple & Aqua Lines)
├── docs/                           # Architecture, API reference, fares, data sources & UI screenshots
├── pipeline/                       # GTFS ingestion & SQLite builder (adapt_pune_gtfs.py, build_pune_metro_gtfs.py)
├── routing/                        # Optional local OTP 2.x + Valhalla Docker Compose setup & OSM tiles
├── server/
│   ├── eta_stage/                  # Staged physics arrival-time nowcasting (nowcast_pune.py, BUS_ETA_LICENSE)
│   ├── build_opt_map_data.py       # Generates simplified/indexed map GeoJSONs in web/data/opt/
│   ├── otp_client.py               # Optional OTP 2.x + Valhalla REST/GraphQL client
│   ├── pune_fares.py               # Official PMPML 11-stage tariff & concession rules engine
│   ├── pune_metro_fares.py         # Maha Metro Token & NCMC fare calculation engine
│   ├── pune_gtfs_raptor.py         # Indexed multimodal Bus + Metro + Walk RAPTOR router
│   ├── pune_live_collector.py      # Feed aggregator, Pune bbox check & freshness state machine
│   ├── pune_live_speeds.py         # Segment speed & dwell aggregation from live observations
│   ├── pune_places_router.py       # Landmark geocoding, stop discovery & itinerary orchestration
│   └── serve_pune.py               # FastAPI server entry point, security headers, tile proxies & SPA mount
├── tests/
│   ├── test_pune_adaptation.py     # GTFS, live freshness, fares, security & multimodal corridor tests
│   └── test_pune_ai.py             # AI tool whitelist, bounds guard, validator & cooldown tests
├── web/                            # No-build MapLibre GL JS + WebGL2 SPA, PWA manifest, sw.js & GeoJSON data
├── Dockerfile                      # Non-root production container image with /health HEALTHCHECK
├── render.yaml                     # Render Web Service deployment blueprint
├── requirements.txt
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE
```

---

## Testing & Verification

### Deterministic Offline Suite (matches CI)

```bash
PUNEBUS_OFFLINE=1 PUNEBUS_DISABLE_GEMINI=1 PUNEBUS_DISABLE_OTP=1 PUNEBUS_DISABLE_VALHALLA=1 \
pytest -v tests/test_pune_adaptation.py tests/test_pune_ai.py \
  -k "not chartr_live_provider_normalization_and_live_probe and not real_provider_probe and not live_gemini and not gemini_function_calling_smoke"
```

### Full Live & Integration Suite

Includes real upstream live feed probes and Gemini smoke checks (when `GEMINI_API_KEY` is set):

```bash
pytest -v tests/test_pune_adaptation.py tests/test_pune_ai.py
```

### Frontend JavaScript Syntax Check

```bash
for f in web/*.js assets/busmap/*.js; do node --check "$f"; done
```

*(Windows PowerShell: `Get-ChildItem web\*.js, assets\busmap\*.js | ForEach-Object { node --check $_.FullName }`)*

---

## Documentation & Engineering Reports

| Document | Scope |
|---|---|
| [`docs/API_REFERENCE.md`](docs/API_REFERENCE.md) | Complete HTTP REST endpoints, query/body schemas & tile proxies |
| [`docs/ROUTING_ENGINE.md`](docs/ROUTING_ENGINE.md) | Multimodal GTFS RAPTOR architecture, coordinate bounds & optional OTP/Valhalla sidecars |
| [`docs/FARES.md`](docs/FARES.md) | Official PMPML June 2025 stage fares, Nov 2026 senior concession & passes |
| [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md) | Static GTFS metadata, live feed schemas & fleet registration rules |
| [`docs/PUNE_GTFS_VALIDATION.md`](docs/PUNE_GTFS_VALIDATION.md) | Static GTFS integrity counts, stop bounds & segment validation |
| [`docs/CHARTR_BACKEND_INVESTIGATION.md`](docs/CHARTR_BACKEND_INVESTIGATION.md) | Live PMPML feed evaluation, throttling & fallback architecture |
| [`docs/PMPML_LIVE_PROVIDERS.md`](docs/PMPML_LIVE_PROVIDERS.md) | Provider matrix & access policy across Pune live telemetry feeds |
| [`docs/LIVE_TRACKING_DIAGNOSIS.md`](docs/LIVE_TRACKING_DIAGNOSIS.md) | Live/stale/offline state machine thresholds & freshness diagnostics |
| [`docs/THIRD_PARTY_LICENSES.md`](docs/THIRD_PARTY_LICENSES.md) | Full open-source, transit & map attribution matrix |
| [`PRODUCTION_READINESS_REPORT.md`](PRODUCTION_READINESS_REPORT.md) | 12-phase codebase audit, remediation summary, Docker & Playwright test evidence |
| [`MAP_PERFORMANCE_REPORT.md`](MAP_PERFORMANCE_REPORT.md) | MapLibre & WebGL2 zoom lag root-cause analysis and optimizations |

---

## Data Sources, Attribution & License

- **Code License:** Distributed under the [**MIT License**](LICENSE), preserving upstream credits for [reclaimchennai/mtc-bus-map](https://github.com/reclaimchennai/mtc-bus-map) and [reclaimchennai/bus-eta](https://github.com/reclaimchennai/bus-eta) ([`server/eta_stage/BUS_ETA_LICENSE`](server/eta_stage/BUS_ETA_LICENSE)).
- **Transit Feeds:** PMPML schedule data sourced via [`croyla/pmpml-gtfs`](https://github.com/croyla/pmpml-gtfs) (`MIT-0`) / `India_GTFS`; Pune Metro schedules and fares from [Maha Metro](https://www.punemetrorail.org/); statutory PMPML tariffs from [`pmpml.org`](https://pmpml.org).
- **Maps & Routing:** Map tiles and geocoding powered by [OpenStreetMap](https://www.openstreetmap.org/copyright) (`ODbL © OpenStreetMap contributors`), [OpenFreeMap](https://openfreemap.org/), [MapLibre GL JS](https://maplibre.org/) (`BSD-3-Clause`), Photon/OSRM, and [Lucide Icons](https://lucide.dev/) (`ISC`).

For contributing guidelines, see [`CONTRIBUTING.md`](CONTRIBUTING.md). For security reporting and API key handling, see [`SECURITY.md`](SECURITY.md).
