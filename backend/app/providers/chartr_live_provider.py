"""Public Chartr PMPML Live Web provider (https://pmpml-live-web.chartr.in/api/buses)."""
from __future__ import annotations

import json
import logging
import math
import os
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from backend.app.providers.base_provider import (
    BaseLiveProvider,
    FRESH_FEED_S,
    VehicleObservation,
    classify_timestamp_freshness,
    parse_epoch_seconds,
)

logger = logging.getLogger("punebus.providers.chartr_live")

DEFAULT_CHARTR_LIVE_URL = "https://pmpml-live-web.chartr.in/api/buses"


def _safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        out = float(val)
        return out if math.isfinite(out) else None
    except (TypeError, ValueError):
        return None


def _safe_bearing(val: Any) -> int:
    num = _safe_float(val)
    if num is None:
        return 0
    return int(round(num)) % 360


class ChartrLiveProvider(BaseLiveProvider):
    """Consume live Pune PMPML bus positions from Chartr's public web dashboard backend.

    https://pmpml-live-web.chartr.in/ serves a live Leaflet map backed by
    GET https://pmpml-live-web.chartr.in/api/buses without partner credentials.
    Cross-origin browser XHR does not include Access-Control-Allow-Origin headers,
    so PuneBus fetches the public endpoint server-side with polite rate limiting.
    """

    name = "chartr_live_web"
    requires_auth = False

    def __init__(
        self,
        url: Optional[str] = None,
        timeout_s: float = 12.0,
        min_poll_interval_s: Optional[float] = None,
    ):
        super().__init__()
        self.url = (
            url
            if url is not None
            else os.environ.get("PUNEBUS_CHARTR_LIVE_URL", DEFAULT_CHARTR_LIVE_URL)
        ).strip()
        self.disabled = os.environ.get("PUNEBUS_DISABLE_CHARTR_LIVE", "0") == "1"
        self.timeout_s = float(timeout_s)
        if min_poll_interval_s is not None:
            self.min_poll_interval_s = float(min_poll_interval_s)
        else:
            env_poll = os.environ.get("PUNEBUS_CHARTR_LIVE_MIN_POLL_S", "10")
            self.min_poll_interval_s = max(0.0, float(env_poll or 10.0))
        self.last_url = self.url
        self._last_request_epoch: float = 0.0
        self._cached_records: Optional[List[Dict[str, Any]]] = None

    def is_configured(self) -> bool:
        return (not self.disabled) and bool(self.url)

    def get_trip_updates(self) -> Optional[Dict[str, Any]]:
        # Chartr /api/buses returns live positions and assigned route_id/route labels;
        # no standalone GTFS-Realtime TripUpdate feed is exposed on the web backend.
        return None

    def _fetch_raw_json(self) -> Optional[Any]:
        now = time.time()
        if now < self.backoff_until:
            return None

        self.last_url = self.url
        self.last_fetch_epoch = int(now)
        req = urllib.request.Request(
            self.url,
            headers={
                "User-Agent": "PuneBus/1.0 (+local-multimodal-planner)",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                self.last_http_status = int(getattr(resp, "status", 200) or 200)
                self.last_content_type = str(resp.headers.get("Content-Type") or "")
                self.last_cache_headers = {
                    k.lower(): str(resp.headers.get(k))
                    for k in ("Date", "Cache-Control", "X-Cache", "ETag", "Last-Modified")
                    if resp.headers.get(k)
                }
                raw_bytes = resp.read()
            payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            self.backoff_s = 0
            self.backoff_until = 0.0
            self._last_request_epoch = time.time()
            self.last_error = None
            return payload
        except urllib.error.HTTPError as exc:
            self.last_http_status = int(exc.code)
            self.last_error = f"HTTP {exc.code} from chartr_live_web"
            self.active = False
            self.backoff_s = min(300, max(15, (self.backoff_s or 15) * 2))
            self.backoff_until = time.time() + self.backoff_s
            logger.warning("chartr_live_web HTTP error status=%s backoff=%ss", exc.code, self.backoff_s)
            return None
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            self.last_http_status = 0
            self.last_error = f"Fetch/parse failure: {type(exc).__name__}"
            self.active = False
            self.backoff_s = min(300, max(15, (self.backoff_s or 15) * 2))
            self.backoff_until = time.time() + self.backoff_s
            logger.warning("chartr_live_web request failed err=%s backoff=%ss", self.last_error, self.backoff_s)
            return None

    def normalize_vehicle(self, raw: Dict[str, Any], feed_ts: int) -> Optional[VehicleObservation]:
        if not isinstance(raw, dict):
            return None
        lat = _safe_float(raw.get("lat"))
        lon = _safe_float(raw.get("lon"))
        if lat is None or lon is None or (lat == 0.0 and lon == 0.0):
            return None

        vid = str(raw.get("id") or raw.get("vehicle_id") or "").strip()
        if not vid:
            return None

        # Never fabricate a current timestamp if upstream omitted or corrupted it.
        fix_ts = parse_epoch_seconds(raw.get("timestamp"), default=0)
        freshness, fix_age = classify_timestamp_freshness(fix_ts, now_ts=feed_ts)
        if freshness == "FRESH":
            pos_type = "GPS"
        elif freshness == "DELAYED":
            pos_type = "DELAYED"
        else:
            pos_type = "STALE"

        ac_flag = str(raw.get("ac") or "").strip().lower() == "ac"
        near_depot = bool(raw.get("near_depot"))
        flags = ("a" if ac_flag else "") + ("p" if near_depot else "")

        route_id = str(raw.get("route_id") or "").strip()
        route_short_name = str(raw.get("route") or "").strip()
        bearing = _safe_bearing(raw.get("orientation"))

        return VehicleObservation(
            vehicle_id=vid,
            registration=vid,
            lat=lat,
            lon=lon,
            bearing=bearing,
            speed_kmh=None,
            route_id=route_id,
            route_short_name=route_short_name,
            trip_id="",
            stop_sequence=None,
            fix_timestamp=fix_ts,
            ac=ac_flag,
            flags=flags,
            eta_pairs=[],
            position_type=pos_type,
            freshness=freshness,
            fix_age_seconds=fix_age,
            raw_source=self.name,
        )

    def get_vehicle_positions(self) -> Optional[Dict[str, Any]]:
        if not self.is_configured():
            return None

        now_f = time.time()
        now = int(now_f)
        if self._cached_records is not None and (now_f - self._last_request_epoch) < self.min_poll_interval_s:
            records = self._cached_records
        else:
            payload = self._fetch_raw_json()
            if payload is None:
                return None
            if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                records = payload["data"]
            elif isinstance(payload, list):
                records = payload
            else:
                self.last_error = "Unexpected JSON structure from chartr_live_web"
                self.active = False
                return None
            self._cached_records = records

        observations: List[VehicleObservation] = []
        parse_errors = 0
        max_fix_ts = 0
        for rec in records:
            obs = self.normalize_vehicle(rec, now)
            if obs is None:
                parse_errors += 1
                continue
            if obs.fix_timestamp > max_fix_ts:
                max_fix_ts = obs.fix_timestamp
            observations.append(obs)

        self.last_raw_count = len(records)
        self.last_parse_errors = parse_errors
        self.last_updated_epoch = max_fix_ts
        age_s = (now - max_fix_ts) if max_fix_ts > 0 else None
        self.active = bool(observations) and age_s is not None and age_s <= FRESH_FEED_S
        if not observations:
            self.last_error = "chartr_live_web returned 0 valid vehicle records"
        elif age_s is None or age_s > FRESH_FEED_S:
            self.last_error = f"chartr_live_web feed aged ({age_s}s > {FRESH_FEED_S}s)" if age_s is not None else "chartr_live_web missing vehicle fix timestamps"
        else:
            self.last_error = None

        logger.info(
            "chartr_live_web status=%s received=%d normalized=%d parse_errs=%d max_fix_ts=%d",
            self.last_http_status,
            len(records),
            len(observations),
            parse_errors,
            max_fix_ts,
        )

        return {
            "provider": self.name,
            "t": now,
            "upstream_t": max_fix_ts,
            "raw_count": len(records),
            "parse_errors": parse_errors,
            "observations": observations,
            "cache_headers": dict(self.last_cache_headers),
        }
