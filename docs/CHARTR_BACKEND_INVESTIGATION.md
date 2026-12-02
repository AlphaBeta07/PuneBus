# Chartr PMPML Live GPS Backend Investigation

## 1. Executive Summary

Investigation of **`https://pmpml-live-web.chartr.in/`** (*"Pune PMPML - Livetracking"*, operated by Chartr) confirms that its public Next.js web application fetches live Pune & Pimpri-Chinchwad PMPML vehicle telemetry over standard unauthenticated HTTPS `GET` polling from **`https://pmpml-live-web.chartr.in/api/buses`**.

- **Live GPS availability:** Verified active and updating continuously across Pune & PCMC (`1,552` active buses observed at `2026-11-30 21:51:09 IST`, with `1,307` fresh observations `<= 180s` old, `245` delayed `181–1800s`, `0` stale `> 1800s`, max GPS fix age `6s`).
- **Geographical validity:** `1,552 / 1,552` buses (`100%`) fall strictly inside Pune Metropolitan Region bounds (`lat 18.05..18.95`, `lon 73.35..74.55`), and `1,268 / 1,552` match directly against PuneBus's GTFS route network (`route_stops.json`).
- **CORS / direct browser consumption:** Cross-origin browser `fetch()`/`XHR` requests fail because responses omit `Access-Control-Allow-Origin`. Server-side retrieval via PuneBus's Python backend (`ChartrLiveProvider`) succeeds with `HTTP 200` without bypassing authentication or reusing private session tokens.

---

## 2. Browser & Network Inspection Methodology

Using headless browser automation (Playwright/Chromium) against `https://pmpml-live-web.chartr.in/`:
- Inspected page assets (Next.js App Router + Leaflet + OpenStreetMap tiles).
- Monitored all Fetch/XHR requests, WebSocket handshakes, and Server-Sent Events (`EventSource`).
- Inspected public Next.js bundle chunk `408-44b38d7c0137f7fb.js` for API route invocations.
- Verified response headers, CORS preflight behavior (`Origin: http://127.0.0.1:8080`), payload schemas, coordinate bounding boxes, and epoch timestamp freshness directly from the backend collector.

Observed transport counts during live page inspection:
- **WebSockets (`ws://` / `wss://`):** `0`
- **EventSource (`text/event-stream`):** `0`
- **Polling mechanism:** Periodic HTTPS `GET` requests initiated by client timer (`~5–6s` cadence observed on `GET /api/buses`).

---

## 3. Verified Public API Endpoints

- **API Hostname:** `pmpml-live-web.chartr.in` (`nginx/1.31.2` behind Amazon CloudFront)

| Endpoint Path | Method | Content-Type | Typical Payload | Auth Required | Purpose |
| --- | --- | --- | --- | --- | --- |
| `/api/buses` | `GET` | `application/json` | `~391–392 KB` | No | **Primary live fleet feed** (ID, coordinates, orientation, AC, route ID/label, epoch timestamp) |
| `/api/gps-positions` | `GET` | `text/plain; charset=utf-8` | `~650 KB` | No | CSV GPS stream (`lat,lon,vehicle_id,device_id,timestamp,ac,depot,agency,vendor`) — **not consumed** due to hardware `device_id` column and missing bearing/route fields |
| `/api/routes` | `GET` | `application/json` | `~1.84 MB` | No | Route metadata and map polylines |
| `/api/anomalies` | `GET` | `application/json` | — | No | Referenced in client chunk `408-44b38d7c0137f7fb.js` |
| `/api/route-details?route=...` | `GET` | `application/json` | — | No | Per-route lookup referenced in client chunk `408-44b38d7c0137f7fb.js` |

---

## 4. `/api/buses` Schema & Sample Sanitized Response

### Response Fields (`data[]`)

| Field | Type | Description |
| --- | --- | --- |
| `id` | `string` | Bus registration / vehicle identifier (e.g. `MH12...` / `MH14...`) |
| `lat` | `string` | Latitude decimal degrees encoded as JSON string (`"18.748337"`) |
| `lon` | `string` | Longitude decimal degrees encoded as JSON string (`"73.859909"`) |
| `orientation` | `integer` | Vehicle heading/bearing in degrees (`0..359`) |
| `ac` | `string` | Cooling class: `"ac"` or `"nac"` (Non-AC) |
| `near_depot` | `boolean` | Whether vehicle is currently near/inside a bus depot |
| `agency` | `string` | Operator code (`"pmpml"`) |
| `route_id` | `string` | Numeric route identifier (aligns with GTFS `route_stops.json`, or `""` when unassigned) |
| `route` | `string` | Directional route code such as `"120DOWN"` or `""` |
| `route_desc` | `string` | Route terminal description string |
| `route_assigned_ts` | `integer` | UNIX epoch seconds when route assignment occurred |
| `timestamp` | `integer` | **GPS observation timestamp** in UNIX epoch seconds (UTC epoch) |

### Sample Sanitized Response (Registration Masked; Zero Hardware Telemetry Exposed)

```json
{
  "data": [
    {
      "ac": "nac",
      "agency": "pmpml",
      "id": "MH12XX0001",
      "lat": "18.748337",
      "lon": "73.859909",
      "near_depot": false,
      "orientation": 0,
      "route": "120DOWN",
      "route_assigned_ts": 1796055630,
      "route_desc": "Endurance Systems Chakan Mahalunge to Bhosari Chakan Road",
      "route_id": "70",
      "timestamp": 1796055581
    }
  ]
}
```

---

## 5. Timestamp Format, Freshness & Coverage Verification

- **Timestamp format:** Integer UNIX epoch seconds in `data[].timestamp` (and `YYYY-MM-DD HH:MM:SS` in `/api/gps-positions` CSV).
- **Verified live snapshot (`2026-11-30 21:51:09 IST` via `PuneLiveCollector`):**
  - `provider`: `chartr_live_web`
  - `records_received`: `1,552` (`531` AC, `1,021` Non-AC)
  - `valid_coordinates`: `1,552` (`0` out-of-bbox rejections)
  - `fresh_vehicles` (`<= 180s`): `1,307`
  - `delayed_vehicles` (`181s..1800s`): `245`
  - `stale_vehicles` (`> 1800s`): `0`
  - `unknown_freshness_vehicles`: `0`
  - `feed_age_seconds`: `6` (`last_gps_update: 2026-11-30T21:51:03+05:30`)
  - `matched_vehicles` (Pune GTFS): `1,268` (`284` unmatched, primarily `~250+` depot/unassigned buses with `route == ""`)
  - `eta_basis_counts`: `{"PHYSICS_DEFAULT": 813, "NONE": 739}`

---

## 6. Authentication, CORS, Caching & Consumption Constraints

1. **Authentication:** None required for `/api/buses` (`requires_auth = False`; `0` Authorization headers or cookies required). Chartr's separate mobile/partner endpoints remain credential-gated (`ChartrProvider`).
2. **CORS Policy:** Direct `GET`/`OPTIONS` requests with third-party `Origin` headers return **`Access-Control-Allow-Origin: null`** (omitted; `OPTIONS` returns `204` with `Allow: GET, HEAD, OPTIONS`). Direct browser XHR from third-party origins fails CORS, so **all consumption goes through PuneBus's Python backend**.
3. **Edge Caching:** Observed `X-Cache: Miss from cloudfront` and `Cache-Control: null` — dynamic live JSON passes through uncached per request.
4. **Permissions & Safeguards:** `robots.txt` returns `HTTP 404` and no public third-party SLA documentation is published on `pmpml-live-web.chartr.in`. To remain conservative and polite:
   - PuneBus fetches `/api/buses` exclusively via [`ChartrLiveProvider`](file:///d:/PuneBus/pune-adaptation/backend/app/providers/chartr_live_provider.py) on the backend with an explicit `User-Agent: PuneBus/1.0 (+local-multimodal-planner)`.
   - Requests are throttled (`PUNEBUS_CHARTR_LIVE_MIN_POLL_S`, default `10s`, slower than Chartr's own `~5–6s` browser polling) with automatic exponential backoff (`15s` up to `300s`) on HTTP 429/5xx errors.
   - Operator/partner feeds retain priority: [`ApliPMPMLProvider`](file:///d:/PuneBus/pune-adaptation/backend/app/providers/aplipmpml_provider.py) (`PUNEBUS_GTFS_RT_VEHICLE_URL`) and [`ChartrProvider`](file:///d:/PuneBus/pune-adaptation/backend/app/providers/chartr_provider.py) sit ahead of `ChartrLiveProvider` in `PuneLiveCollector.providers`, and `PUNEBUS_DISABLE_CHARTR_LIVE=1` disables this adapter cleanly if official credentials become active.

---

## 7. Integration Feasibility & Implementation Status

**Feasible & Implemented.** [`ChartrLiveProvider`](file:///d:/PuneBus/pune-adaptation/backend/app/providers/chartr_live_provider.py) is integrated into [`PuneLiveCollector`](file:///d:/PuneBus/pune-adaptation/server/pune_live_collector.py):

- Parses string `lat`/`lon`, bearing (`orientation`), `ac`, `near_depot`, `route_id`, `route`, and integer epoch `timestamp`.
- Enforces Pune bounding-box validation and independent per-vehicle freshness classification (`FRESH <= 180s`, `DELAYED <= 1800s`, `STALE > 1800s`, `UNKNOWN` on missing timestamp — never substituting `time.time()`).
- Matches live buses to Pune GTFS shapes/stops (`PuneRouteMatcher`) and runs `PuneNowcastModel` for stop ETAs before publishing normalized frames to `/api/live/vehicles` and `/api/live/status`.
