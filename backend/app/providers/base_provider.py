"""Base interfaces and canonical schemas for PuneBus PMPML live data providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import datetime as dt
import os
import time
from typing import Any, Dict, List, Optional, Tuple

# Greater Pune / PMRDA valid GPS enclosure (reject out-of-city Chennai/Bengaluru fixtures)
PUNE_LAT_MIN, PUNE_LAT_MAX = 18.05, 18.95
PUNE_LON_MIN, PUNE_LON_MAX = 73.35, 74.55

def _env_int(name: str, default: int, lo: int = 10, hi: int = 86400) -> int:
    try:
        return max(lo, min(hi, int(os.environ.get(name, str(default)))))
    except Exception:
        return default


FRESH_THRESHOLD_S = _env_int("PUNEBUS_FRESH_THRESHOLD_S", _env_int("PUNEBUS_FRESH_FEED_S", 180))
DELAYED_THRESHOLD_S = _env_int("PUNEBUS_DELAYED_THRESHOLD_S", _env_int("PUNEBUS_DELAYED_MAX_S", 1800))
FRESH_FEED_S = FRESH_THRESHOLD_S
DELAYED_MAX_S = DELAYED_THRESHOLD_S
MAX_FIX_AGE_S = _env_int("PUNEBUS_MAX_FIX_AGE_S", 300)


def parse_epoch_seconds(val: Any, default: int = 0) -> int:
    """Parse seconds, millisecond epochs, or ISO-8601 strings into UNIX epoch seconds. Never uses now()."""
    if val is None or val == "":
        return default
    if isinstance(val, (int, float)):
        v = float(val)
        if v <= 0:
            return default
        if v > 1e11:  # normalize milliseconds -> seconds
            v /= 1000.0
        return int(v)
    s = str(val).strip()
    if not s:
        return default
    try:
        v = float(s)
        if v <= 0:
            return default
        if v > 1e11:
            v /= 1000.0
        return int(v)
    except ValueError:
        pass
    try:
        iso = s.replace("Z", "+00:00")
        parsed = dt.datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
        return int(parsed.timestamp())
    except Exception:
        return default


def classify_timestamp_freshness(
    fix_ts: Optional[int],
    now_ts: Optional[float] = None,
    fresh_threshold_s: Optional[int] = None,
    delayed_threshold_s: Optional[int] = None,
) -> Tuple[str, Optional[int]]:
    """Classify an individual GPS timestamp strictly against now_ts without fabricating current time."""
    now_val = time.time() if now_ts is None else now_ts
    fresh_s = FRESH_THRESHOLD_S if fresh_threshold_s is None else fresh_threshold_s
    delayed_s = DELAYED_THRESHOLD_S if delayed_threshold_s is None else delayed_threshold_s
    if not fix_ts or int(fix_ts) <= 0 or int(fix_ts) > int(now_val) + 600:
        return "UNKNOWN", None
    age = max(0, int(now_val - int(fix_ts)))
    if age <= fresh_s:
        return "FRESH", age
    if age <= delayed_s:
        return "DELAYED", age
    return "STALE", age


def in_pune_bbox(lat: Optional[float], lon: Optional[float]) -> bool:
    if lat is None or lon is None:
        return False
    try:
        la = float(lat)
        lo = float(lon)
    except (TypeError, ValueError):
        return False
    return (PUNE_LAT_MIN <= la <= PUNE_LAT_MAX) and (PUNE_LON_MIN <= lo <= PUNE_LON_MAX)


@dataclass
class VehicleObservation:
    vehicle_id: str
    registration: str
    lat: float
    lon: float
    bearing: int = 0
    speed_kmh: Optional[float] = None
    route_id: str = ""
    route_short_name: str = ""
    trip_id: str = ""
    stop_sequence: Optional[int] = None
    fix_timestamp: int = 0
    ac: bool = False
    flags: str = ""
    eta_pairs: List[int] = field(default_factory=list)
    position_type: str = "GPS"  # GPS | INTERPOLATED | STALE
    freshness: str = "UNKNOWN"  # FRESH | DELAYED | STALE | UNKNOWN
    fix_age_seconds: Optional[int] = None
    raw_source: str = ""


@dataclass
class TripUpdateRecord:
    trip_id: str
    route_id: str = ""
    vehicle_id: str = ""
    timestamp: int = 0
    stop_time_updates: List[Dict[str, Any]] = field(default_factory=list)


class BaseLiveProvider(ABC):
    """Modular adapter contract for PMPML real-time feeds."""

    name: str = "base"
    requires_auth: bool = False

    def __init__(self, timeout: float = 8.0, min_poll_interval_s: float = 15.0):
        self.timeout = timeout
        self.min_poll_interval_s = min_poll_interval_s
        self.last_fetch_epoch: Optional[int] = None
        self.last_updated_epoch: Optional[int] = None
        self.last_http_status: Optional[int] = None
        self.last_content_type: Optional[str] = None
        self.last_url: Optional[str] = None
        self.last_raw_count: int = 0
        self.last_parse_errors: int = 0
        self.last_cache_headers: Dict[str, Any] = {}
        self.last_error: Optional[str] = None
        self.active: bool = False
        self.backoff_until: float = 0.0
        self.backoff_s: float = min_poll_interval_s
        self._etag: Optional[str] = None
        self._last_modified: Optional[str] = None
        self._cached_raw: Optional[Dict[str, Any]] = None

    @abstractmethod
    def is_configured(self) -> bool:
        """Whether this provider has required endpoints/credentials configured."""

    @abstractmethod
    def get_vehicle_positions(self) -> Optional[Dict[str, Any]]:
        """Fetch raw/normalized snapshot `{t, cycle, v_obs, ...}` or None if unavailable."""

    @abstractmethod
    def get_trip_updates(self) -> Optional[Dict[str, Any]]:
        """Fetch GTFS-RT / provider trip updates or None if unsupported."""

    @abstractmethod
    def normalize_vehicle(self, raw: Any, feed_ts: int) -> Optional[VehicleObservation]:
        """Convert provider record into VehicleObservation without inventing missing route/trip fields."""

    def validate_vehicle(self, obs: Optional[VehicleObservation], feed_ts: int, now_ts: Optional[float] = None) -> TupleResult:  # type: ignore[name-defined]
        now_val = time.time() if now_ts is None else now_ts
        if obs is None:
            return False, "unparseable_record"
        if not obs.vehicle_id and not obs.registration:
            return False, "missing_vehicle_id"
        if not in_pune_bbox(obs.lat, obs.lon):
            return False, "outside_pune_bbox"
        if obs.fix_timestamp <= 0 or obs.fix_timestamp > int(now_val) + 600:
            return False, "unknown_freshness"
        return True, "ok"

    def get_last_updated(self) -> Optional[int]:
        return self.last_updated_epoch

    def get_provider_status(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "configured": self.is_configured(),
            "requires_auth": self.requires_auth,
            "active": self.active,
            "provider_url": self.last_url,
            "last_http_status": self.last_http_status,
            "content_type": self.last_content_type,
            "raw_count": self.last_raw_count,
            "parse_errors": self.last_parse_errors,
            "last_fetch_epoch": self.last_fetch_epoch,
            "last_updated_epoch": self.last_updated_epoch,
            "cache_headers": self.last_cache_headers,
            "error": self.last_error,
        }


TupleResult = Any
