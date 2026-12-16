# PuneBus REST API Reference

Interactive API documentation is generated automatically at runtime by FastAPI:

- **Swagger UI:** `GET /docs`
- **ReDoc:** `GET /redoc`
- **OpenAPI Schema:** `GET /openapi.json`

All endpoints are served from [`server/serve_pune.py`](../server/serve_pune.py). Default local base URL: `http://127.0.0.1:8010`.

---

## Endpoints Summary

### Health & Uptime
| Method | Path | Description |
|---|---|---|
| `GET`, `HEAD` | `/health` | Lightweight health probe (`application`, `status`, UTC `timestamp`) safe for 5–10 min external monitors; triggers zero external calls or routing work. |
| `GET`, `HEAD` | `/ping` | Minimal readiness ping (`{"ok": true, "service": "punebus"}`). |
| `GET`, `HEAD` | `/api/health` | API readiness check returning `ok` plus the latest `collector.last_status` telemetry snapshot. |

### Live PMPML Telemetry & Crowd Reports
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/live/status` | Honest live pipeline status (`online`, `partial`, `delayed`, `stale`, `offline`), active provider name, valid/fresh/stale/matched vehicle counts, and feed age. |
| `GET` | `/api/live/vehicles` | Live vehicle payload (`?include_stale=true` optionally returns frozen inspection snapshots with `s` flags rather than mixing them into fresh buses). |
| `GET` | `/api/live/trip-updates` | Active GTFS-Realtime trip updates (if configured) and status diagnostics. |
| `POST` | `/api/live/refresh` | Triggers a guarded collector refresh (respects upstream poll cooldowns). |
| `POST` | `/api/watch` | Records temporary route-watch interest (`{"sn": "100"}`) for active priority routes. |
| `POST` | `/api/report` | Rate-limited (30/hour per IP) rider crowd, timing, or accessibility report (`seats`, `timing`, `access`). |
| `GET` | `/api/recent` | Recent anonymized crowd/timing reports within the last 90 minutes (`?reg=` or `?stop=`). |

### Official Verified Fares (PMPML & Pune Metro)
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/fares` | Official PMPML stage-fare metadata, effective versions (`2025-06-01`, `2026-11-01-senior`), sources, and pass catalog. |
| `GET` | `/api/fares/stages` | Stage-wise tariff table filtered by `service_type`, `passenger_category` (`adult`, `child`, `senior_citizen`, `student`), and `as_of_date`. |
| `GET` | `/api/fares/route/{route_id}` | Minimum/maximum verified ticket fares across the route length, or honest `UNVERIFIED` status for special services. |
| `POST` | `/api/fares/calculate` | Stop-to-stop boarding-to-alighting segment fare (`FareCalcReq`: `route_id`, `boarding_stop_id`, `alighting_stop_id`, `passenger_category`, `as_of_date`). |
| `GET` | `/api/metro/stations` | Operational Pune Metro (Maha Metro) Purple & Aqua station metadata, schedule window (`06:00–23:00`), and District Court interchange (`CVC`). |
| `GET` | `/api/metro/fares` | Station-to-station Pune Metro fare (`?from_station=&to_station=&ticket_type=token\|ncmc`). |

### Geocoding, Pedestrian Routing & Multimodal Journey Planning
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/geocoding/search` | Pune-bounded autocomplete across curated landmarks, bus stops, Metro stations, and OpenStreetMap Photon/Nominatim (`?q=&limit=`). Out-of-region queries return `outside_service_area: true`. |
| `GET` | `/api/places/resolve` | Resolves a single query (`?q=`) into verified Pune coordinates or returns `404`. |
| `GET` | `/api/places/nearby-stops` | Progressive nearby bus stops and Metro stations around validated WGS-84 coordinates (`?lat=&lon=&limit=`) with pedestrian walking paths. |
| `GET` | `/api/walk/route` | Pedestrian route between two validated coordinates (`?from_lat=&from_lon=&to_lat=&to_lon=`), labeled `valhalla_osm_pedestrian` / `osrm_foot` or `straight_line_approx`. |
| `POST` | `/api/journey/plan` | Multimodal `BUS + METRO + WALK` journey planner (`JourneyPlanReq`). Supports `departure_time`, `arrive_by`, `max_walk_distance` (200–4000 m), `max_transfers` (0–3), `modes`, `sort_by` (`fastest`, `cheapest`, `least_walking`, `fewest_transfers`, `earliest_departure`), and `passenger_category`. |

### Grounded Gemini AI Journey Assistant
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/ai/health` | Assistant readiness, whitelisted tool names (9 read-only tools), and Gemini model health summary (never exposes API keys). |
| `GET` | `/api/ai/tools` | Lists allowed backend function-calling tools registered for PuneBus AI. |
| `POST` | `/api/ai/chat` | Conversational journey planner (`AiChatReq`: `query`, `conversation_id`, `user_location`). Uses deterministic fallback when `PUNEBUS_DISABLE_GEMINI=1` or external quota limits apply. |

### Map Configuration, Proxied Tiles & Deep Links
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/map/config` | Returns satellite provider configuration (Esri default or proxied MapTiler) and honest road-traffic status (`_traffic_summary`). |
| `GET` | `/api/map/traffic-status` | Live traffic tile provider status plus observed PMPML segment speeds (`web/live/speeds.json`). |
| `GET` | `/api/tiles/satellite/{z}/{x}/{y}` | Backend proxy for custom/MapTiler satellite tiles when configured (`MAPTILER_API_KEY` or `SATELLITE_TILE_URL`); validates Web Mercator bounds (`400` on invalid coordinates, `404` if unconfigured). |
| `GET` | `/api/tiles/traffic/{z}/{x}/{y}` | Backend proxy for live road-traffic flow tiles (`TOMTOM_API_KEY`, `HERE_API_KEY`, or `TRAFFIC_FLOW_TILE_URL`); returns `404` when unconfigured. |
| `GET` | `/r/{sn}`, `/s/{coord}`, `/b/{reg}`, `/pune-bus/{reg}` | Shareable URL-encoded redirects to open a route, stop, or vehicle directly on the map. |
| `GET` | `/db`, `/db/` | Temporary redirect (`307`) to `/#live`. |
