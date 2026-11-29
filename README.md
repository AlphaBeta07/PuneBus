# PuneBus (`pune-adaptation`) — Pune PMPML Adaptation of `reclaimchennai/mtc-bus-map` & `bus-eta`

Direct port of [reclaimchennai/mtc-bus-map](https://github.com/reclaimchennai/mtc-bus-map) and [reclaimchennai/bus-eta](https://github.com/reclaimchennai/bus-eta) for **PMPML Pune**, preserving the no-build vanilla JS + MapLibre GL JS + custom WebGL2 3D isometric bus layer, `BUSCABLES` multi-route lane bundling, `SELFX` picked-bus halo, `BUSDELTA` polling, two-rail U-turn stop diagrams, and 24-hour solar departure clock.

## Directory Layout

- `web/` — Fullscreen MapLibre GL JS v4.7.1 frontend (`index.html`, `app.js`, `buses.js`, `iso.js`, `live.js`, `traffic.js`, `pune_features.js`, `manifest.webmanifest`, `sw.js`)
- `assets/busmap/` — Shared UI chrome (`busmap.js`, `busmap.css`, `cables.js`, `delta.js`, `selfx.js`)
- `pipeline/` — `adapt_pune_gtfs.py` building `web/data/*` and `data/pune_transit.db` from `../India_GTFS/maharashtra/pune/bus.zip`
- `server/` — `serve_pune.py` (FastAPI + static mount), `pune_live_collector.py`, `pune_live_speeds.py`, `pune_fares.py`, `pune_places_router.py`, and staged ETA module `eta_stage/nowcast_pune.py`
- `tests/` — Pytest integration & unit test suite (`test_pune_adaptation.py`)

## Build & Run

```powershell
# 1. Build static GTFS map layers, SQLite store, and verified fare rules
d:\PuneBus\.venv\Scripts\python.exe pipeline\adapt_pune_gtfs.py

# 2. Run local server (live polling + API + web/)
d:\PuneBus\.venv\Scripts\python.exe server\serve_pune.py --port 8010

# 3. Run offline without external polling
d:\PuneBus\.venv\Scripts\python.exe server\serve_pune.py --port 8010 --offline

# 4. Run unit & integration tests
d:\PuneBus\.venv\Scripts\pytest.exe -v tests\test_pune_adaptation.py
```

## Documentation & Licenses

- Original & Pune migration docs: [ORIGINAL_ARCHITECTURE.md](../docs/ORIGINAL_ARCHITECTURE.md), [PUNE_MIGRATION_PLAN.md](../docs/PUNE_MIGRATION_PLAN.md), [DATA_SOURCE_MAPPING.md](../docs/DATA_SOURCE_MAPPING.md), [PUNE_GTFS_VALIDATION.md](../docs/PUNE_GTFS_VALIDATION.md), [FARES.md](../docs/FARES.md)
- Third-party licenses & MIT/CC BY 4.0 preservation: [THIRD_PARTY_LICENSES.md](../docs/THIRD_PARTY_LICENSES.md), [LICENSE](./LICENSE), [BUS_ETA_LICENSE](./server/eta_stage/BUS_ETA_LICENSE)
