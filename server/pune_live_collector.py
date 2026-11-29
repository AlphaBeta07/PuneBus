#!/usr/bin/env python3
"""Pune PMPML live telemetry collector, validator, archiver, and speed aggregator.

Pluggable providers in priority order:
1. ReclaimPuneProvider (`https://maps.reclaim.city/pmpml/live/vehicles.json`)
2. GtfsRtPuneProvider (optional `PUNEBUS_GTFS_RT_VEHICLE_URL` + `PUNEBUS_GTFS_RT_TRIP_URL`)
3. VerifiedFallbackProvider (only returns cached real snapshot if fresh <= 180s;
   otherwise returns offline empty state so UI never fabricates live buses)
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import math
import os
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'server', 'eta_stage'))
import nowcast_pune  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
# Pune PMRDA valid coordinate enclosure
PUNE_LAT_MIN, PUNE_LAT_MAX = 18.05, 18.95
PUNE_LON_MIN, PUNE_LON_MAX = 73.35, 74.55
EARTH_K = 111320.0
STALE_FEED_S = 180
MAX_FIX_AGE_S = 300
POLL_COOLDOWN_S = 15


def hav(la1: float, lo1: float, la2: float, lo2: float) -> float:
    p = math.pi / 180.0
    a = (
        math.sin((la2 - la1) * p / 2) ** 2
        + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2
    )
    return 12742000.0 * math.asin(math.sqrt(min(1.0, a)))


def in_pune_bbox(lat: float, lon: float) -> bool:
    return (
        isinstance(lat, (int, float))
        and isinstance(lon, (int, float))
        and PUNE_LAT_MIN <= lat <= PUNE_LAT_MAX
        and PUNE_LON_MIN <= lon <= PUNE_LON_MAX
    )


class PuneRouteMatcher:
    """Matches incoming GPS vehicles against canonical Pune GTFS stops/distances."""

    def __init__(self, data_dir: str):
        self.route_stops: Dict[str, Any] = {}
        self.stop_dist: Dict[str, List[int]] = {}
        self.by_sn: Dict[str, List[str]] = collections.defaultdict(list)
        self.ids: Dict[str, List[str]] = {}
        self.ll: Dict[str, List[Tuple[float, float]]] = {}
        rs_p = os.path.join(data_dir, 'route_stops.json')
        sd_p = os.path.join(data_dir, 'stop_dist.json')
        if os.path.exists(rs_p):
            self.route_stops = json.load(open(rs_p, encoding='utf-8'))
            for code, entry in self.route_stops.items():
                sn = str(entry.get('sn') or '').strip().upper()
                self.by_sn[sn].append(code)
                stops = ((entry.get('d') or [{}])[0]).get('s') or []
                self.ids[code] = [str(s[0]) for s in stops]
                self.ll[code] = [(float(s[2]), float(s[3])) for s in stops]
        if os.path.exists(sd_p):
            self.stop_dist = json.load(open(sd_p, encoding='utf-8'))

    def match_code(self, raw_code: str, lat: float, lon: float) -> Optional[str]:
        c = str(raw_code or '').strip()
        if c in self.route_stops:
            return c
        cands = self.by_sn.get(c.upper().lstrip('C:'))
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0]
        # Disambiguate UP/DOWN working using minimum projection distance
        best_c, best_d = cands[0], float('inf')
        for cand in cands:
            proj = self.project(cand, lat, lon)
            if proj and proj[2] < best_d:
                best_d, best_c = proj[2], cand
        return best_c

    def project(self, code: str, lat: float, lon: float) -> Optional[Tuple[float, int, float]]:
        """Project (lat, lon) onto stop chords -> (s_obs_m, k_next, offset_m)."""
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


class ReclaimPuneProvider:
    """Polls public https://maps.reclaim.city/pmpml/live/ JSON endpoints respectfully."""

    name = 'reclaim_pmpml_live'

    def __init__(self, base_url: str = 'https://maps.reclaim.city/pmpml/live', timeout: float = 8.0):
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self.backoff_until = 0.0
        self.backoff_s = 15.0

    def fetch(self) -> Optional[Dict[str, Any]]:
        now = time.time()
        if now < self.backoff_until:
            return None
        try:
            with httpx.Client(timeout=self.timeout, headers={'User-Agent': 'PuneBus/1.0 (+pune-adaptation)'}) as client:
                r = client.get(f'{self.base_url}/vehicles.json', params={'t': int(now // 15)})
                if r.status_code in (429, 500, 502, 503, 504):
                    self.backoff_until = now + self.backoff_s
                    self.backoff_s = min(300.0, self.backoff_s * 2.0)
                    return None
                r.raise_for_status()
                self.backoff_s = 15.0
                return r.json()
        except Exception:
            self.backoff_until = now + min(60.0, self.backoff_s)
            self.backoff_s = min(300.0, self.backoff_s * 2.0)
            return None

    def fetch_aux(self, kind: str) -> Optional[Dict[str, Any]]:
        if kind not in ('speeds', 'dwell', 'incidents'):
            return None
        try:
            with httpx.Client(timeout=self.timeout, headers={'User-Agent': 'PuneBus/1.0 (+pune-adaptation)'}) as client:
                r = client.get(f'{self.base_url}/{kind}.json')
                if r.status_code == 200:
                    return r.json()
        except Exception:
            return None
        return None


class GtfsRtPuneProvider:
    """Configurable GTFS-RT VehiclePositions provider (`PUNEBUS_GTFS_RT_VEHICLE_URL`)."""

    name = 'gtfs_rt_pune'

    def __init__(self, url: Optional[str] = None, timeout: float = 8.0):
        self.url = (url or os.environ.get('PUNEBUS_GTFS_RT_VEHICLE_URL') or '').strip()
        self.timeout = timeout

    def fetch(self) -> Optional[Dict[str, Any]]:
        if not self.url:
            return None
        try:
            from google.transit import gtfs_realtime_pb2  # type: ignore

            with httpx.Client(timeout=self.timeout, headers={'User-Agent': 'PuneBus/1.0'}) as client:
                r = client.get(self.url)
                r.raise_for_status()
                ct = (r.headers.get('content-type') or '').lower()
                if 'json' in ct:
                    data = r.json()
                    if isinstance(data, dict) and isinstance(data.get('v'), list):
                        return data
                feed = gtfs_realtime_pb2.FeedMessage()
                feed.ParseFromString(r.content)
                ft = int(feed.header.timestamp or time.time())
                rows = []
                for ent in feed.entity:
                    if not ent.HasField('vehicle'):
                        continue
                    v = ent.vehicle
                    pos = v.position
                    reg = v.vehicle.label or v.vehicle.id or ent.id
                    rc = v.trip.route_id or ''
                    fix = int(v.timestamp or ft)
                    rows.append([str(reg), str(rc), round(pos.latitude, 5), round(pos.longitude, 5), int(pos.bearing or 0), fix, '', []])
                return {'t': ft, 'fmt': 2, 'polled': len(rows), 'cycle': 30, 'v': rows}
        except Exception:
            return None


class PuneLiveCollector:
    """Collects, validates, archives, nowcasts, and atomically writes Pune live feeds."""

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
            else os.environ.get('PUNEBUS_OFFLINE', '0') == '1'
        )
        os.makedirs(self.live_dir, exist_ok=True)
        os.makedirs(self.archive_dir, exist_ok=True)

        self.matcher = PuneRouteMatcher(data_dir)
        self.model = nowcast_pune.PuneNowcastModel(
            model_path=os.path.join(archive_dir, 'model.json'),
            speeds_path=os.path.join(live_dir, 'speeds.json'),
            dwell_path=os.path.join(live_dir, 'dwell.json'),
        )
        self.pace = nowcast_pune.Pace()
        self.providers = [GtfsRtPuneProvider(), ReclaimPuneProvider()]
        self.last_poll_at = 0.0
        self.last_obs: Dict[str, Tuple[str, int, Optional[float], Optional[int]]] = {}
        self.last_snap: Optional[Dict[str, Any]] = self._read_cached_vehicles()
        now = time.time()
        ft0 = int((self.last_snap or {}).get('t') or 0)
        v0 = (self.last_snap or {}).get('v') or []
        fresh0 = bool(v0) and (now - ft0 <= STALE_FEED_S)
        self.last_status: Dict[str, Any] = {
            'status': 'LIVE' if fresh0 else ('DELAYED' if v0 else 'CONNECTING'),
            'provider': (self.last_snap or {}).get('source') if v0 else None,
            'last_poll_epoch': ft0,
            'feed_timestamp': ft0,
            'feed_age_seconds': max(0, int(now - ft0)) if ft0 else None,
            'vehicles_raw': len(v0),
            'vehicles_valid': len(v0),
            'rejected_bbox': 0,
            'rejected_stale': 0,
            'eta_basis_counts': {},
            'eta_stage': nowcast_pune.check_ml_stage_readiness(self.archive_dir),
        }

    def _read_cached_vehicles(self) -> Optional[Dict[str, Any]]:
        vp = os.path.join(self.live_dir, 'vehicles.json')
        if os.path.exists(vp):
            try:
                return json.load(open(vp, encoding='utf-8'))
            except Exception:
                return None
        return None

    def _write_atomic(self, filename: str, obj: Dict[str, Any]) -> None:
        path = os.path.join(self.live_dir, filename)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(obj, fh, ensure_ascii=False, separators=(',', ':'))
        os.replace(tmp, path)

    def _normalize_and_enrich(self, raw: Dict[str, Any], provider_name: str) -> Dict[str, Any]:
        now = time.time()
        ft = int(raw.get('t') or now)
        rows_in = raw.get('v') or []
        valid_rows: List[List[Any]] = []
        rejected_bbox = 0
        rejected_stale = 0
        basis_counts = collections.Counter()
        obs_records = []
        speed_records = []

        for row in rows_in:
            if not isinstance(row, list) or len(row) < 6:
                continue
            reg = str(row[0] or '').strip()
            rc_raw = str(row[1] or '').strip()
            lat = float(row[2])
            lon = float(row[3])
            brg = int(row[4] or 0)
            fix = int(row[5] or ft)
            # Only preserve honest verified AC flag ('a'); strip unsupported unverified flags
            fl_raw = str(row[6] or '')
            flags = 'a' if 'a' in fl_raw else ''
            upstream_eta = row[7] if len(row) > 7 and isinstance(row[7], list) else []

            if not reg or not in_pune_bbox(lat, lon):
                rejected_bbox += 1
                continue
            if abs(ft - fix) > MAX_FIX_AGE_S * 4:  # drop very old ghost artifacts (>20 min)
                rejected_stale += 1
                continue

            matched_code = self.matcher.match_code(rc_raw, lat, lon)
            out_code = matched_code or rc_raw

            eta_out = list(upstream_eta)
            eta_basis = 'LIVE_GPS' if eta_out else 'NONE'
            proj = self.matcher.project(matched_code, lat, lon) if matched_code else None
            if not eta_out and proj and proj[2] <= 180.0:
                s_obs, k_next, _off = proj
                ids = self.matcher.ids.get(matched_code) or []
                ds = self.matcher.stop_dist.get(matched_code) or []
                pred_flat, nc_basis = self.model.predict_stops(ids, ds, s_obs, fix, k_next, pace=self.pace.get(reg), max_stops=8)
                if pred_flat:
                    eta_out = pred_flat
                    eta_basis = nc_basis

            basis_counts[eta_basis] += 1
            valid_rows.append([reg, out_code, round(lat, 5), round(lon, 5), brg, fix, flags, eta_out])

            # Archive genuine observation + along-route segment speed cleanly
            prev = self.last_obs.get(reg)
            k_obs = eta_out[0] if len(eta_out) >= 2 else (proj[1] if proj else None)
            if not prev or prev[1] < fix:
                obs_records.append({'t': fix, 'reg': reg, 'r': out_code, 'la': round(lat, 5), 'lo': round(lon, 5), 'k': k_obs, 'f': flags})
                if proj and proj[2] <= 120.0 and prev and prev[0] == out_code and prev[2] is not None:
                    dtt = fix - prev[1]
                    dd = proj[0] - prev[2]
                    kmh = (dd / dtt * 3.6) if dtt > 0 else 0.0
                    if 45 <= dtt <= 2400 and dd >= 30.0 and 2.0 <= kmh <= 75.0:
                        i0 = max(0, prev[3] if prev[3] is not None else 0)
                        i1 = max(i0, proj[1] - 1)
                        speed_records.append({'t': fix, 'r': out_code, 'i0': i0, 'i1': i1, 'v': round(kmh, 1), 'dt': dtt})
                self.last_obs[reg] = (out_code, fix, proj[0] if proj else None, max(0, (proj[1] - 1)) if proj else None)

        self._append_archive(obs_records, speed_records)
        heard_recent = any(r[5] > ft - MAX_FIX_AGE_S and r[5] < ft + 600 for r in valid_rows)
        feed_fresh = bool(valid_rows) and heard_recent and (now - ft <= STALE_FEED_S)

        snap = {
            't': ft,
            'fmt': 2,
            'polled': len(valid_rows),
            'cycle': int(raw.get('cycle') or 30),
            'source': provider_name,
            'eta_stage': 'stage1_2_physics_nowcast',
            'v': valid_rows,
        }
        self._write_atomic('vehicles.json', snap)
        self.last_snap = snap
        self.last_status = {
            'status': 'LIVE' if feed_fresh else ('DELAYED' if valid_rows else 'OFFLINE'),
            'provider': provider_name,
            'last_poll_epoch': int(now),
            'feed_timestamp': ft,
            'feed_age_seconds': max(0, int(now - ft)),
            'vehicles_raw': len(rows_in),
            'vehicles_valid': len(valid_rows),
            'rejected_bbox': rejected_bbox,
            'rejected_stale': rejected_stale,
            'eta_basis_counts': dict(basis_counts),
            'eta_stage': nowcast_pune.check_ml_stage_readiness(self.archive_dir),
        }
        return snap

    def _append_archive(self, obs_records: List[dict], speed_records: List[dict]) -> None:
        day = dt.datetime.now(IST).strftime('%Y-%m-%d')
        for name, recs in (('obs', obs_records), ('speed', speed_records)):
            if recs:
                p = os.path.join(self.archive_dir, f'{name}-{day}.jsonl')
                with open(p, 'a', encoding='utf-8') as fh:
                    fh.write(''.join(json.dumps(r, separators=(',', ':')) + '\n' for r in recs))

    def poll_once(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        if not force and now - self.last_poll_at < POLL_COOLDOWN_S and self.last_snap is not None:
            return self.last_snap

        self.last_poll_at = now
        if self.offline_mode:
            snap = {'t': int(now), 'fmt': 2, 'polled': 0, 'cycle': 30, 'source': 'offline_mode', 'v': []}
            self._write_atomic('vehicles.json', snap)
            self.last_snap = snap
            self.last_status['status'] = 'OFFLINE'
            self.last_status['vehicles_valid'] = 0
            return snap

        for prov in self.providers:
            raw = prov.fetch()
            if raw and isinstance(raw.get('v'), list):
                snap = self._normalize_and_enrich(raw, prov.name)
                if isinstance(prov, ReclaimPuneProvider):
                    for kind in ('speeds', 'dwell', 'incidents'):
                        aux = prov.fetch_aux(kind)
                        if aux:
                            self._write_atomic(f'{kind}.json', aux)
                    self.model.reload()
                return snap

        # VerifiedFallbackProvider: serve cached ONLY if genuine & fresh <= STALE_FEED_S
        cached = self.last_snap or self._read_cached_vehicles()
        if cached and isinstance(cached.get('t'), int) and (now - cached['t'] <= STALE_FEED_S) and cached.get('v'):
            self.last_status.update({
                'status': 'DELAYED',
                'provider': 'verified_cache_fallback',
                'feed_timestamp': cached['t'],
                'feed_age_seconds': int(now - cached['t']),
                'vehicles_valid': len(cached['v']),
            })
            return cached

        # Never fabricate live Pune buses when upstream is unreachable/stale
        empty = {'t': int(now), 'fmt': 2, 'polled': 0, 'cycle': 30, 'source': 'offline_unavailable', 'v': []}
        self._write_atomic('vehicles.json', empty)
        self.last_snap = empty
        self.last_status.update({
            'status': 'OFFLINE',
            'provider': None,
            'last_poll_epoch': int(now),
            'feed_timestamp': int(now),
            'feed_age_seconds': 0,
            'vehicles_raw': 0,
            'vehicles_valid': 0,
        })
        return empty
