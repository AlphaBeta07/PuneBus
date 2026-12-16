# Transit Routing Architecture (`server/pune_places_router.py` & `server/pune_gtfs_raptor.py`)

PuneBus combines a fast, in-process **GTFS Multimodal RAPTOR** engine with optional **OpenTripPlanner 2.x** and **Valhalla** sidecar containers defined in [`routing/docker-compose.yml`](../routing/docker-compose.yml).

---

## 1. Execution Flow

1. **Coordinate & Bounds Validation (`server/serve_pune.py`)**
   - `_validate_coord()` rejects non-finite (`NaN`/`Inf`) or out-of-range WGS-84 coordinates (`400 Bad Request`).
   - `PUNE_BBOX` `(73.45, 18.10, 74.45, 18.92)` bounds geocoding and routing requests to Greater Pune and Pimpri-Chinchwad so external locations are never silently misrouted.

2. **Place Search & Stop Discovery (`server/pune_places_router.py`)**
   - Combines a verified Pune/PCMC landmark & IT-park catalog (`VERIFIED_LANDMARKS`: Swargate, Pune Station, Hinjawadi Phases 1–3, Shaniwar Wada, Civil Court, Magarpatta, Kharadi, Viman Nagar, etc.), indexed PMPML stops (`data/pune_transit.db`), and Pune Metro stations with bounded Photon/Nominatim geocoding.
   - Progressive stop/station discovery expands around origin and destination within configured walking radii (`max_walk_distance`, 200–4000 m).

3. **Optional External Engines (`server/otp_client.py`)**
   - When `PUNEBUS_OTP_URL` is reachable and `PUNEBUS_DISABLE_OTP != "1"`, OTP 2.x can supply road + transit multimodal itineraries (`OTP_URL` default `http://127.0.0.1:18080/otp/gtfs/v1`).
   - When `PUNEBUS_VALHALLA_URL` is reachable and `PUNEBUS_DISABLE_VALHALLA != "1"`, Valhalla OSM pedestrian routing (`http://127.0.0.1:18002`) computes street-accurate footpath distances and geometries.
   - In single-container deployments (such as Render Free where JVM OTP + Valhalla exceed starter RAM budgets), `PunePlacesRouter` automatically runs the native Python GTFS RAPTOR engine and falls back cleanly with honest `walking_basis` metadata (`osrm_foot` or `straight_line_approx`).

4. **Scheduled Multimodal GTFS + Metro RAPTOR (`server/pune_gtfs_raptor.py`)**
   - Thread-safe `_RAPTOR_GRAPH_CACHE` loads PMPML (`data/bus.zip` + `data/pune_transit.db`: 689 routes, 9,738 trips, 403,618 stop times) and Pune Metro (`data/pune_metro_gtfs.zip`: Purple & Aqua lines, 28 stations, District Court `CVC` interchange).
   - Evaluates active GTFS `calendar.txt` weekdays, `>= 24:00:00` midnight trips, and `IST` departure or `arrive_by` constraints using `bisect_left` over sorted per-stop departures.
   - Supports 0, 1, and 2 transfers across cross-bay stops (`<= 350 m`) and Bus <-> Metro station walks (`<= 550 m`), honoring requested `modes` (`BUS`, `METRO`, `WALK`).
   - Slices actual GTFS road/track shapes between boarding and alighting stops and prices every transit leg independently through `pune_fares` and `pune_metro_fares`.
   - When zero journeys match strict constraints, optionally surfaces clearly labeled relaxed alternatives (e.g. expanded walk radius) or specific diagnostic reasons without fabricating schedules.

5. **Ranking & Presentation**
   - Supports 5 sort criteria: `fastest`, `cheapest`, `least_walking`, `fewest_transfers`, and `earliest_departure`.
