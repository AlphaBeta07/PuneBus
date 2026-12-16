# Pune GTFS Pipeline & Data Validation Report

Generated: `2026-11-29T19:32:08+05:30`
Source GTFS: `data/bus.zip`

## 1. Feed Provenance & Schedule Window
- Agency: `Pune Mahanagar Parivahan Mahamandal Limited` (`https://www.pmpml.org`)
- Calendar window: `20261114` to `20270513`
- Feed publisher metadata: `BLRTransit` (`https://blrtransit.com`)

## 2. Integrity & Completeness Checks
| Check | Result |
|---|---:|
| Routes parsed (`pmpml_routes.geojson`) | `689` / `689` |
| Unique service numbers | `346` |
| Routes with 0 trips skipped | `0` |
| Raw GTFS stop bays (`bus_stop_sides.geojson`) | `7011` |
| Clustered physical stop pins (`bus_stops.geojson`) | `4214` |
| Terminus pins (`bus_termini.geojson`) | `228` |
| Stop-to-stop road segments (`seg_geo.json`) | `9015` |
| Route-level working timings (`timings.json`) | `689` |
| Stops latitude span | `18.10296` – `18.89207` |
| Stops longitude span | `73.40700` – `74.45855` |
| Stops outside Greater Pune bbox | `0` |
| Routes with verified official PMPML stage fare bounds | `686` |
| Routes marked `UNVERIFIED` / `UNAVAILABLE` fare | `3` |

## 3. Generated Data Sizes (`pune-adaptation/web/data/`)
- `bus_stop_sides.geojson`: 1529.7 KB
- `bus_stops.geojson`: 876.7 KB
- `bus_termini.geojson`: 54.5 KB
- `metro_lines.geojson`: 10.7 KB
- `metro_stations.geojson`: 1.3 KB
- `pmpml_fares_official.json`: 180.8 KB
- `pmpml_routes.geojson`: 2500.0 KB
- `route_stops.json`: 1513.8 KB
- `routes_lite.geojson`: 700.3 KB
- `seg_geo.json`: 1970.2 KB
- `share_index.json`: 892.5 KB
- `stop_dist.json`: 172.4 KB
- `timings.json`: 109.4 KB
- `pune_transit.db`: 31.96 MB
