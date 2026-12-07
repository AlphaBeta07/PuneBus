#!/usr/bin/env python3
"""Centralized PuneBus PMPML live GPS collector, validator, GTFS matcher & health tracker.

Uses modular adapters from `backend.app.providers`:
1. ApliPMPMLProvider (`PUNEBUS_GTFS_RT_VEHICLE_URL` + optional `TRIP_URL`)
2. ChartrProvider (`PUNEBUS_CHARTR_BASE_URL` + authorized `API_KEY` / `BEARER_TOKEN`)
3. ReclaimProvider (`https://maps.reclaim.city/pmpml/live/vehicles.json`)
4. FallbackProvider (local `web/live/vehicles.json` ONLY if verified & not expired <= 1800s)

Status rules (never infers `online` from HTTP 200 alone; checks actual vehicle timestamps):
- `online`:  Fresh feed (<=180s), recent vehicle fixes (<=300s), all valid vehicles matched.
- `partial`: Fresh feed (<=180s), >0 valid Pune vehicles, but incomplete (unmatched routes or rejected records).
- `delayed`: Valid Pune observations exist, but feed/latest vehicle timestamp is 181s..1800s old (frozen STALE).
- `offline`: No usable live observations available, offline_mode=True, or upstream snapshot expired (>1800s).
"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import io
import json
import logging
import math
import os
import re
import sys
import threading
import time
import zipfile
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "server", "eta_stage"))

import nowcast_pune  # noqa: E402
from backend.app.providers import (  # noqa: E402
    ApliPMPMLProvider,
    ChartrLiveProvider,
    ChartrProvider,
    DELAYED_MAX_S,
    DELAYED_THRESHOLD_S,
    FRESH_FEED_S,
    FRESH_THRESHOLD_S,
    FallbackProvider,
    MAX_FIX_AGE_S,
    ReclaimProvider,
    VehicleObservation,
    classify_timestamp_freshness,
    in_pune_bbox,
)
from backend.app.providers.base_provider import parse_epoch_seconds  # noqa: E402

LOGGER = logging.getLogger("punebus.live")

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
EARTH_K = 111320.0
POLL_COOLDOWN_S = 15


def _iso_ist(ts: Optional[int]) -> Optional[str]:
    if not ts or ts <= 0:
        return None
    return dt.datetime.fromtimestamp(int(ts), IST).isoformat()


class PuneRouteMatcher:
    """Matches GPS/GTFS-RT vehicles against PMPML GTFS (`routes.txt`, `trips.txt`, `stops.txt`, `stop_times.txt`, `shapes.txt`, `calendar*.txt`)."""

    def __init__(self, data_dir: str, gtfs_zip_path: Optional[str] = None):
        self.route_stops: Dict[str, Any] = {}
        self.stop_dist: Dict[str, List[int]] = {}
        self.by_sn: Dict[str, List[str]] = collections.defaultdict(list)
        self.by_sn_compact: Dict[str, List[str]] = collections.defaultdict(list)
        self.ids: Dict[str, List[str]] = {}
        self.ll: Dict[str, List[Tuple[float, float]]] = {}

        # Full GTFS index tables loaded from bus.zip / pmpml_gtfs.zip
        self.gtfs_routes: Dict[str, Dict[str, str]] = {}
        self.gtfs_trips: Dict[str, Dict[str, str]] = {}
        self.gtfs_stops: Dict[str, Tuple[str, float, float]] = {}
        self.gtfs_trip_stops: Dict[str, List[Tuple[int, str]]] = {}
        self.gtfs_calendar: Dict[str, Dict[str, Any]] = {}
        self.gtfs_cal_dates: Dict[str, Dict[str, int]] = collections.defaultdict(dict)

        rs_p = os.path.join(data_dir, "route_stops.json")
        sd_p = os.path.join(data_dir, "stop_dist.json")
        if os.path.exists(rs_p):
            with open(rs_p, encoding="utf-8") as fh:
                self.route_stops = json.load(fh)
            for code, entry in self.route_stops.items():
                sn = str(entry.get("sn") or "").strip().upper()
                self.by_sn[sn].append(code)
                compact = re.sub(r"[^A-Z0-9]+", "", sn)
                if compact:
                    self.by_sn_compact[compact].append(code)
                stops = ((entry.get("d") or [{}])[0]).get("s") or []
                self.ids[code] = [str(s[0]) for s in stops]
                self.ll[code] = [(float(s[2]), float(s[3])) for s in stops]
        if os.path.exists(sd_p):
            with open(sd_p, encoding="utf-8") as fh:
                self.stop_dist = json.load(fh)

        # Load core GTFS zip directly for trip_id + calendar validation
        zpath = gtfs_zip_path or os.path.join(os.path.dirname(data_dir.rstrip("/\\")), "..", "data", "bus.zip")
        if not os.path.exists(zpath):
            zpath = os.path.join(ROOT, "data", "bus.zip")
        if os.path.exists(zpath):
            self._load_gtfs_zip(zpath)

    def _load_gtfs_zip(self, zpath: str) -> None:
        try:
            with zipfile.ZipFile(zpath) as z:
                names = set(z.namelist())
                if "routes.txt" in names:
                    for r in csv.DictReader(io.StringIO(z.read("routes.txt").decode("utf-8", errors="ignore"))):
                        self.gtfs_routes[r["route_id"]] = r
                if "trips.txt" in names:
                    for t in csv.DictReader(io.StringIO(z.read("trips.txt").decode("utf-8", errors="ignore"))):
                        self.gtfs_trips[t["trip_id"]] = t
                if "stops.txt" in names:
                    for s in csv.DictReader(io.StringIO(z.read("stops.txt").decode("utf-8", errors="ignore"))):
                        try:
                            self.gtfs_stops[s["stop_id"]] = (s["stop_name"], float(s["stop_lat"]), float(s["stop_lon"]))
                        except Exception:
                            pass
                if "calendar.txt" in names:
                    for c in csv.DictReader(io.StringIO(z.read("calendar.txt").decode("utf-8", errors="ignore"))):
                        self.gtfs_calendar[c["service_id"]] = c
                if "calendar_dates.txt" in names:
                    for cd in csv.DictReader(io.StringIO(z.read("calendar_dates.txt").decode("utf-8", errors="ignore"))):
                        self.gtfs_cal_dates[cd["service_id"]][cd["date"]] = int(cd.get("exception_type") or 0)
        except Exception:
            pass

    def active_service_ids(self, yyyymmdd: Optional[str] = None) -> Set[str]:
        if not yyyymmdd:
            now_ist = dt.datetime.now(IST)
            yyyymmdd = now_ist.strftime("%Y%m%d")
            wd_idx = now_ist.weekday()
        else:
            wd_idx = dt.datetime.strptime(yyyymmdd, "%Y%m%d").weekday()
        day_cols = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        wd_col = day_cols[wd_idx]

        active: Set[str] = set()
        for sid, row in self.gtfs_calendar.items():
            if row.get("start_date", "") <= yyyymmdd <= row.get("end_date", "99999999"):
                if str(row.get(wd_col, "0")) == "1":
                    active.add(sid)
        for sid, dates in self.gtfs_cal_dates.items():
            if yyyymmdd in dates:
                if dates[yyyymmdd] == 1:
                    active.add(sid)
                elif dates[yyyymmdd] == 2:
                    active.discard(sid)
        return active

    def match_vehicle(
        self,
        route_raw: str,
        trip_id: str,
        lat: float,
        lon: float,
        short_hint: str = "",
    ) -> Dict[str, Any]:
        """Resolve incoming GPS observation against GTFS trips & routes without fabricating unknown routes."""
        tid = (trip_id or "").strip()
        if tid and tid in self.gtfs_trips:
            trp = self.gtfs_trips[tid]
            rid = trp["route_id"]
            gtfs_r = self.gtfs_routes.get(rid, {})
            sn = gtfs_r.get("route_short_name") or short_hint or rid
            return {
                "matched": True,
                "match_method": "gtfs_trip_id",
                "code": rid if rid in self.route_stops else self.match_code(sn, lat, lon) or rid,
                "route_id": rid,
                "route_short_name": sn,
                "trip_id": tid,
                "direction_id": trp.get("direction_id"),
                "shape_id": trp.get("shape_id"),
                "service_id": trp.get("service_id"),
            }

        raw_key = str(route_raw or "").strip()
        cleaned_key = raw_key[2:] if raw_key.lower().startswith("c:") else raw_key
        if cleaned_key:
            code = self.match_code(cleaned_key, lat, lon)
            if code:
                entry = self.route_stops.get(code, {})
                gtfs_r = self.gtfs_routes.get(code, {})
                sn = entry.get("sn") or gtfs_r.get("route_short_name") or cleaned_key
                return {
                    "matched": True,
                    "match_method": "gtfs_route",
                    "code": code,
                    "route_id": code,
                    "route_short_name": sn,
                    "trip_id": "",
                    "direction_id": None,
                    "shape_id": None,
                    "service_id": None,
                }

        if short_hint:
            hint_clean = short_hint[2:] if short_hint.lower().startswith("c:") else short_hint
            code = self.match_code(hint_clean, lat, lon)
            if code:
                entry = self.route_stops.get(code, {})
                return {
                    "matched": True,
                    "match_method": "gtfs_short_name",
                    "code": code,
                    "route_id": code,
                    "route_short_name": entry.get("sn") or hint_clean,
                    "trip_id": "",
                    "direction_id": None,
                    "shape_id": None,
                    "service_id": None,
                }

        return {
            "matched": False,
            "match_method": "unmatched",
            "code": "",
            "route_id": "",
            "route_short_name": "",
            "trip_id": "",
            "direction_id": None,
            "shape_id": None,
            "service_id": None,
        }

    def match_code(self, raw_code: str, lat: float, lon: float) -> Optional[str]:
        c = str(raw_code or "").strip()
        if c.lower().startswith("c:"):
            c = c[2:].strip()
        if not c:
            return None
        if c in self.route_stops:
            return c
        norm = c.upper()
        for suffix in ("UP", "DOWN"):
            if norm.endswith(suffix) and norm[:-len(suffix)] in self.by_sn:
                norm = norm[:-len(suffix)]
        cands = self.by_sn.get(norm)
        if not cands:
            compact = re.sub(r"[^A-Z0-9]+", "", norm)
            cands = self.by_sn_compact.get(compact)
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0]
        best_c, best_d = cands[0], float("inf")
        for cand in cands:
            proj = self.project(cand, lat, lon)
            if proj and proj[2] < best_d:
                best_d, best_c = proj[2], cand
        return best_c

    def project(self, code: str, lat: float, lon: float) -> Optional[Tuple[float, int, float]]:
        """Project (lat, lon) onto ordered stop chords -> (s_obs_m, k_next, offset_m)."""
        ll = self.ll.get(code)
        ds = self.stop_dist.get(code)
        if not ll or not ds or len(ll) != len(ds) or len(ll) < 2:
            return None
        cx = math.cos(math.radians(lat)) * EARTH_K
        best = None
        for i in range(len(ll) - 1):
            (ay, ax), (by, bx) = ll[i], ll[i + 1]
            vx, vy = (bx - ax) * cx, (by - ay) * EARTH_K
            px, py = (lon - ax) * cx, (lat - ay) * EARTH_K
            l2 = vx * vx + vy * vy
            t = max(0.0, min(1.0, (px * vx + py * vy) / l2)) if l2 else 0.0
            off = math.hypot(px - t * vx, py - t * vy)
            if best is None or off < best[2]:
                s_obs = ds[i] + t * (ds[i + 1] - ds[i])
                best = (s_obs, i + 1, off)
        return best


class PuneLiveCollector:
    """Centralized collector orchestrating verified providers, GTFS matching & atomic live feed publication."""

    def __init__(
        self,
        data_dir: str,
        live_dir: str,
        archive_dir: str,
        offline_mode: Optional[bool] = None,
    ):
        self.data_dir = data_dir
        self.live_dir = live_dir
        self.archive_dir = archive_dir
        self.offline_mode = (
            offline_mode if offline_mode is not None
            else os.environ.get("PUNEBUS_OFFLINE", "0") == "1"
        )
        os.makedirs(self.live_dir, exist_ok=True)
        os.makedirs(self.archive_dir, exist_ok=True)

        self.matcher = PuneRouteMatcher(data_dir)
        self.model = nowcast_pune.PuneNowcastModel(
            model_path=os.path.join(archive_dir, "model.json"),
            speeds_path=os.path.join(live_dir, "speeds.json"),
            dwell_path=os.path.join(live_dir, "dwell.json"),
        )
        self.pace = nowcast_pune.Pace()

        self.aplipmpml_provider = ApliPMPMLProvider()
        self.chartr_provider = ChartrProvider()
        self.chartr_live_provider = ChartrLiveProvider()
        self.reclaim_provider = ReclaimProvider()
        self.fallback_provider = FallbackProvider(os.path.join(self.live_dir, "vehicles.json"))
        self.providers = [
            self.aplipmpml_provider,
            self.chartr_provider,
            self.chartr_live_provider,
            self.reclaim_provider,
        ]

        self.fresh_threshold_s = FRESH_THRESHOLD_S
        self.delayed_threshold_s = DELAYED_THRESHOLD_S
        self._poll_lock = threading.Lock()
        self.last_poll_at = 0.0
        self.last_obs: Dict[str, Tuple[str, int, Optional[float], Optional[int]]] = {}
        self.last_trip_updates: Dict[str, Any] = {"t": 0, "provider": None, "trip_updates": [], "error": None}
        self._last_stale_rows: List[List[Any]] = []
        self._last_stale_objects: List[Dict[str, Any]] = []
        self.last_snap: Optional[Dict[str, Any]] = self._read_cached_vehicles()

        now = time.time()
        v0 = (self.last_snap or {}).get("v") or []
        ft0 = int((self.last_snap or {}).get("upstream_t") or ((self.last_snap or {}).get("t") if v0 else 0) or 0)
        age0 = int(now - ft0) if ft0 else None
        usable0 = bool(v0) and age0 is not None and age0 <= self.delayed_threshold_s
        status0 = ("online" if age0 <= self.fresh_threshold_s else "delayed") if usable0 else "offline"

        self.last_status: Dict[str, Any] = self._build_status_payload(
            provider=(self.last_snap or {}).get("source") if v0 else None,
            status=status0,
            last_successful_fetch=ft0 if usable0 else None,
            last_vehicle_timestamp=ft0 or None,
            vehicles_received=len(v0),
            valid_coordinates=len(v0) if usable0 else 0,
            fresh_vehicles=len(v0) if (usable0 and status0 == "online") else 0,
            delayed_vehicles=len(v0) if (usable0 and status0 == "delayed") else 0,
            stale_vehicles=0,
            unknown_freshness_vehicles=0,
            vehicles_matched=sum(1 for r in v0 if len(r) > 1 and r[1]) if usable0 else 0,
            rendered_vehicles=len(v0) if usable0 else 0,
            rejected_bbox=0,
            rejected_stale=0,
            eta_basis_counts={},
            error=None if usable0 else ("Offline mode enabled" if self.offline_mode else "No usable live vehicle feed"),
            feed_age_seconds=age0,
        )

    def _build_status_payload(
        self,
        provider: Optional[str],
        status: str,
        last_successful_fetch: Optional[int],
        last_vehicle_timestamp: Optional[int],
        vehicles_received: int,
        valid_coordinates: int,
        fresh_vehicles: int,
        delayed_vehicles: int,
        stale_vehicles: int,
        unknown_freshness_vehicles: int,
        vehicles_matched: int,
        rendered_vehicles: int,
        rejected_bbox: int,
        rejected_stale: int,
        eta_basis_counts: Dict[str, int],
        error: Optional[str],
        feed_age_seconds: Optional[int],
        rejected_parse: int = 0,
        gtfs_matched_total: Optional[int] = None,
        status_reason: Optional[str] = None,
    ) -> Dict[str, Any]:
        return {
            # Required Section 7 diagnostic API schema
            "provider": provider,
            "status": status,
            "records_received": vehicles_received,
            "valid_coordinates": valid_coordinates,
            "fresh_vehicles": fresh_vehicles,
            "delayed_vehicles": delayed_vehicles,
            "stale_vehicles": stale_vehicles,
            "unknown_freshness_vehicles": unknown_freshness_vehicles,
            "matched_vehicles": vehicles_matched,
            "rendered_vehicles": rendered_vehicles,
            "feed_age_seconds": feed_age_seconds,
            "last_successful_fetch": _iso_ist(last_successful_fetch),
            "last_gps_update": _iso_ist(last_vehicle_timestamp),
            "error": error,
            "status_reason": status_reason,
            # Legacy & extended operational counters
            "last_vehicle_timestamp": _iso_ist(last_vehicle_timestamp),
            "vehicles_received": vehicles_received,
            "vehicles_valid": valid_coordinates,
            "vehicles_matched": vehicles_matched,
            "gtfs_matched_total": gtfs_matched_total if gtfs_matched_total is not None else vehicles_matched,
            "last_poll_epoch": last_successful_fetch,
            "feed_timestamp": last_vehicle_timestamp or 0,
            "vehicles_raw": vehicles_received,
            "vehicles_in_bbox": valid_coordinates,
            "vehicles_unmatched": max(0, rendered_vehicles - vehicles_matched),
            "rejected_bbox": rejected_bbox,
            "rejected_stale": rejected_stale,
            "rejected_parse": rejected_parse,
            "thresholds": {
                "fresh_seconds": self.fresh_threshold_s,
                "delayed_seconds": self.delayed_threshold_s,
            },
            "eta_basis_counts": eta_basis_counts,
            "eta_stage": nowcast_pune.check_ml_stage_readiness(self.archive_dir),
            "providers": [p.get_provider_status() for p in (*self.providers, self.fallback_provider)],
        }

    def get_vehicles_payload(self, include_stale: bool = False) -> Dict[str, Any]:
        """Return active normalized vehicles, optionally including frozen stale records for explicit inspection."""
        snap = self.last_snap
        if snap is None:
            snap = self.poll_once(force=False)
        if not include_stale or not self._last_stale_rows:
            return snap
        combined_rows = list(snap.get("v") or []) + list(self._last_stale_rows)
        combined_objs = list(snap.get("vehicles") or []) + list(self._last_stale_objects)
        return {
            **snap,
            "polled": len(combined_rows),
            "includes_stale": True,
            "v": combined_rows,
            "vehicles": combined_objs,
        }

    def _read_cached_vehicles(self) -> Optional[Dict[str, Any]]:
        vp = os.path.join(self.live_dir, "vehicles.json")
        if os.path.exists(vp):
            try:
                with open(vp, encoding="utf-8") as fh:
                    return json.load(fh)
            except Exception:
                return None
        return None

    def _write_atomic(self, filename: str, obj: Dict[str, Any]) -> None:
        if self.offline_mode and filename == "vehicles.json" and obj.get("source") == "offline_mode":
            pass
        path = os.path.join(self.live_dir, filename)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)

    def _normalize_and_enrich(self, raw: Dict[str, Any], provider_name: str, write_disk: bool = True) -> Dict[str, Any]:
        now = time.time()
        ft = parse_epoch_seconds(raw.get("t"), default=0)
        obs_in: List[VehicleObservation] = list(raw.get("observations") or [])
        rejected_parse = int(raw.get("parse_errors") or 0)

        # Accept legacy raw['v'] list format seamlessly (used in unit tests & cached fmt:2)
        if not obs_in and isinstance(raw.get("v"), list):
            for row in raw["v"]:
                if not isinstance(row, list) or len(row) < 6:
                    rejected_parse += 1
                    continue
                reg = str(row[0] or "").strip()
                rc_raw = str(row[1] or "").strip()
                sn_clean = rc_raw[2:] if rc_raw.lower().startswith("c:") else rc_raw
                try:
                    lat = float(row[2])
                    lon = float(row[3])
                    brg = int(float(row[4] or 0))
                except (TypeError, ValueError):
                    rejected_parse += 1
                    continue
                fix = parse_epoch_seconds(row[5], default=0)
                fl_raw = str(row[6] or "")
                upstream_eta = [int(x) for x in row[7]] if len(row) > 7 and isinstance(row[7], list) else []
                freshness, age_fix = classify_timestamp_freshness(fix, now, self.fresh_threshold_s, self.delayed_threshold_s)
                obs_in.append(VehicleObservation(
                    vehicle_id=reg,
                    registration=reg,
                    lat=lat,
                    lon=lon,
                    bearing=brg,
                    route_id=rc_raw,
                    route_short_name=sn_clean.strip(),
                    fix_timestamp=fix,
                    ac=("a" in fl_raw),
                    flags=("a" if "a" in fl_raw else ""),
                    eta_pairs=upstream_eta,
                    position_type="GPS" if freshness == "FRESH" else "STALE",
                    freshness=freshness,
                    fix_age_seconds=age_fix,
                    raw_source=provider_name,
                ))

        raw_count = int(raw.get("raw_count") or len(raw.get("v") or []) or len(obs_in))
        dedup_by_id: Dict[str, VehicleObservation] = {}
        rejected_bbox = 0

        for obs in obs_in:
            if not obs.registration or not in_pune_bbox(obs.lat, obs.lon):
                rejected_bbox += 1
                continue
            prev_o = dedup_by_id.get(obs.vehicle_id)
            if prev_o is None or obs.fix_timestamp > prev_o.fix_timestamp:
                dedup_by_id[obs.vehicle_id] = obs

        valid_obs = list(dedup_by_id.values())
        valid_coords_count = len(valid_obs)
        valid_ts_list = [o.fix_timestamp for o in valid_obs if 0 < o.fix_timestamp <= int(now) + 600]
        max_fix_ts = max(valid_ts_list, default=(ft if ft > 0 else 0))
        feed_age_s = max(0, int(now - max_fix_ts)) if max_fix_ts > 0 else None

        active_rows: List[List[Any]] = []
        active_objects: List[Dict[str, Any]] = []
        stale_rows: List[List[Any]] = []
        stale_objects: List[Dict[str, Any]] = []
        basis_counts = collections.Counter()
        obs_records = []
        speed_records = []

        fresh_count = 0
        delayed_count = 0
        stale_count = 0
        unknown_count = 0
        matched_live = 0
        matched_all = 0

        for obs in valid_obs:
            freshness, fix_age = classify_timestamp_freshness(
                obs.fix_timestamp, now, self.fresh_threshold_s, self.delayed_threshold_s
            )
            if freshness == "FRESH":
                fresh_count += 1
            elif freshness == "DELAYED":
                delayed_count += 1
            elif freshness == "STALE":
                stale_count += 1
            else:
                unknown_count += 1

            match = self.matcher.match_vehicle(obs.route_id, obs.trip_id, obs.lat, obs.lon, obs.route_short_name)
            if match["matched"]:
                matched_all += 1
            out_code = match["code"]
            out_sn = match["route_short_name"]

            is_live_usable = freshness in ("FRESH", "DELAYED")
            if is_live_usable and match["matched"]:
                matched_live += 1

            eta_out = list(obs.eta_pairs) if freshness == "FRESH" else []
            eta_basis = "LIVE_GPS" if eta_out else "NONE"
            proj = self.matcher.project(out_code, obs.lat, obs.lon) if out_code else None
            if freshness == "FRESH" and not eta_out and proj and proj[2] <= 180.0:
                s_obs, k_next, _off = proj
                ids = self.matcher.ids.get(out_code) or []
                ds = self.matcher.stop_dist.get(out_code) or []
                pred_flat, nc_basis = self.model.predict_stops(ids, ds, s_obs, obs.fix_timestamp, k_next, pace=self.pace.get(obs.registration), max_stops=8)
                if pred_flat:
                    eta_out = pred_flat
                    eta_basis = nc_basis

            if is_live_usable:
                basis_counts[eta_basis] += 1

            is_frozen = freshness != "FRESH"
            pos_type = "STALE" if is_frozen else ("INTERPOLATED" if eta_basis == "LIVE_GPS" and eta_out else "GPS")

            # Compact fmt:2 flags: a=AC, s=STALE/frozen, n=unmatched trip/route
            fl_parts = ["a"] if obs.ac else []
            if is_frozen:
                fl_parts.append("s")
            else:
                fl_parts.append("i" if pos_type == "INTERPOLATED" else "g")
            if not match["matched"]:
                fl_parts.append("n")
            fl_str = "".join(fl_parts)

            disp_sn = out_sn if (out_sn and out_sn != out_code) else (obs.route_short_name if not match["matched"] and obs.route_short_name else "")
            row_arr: List[Any] = [obs.registration, out_code, round(obs.lat, 5), round(obs.lon, 5), obs.bearing, obs.fix_timestamp, fl_str, eta_out]
            if disp_sn:
                row_arr.append(disp_sn)

            obj_rec = {
                "vehicle_id": obs.vehicle_id,
                "registration": obs.registration,
                "lat": round(obs.lat, 5),
                "lon": round(obs.lon, 5),
                "bearing": obs.bearing,
                "speed_kmh": obs.speed_kmh,
                "fix_timestamp": obs.fix_timestamp,
                "fix_iso": _iso_ist(obs.fix_timestamp),
                "fix_age_seconds": fix_age,
                "freshness": freshness,
                "position_type": pos_type,
                "ac": obs.ac,
                "route_id": match["route_id"] or None,
                "route_short_name": out_sn or None,
                "reported_route": obs.route_short_name or None,
                "trip_id": match["trip_id"] or None,
                "trip_matched": match["matched"],
                "match_method": match["match_method"],
                "route_unavailable": not match["matched"],
                "eta_basis": eta_basis,
                "eta_stops": len(eta_out) // 2,
            }

            if is_live_usable:
                active_rows.append(row_arr)
                active_objects.append(obj_rec)
                prev = self.last_obs.get(obs.registration)
                k_obs = eta_out[0] if len(eta_out) >= 2 else (proj[1] if proj else None)
                if obs.fix_timestamp > 0 and (not prev or prev[1] < obs.fix_timestamp):
                    obs_records.append({"t": obs.fix_timestamp, "reg": obs.registration, "r": out_code, "la": round(obs.lat, 5), "lo": round(obs.lon, 5), "k": k_obs, "f": fl_str})
                    if out_code and proj and proj[2] <= 120.0 and prev and prev[0] == out_code and prev[2] is not None:
                        dtt = obs.fix_timestamp - prev[1]
                        dd = proj[0] - prev[2]
                        kmh = (dd / dtt * 3.6) if dtt > 0 else 0.0
                        if 45 <= dtt <= 2400 and dd >= 30.0 and 2.0 <= kmh <= 75.0:
                            i0 = max(0, prev[3] if prev[3] is not None else 0)
                            i1 = max(i0, proj[1] - 1)
                            speed_records.append({"t": obs.fix_timestamp, "r": out_code, "i0": i0, "i1": i1, "v": round(kmh, 1), "dt": dtt})
                    self.last_obs[obs.registration] = (out_code, obs.fix_timestamp, proj[0] if proj else None, max(0, (proj[1] - 1)) if proj else None)
            else:
                stale_rows.append(row_arr)
                stale_objects.append(obj_rec)

        if write_disk and obs_records:
            self._append_archive(obs_records, speed_records)

        self._last_stale_rows = stale_rows
        self._last_stale_objects = stale_objects
        rendered_count = len(active_rows)
        rejected_stale = stale_count + unknown_count

        # 5-state classification (Section 6)
        status_reason: Optional[str] = None
        err_msg: Optional[str] = None
        if valid_coords_count == 0 or (fresh_count == 0 and delayed_count == 0 and stale_count == 0):
            status_val = "offline"
            err_msg = "No usable GPS observations (valid coordinates or valid timestamps unavailable)"
            status_reason = err_msg
        elif fresh_count == 0 and delayed_count == 0 and stale_count > 0:
            status_val = "stale"
            err_msg = None  # Provider HTTP response succeeded cleanly, but all observations are stale
            status_reason = (
                f"Upstream {provider_name} snapshot stale ({feed_age_s}s old > {self.delayed_threshold_s}s cutoff); "
                f"{stale_count} stale vehicles withheld from live view."
            )
        elif fresh_count == 0 and delayed_count > 0:
            status_val = "delayed"
            err_msg = None
            status_reason = f"Vehicle fixes delayed ({feed_age_s}s old); displaying {delayed_count} frozen last-known positions"
        elif stale_count > 0 or unknown_count > 0 or delayed_count > 0 or rejected_bbox > 0 or rejected_parse > 0 or matched_live < rendered_count:
            status_val = "partial"
            err_msg = None
            status_reason = (
                f"{fresh_count} fresh, {delayed_count} delayed, {stale_count} stale excluded, "
                f"{unknown_count} unknown-ts excluded, {matched_live}/{rendered_count} matched"
            )
        else:
            status_val = "online"
            err_msg = None
            status_reason = f"All {fresh_count} vehicles verified fresh and GTFS-matched"

        LOGGER.info(
            "live_pipeline provider=%s status=%s records_received=%d valid_coordinates=%d fresh=%d delayed=%d stale=%d unknown_ts=%d matched=%d rendered=%d rejected_bbox=%d rejected_stale=%d parse_errs=%d feed_age_s=%s",
            provider_name, status_val, raw_count, valid_coords_count, fresh_count, delayed_count, stale_count,
            unknown_count, matched_live, rendered_count, rejected_bbox, rejected_stale, rejected_parse, feed_age_s,
        )

        if len(self.last_obs) > 2500:
            obs_cutoff = int(now) - 6 * 3600
            stale_regs = [reg for reg, tup in self.last_obs.items() if tup[1] < obs_cutoff]
            for reg in stale_regs:
                self.last_obs.pop(reg, None)

        snap = {
            "t": max_fix_ts if active_rows else int(now),
            "upstream_t": max_fix_ts,
            "fmt": 2,
            "polled": rendered_count,
            "cycle": int(raw.get("cycle") or 30),
            "source": provider_name,
            "status": status_val,
            "eta_stage": "stage1_2_physics_nowcast",
            "v": active_rows,
            "vehicles": active_objects,
        }
        if write_disk:
            disk_snap = {k: v for k, v in snap.items() if k != "vehicles"}
            self._write_atomic("vehicles.json", disk_snap)

        self.last_snap = snap
        self.last_status = self._build_status_payload(
            provider=provider_name,
            status=status_val,
            last_successful_fetch=int(now),
            last_vehicle_timestamp=max_fix_ts or None,
            vehicles_received=raw_count,
            valid_coordinates=valid_coords_count,
            fresh_vehicles=fresh_count,
            delayed_vehicles=delayed_count,
            stale_vehicles=stale_count,
            unknown_freshness_vehicles=unknown_count,
            vehicles_matched=matched_live,
            rendered_vehicles=rendered_count,
            rejected_bbox=rejected_bbox,
            rejected_stale=rejected_stale,
            rejected_parse=rejected_parse,
            gtfs_matched_total=matched_all,
            eta_basis_counts=dict(basis_counts),
            error=err_msg,
            status_reason=status_reason,
            feed_age_seconds=feed_age_s,
        )
        return snap

    def _append_archive(self, obs_records: List[dict], speed_records: List[dict], max_archive_mb: int = 128) -> None:
        today = dt.datetime.now(IST).date()
        day = today.strftime("%Y-%m-%d")
        for name, recs in (("obs", obs_records), ("speed", speed_records)):
            if recs:
                p = os.path.join(self.archive_dir, f"{name}-{day}.jsonl")
                with open(p, "a", encoding="utf-8") as fh:
                    fh.write("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in recs))
        cutoff_day = (today - dt.timedelta(days=14)).strftime("%Y-%m-%d")
        max_bytes = max(4, int(max_archive_mb)) * 1024 * 1024
        try:
            remaining: List[Tuple[str, str, int]] = []
            for fname in os.listdir(self.archive_dir):
                if fname.endswith(".jsonl") and (fname.startswith("obs-") or fname.startswith("speed-")):
                    fpath = os.path.join(self.archive_dir, fname)
                    fday = fname.split("-", 1)[1].split(".", 1)[0]
                    if len(fday) == 10 and fday < cutoff_day:
                        try:
                            os.remove(fpath)
                        except OSError:
                            pass
                        continue
                    try:
                        remaining.append((fday, fpath, os.path.getsize(fpath)))
                    except OSError:
                        pass
            total_bytes = sum(sz for _, _, sz in remaining)
            if total_bytes > max_bytes:
                # Evict oldest daily archive files first while always preserving today's active logs if possible
                for fday, fpath, sz in sorted(remaining, key=lambda x: (x[0], 0 if os.path.basename(x[1]).startswith("obs-") else 1)):
                    if total_bytes <= max_bytes or fday == day:
                        continue
                    try:
                        os.remove(fpath)
                        total_bytes -= sz
                    except OSError:
                        pass
        except OSError:
            pass

    def poll_once(self, force: bool = False) -> Dict[str, Any]:
        with self._poll_lock:
            now = time.time()
            if not force and now - self.last_poll_at < POLL_COOLDOWN_S and self.last_snap is not None:
                return self.last_snap

            self.last_poll_at = now
            if self.offline_mode:
                self._last_stale_rows = []
                self._last_stale_objects = []
                snap = {"t": int(now), "upstream_t": 0, "fmt": 2, "polled": 0, "cycle": 30, "source": "offline_mode", "status": "offline", "v": [], "vehicles": []}
                self._write_atomic("vehicles.json", {k: v for k, v in snap.items() if k != "vehicles"})
                self.last_snap = snap
                self.last_status = self._build_status_payload(
                    provider=None, status="offline", last_successful_fetch=None, last_vehicle_timestamp=None,
                    vehicles_received=0, valid_coordinates=0, fresh_vehicles=0, delayed_vehicles=0,
                    stale_vehicles=0, unknown_freshness_vehicles=0, vehicles_matched=0, rendered_vehicles=0,
                    rejected_bbox=0, rejected_stale=0, eta_basis_counts={},
                    error="PUNEBUS_OFFLINE=1 offline mode enabled", status_reason="Offline mode enabled", feed_age_seconds=None,
                )
                return snap

            stale_candidate: Optional[Dict[str, Any]] = None
            for prov in self.providers:
                if not prov.is_configured():
                    continue
                raw = prov.get_vehicle_positions()
                if raw and (raw.get("observations") or raw.get("v")):
                    snap = self._normalize_and_enrich(raw, prov.name, write_disk=True)
                    tu = prov.get_trip_updates()
                    if tu:
                        self.last_trip_updates = {
                            "t": tu.get("t") or int(now),
                            "provider": prov.name,
                            "trip_updates": [vars(x) if hasattr(x, "__dict__") else x for x in (tu.get("trip_updates") or [])],
                            "error": None,
                        }
                    if isinstance(prov, ReclaimProvider):
                        for kind in ("speeds", "dwell", "incidents"):
                            aux = prov.fetch_aux(kind)
                            if aux:
                                self._write_atomic(f"{kind}.json", aux)
                        self.model.reload()
                    self.last_poll_at = time.time()
                    if self.last_status["status"] in ("online", "partial", "delayed"):
                        return snap
                    if self.last_status["status"] == "stale" and stale_candidate is None:
                        stale_candidate = {
                            "snap": snap,
                            "status": dict(self.last_status),
                            "stale_rows": list(self._last_stale_rows),
                            "stale_objs": list(self._last_stale_objects),
                        }
                    # Keep stale/offline result cleanly if no alternative configured provider remains
                    if not any(p is not prov and p.is_configured() for p in self.providers):
                        return snap

            # Verified cache fallback (only if genuine <= delayed_threshold_s old)
            fb = self.fallback_provider.get_vehicle_positions()
            if fb and fb.get("observations"):
                res = self._normalize_and_enrich(fb, self.fallback_provider.name, write_disk=False)
                self.last_poll_at = time.time()
                return res

            # If an earlier configured provider returned an honest stale feed, restore it rather than claiming offline
            if stale_candidate is not None:
                snap = stale_candidate["snap"]
                self.last_snap = snap
                self.last_status = stale_candidate["status"]
                self._last_stale_rows = stale_candidate["stale_rows"]
                self._last_stale_objects = stale_candidate["stale_objs"]
                self._write_atomic("vehicles.json", {k: v for k, v in snap.items() if k != "vehicles"})
                self.last_poll_at = time.time()
                return snap

            # Preserve last known upstream error / timestamp when offline
            self._last_stale_rows = []
            self._last_stale_objects = []
            prev_err = self.last_status.get("error") or self.reclaim_provider.last_error or "No authorized fresh PMPML live feed available"
            prev_ft = self.last_status.get("feed_timestamp") or 0
            empty = {"t": int(now), "upstream_t": prev_ft, "fmt": 2, "polled": 0, "cycle": 30, "source": "offline_unavailable", "status": "offline", "v": [], "vehicles": []}
            self._write_atomic("vehicles.json", {k: v for k, v in empty.items() if k != "vehicles"})
            self.last_snap = empty
            self.last_status = self._build_status_payload(
                provider=self.last_status.get("provider"),
                status="offline",
                last_successful_fetch=self.last_status.get("last_poll_epoch"),
                last_vehicle_timestamp=prev_ft or None,
                vehicles_received=self.last_status.get("records_received", 0),
                valid_coordinates=0,
                fresh_vehicles=0,
                delayed_vehicles=0,
                stale_vehicles=0,
                unknown_freshness_vehicles=0,
                vehicles_matched=0,
                rendered_vehicles=0,
                rejected_bbox=self.last_status.get("rejected_bbox", 0),
                rejected_stale=self.last_status.get("rejected_stale", 0),
                eta_basis_counts={},
                error=prev_err,
                status_reason=prev_err,
                feed_age_seconds=self.last_status.get("feed_age_seconds"),
            )
            self.last_poll_at = time.time()
            return empty
