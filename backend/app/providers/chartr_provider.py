"""Chartr PMPML API provider adapter (`croyla/pmpml-gtfs/api-doc.yaml` contract).

Only becomes active when authorized operator credentials (`PUNEBUS_CHARTR_API_KEY` or
`PUNEBUS_CHARTR_BEARER_TOKEN`) and base URL (`PUNEBUS_CHARTR_BASE_URL`) are explicitly provided.
Respects 401/403/404 responses and never attempts to bypass authentication.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from backend.app.providers.base_provider import (
    BaseLiveProvider,
    FRESH_FEED_S,
    MAX_FIX_AGE_S,
    VehicleObservation,
    parse_epoch_seconds,
)

LOGGER = logging.getLogger("punebus.live")


DEFAULT_PUNE_CENTERS = [
    (18.5204, 73.8567),  # Central Pune / Deccan / Shivajinagar
    (18.6298, 73.7997),  # Pimpri-Chinchwad (PCMC)
    (18.5913, 73.7389),  # Hinjawadi IT Park
    (18.4475, 73.8585),  # Katraj / South Pune
    (18.5250, 73.9350),  # Hadapsar / Magarpatta / East Pune
]


class ChartrProvider(BaseLiveProvider):
    name = "chartr_pmpml"
    requires_auth = True

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        bearer_token: Optional[str] = None,
        centers: Optional[List[List[float]]] = None,
        timeout: float = 8.0,
        min_poll_interval_s: float = 20.0,
    ):
        super().__init__(timeout=timeout, min_poll_interval_s=min_poll_interval_s)
        self.base_url = (base_url or os.environ.get("PUNEBUS_CHARTR_BASE_URL") or "").strip().rstrip("/")
        self.api_key = (api_key or os.environ.get("PUNEBUS_CHARTR_API_KEY") or "").strip()
        self.bearer_token = (bearer_token or os.environ.get("PUNEBUS_CHARTR_BEARER_TOKEN") or "").strip()
        if centers:
            self.centers = [(float(c[0]), float(c[1])) for c in centers]
        else:
            raw_c = os.environ.get("PUNEBUS_CHARTR_CENTERS_JSON", "").strip()
            try:
                import json
                parsed = json.loads(raw_c) if raw_c else None
                self.centers = [(float(c[0]), float(c[1])) for c in parsed] if parsed else list(DEFAULT_PUNE_CENTERS)
            except Exception:
                self.centers = list(DEFAULT_PUNE_CENTERS)
        if not self.is_configured():
            self.last_error = "Chartr PMPML credentials/base URL not configured"

    def is_configured(self) -> bool:
        return bool(self.base_url and (self.api_key or self.bearer_token))

    def get_vehicle_positions(self) -> Optional[Dict[str, Any]]:
        if not self.is_configured():
            self.active = False
            return None
        now = time.time()
        if now < self.backoff_until:
            return self._cached_raw
        headers = {"User-Agent": "PuneBus/1.0"}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"

        url = f"{self.base_url}/nearby-buses"
        self.last_url = url
        try:
            dedup: Dict[str, VehicleObservation] = {}
            raw_total = 0
            parse_errs = 0
            with httpx.Client(timeout=self.timeout, headers=headers) as cli:
                for la, lo in self.centers:
                    r = cli.post(url, json={"device_id": "", "lat": la, "lon": lo})
                    self.last_fetch_epoch = int(now)
                    self.last_http_status = r.status_code
                    self.last_content_type = (r.headers.get("content-type") or "").split(";")[0].strip() or None
                    if r.status_code in (401, 403, 404, 429, 500, 502, 503, 504):
                        self.active = False
                        self.last_error = f"HTTP {r.status_code} from {url}"
                        self.backoff_until = now + self.backoff_s
                        self.backoff_s = min(300.0, self.backoff_s * 2.0)
                        return None
                    r.raise_for_status()
                    body = r.json() or {}
                    raw_list = body.get("data") or []
                    if not isinstance(raw_list, list):
                        self.active = False
                        self.last_error = "Unexpected Chartr payload structure"
                        return None
                    raw_total += len(raw_list)
                    for item in raw_list:
                        obs = self.normalize_vehicle(item, int(now))
                        if obs:
                            prev = dedup.get(obs.vehicle_id)
                            if prev is None or obs.fix_timestamp > prev.fix_timestamp:
                                dedup[obs.vehicle_id] = obs
                        else:
                            parse_errs += 1

            obs_list = list(dedup.values())
            max_ts = max((o.fix_timestamp for o in obs_list if o.fix_timestamp > 0), default=0)
            raw_list = obs_list  # keep downstream length consistent

            self.last_raw_count = len(raw_list)
            self.last_parse_errors = parse_errs
            ft = max_ts or 0
            self.last_updated_epoch = ft or None
            age_s = max(0, int(now - ft)) if ft else None
            self.active = bool(obs_list) and age_s is not None and age_s <= FRESH_FEED_S
            self.last_error = (f"Feed stale ({age_s}s old)" if (age_s is not None and age_s > FRESH_FEED_S) else None)
            self.backoff_s = self.min_poll_interval_s
            LOGGER.info(
                "provider=%s url=%s status=%s content_type=%s received=%d parsed=%d parse_errors=%d feed_age_s=%s",
                self.name, url, r.status_code, self.last_content_type, len(raw_list), len(obs_list), parse_errs, age_s,
            )
            self._cached_raw = {
                "t": ft,
                "cycle": 30,
                "source": self.name,
                "raw_count": len(raw_list),
                "parse_errors": parse_errs,
                "observations": obs_list,
            }
            return self._cached_raw
        except Exception as exc:
            self.active = False
            self.last_fetch_epoch = int(now)
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.backoff_until = now + min(60.0, self.backoff_s)
            self.backoff_s = min(300.0, self.backoff_s * 2.0)
            return None

    def get_trip_updates(self) -> Optional[Dict[str, Any]]:
        return None

    def normalize_vehicle(self, raw: Any, feed_ts: int) -> Optional[VehicleObservation]:
        from backend.app.providers.base_provider import classify_timestamp_freshness

        if not isinstance(raw, dict):
            return None
        try:
            vid = str(raw.get("id") or raw.get("vehicle_id") or raw.get("vehicleId") or raw.get("reg") or "").strip()
            lat = float(raw.get("lat") if raw.get("lat") is not None else raw["latitude"])
            lon_v = raw.get("lon") if raw.get("lon") is not None else (raw.get("lng") if raw.get("lng") is not None else raw["longitude"])
            lon = float(lon_v)
            brg = int(float(raw.get("orientation") or raw.get("bearing") or raw.get("heading") or 0)) % 360
            fix = parse_epoch_seconds(raw.get("timestamp") or raw.get("fix_timestamp"), default=0)
            ac_raw = raw.get("ac")
            ac = ac_raw is True or str(ac_raw or "").lower() in ("ac", "true", "1", "yes")
            route_id = str(raw.get("route_id") or "").strip()
            route_sn = str(raw.get("route") or raw.get("route_short_name") or raw.get("route_desc") or "").strip()
            freshness, age_fix = classify_timestamp_freshness(fix)
            return VehicleObservation(
                vehicle_id=vid,
                registration=vid,
                lat=round(lat, 5),
                lon=round(lon, 5),
                bearing=brg,
                route_id=route_id,
                route_short_name=route_sn,
                fix_timestamp=fix,
                ac=ac,
                flags="a" if ac else "",
                position_type="GPS" if freshness == "FRESH" else "STALE",
                freshness=freshness,
                fix_age_seconds=age_fix,
                raw_source=self.name,
            )
        except Exception:
            return None
