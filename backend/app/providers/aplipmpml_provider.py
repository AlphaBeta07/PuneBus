"""Apli-PMPML / Authorized GTFS-Realtime provider adapter.

Activated only when authorized `PUNEBUS_GTFS_RT_VEHICLE_URL` (and optional `PUNEBUS_GTFS_RT_TRIP_URL` /
`PUNEBUS_GTFS_RT_HEADERS_JSON`) environment variables are provided and return verified Pune GPS fixes.
Supports both standard GTFS-Realtime Protocol Buffers (`.pb`) and JSON feeds.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from backend.app.providers.base_provider import (
    BaseLiveProvider,
    FRESH_FEED_S,
    MAX_FIX_AGE_S,
    TripUpdateRecord,
    VehicleObservation,
    parse_epoch_seconds,
)

LOGGER = logging.getLogger("punebus.live")


class ApliPMPMLProvider(BaseLiveProvider):
    name = "aplipmpml_gtfs_rt"
    requires_auth = True

    def __init__(
        self,
        vehicle_url: Optional[str] = None,
        trip_url: Optional[str] = None,
        headers_json: Optional[str] = None,
        timeout: float = 8.0,
        min_poll_interval_s: float = 15.0,
    ):
        super().__init__(timeout=timeout, min_poll_interval_s=min_poll_interval_s)
        self.vehicle_url = (vehicle_url or os.environ.get("PUNEBUS_GTFS_RT_VEHICLE_URL") or "").strip()
        self.trip_url = (trip_url or os.environ.get("PUNEBUS_GTFS_RT_TRIP_URL") or "").strip()
        raw_hdrs = headers_json or os.environ.get("PUNEBUS_GTFS_RT_HEADERS_JSON") or ""
        try:
            self.extra_headers: Dict[str, str] = json.loads(raw_hdrs) if raw_hdrs else {}
        except Exception:
            self.extra_headers = {}
        if not self.vehicle_url:
            self.last_error = "PUNEBUS_GTFS_RT_VEHICLE_URL not configured (authorized partner feed required)"

    def is_configured(self) -> bool:
        return bool(self.vehicle_url)

    def get_vehicle_positions(self) -> Optional[Dict[str, Any]]:
        if not self.is_configured():
            self.active = False
            return None
        now = time.time()
        if now < self.backoff_until:
            return self._cached_raw
        headers = {"User-Agent": "PuneBus/1.0 (+gtfs-rt)", **self.extra_headers}
        self.last_url = self.vehicle_url.split("?")[0]
        try:
            from google.transit import gtfs_realtime_pb2  # type: ignore

            with httpx.Client(timeout=self.timeout, headers=headers) as cli:
                r = cli.get(self.vehicle_url)
            self.last_fetch_epoch = int(now)
            self.last_http_status = r.status_code
            ct = (r.headers.get("content-type") or "").lower()
            self.last_content_type = ct.split(";")[0].strip() or None
            if r.status_code in (401, 403, 404, 429, 500, 502, 503, 504):
                self.active = False
                self.last_error = f"HTTP {r.status_code} from GTFS-RT endpoint"
                self.backoff_until = now + self.backoff_s
                self.backoff_s = min(300.0, self.backoff_s * 2.0)
                return None
            r.raise_for_status()

            obs_list: List[VehicleObservation] = []
            raw_total = 0
            parse_errs = 0
            if "json" in ct:
                data = r.json()
                ft = parse_epoch_seconds((data.get("header") or {}).get("timestamp") or data.get("t"), default=0)
                ents = data.get("entity") or data.get("v") or data.get("data") or []
                raw_total = len(ents)
                for ent in ents:
                    obs = self.normalize_vehicle(ent, ft)
                    if obs:
                        obs_list.append(obs)
                    else:
                        parse_errs += 1
            else:
                feed = gtfs_realtime_pb2.FeedMessage()
                feed.ParseFromString(r.content)
                ft = parse_epoch_seconds(feed.header.timestamp, default=0)
                for ent in feed.entity:
                    if not ent.HasField("vehicle"):
                        continue
                    raw_total += 1
                    obs = self.normalize_vehicle(ent, ft)
                    if obs:
                        obs_list.append(obs)
                    else:
                        parse_errs += 1

            obs_max_ts = max((o.fix_timestamp for o in obs_list if o.fix_timestamp > 0), default=0)
            eff_ts = obs_max_ts or ft
            self.last_raw_count = raw_total
            self.last_parse_errors = parse_errs
            self.last_updated_epoch = eff_ts or None
            age_s = max(0, int(now - eff_ts)) if eff_ts else None
            self.active = bool(obs_list) and age_s is not None and age_s <= FRESH_FEED_S
            self.last_error = f"Feed stale ({age_s}s old)" if (age_s is not None and age_s > FRESH_FEED_S) else None
            self.backoff_s = self.min_poll_interval_s
            LOGGER.info(
                "provider=%s url=%s status=%s content_type=%s received=%d parsed=%d parse_errors=%d feed_age_s=%d",
                self.name, self.last_url, r.status_code, self.last_content_type, raw_total, len(obs_list), parse_errs, age_s,
            )
            self._cached_raw = {
                "t": ft,
                "cycle": 20,
                "source": self.name,
                "raw_count": raw_total,
                "parse_errors": parse_errs,
                "observations": obs_list,
            }
            return self._cached_raw
        except Exception as exc:
            self.active = False
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.backoff_until = now + min(60.0, self.backoff_s)
            self.backoff_s = min(300.0, self.backoff_s * 2.0)
            return None

    def get_trip_updates(self) -> Optional[Dict[str, Any]]:
        if not self.trip_url:
            return None
        headers = {"User-Agent": "PuneBus/1.0 (+gtfs-rt)", **self.extra_headers}
        try:
            from google.transit import gtfs_realtime_pb2  # type: ignore

            with httpx.Client(timeout=self.timeout, headers=headers) as cli:
                r = cli.get(self.trip_url)
            if r.status_code != 200:
                return None
            feed = gtfs_realtime_pb2.FeedMessage()
            feed.ParseFromString(r.content)
            ft = int(feed.header.timestamp or time.time())
            updates: List[TripUpdateRecord] = []
            for ent in feed.entity:
                if not ent.HasField("trip_update"):
                    continue
                tu = ent.trip_update
                stus = []
                for stu in tu.stop_time_update:
                    stus.append({
                        "stop_id": stu.stop_id,
                        "stop_sequence": stu.stop_sequence,
                        "arrival_time": stu.arrival.time if stu.HasField("arrival") else None,
                        "departure_time": stu.departure.time if stu.HasField("departure") else None,
                        "delay": stu.arrival.delay if stu.HasField("arrival") else 0,
                    })
                updates.append(TripUpdateRecord(
                    trip_id=tu.trip.trip_id,
                    route_id=tu.trip.route_id,
                    vehicle_id=tu.vehicle.label or tu.vehicle.id or "",
                    timestamp=int(tu.timestamp or ft),
                    stop_time_updates=stus,
                ))
            return {"t": ft, "source": self.name, "trip_updates": updates}
        except Exception:
            return None

    def normalize_vehicle(self, raw: Any, feed_ts: int) -> Optional[VehicleObservation]:
        from backend.app.providers.base_provider import classify_timestamp_freshness

        try:
            # Handle GTFS-RT protobuf entity
            if hasattr(raw, "vehicle"):
                v = raw.vehicle
                pos = v.position
                vid = str(v.vehicle.label or v.vehicle.id or raw.id or "").strip()
                fix = parse_epoch_seconds(v.timestamp, default=0)
                freshness, age_fix = classify_timestamp_freshness(fix)
                spd_mps = float(pos.speed) if pos.HasField("speed") else None
                return VehicleObservation(
                    vehicle_id=vid,
                    registration=vid,
                    lat=round(float(pos.latitude), 5),
                    lon=round(float(pos.longitude), 5),
                    bearing=int(pos.bearing or 0) % 360,
                    speed_kmh=round(spd_mps * 3.6, 1) if spd_mps is not None else None,
                    route_id=str(v.trip.route_id or "").strip(),
                    route_short_name="",
                    trip_id=str(v.trip.trip_id or "").strip(),
                    stop_sequence=int(v.current_stop_sequence) if v.current_stop_sequence else None,
                    fix_timestamp=fix,
                    position_type="GPS" if freshness == "FRESH" else "STALE",
                    freshness=freshness,
                    fix_age_seconds=age_fix,
                    raw_source=self.name,
                )
            # Handle JSON dict entity / compact row
            if isinstance(raw, dict):
                v = raw.get("vehicle") if isinstance(raw.get("vehicle"), dict) else raw
                pos = v.get("position") if isinstance(v.get("position"), dict) else v
                lat = float(pos["latitude"] if "latitude" in pos else pos["lat"])
                lon_val = pos.get("longitude") if pos.get("longitude") is not None else (pos.get("lon") if pos.get("lon") is not None else pos.get("lng"))
                lon = float(lon_val)
                veh_desc = v.get("vehicle") if isinstance(v.get("vehicle"), dict) else {}
                vid = str(
                    veh_desc.get("label") or veh_desc.get("id") or v.get("vehicle_id") or v.get("vehicleId")
                    or v.get("reg") or v.get("id") or raw.get("id") or ""
                ).strip()
                trp = v.get("trip") if isinstance(v.get("trip"), dict) else {}
                fix = parse_epoch_seconds(v.get("timestamp") or v.get("fix_timestamp") or raw.get("timestamp"), default=0)
                freshness, age_fix = classify_timestamp_freshness(fix)
                brg_v = pos.get("bearing") if pos.get("bearing") is not None else (pos.get("heading") if pos.get("heading") is not None else pos.get("orientation"))
                route_sn = str(v.get("route_short_name") or v.get("route") or v.get("route_no") or "").strip()
                return VehicleObservation(
                    vehicle_id=vid,
                    registration=vid,
                    lat=round(lat, 5),
                    lon=round(lon, 5),
                    bearing=int(float(brg_v or 0)) % 360,
                    route_id=str(trp.get("route_id") or v.get("route_id") or "").strip(),
                    route_short_name=route_sn,
                    trip_id=str(trp.get("trip_id") or v.get("trip_id") or "").strip(),
                    fix_timestamp=fix,
                    position_type="GPS" if freshness == "FRESH" else "STALE",
                    freshness=freshness,
                    fix_age_seconds=age_fix,
                    raw_source=self.name,
                )
        except Exception:
            return None
        return None
