"""Verified cache fallback provider (never emits synthetic, Chennai, Bengaluru, or expired data)."""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

from backend.app.providers.base_provider import (
    BaseLiveProvider,
    DELAYED_MAX_S,
    VehicleObservation,
    classify_timestamp_freshness,
    parse_epoch_seconds,
)


class FallbackProvider(BaseLiveProvider):
    name = "verified_cache_fallback"
    requires_auth = False

    def __init__(self, vehicles_json_path: str):
        super().__init__(timeout=1.0, min_poll_interval_s=5.0)
        self.vehicles_json_path = vehicles_json_path

    def is_configured(self) -> bool:
        return os.path.exists(self.vehicles_json_path)

    def get_vehicle_positions(self) -> Optional[Dict[str, Any]]:
        if not self.is_configured():
            self.active = False
            self.last_error = "No verified local snapshot cached"
            return None
        try:
            with open(self.vehicles_json_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:
            self.active = False
            self.last_error = f"Cache read error: {exc}"
            return None

        now = time.time()
        ft = int(data.get("t") or 0)
        rows = data.get("v") or []
        self.last_fetch_epoch = int(now)
        self.last_updated_epoch = ft or None
        if not rows or not ft:
            self.active = False
            self.last_error = "Cached snapshot contains 0 vehicles"
            return None

        age_s = max(0, int(now - ft))
        if age_s > DELAYED_MAX_S:
            self.active = False
            self.last_error = f"Cached snapshot expired ({age_s}s old > {DELAYED_MAX_S}s limit)"
            return None

        obs_list: List[VehicleObservation] = []
        for row in rows:
            obs = self.normalize_vehicle(row, ft)
            if obs:
                obs_list.append(obs)
        self.active = False  # cached fallback is delayed/readonly, never primary online
        self.last_error = f"Serving delayed verified cache ({age_s}s old)"
        return {
            "t": ft,
            "cycle": int(data.get("cycle") or 30),
            "source": self.name,
            "raw_count": len(rows),
            "observations": obs_list,
            "raw_v": rows,
        }

    def get_trip_updates(self) -> Optional[Dict[str, Any]]:
        return None

    def normalize_vehicle(self, raw: Any, feed_ts: int) -> Optional[VehicleObservation]:
        if not isinstance(raw, list) or len(raw) < 6:
            return None
        try:
            reg = str(raw[0] or "").strip()
            rc = str(raw[1] or "").strip()
            sn_clean = rc[2:] if rc.lower().startswith("c:") else rc
            fix = parse_epoch_seconds(raw[5], default=0)
            freshness, age_fix = classify_timestamp_freshness(fix)
            fl = str(raw[6] or "") if len(raw) > 6 else ""
            etas = [int(x) for x in raw[7]] if len(raw) > 7 and isinstance(raw[7], list) else []
            return VehicleObservation(
                vehicle_id=reg,
                registration=reg,
                lat=round(float(raw[2]), 5),
                lon=round(float(raw[3]), 5),
                bearing=int(float(raw[4] or 0)) % 360,
                route_id=rc,
                route_short_name=sn_clean,
                fix_timestamp=fix,
                ac="a" in fl,
                flags="a" if "a" in fl else "",
                eta_pairs=etas,
                position_type="STALE",
                freshness=freshness,
                fix_age_seconds=age_fix,
                raw_source=self.name,
            )
        except Exception:
            return None
