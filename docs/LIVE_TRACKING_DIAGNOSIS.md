# PuneBus Live GPS Freshness & Rendering Diagnosis

**Verification Date:** `2026-11-30T21:16:36+05:30`  
**Scope:** End-to-end investigation of why `reclaim_pmpml_live` returned `received=1250` with `rejected_stale=0`, `feed_age_s=128246`, and `0` rendered buses, plus full backend/frontend repair and E2E verification.

---

## 1. Root Cause of `feed_age_s = 128,834s` & Previous `rejected_stale = 0`

### A. Why `rejected_stale` Previously Reported `0`
- Previously, `PuneLiveCollector._normalize_and_enrich()` checked staleness using `abs(ft - obs.fix_timestamp)` (comparing each vehicle's GPS timestamp against the **feed's own `t` timestamp** rather than current wall-clock time `time.time()`), and providers substituted `feed_ts` / `int(time.time())` when timestamps were missing.
- Because all `1,250` records inside Reclaim's frozen `2026-11-29 09:29:55 IST` snapshot sat within `~243s` of `ft = 1795924795`, `abs(ft - obs.fix_timestamp)` evaluated cleanly even though every observation was **~35.6 hours (`128,246s–128,834s`) behind `now`**.

### B. Investigation of the 1,250 Records (`2026-11-30 21:09 IST`)
Inspected individual records from `https://maps.reclaim.city/pmpml/live/vehicles.json`:
- **Feed timestamp `t`:** `1795924795` (`2026-11-29T09:29:55+05:30`, `age = 128,402s`)
- **Min individual GPS `fix`:** `1795923874` (`2026-11-29T09:14:34+05:30`, `age = 129,323s`)
- **Max individual GPS `fix`:** `1795924762` (`2026-11-29T09:29:22+05:30`, `age = 128,435s`)
- **Age distribution across all 1,250 vehicles:** `0` fresh (`<= 180s`), `0` delayed (`181..1800s`), `1,250` stale (`> 1800s`).
- **Conclusion:** It is a **uniform, static upstream snapshot** paused on `2026-11-29 09:29:55 IST` — NOT a mixture of new and old fixes, and NOT a live feed with an incorrect header clock.
- Sample inspected records:
  - `MH12XM6880` | Route `71` | `18.66089, 73.84839` | brg `16` | `1795924700` (`2026-11-29T09:28:20+05:30`, delta from feed `95s`)
  - `MH12YB3150` | Route `393` | `18.41419, 74.00011` | brg `42` | `1795924650` (`2026-11-29T09:27:30+05:30`, delta `145s`)
  - `MH12XM6568` | Route `327` | `18.45022, 73.91683` | brg `350` | `1795924742` (`2026-11-29T09:29:02+05:30`, delta `53s`)
  - `MH12SX5156` | Route `861` | `18.53122, 73.84448` | brg `26` | `1795924737` (`2026-11-29T09:28:57+05:30`, delta `58s`)

### C. Upstream HTTP & CDN Cache Investigation
| Request | HTTP Status | `Last-Modified` | `ETag` | `CF-Cache-Status` | Finding |
|---|---|---|---|---|---|
| `https://maps.reclaim.city/pmpml/live/vehicles.json` | `200 OK` | `Sun, 29 Nov 2026 03:59:55 GMT` | `W/"dn7e7hh96pl04k26"` | `REVALIDATED` | Revalidated with origin; origin file unchanged since 29 Nov |
| `https://maps.reclaim.city/pmpml/live/vehicles.json?_audit=...` (`Cache-Control: no-cache`) | `200 OK` | `Sun, 29 Nov 2026 03:59:55 GMT` | `W/"dn7e7hh96pl04k26"` | `REVALIDATED` | Byte-identical to unbusted request (`CF-Cache-Status: REVALIDATED` proves origin itself stopped updating, not CDN stall) |
| `https://maps.reclaim.city/pmpml/live/incidents.json` | `200 OK` | `Mon, 30 Nov 2026 15:39:07 GMT` | `W/"dn8npdjpudll35w"` | `REVALIDATED` | Same server still updating incidents live |
| `https://maps.reclaim.city/pmpml/live/speeds.json` | `200 OK` | `Mon, 30 Nov 2026 15:37:12 GMT` | `W/"dn8nnwnwpv9gfjem"` | `REVALIDATED` | Same server still updating speeds live |
| `https://maps.reclaim.city/pune/live/vehicles.json` | `200 OK` | `Sun, 29 Nov 2026 03:59:55 GMT` | `W/"dn7e7hh96pl04k26"` | `HIT` | Alias to identical frozen snapshot |

---

## 2. Observed `/api/live/status` Diagnostic Output (`2026-11-30 21:16 IST`)

```json
{
  "provider": "reclaim_pmpml_live",
  "status": "stale",
  "records_received": 1250,
  "valid_coordinates": 1250,
  "fresh_vehicles": 0,
  "delayed_vehicles": 0,
  "stale_vehicles": 1250,
  "unknown_freshness_vehicles": 0,
  "matched_vehicles": 0,
  "gtfs_matched_total": 1210,
  "rendered_vehicles": 0,
  "feed_age_seconds": 128834,
  "last_successful_fetch": "2026-11-30T21:16:36+05:30",
  "last_gps_update": "2026-11-29T09:29:22+05:30",
  "error": null,
  "status_reason": "Upstream reclaim_pmpml_live snapshot stale (128834s old > 1800s cutoff); 1250 stale vehicles withheld from live view."
}
```

- **Frontend separation of counters (`web/live.js`):**
  - Default `STALE` view keeps `Standard (Non-AC): 0`, `AC Bus: 0`, displays `Stale withheld: 1,250`, and refuses to show 35h-old buses as live moving vehicles.
  - Clicking **`Inspect frozen`** calls `/api/live/vehicles?include_stale=1`, rendering all `1,250` genuine buses (`844` Standard Non-AC, `406` AC Bus, `40` Hide no-trip) strictly frozen (`'s'` flag, zero dead-reckoning animation or motion arrows) with `STALE POSITION` cards — and auto-recovers back to `LIVE` / `PARTIAL` when fresh GPS updates (`fresh_vehicles > 0`) arrive.

---

## 3. Authorized Alternative Source Investigation

- `https://maps.reclaim.city/gtfs/feeds.json` (`id: "pune"`): static GTFS only (`689` routes, `7,011` stops, `9,738` trips), no `realtime` URL (`/pune/rt/*.pb` -> `HTTP 404`).
- `https://prod-pmpml-routesapi.chartr.in`: root `/` returns `HTTP 200`, documented live endpoints (`/nearby-buses`, `/buses-on-route`) return `HTTP 404` without authorized gateway credentials.
- `https://pmpml.org`: `HTTP 200` informational website (`/api` -> `HTTP 404`), no public open GTFS-RT endpoint exposed.
- **Activation path once access is available:**
  - Option A (GTFS-RT): `PUNEBUS_GTFS_RT_VEHICLE_URL` (+ optional `PUNEBUS_GTFS_RT_TRIP_URL`, `PUNEBUS_GTFS_RT_HEADERS_JSON`).
  - Option B (Chartr/Apli-PMPML Gateway): `PUNEBUS_CHARTR_BASE_URL` + `PUNEBUS_CHARTR_API_KEY` / `PUNEBUS_CHARTR_BEARER_TOKEN`.
  - Option C (Automatic): Wait for Reclaim City to resume publishing fresh timestamps on `https://maps.reclaim.city/pmpml/live/vehicles.json`; `PuneLiveCollector` automatically switches from `stale` to `online` / `partial`.
