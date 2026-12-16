# PuneBus Data Sources & Attribution

PuneBus integrates verified, publicly accessible Pune public transit datasets and real-time feeds. No fabricated GPS coordinates, synthetic registration plates, or mock routes are generated in production.

---

## 1. Static GTFS Dataset (PMPML)

- **Primary URL**: `https://maps.reclaim.city/gtfs/pune.zip`
- **Mirror / Upstream GitHub**: `https://raw.githubusercontent.com/reclaimchennai/India_GTFS/main/maharashtra/pune/bus.zip` (`reclaimchennai/India_GTFS`)
- **Upstream Generator**: `https://github.com/croyla/pmpml-gtfs` (License: `MIT-0`)
- **Agency**: Pune Mahanagar Parivahan Mahamandal Limited (`PMPML`)
- **Timezone**: `Asia/Kolkata`
- **Service Window**: `2026-11-14` to `2027-05-13` (per `calendar.txt` / `feed_info.txt`)
- **Observed Dataset Counts**:
  - `agency.txt`: 1 agency (`PMPML`)
  - `routes.txt`: 689 directional route records (each physical bus line typically has UP and DOWN directional `route_id` entries)
  - `stops.txt`: 7,011 stops
  - `trips.txt`: 9,738 trips
  - `stop_times.txt`: 403,618 stop time entries
  - `shapes.txt`: 115,983 shape points across 689 shapes (thinned to 4 m tolerance)

### Route Service Categories Derived from Route Identifiers
- **Regular PMPML Routes**: Numeric/alphanumeric codes (`1`, `100`, `208`, `52A`, etc.)
- **Metro Feeder / Shuttle**: Routes starting with `Metro` / `MS` / `Feeder` (12 directional routes in feed)
- **Night Service**: Routes marked as night routes (12 directional routes in feed)

---

## 2. Live Vehicle Tracking & Real-Time Feeds

PuneBus implements a pluggable `RealtimeProvider` adapter architecture supporting two verified live sources:

### 2.1 Primary Live Feed (`reclaim.city` PMPML Live Feed)
- **Endpoint**: `https://maps.reclaim.city/pmpml/live/vehicles.json`
- **Origin**: Aggregated from PMPML's public live tracking system.
- **Polling Cycle**: `15` seconds (`cycle: 15`).
- **Observed Fleet Volume**: ~1,200 active vehicles during service hours.
- **Fields**:
  - Vehicle registration (`MH12...`, `MH14...`, `MH61E...`)
  - Matched `route_id` (matching GTFS `routes.txt`)
  - GPS `latitude`, `longitude`, `bearing`
  - Vehicle GPS fix epoch timestamp (`gps_timestamp`)
  - Tracker AC flag (`"a"` when AC reported)
  - Predicted upcoming stop arrival deltas (`[stop_sequence, eta_seconds, ...]`)

### 2.2 Secondary / Standard Feed (GTFS-Realtime 2.0)
- **VehiclePositions**: `https://maps.reclaim.city/pune/rt/vehicle_positions.pb` (and `.json`)
- **TripUpdates**: `https://maps.reclaim.city/pune/rt/trip_updates.pb` (and `.json`)
- **Status**: `https://maps.reclaim.city/pune/rt/status.json`
- **Format**: Protocol Buffers (`gtfs-realtime-bindings`) and Protobuf JSON mapping (`FULL_DATASET`, `Cache-Control: public, max-age=10`).
- **Known Limitation**: In GTFS-Realtime, `trip_id` and `route_id` are only populated when matched to a scheduled GTFS trip (`croyla/pmpml-gtfs` lists ~94% of trips starting before 15:00 IST), so later-day vehicles appear in `vehicle_positions.pb` without `route_id`, whereas `pmpml/live/vehicles.json` preserves the tracker's `route_id` for all vehicles.

---

## 3. Auxiliary Transit & Contextual Feeds

- **Stage Fare Estimates**: `https://maps.reclaim.city/pmpml/data/fares.json` (keyed by `route_id`: `min`, `max`, `km`, source reference `mypunepulse.com` June 2025 PMPML stage fares)
- **Pune Metro Network Overlay**: `https://maps.reclaim.city/pmpml/data/metro_lines.geojson` (Aqua Line & Purple Line MultiLineStrings)
- **Traffic Police Advisories**: `https://maps.reclaim.city/pmpml/live/incidents.json` (GeoJSON advisories sourced from `@PuneCityTraffic` with affected `route_ids` and `stop_ids`)
- **Observed Stop Dwell Times**: `https://maps.reclaim.city/pmpml/live/dwell.json` (median seconds buses dwell at major stops)
- **Observed Road Speeds**: `https://maps.reclaim.city/pmpml/live/speeds.json` (stop-to-stop observed speeds in km/h)

---

## 4. Fleet Classification Methodology

PMPML's live tracker supplies vehicle registration plates and an AC flag (`"a"`), without explicit model or wheelchair ramp metadata. Based on documented PMPML procurement registration series (`PMPML_RULES`):

| Type Key | Display Name | Category | AC | Low-Floor Accessible | Map Color |
|---|---|---|---|---|---|
| `ebus-12` | Olectra electric AC, 12 m | Electric | Yes | Yes | `#1f78c1` |
| `ebus-9` | Olectra electric AC, 9 m | Electric | Yes | Yes | `#5aa7dc` |
| `tata-cng` | Tata Marcopolo CNG, 12 m | CNG | No (unless tracker flag `"a"`) | No | `#4cae3c` |
| `al-cng` | Ashok Leyland CNG, 12 m | CNG | No (unless tracker flag `"a"`) | No | `#2b7a37` |
| `eicher-midi` | Eicher Starline CNG AC midi | CNG | Yes | No | `#c8452f` |
| `unknown` | Unspecified / Unknown series | Unspecified | From tracker flag (`Unknown` if unset) | Unknown | `#6b7280` |

Note: If a vehicle registration plate does not match any verified series range, PuneBus preserves its tracker AC flag when present and marks the vehicle category as `Unknown / Unspecified` (never fabricating fleet metadata).

---

## 5. Direct Apli-PMPML / Chartr Endpoint Note

- `https://prod-pmpml-routesapi.chartr.in/routes` returns `HTTP 401 Unauthorized` without private mobile app credentials. PuneBus does not bypass or reverse authenticated client keys; instead, static schedule ingestion relies on the open `MIT-0` `croyla/pmpml-gtfs` / `India_GTFS` build and live data uses the open `reclaim.city` endpoints via a modular `RealtimeProvider` interface so an official PMPML open-data API can be plugged in cleanly if published in the future.

---

## 6. Map Base Tiles

- **Style**: `https://tiles.openfreemap.org/styles/positron` (OpenFreeMap, OpenStreetMap-compatible vector tiles, no API key required, open usage).
- **Attribution**: `© OpenStreetMap contributors`, `© OpenFreeMap`.
