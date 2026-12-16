# PuneBus — Complete End-to-End Functionality, Data & Accuracy Audit Report

> See also the post-remediation verification matrix in [`../PRODUCTION_READINESS_REPORT.md`](../PRODUCTION_READINESS_REPORT.md).

**Audit Date:** 2026-12-01 (00:19–00:46 IST)  
**Target Environment:** Local FastAPI (`server/serve_pune.py`), OpenTripPlanner 2.11 (`:18080`), Valhalla (`:18002`)

---

## A. Feature-Wise Audit Status

| Feature / Subsystem | Status | Evidence Summary |
| --- | --- | --- |
| Live PMPML GPS Feed (`ChartrLiveProvider`) | **PASS** | `HTTP 200`, `1,282–1,552` buses, `979–1,307` fresh (`<=180s`), `5–14s` feed age, `0` out-of-bbox, `182` vehicles moving realistically in `34s` |
| Legacy Reclaim Feed (`reclaim_pmpml_live`) | **FAIL (Upstream Frozen)** | Returns `1,250` frozen records from `2026-11-29 09:29:22 IST` (`141,171s` old); honestly rejected (`0` fresh) |
| Live Bus Movement & Animation | **PASS** | `0` duplicate IDs, `182` displaced buses over `34s`, max speed `60.5 km/h`, `0` teleports `>110 km/h` |
| PMPML Static GTFS Pipeline | **PASS** | `689` directional routes (`346` unique route numbers), `7,011` stops, `9,738` trips, `403,618` stop_times, `0` invalid coords, active `20261114–20270513` |
| Pune Metro GTFS & Interchange | **PASS** | `28` operational stations (`30` GTFS stops incl. parent + CVC platforms), `CVC` `180s` interchange, `06:00–23:00`, `6/10 min` cadence |
| Pedestrian Routing (Valhalla OSM) | **PASS** | Uses Valhalla street graph (`valhalla_osm_pedestrian`) rather than straight-line (e.g. `212 m` straight -> `587 m` with stairs/footpaths) |
| Multimodal Journey Planner (OTP 2.11) | **PASS** | All `6` OD corridors and all `7` mode combinations routed; `Mumbai` / `(0,0)` rejected cleanly at bounds guard |
| Location Search & Proximity | **PASS** | All `9` landmarks resolved (`31–433 m` to nearest stop); `nearby-stops` central Pune runs in `634–682 ms`; `"London"` rejected |
| Fare Engine (PMPML + Pune Metro) | **PASS** | `11` verified PMPML stages (`2025-06-01` + `2026-11-01` senior), `28×28` Metro matrix (Token & NCMC -10%), unverified tiers stay `UNVERIFIED` |
| Gemini AI Assistant | **PARTIAL** | `14/14` `/api/ai/chat` + live function calling passed (`0` key leaks); primary `gemini-3.8-flash` / `3.7-flash` currently `429` quota-exhausted and automatically cool down to `gemini-3.5-flash-lite` |
| Map Layers & Visual Rendering | **PASS** | `73` MapLibre layers in correct order (`metro < routes < stops < sel < pb-journey`); `689/689` route shapes match stops (`<466 m` max vertex drift) |
| Responsive UI (10 Viewports `320px–1920px`) | **PASS** | `0 px` horizontal overflow across all 10 viewports; `320px–390px` header pill clipping fixed and re-verified |
| PWA & Offline Shell | **PARTIAL** | Manifest, 4 icons (`200`), SW (`pmpml-v2`), offline shell reload & `/data/` caching pass; vector map tiles remain online-dependent |
| Security & Validation | **PASS** | `0` API key/IMEI leaks across `17` HTTP assets & APIs; `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `400/404` checks, rate limits, `117 MB` RSS |

---

## B–L. Detailed Results Summary

See [`../PRODUCTION_READINESS_REPORT.md`](../PRODUCTION_READINESS_REPORT.md) and [`../AUDIT_REPORT.md`](../AUDIT_REPORT.md) for the subsequent remediation changelog, Docker container verification, and regression test evidence.
