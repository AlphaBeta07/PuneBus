# PMPML Live Data Provider Investigation

**Verification Date:** `2026-11-30T21:38:14+05:30`  
**Policy:** Strictly genuine Pune / Pimpri-Chinchwad GPS data only. Respect authentication, access controls, and rate limits. Never bypass credentials and never fabricate or substitute Chennai/Bengaluru/Mumbai vehicle coordinates.

---

## Candidate Source Audit Matrix

| Provider Name | Official Documentation | Endpoint / Integration Method | Auth Requirements | HTTP Status (`2026-11-30 21:38 IST`) | Actual GPS Timestamp | Fresh Pune Vehicles | Update Frequency | Access Restrictions & Notes |
|---|---|---|---|---|---|---:|---|---|
| **Reclaim City PMPML Web Live (`reclaim_pmpml_live`)** | [maps.reclaim.city/pmpml/](https://maps.reclaim.city/pmpml/) | `GET https://maps.reclaim.city/pmpml/live/vehicles.json` (`fmt: 2` JSON) | None (public CORS GET) | **`200 OK`** (`212,622 B`, `CF-Cache-Status: REVALIDATED`) | **`2026-11-29T09:29:22+05:30`** (feed `t = 1795924795`, `2026-11-29 09:29:55 IST`) | **`0` / 1,250** (`1,250` valid Pune bbox `[18.177..18.892, 73.408..74.431]`, all ~36h stale) | Historically `30s` cycle (`cycle: 30`); **currently paused** | Original page HTML (`Last-Modified: 28 Nov 2026 05:01:36 GMT`) displays `#tracker-offline`: *"Live bus tracking is temporarily offline and will be available shortly."* Other Reclaim endpoints on same server (`mumbai`, `mapsv2`, `bengaluru`, and Pune `incidents.json`/`speeds.json`/`dwell.json`) are updating today (`2026-11-30`). |
| **Reclaim City `/pune/live` Alias** | [maps.reclaim.city/pune/](https://maps.reclaim.city/pune/) | `GET https://maps.reclaim.city/pune/live/vehicles.json` | None | **`200 OK`** | **`2026-11-29T09:29:22+05:30`** | **`0` / 1,250** | Paused (identical file `ETag: W/"dn7e7hh96pl04k26"`) | Alias serving identical paused snapshot as `/pmpml/live/vehicles.json`. |
| **Reclaim City GTFS-Realtime (`/pune/rt`, `/pmpml/rt`)** | [api.reclaim.city/docs](https://api.reclaim.city/docs), [feeds.json](https://maps.reclaim.city/gtfs/feeds.json), [India_GTFS/maharashtra/README.md](https://github.com/reclaimchennai/India_GTFS/blob/main/maharashtra/README.md) | `GET .../pune/rt/vehicle_positions.pb`, `.../pmpml/rt/vehicle_positions.pb` | None | **`404 Not Found`** | None | **`0`** | Not hosted for Pune | Reclaim hosts 11 live GTFS-RT networks (`mumbai`, `mtc`, `bengaluru`, `delhi`, etc.); `pune` in `feeds.json` has `realtime: null` (static GTFS only: `689` routes, `7,011` stops, `9,738` trips). |
| **Chartr / Apli-PMPML Route & Bus API (`chartr_pmpml`)** | [croyla/pmpml-gtfs (`api-doc.yaml`)](https://github.com/croyla/pmpml-gtfs/blob/main/api-doc.yaml), [Apli-PMPML App](https://play.google.com/store/apps/details?id=in.chartr.pmpml) | `POST https://prod-pmpml-routesapi.chartr.in/nearby-buses`, `POST .../buses-on-route` | `bearerAuth` (HTTP Bearer) & `x-api-key` header (`401 authorization failed` documented) | Root `/`: **`200 OK`**; `/nearby-buses` & `/buses-on-route`: **`404 Not Found`**; `schedule-api.chartr.in/schedules/pune/`: **`404 Not Found`** | Historical OpenAPI spec example from **`2024-10-29`** (`timestamp: 1730193874`); no live public response | **`0`** publicly | Private app backend (`~15–30s`) | Public endpoints in 2024 `api-doc.yaml` return `404` or require authorized Chartr/PMPML operator gateway access. `ChartrProvider` implemented across 5 Pune/PCMC coverage hubs waiting cleanly on `PUNEBUS_CHARTR_BASE_URL` + `API_KEY` / `BEARER_TOKEN`. |
| **Official PMPML / Google Cloud ITMS GTFS-Realtime (`aplipmpml_gtfs_rt`)** | [PMPML Google Cloud ITMS Announcement](https://pmpml.org/), GTFS-RT 2.0 spec | Standard `VehiclePositions` + `TripUpdates` (`.pb` or `.json`) | Authorized partner feed URL & API/bearer headers | Private partner-only | Unavailable publicly | **`0`** publicly | Real-time OBU telemetry (`15–30s` partner feed) | PMPML ingests bus OBU GPS into Google Cloud / partner channels (used by Google Maps and Apli-PMPML), with no open public self-serve developer portal. `ApliPMPMLProvider` implemented and ready for `PUNEBUS_GTFS_RT_VEHICLE_URL` + headers. |
| **Pune Metro (Maha Metro)** | [punemetrorail.org](https://www.punemetrorail.org/) | Static GTFS constructed from official timings/stations (`06:00–23:00`, Purple & Aqua lines) | No public live train telemetry portal | Website `200 OK`; no GTFS-RT URL published | Static schedule only | **`0`** live (`28` active stations, schedule-routed) | Static schedule | Maha Metro publishes station/fare tables without a public train-position API. |
| **PMPML Corporate Portal (`pmpml.org`) & Community Trackers (`blrtransit.com`, `buskosh.app`)** | [pmpml.org](https://pmpml.org/), [blrtransit.com](https://blrtransit.com/), [buskosh.app](https://buskosh.app/) | Static websites / timetables | None | `pmpml.org/`: `200`; `pmpml.org/api`: **`404`**; `blrtransit.com/pmpml`: **`404`** | None | **`0`** | Static | No public live vehicle GPS API available. |

---

## Summary Conclusion

1. **All public Pune/PMPML endpoints currently return `0` fresh vehicles.**
2. **Reclaim City (`reclaim_pmpml_live`)** previously ingested PMPML live data (~1,250 buses covering `[18.17774..18.89198, 73.40808..74.43086]`) until **29 Nov 2026 09:29:55 IST**, and explicitly posted `#tracker-offline` (*"Live bus tracking is temporarily offline and will be available shortly"*) while Chartr's old `/nearby-buses` & `/buses-on-route` routes return `404` and Reclaim's other cities (`mumbai`, `mtc`, `bengaluru`) continue streaming normally.
3. **Why PuneBus remains completely functional:** Static PMPML bus routes (`689` variants, `4,214` / `7,011` stops), Pune Metro (`28` active stations across Purple & Aqua lines), OSM street walking (`OTP 2.11` + `Valhalla`), official verified bus & metro fares, and PuneBus AI multimodal planning all remain operational, while live status accurately displays **`STALE`** with `Inspect frozen` opt-in inspection of the genuine 29 Nov positions (`844` Standard Non-AC, `406` AC Bus, `40` unmatched).

---

## Required Access / Configuration to Restore Real-Time PMPML Buses

Once authorized access or Reclaim's upstream feed is available, configure environment variables with zero code changes:

- **Option 1 — Reclaim City Upstream Resumption:** Automatic zero-config recovery (`ReclaimProvider`) as soon as `https://maps.reclaim.city/pmpml/live/vehicles.json` updates its timestamp within `PUNEBUS_FRESH_THRESHOLD_S` (`180s`).
- **Option 2 — Authorized PMPML GTFS-Realtime Partner Access:** Obtain an agency/partner GTFS-Realtime feed from **PMPML ITMS / Pune Smart City / Google Cloud Transit partner channel** and set:
  ```env
  PUNEBUS_GTFS_RT_VEHICLE_URL=https://<authorized-host>/vehicle_positions.pb
  PUNEBUS_GTFS_RT_TRIP_URL=https://<authorized-host>/trip_updates.pb
  PUNEBUS_GTFS_RT_HEADERS_JSON={"Authorization":"Bearer <token>"}
  ```
- **Option 3 — Authorized Apli-PMPML / Chartr API Gateway Credentials:** Obtain authorized API Gateway base URL + `x-api-key` or `Authorization: Bearer` credentials from **PMPML / Chartr** and set:
  ```env
  PUNEBUS_CHARTR_BASE_URL=https://<authorized-chartr-gateway>
  PUNEBUS_CHARTR_API_KEY=<authorized-key>
  PUNEBUS_CHARTR_BEARER_TOKEN=<authorized-token>
  ```
