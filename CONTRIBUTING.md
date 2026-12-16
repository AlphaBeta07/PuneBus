# Contributing to PuneBus

Thank you for helping improve **PuneBus**. Please follow these guidelines to keep transit data honest, fast, and reliable for Pune commuters.

---

## Non-Negotiable Engineering Principles

1. **No Fabricated Transit Data:** Never invent GPS coordinates, fake moving buses, unverified bus schedules, or estimated ticket fares without primary PMPML or Maha Metro documentation. Always preserve `ONLINE`, `PARTIAL`, `DELAYED`, `STALE`, `OFFLINE`, and `UNVERIFIED` status labels.
2. **Keep Secrets Server-Side:** Never commit `.env` files, personal API keys (`GEMINI_API_KEY`, `MAPTILER_API_KEY`, `TOMTOM_API_KEY`, `HERE_API_KEY`), or credentials in source code, HTML, or frontend JavaScript.
3. **Preserve Clean Degradation:** Backend endpoints must validate inputs (for example `_validate_coord` and `_validate_tile_xyz` in `server/serve_pune.py`), handle missing external providers gracefully, and remain functional when optional OTP/Valhalla sidecars or Gemini keys are absent.
4. **Desktop & Mobile Parity:** Keep the Progressive Web App responsive across desktop and narrow mobile screens without horizontal overflow or blocking modals.

---

## Development Setup

```bash
git clone https://github.com/AlphaBeta07/PuneBus.git
cd PuneBus
python -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env

# Build the local SQLite database from GTFS archives
python pipeline/adapt_pune_gtfs.py \
  --gtfs data/bus.zip \
  --metro web/data/metro_lines.geojson \
  --out web/data \
  --db data/pune_transit.db \
  --report data/PUNE_GTFS_VALIDATION.md

# Start local development server
python server/serve_pune.py --port 8010 --offline
```

If you modify `web/data/*.geojson` or route optimization scripts (`server/build_opt_map_data.py`), regenerate derived assets cleanly under `web/data/opt/` without deleting source GTFS datasets.

---

## Verification Checklist Before Opening a PR

1. **Python bytecode compile check:**
   ```bash
   python -m compileall -q backend pipeline server tests
   ```
2. **Frontend JS syntax check:**
   ```bash
   for f in web/*.js assets/busmap/*.js; do node --check "$f"; done
   ```
3. **Offline deterministic pytest suite:**
   ```bash
   PUNEBUS_OFFLINE=1 PUNEBUS_DISABLE_GEMINI=1 PUNEBUS_DISABLE_OTP=1 PUNEBUS_DISABLE_VALHALLA=1 \
   pytest -v tests/test_pune_adaptation.py tests/test_pune_ai.py \
     -k "not chartr_live_provider_normalization_and_live_probe and not real_provider_probe and not live_gemini and not gemini_function_calling_smoke"
   ```
4. **Full live suite** *(when network/API keys are available)*:
   ```bash
   pytest -v tests/test_pune_adaptation.py tests/test_pune_ai.py
   ```
5. Verify no secrets or machine-specific local paths (`C:\Users\...`, `D:\...`) were introduced.
