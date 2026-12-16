# Third-Party Licenses & Attribution

PuneBus adapts open-source transit mapping and ETA components alongside open Pune transit and geospatial datasets. All upstream license notices are preserved in the repository.

---

## 1. Upstream Codebases

### `reclaimchennai/mtc-bus-map`
- **Source:** https://github.com/reclaimchennai/mtc-bus-map
- **License:** **MIT License** (`Copyright (c) 2026 Reclaim Chennai`) — see [`LICENSE`](../LICENSE)

### `reclaimchennai/bus-eta`
- **Source:** https://github.com/reclaimchennai/bus-eta
- **License:** **MIT License** (code) / **CC BY 4.0** (upstream artifacts notice) — preserved at [`server/eta_stage/BUS_ETA_LICENSE`](../server/eta_stage/BUS_ETA_LICENSE)
- **Note:** Chennai pre-trained model weights are gated off and never applied to Pune telemetry.

---

## 2. Transit, Fare, Map & UI Assets

| Asset / Dataset | Provider / Author | License / Attribution |
|---|---|---|
| PMPML GTFS (`data/bus.zip`, `data/pmpml_gtfs*.zip`) | [`croyla/pmpml-gtfs`](https://github.com/croyla/pmpml-gtfs) / `reclaimchennai/India_GTFS` / BLRTransit | Open transit schedule (`MIT-0` generator) |
| Official PMPML Stage Fares & Passes | Pune Mahanagar Parivahan Mahamandal Limited (`https://pmpml.org`) | Official public statutory tariff circulars (`2025-06-01` & `2026-11-01`) |
| Pune Metro Data (`data/pune_metro_gtfs.zip`, `data/metro_official/`) | Maha Metro Pune (`https://www.punemetrorail.org`) | Official published timetable & fare tables |
| Live PMPML Feeds | Reclaim City Open Transit (`maps.reclaim.city`) & Chartr public feed (`pmpml-live-web.chartr.in`) | Public read-only transit feeds; strictly checked for freshness (`<= 180s` fresh / stale / offline) |
| Map Tiles & Geocoding | OpenFreeMap (`tiles.openfreemap.org`), OpenStreetMap contributors, Photon, OSRM, Esri World Imagery (satellite option) | OpenStreetMap data **ODbL** (`© OpenStreetMap contributors`), `© OpenFreeMap` |
| MapLibre GL JS `v4.7.1` | MapLibre Contributors | **BSD-3-Clause** License |
| UI Icons | Lucide Icons | **ISC** License |
