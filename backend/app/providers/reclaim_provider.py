"""Reclaim City PMPML live adapter (`https://maps.reclaim.city/pmpml/live/vehicles.json`).

Note verified on 2026-11-30:
- `feeds.json` (`id: "pune"`) does not expose `/pune/rt/*.pb` (returns 404).
- `maps.reclaim.city/pmpml/live/vehicles.json` serves real Pune fleet positions in `fmt: 2`.
- Respects HTTP ETag / Last-Modified headers, rate limits (>=15s cooldown), and exponential backoff.
- Never reports `active=True` as healthy online if the upstream snapshot timestamp is stale (>180s).
"""

from __future__ import annotations

import logging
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


class ReclaimProvider(BaseLiveProvider):
    name = "reclaim_pmpml_live"
    requires_auth = False

    def __init__(
        self,
        base_url: str = "https://maps.reclaim.city/pmpml/live",
        timeout: float = 8.0,
        min_poll_interval_s: float = 15.0,
    ):
        super().__init__(timeout=timeout, min_poll_interval_s=min_poll_interval_s)
        self.base_url = base_url.rstrip("/")

    def is_configured(self) -> bool:
        return bool(self.base_url)

    def get_vehicle_positions(self) -> Optional[Dict[str, Any]]:
        now = time.time()
        if now < self.backoff_until:
            return self._cached_raw
        headers = {"User-Agent": "PuneBus/1.0 (+central-collector)"}
        if self._etag:
            headers["If-None-Match"] = self._etag
        if self._last_modified:
            headers["If-Modified-Since"] = self._last_modified

        url = f"{self.base_url}/vehicles.json"
        self.last_url = url
        try:
            with httpx.Client(timeout=self.timeout, headers=headers) as cli:
                r = cli.get(url, params={"t": int(now // 15)})
            self.last_fetch_epoch = int(now)
            self.last_http_status = r.status_code
            self.last_content_type = (r.headers.get("content-type") or "").split(";")[0].strip() or None
            self.last_cache_headers = {
                k: r.headers.get(k)
                for k in ("date", "last-modified", "etag", "cache-control", "age", "cf-cache-status")
                if r.headers.get(k) is not None
            }

            if r.status_code == 304 and self._cached_raw is not None:
                self.backoff_s = self.min_poll_interval_s
                self.last_error = None
                return self._cached_raw

            if r.status_code in (401, 403, 404, 429, 500, 502, 503, 504):
                self.active = False
                self.last_error = f"HTTP {r.status_code} from {url}"
                self.backoff_until = now + self.backoff_s
                self.backoff_s = min(300.0, self.backoff_s * 2.0)
                LOGGER.warning("provider=%s url=%s status=%s err=%s", self.name, url, r.status_code, self.last_error)
                return None

            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict) or not isinstance(data.get("v"), list):
                self.active = False
                self.last_error = "Malformed JSON schema: expected {t, v: [...]}"
                return None

            if r.headers.get("etag"):
                self._etag = r.headers["etag"]
            if r.headers.get("last-modified"):
                self._last_modified = r.headers["last-modified"]

            ft = parse_epoch_seconds(data.get("t"), default=0)
            self.last_updated_epoch = ft or None
            self.backoff_s = self.min_poll_interval_s
            self.backoff_until = 0.0

            obs_list: List[VehicleObservation] = []
            parse_errs = 0
            for row in data["v"]:
                obs = self.normalize_vehicle(row, ft)
                if obs is not None:
                    obs_list.append(obs)
                else:
                    parse_errs += 1
            self.last_raw_count = len(data["v"])
            self.last_parse_errors = parse_errs

            obs_max_ts = max((o.fix_timestamp for o in obs_list if o.fix_timestamp > 0), default=0)
            eff_ts = obs_max_ts or ft
            self.last_updated_epoch = eff_ts or None
            age_s = max(0, int(now - eff_ts)) if eff_ts else None
            self.active = bool(obs_list) and age_s is not None and age_s <= FRESH_FEED_S
            if age_s is None:
                self.last_error = "Feed timestamp missing"
            elif age_s > FRESH_FEED_S:
                self.last_error = f"Upstream reclaim_pmpml_live snapshot stale ({age_s}s old)"
            else:
                self.last_error = None

            LOGGER.info(
                "provider=%s url=%s status=%s content_type=%s cache=%s received=%d parsed=%d parse_errors=%d feed_age_s=%s",
                self.name, url, r.status_code, self.last_content_type,
                self.last_cache_headers.get("cf-cache-status"), len(data["v"]), len(obs_list), parse_errs, age_s,
            )

            self._cached_raw = {
                "t": ft,
                "cycle": int(data.get("cycle") or 30),
                "polled": int(data.get("polled") or len(obs_list)),
                "fmt": int(data.get("fmt") or 2),
                "source": self.name,
                "raw_count": len(data["v"]),
                "parse_errors": parse_errs,
                "observations": obs_list,
                "raw_v": data["v"],
            }
            return self._cached_raw
        except Exception as exc:
            self.active = False
            self.last_fetch_epoch = int(now)
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.backoff_until = now + min(60.0, self.backoff_s)
            self.backoff_s = min(300.0, self.backoff_s * 2.0)
            LOGGER.warning("provider=%s url=%s err=%s", self.name, url, self.last_error)
            return None

    def get_trip_updates(self) -> Optional[Dict[str, Any]]:
        # Maps ETA pairs embedded in fmt:2 rows or /pmpml/rt/trip_updates.pb (404 as of 2026-11-30)
        return None

    def fetch_aux(self, kind: str) -> Optional[Dict[str, Any]]:
        if kind not in ("speeds", "dwell", "incidents"):
            return None
        try:
            with httpx.Client(timeout=self.timeout, headers={"User-Agent": "PuneBus/1.0"}) as cli:
                r = cli.get(f"{self.base_url}/{kind}.json")
            if r.status_code == 200:
                return r.json()
        except Exception:
            return None
        return None

    def normalize_vehicle(self, raw: Any, feed_ts: int) -> Optional[VehicleObservation]:
        from backend.app.providers.base_provider import classify_timestamp_freshness

        if not isinstance(raw, list) or len(raw) < 6:
            return None
        reg = str(raw[0] or "").strip()
        rc_raw = str(raw[1] or "").strip()
        sn_clean = rc_raw[2:] if rc_raw.lower().startswith("c:") else rc_raw
        try:
            lat = float(raw[2])
            lon = float(raw[3])
            brg = int(float(raw[4] or 0))
        except (TypeError, ValueError):
            return None
        fix = parse_epoch_seconds(raw[5], default=0)
        fl_raw = str(raw[6] or "") if len(raw) > 6 else ""
        is_ac = "a" in fl_raw
        etas: List[int] = []
        if len(raw) > 7 and isinstance(raw[7], list):
            for x in raw[7]:
                try:
                    etas.append(int(x))
                except (TypeError, ValueError):
                    pass
        freshness, age_fix = classify_timestamp_freshness(fix)
        pos_type = "GPS" if freshness == "FRESH" else "STALE"
        return VehicleObservation(
            vehicle_id=reg,
            registration=reg,
            lat=round(lat, 5),
            lon=round(lon, 5),
            bearing=brg % 360,
            route_id=rc_raw,
            route_short_name=sn_clean.strip(),
            trip_id="",
            fix_timestamp=fix,
            ac=is_ac,
            flags="a" if is_ac else "",
            eta_pairs=etas,
            position_type=pos_type,
            freshness=freshness,
            fix_age_seconds=age_fix,
            raw_source=self.name,
        )
