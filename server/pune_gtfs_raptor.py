"""Scheduled Multimodal GTFS + Pune Metro RAPTOR Engine for PuneBus.

Loads real scheduled timetables from:
- `data/pune_transit.db` + `data/bus.zip` (PMPML stops, routes, trips, stop_times, calendar)
- `data/pune_metro_gtfs.zip` + `web/data/metro_stations.geojson` (Pune Metro Purple/Aqua + transfers)
- `web/data/pmpml_routes.geojson` + `web/data/metro_lines.geojson` (street & track polylines)

Supports genuine schedule-based 0, 1, and 2-transfer itineraries across:
- PMPML Bus <-> Walking
- Pune Metro <-> Walking & District Court Purple <-> Aqua interchange
- Cross-bay / adjacent stop walking transfers (<= 350 m) and Bus <-> Metro station walks (<= 550 m)
- GTFS times >= 24:00:00, calendar service days, and IST (Asia/Kolkata) windows
"""
from __future__ import annotations

import bisect
import collections
import csv
import datetime as dt
import io
import json
import math
import os
import sqlite3
import threading
import zipfile
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import pune_fares
import pune_metro_fares

EARTH_K = 111320.0
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
INF_TIME = 10 ** 9
_GRID_DEG = 0.0045  # ~500m spatial lookup cell


def hav(la1: float, lo1: float, la2: float, lo2: float) -> float:
    p = math.pi / 180.0
    a = (
        math.sin((la2 - la1) * p / 2) ** 2
        + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2
    )
    return 12742000.0 * math.asin(math.sqrt(min(1.0, a)))


def _parse_hms(s: str) -> int:
    parts = [int(x) for x in s.strip().split(':')[:3]]
    while len(parts) < 3:
        parts.append(0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def _fmt_hhmm(sec: int) -> str:
    return f"{(sec // 3600) % 24:02d}:{(sec % 3600) // 60:02d}"


def _load_calendar_info(zip_path: str) -> Tuple[Dict[str, Tuple[int, ...]], Tuple[Optional[str], Optional[str]]]:
    """Read GTFS calendar.txt returning service_id -> 7-day weekday bitmask and overall date range."""
    cal: Dict[str, Tuple[int, ...]] = {}
    min_d: Optional[str] = None
    max_d: Optional[str] = None
    if not os.path.exists(zip_path):
        return cal, (None, None)
    try:
        with zipfile.ZipFile(zip_path) as z:
            if 'calendar.txt' not in z.namelist():
                return cal, (None, None)
            rows = csv.DictReader(io.StringIO(z.read('calendar.txt').decode('utf-8-sig')))
            days_cols = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
            for r in rows:
                sid = (r.get('service_id') or '').strip()
                if not sid:
                    continue
                mask = tuple(int(r.get(d) or '1') for d in days_cols)
                cal[sid] = mask
                sd = (r.get('start_date') or '').strip()
                ed = (r.get('end_date') or '').strip()
                if sd and (min_d is None or sd < min_d):
                    min_d = sd
                if ed and (max_d is None or ed > max_d):
                    max_d = ed
    except Exception:
        pass
    return cal, (min_d, max_d)


_RAPTOR_CACHE_LOCK = threading.Lock()
_RAPTOR_GRAPH_CACHE: Dict[Tuple[Any, ...], Dict[str, Any]] = {}


def _file_sig(path: str) -> Tuple[bool, float, int]:
    try:
        st = os.stat(path)
        return (True, float(st.st_mtime), int(st.st_size))
    except OSError:
        return (False, 0.0, 0)


class PuneGtfsRaptor:
    """In-memory multi-modal RAPTOR router lazily constructed from verified Pune GTFS data."""

    def __init__(self, root_dir: str, db_path: str):
        self.root_dir = root_dir
        self.db_path = db_path
        self._build_lock = threading.Lock()
        self._built = False

        # Core RAPTOR structures populated lazily on first query
        self.stops: Dict[str, Dict[str, Any]] = {}
        self.grid: Dict[Tuple[int, int], List[str]] = collections.defaultdict(list)
        self.footpaths: Dict[str, List[Tuple[str, int, int, bool]]] = collections.defaultdict(list)
        self.patterns: List[Dict[str, Any]] = []
        self.stop_routes: Dict[str, List[Tuple[int, int]]] = collections.defaultdict(list)
        self.bus_geoms: Dict[str, List[List[float]]] = {}
        self.metro_geoms: Dict[str, List[List[float]]] = {}
        self.bus_calendar: Dict[str, Tuple[int, ...]] = {}
        self.metro_calendar: Dict[str, Tuple[int, ...]] = {}
        self.calendar_window: Dict[str, Any] = {}

    def _cache_key(self) -> Tuple[Any, ...]:
        routes_p = os.path.join(self.root_dir, 'web', 'data', 'pmpml_routes.geojson')
        if not os.path.exists(routes_p):
            routes_p = os.path.join(self.root_dir, 'web', 'data', 'routes_lite.geojson')
        return (
            os.path.abspath(self.root_dir),
            os.path.abspath(self.db_path),
            _file_sig(self.db_path),
            _file_sig(os.path.join(self.root_dir, 'data', 'bus.zip')),
            _file_sig(os.path.join(self.root_dir, 'data', 'pune_metro_gtfs.zip')),
            _file_sig(routes_p),
            _file_sig(os.path.join(self.root_dir, 'web', 'data', 'metro_lines.geojson')),
        )

    def ensure_built(self) -> None:
        if self._built:
            return
        with self._build_lock:
            if self._built:
                return
            key = self._cache_key()
            with _RAPTOR_CACHE_LOCK:
                cached = _RAPTOR_GRAPH_CACHE.get(key)
            if cached is not None:
                self.stops = cached['stops']
                self.grid = cached['grid']
                self.footpaths = cached['footpaths']
                self.patterns = cached['patterns']
                self.stop_routes = cached['stop_routes']
                self.bus_geoms = cached['bus_geoms']
                self.metro_geoms = cached['metro_geoms']
                self.bus_calendar = cached['bus_calendar']
                self.metro_calendar = cached['metro_calendar']
                self.calendar_window = cached['calendar_window']
                self._built = True
                return
            self._load_all()
            with _RAPTOR_CACHE_LOCK:
                _RAPTOR_GRAPH_CACHE[key] = {
                    'stops': self.stops,
                    'grid': self.grid,
                    'footpaths': self.footpaths,
                    'patterns': self.patterns,
                    'stop_routes': self.stop_routes,
                    'bus_geoms': self.bus_geoms,
                    'metro_geoms': self.metro_geoms,
                    'bus_calendar': self.bus_calendar,
                    'metro_calendar': self.metro_calendar,
                    'calendar_window': self.calendar_window,
                }
            self._built = True

    def _grid_cell(self, lat: float, lon: float) -> Tuple[int, int]:
        return int(math.floor(lat / _GRID_DEG)), int(math.floor(lon / _GRID_DEG))

    def _load_all(self) -> None:
        bus_zip = os.path.join(self.root_dir, 'data', 'bus.zip')
        metro_zip = os.path.join(self.root_dir, 'data', 'pune_metro_gtfs.zip')
        self.bus_calendar, bus_win = _load_calendar_info(bus_zip)
        self.metro_calendar, metro_win = _load_calendar_info(metro_zip)
        self.calendar_window = {'bus': bus_win, 'metro': metro_win}

        # 1. Load vector road / Metro shapes for crisp geometry slicing
        for fname in ('pmpml_routes.geojson', 'routes_lite.geojson'):
            p = os.path.join(self.root_dir, 'web', 'data', fname)
            if not os.path.exists(p):
                continue
            try:
                with open(p, encoding='utf-8') as fh:
                    gj = json.load(fh)
                for feat in gj.get('features') or []:
                    props = feat.get('properties') or {}
                    geom = feat.get('geometry') or {}
                    code = str(props.get('code') or '').strip()
                    if not code or code in self.bus_geoms:
                        continue
                    gtype = geom.get('type')
                    raw = geom.get('coordinates') or []
                    coords = raw if gtype == 'LineString' else ([pt for seg in raw for pt in seg] if gtype == 'MultiLineString' else [])
                    if len(coords) >= 2:
                        self.bus_geoms[code] = [[round(float(c[0]), 6), round(float(c[1]), 6)] for c in coords]
                if self.bus_geoms:
                    break
            except Exception:
                pass

        ml_path = os.path.join(self.root_dir, 'web', 'data', 'metro_lines.geojson')
        if os.path.exists(ml_path):
            try:
                with open(ml_path, encoding='utf-8') as fh:
                    gj = json.load(fh)
                for feat in gj.get('features') or []:
                    props = feat.get('properties') or {}
                    geom = feat.get('geometry') or {}
                    rid = str(props.get('route_id') or '').strip()
                    if not rid:
                        continue
                    gtype = geom.get('type')
                    raw = geom.get('coordinates') or []
                    coords = raw if gtype == 'LineString' else ([pt for seg in raw for pt in seg] if gtype == 'MultiLineString' else [])
                    if len(coords) >= 2:
                        self.metro_geoms[rid] = [[round(float(c[0]), 6), round(float(c[1]), 6)] for c in coords]
            except Exception:
                pass

        # 2. Load PMPML bus stops, routes & trips from SQLite
        if os.path.exists(self.db_path):
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                for row in conn.execute('SELECT stop_id, stop_name, lat, lon FROM stops'):
                    sid = str(row['stop_id'])
                    node = {
                        'sid': sid,
                        'name': str(row['stop_name']),
                        'lat': float(row['lat']),
                        'lon': float(row['lon']),
                        'mode': 'BUS',
                    }
                    self.stops[sid] = node
                    self.grid[self._grid_cell(node['lat'], node['lon'])].append(sid)

                routes_meta: Dict[str, Dict[str, Any]] = {}
                for row in conn.execute('SELECT route_id, short_name, category FROM routes'):
                    routes_meta[str(row['route_id'])] = {
                        'short_name': str(row['short_name']),
                        'category': str(row['category']),
                    }

                # Canonical ordered stops & cum_dist_m per route_id
                rs_map: Dict[str, Tuple[List[str], List[int]]] = {}
                for row in conn.execute('SELECT route_id, seq, stop_id, cum_dist_m FROM route_stops ORDER BY route_id, seq'):
                    rid = str(row['route_id'])
                    if rid not in rs_map:
                        rs_map[rid] = ([], [])
                    rs_map[rid][0].append(str(row['stop_id']))
                    rs_map[rid][1].append(int(row['cum_dist_m']))

                # Read all trips & stop_times once ordered chronologically per route_id
                trips_by_route: Dict[str, Dict[str, List[Tuple[int, str, int, int]]]] = collections.defaultdict(
                    lambda: collections.defaultdict(list)
                )
                sql_st = """
                    SELECT t.route_id, st.trip_id, st.stop_sequence, st.stop_id, st.dep_sec, st.arr_sec
                    FROM stop_times st
                    JOIN trips t ON t.trip_id = st.trip_id
                    ORDER BY t.route_id, st.trip_id, st.stop_sequence
                """
                for rid, tid, seq, sid, dep_s, arr_s in conn.execute(sql_st):
                    trips_by_route[str(rid)][str(tid)].append((int(seq), str(sid), int(dep_s), int(arr_s)))

                for rid, trip_dict in trips_by_route.items():
                    rm = routes_meta.get(rid)
                    if not rm:
                        continue
                    pat_map: Dict[Tuple[str, ...], List[Tuple[str, Tuple[int, ...], Tuple[int, ...]]]] = collections.defaultdict(list)
                    for tid, pts in trip_dict.items():
                        if len(pts) < 2:
                            continue
                        sids = tuple(p[1] for p in pts)
                        deps = tuple(p[2] for p in pts)
                        arrs = tuple(p[3] for p in pts)
                        pat_map[sids].append((tid, deps, arrs))

                    canon_sids, canon_dists = rs_map.get(rid, ([], []))
                    for stop_seq_t, t_list in pat_map.items():
                        t_list.sort(key=lambda x: x[1][0])
                        if list(stop_seq_t) == canon_sids and len(canon_dists) == len(stop_seq_t):
                            cum_dists = tuple(canon_dists)
                        else:
                            # Fallback cum distances along stops if a sub-pattern appeared
                            cd = [0]
                            for idx in range(1, len(stop_seq_t)):
                                a = self.stops.get(stop_seq_t[idx - 1])
                                b = self.stops.get(stop_seq_t[idx])
                                step_m = round(hav(a['lat'], a['lon'], b['lat'], b['lon']) * 1.15) if (a and b) else 400
                                cd.append(cd[-1] + step_m)
                            cum_dists = tuple(cd)

                        pidx = len(self.patterns)
                        self.patterns.append({
                            'mode': 'BUS',
                            'route_id': rid,
                            'short_name': rm['short_name'],
                            'category': rm['category'],
                            'service_id': 'WEEKDAY',
                            'stops': stop_seq_t,
                            'cum_dists': cum_dists,
                            'trips': t_list,
                        })
                        for pos, sid in enumerate(stop_seq_t):
                            self.stop_routes[sid].append((pidx, pos))
            finally:
                conn.close()

        # 3. Load Pune Metro stops, transfers.txt & scheduled trips cleanly into same RAPTOR graph
        if os.path.exists(metro_zip):
            with zipfile.ZipFile(metro_zip) as zm:
                m_stops_rows = list(csv.DictReader(io.StringIO(zm.read('stops.txt').decode('utf-8-sig'))))
                for r in m_stops_rows:
                    sid = (r.get('stop_id') or '').strip()
                    if not sid or sid == 'METRO_CVC_PARENT':
                        continue
                    code = sid.replace('METRO_', '').split('_')[0]
                    node = {
                        'sid': sid,
                        'name': (r.get('stop_name') or '').replace(' Metro Station', '').strip() or sid,
                        'lat': float(r['stop_lat']),
                        'lon': float(r['stop_lon']),
                        'mode': 'METRO',
                        'metro_code': code,
                    }
                    self.stops[sid] = node
                    self.grid[self._grid_cell(node['lat'], node['lon'])].append(sid)

                if 'transfers.txt' in zm.namelist():
                    for r in csv.DictReader(io.StringIO(zm.read('transfers.txt').decode('utf-8-sig'))):
                        f_id = (r.get('from_stop_id') or '').strip()
                        t_id = (r.get('to_stop_id') or '').strip()
                        mt = int(r.get('min_transfer_time') or '180')
                        if f_id in self.stops and t_id in self.stops:
                            self.footpaths[f_id].append((t_id, 60, mt, True))

                m_trips = {}
                for r in csv.DictReader(io.StringIO(zm.read('trips.txt').decode('utf-8-sig'))):
                    m_trips[r['trip_id'].strip()] = (
                        r['route_id'].strip(),
                        (r.get('direction_id') or '0').strip(),
                        (r.get('service_id') or 'METRO_DAILY').strip(),
                    )
                m_st_by_trip: Dict[str, List[Tuple[int, str, int, int]]] = collections.defaultdict(list)
                for r in csv.DictReader(io.StringIO(zm.read('stop_times.txt').decode('utf-8-sig'))):
                    tid = r['trip_id'].strip()
                    if tid not in m_trips:
                        continue
                    m_st_by_trip[tid].append((
                        int(r['stop_sequence']),
                        r['stop_id'].strip(),
                        _parse_hms(r['departure_time']),
                        _parse_hms(r['arrival_time']),
                    ))
                m_patterns: Dict[Tuple[str, Tuple[str, ...]], List[Tuple[str, Tuple[int, ...], Tuple[int, ...]]]] = collections.defaultdict(list)
                m_svc_by_key: Dict[Tuple[str, Tuple[str, ...]], str] = {}
                for tid, pts in m_st_by_trip.items():
                    pts.sort(key=lambda x: x[0])
                    rid, _dir, svc_id = m_trips[tid]
                    sids = tuple(p[1] for p in pts if p[1] in self.stops)
                    deps = tuple(p[2] for p in pts if p[1] in self.stops)
                    arrs = tuple(p[3] for p in pts if p[1] in self.stops)
                    if len(sids) >= 2:
                        m_patterns[(rid, sids)].append((tid, deps, arrs))
                        m_svc_by_key[(rid, sids)] = svc_id

                for (rid, stop_seq_t), t_list in m_patterns.items():
                    t_list.sort(key=lambda x: x[1][0])
                    lbl, hex_col = ('Aqua Line', '#0284c7') if rid == 'PM_AQUA' else ('Purple Line', '#7e22ce')
                    cd = [0]
                    for idx in range(1, len(stop_seq_t)):
                        a, b = self.stops[stop_seq_t[idx - 1]], self.stops[stop_seq_t[idx]]
                        cd.append(cd[-1] + round(hav(a['lat'], a['lon'], b['lat'], b['lon']) * 1.05))
                    pidx = len(self.patterns)
                    self.patterns.append({
                        'mode': 'METRO',
                        'route_id': rid,
                        'short_name': lbl,
                        'category': hex_col,
                        'service_id': m_svc_by_key[(rid, stop_seq_t)],
                        'stops': stop_seq_t,
                        'cum_dists': tuple(cd),
                        'trips': t_list,
                    })
                    for pos, sid in enumerate(stop_seq_t):
                        self.stop_routes[sid].append((pidx, pos))

        # 4. Build spatial footpaths for Bus <-> Bus bay transfers (<=350m) & Bus <-> Metro walks (<=550m)
        metro_sids = {sid for sid, nd in self.stops.items() if nd['mode'] == 'METRO'}
        for sid, node in self.stops.items():
            ci, cj = self._grid_cell(node['lat'], node['lon'])
            is_metro = node['mode'] == 'METRO'
            max_straight_m = 550.0 if is_metro else 350.0
            seen_nb = {nb_id for nb_id, *_ in self.footpaths[sid]}
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    for nb_sid in self.grid.get((ci + di, cj + dj), ()):
                        if nb_sid == sid or nb_sid in seen_nb:
                            continue
                        nb = self.stops[nb_sid]
                        if is_metro and nb['mode'] == 'METRO':
                            continue  # Inter-line CVC handled explicitly by transfers.txt
                        lim = 550.0 if (is_metro or nb['mode'] == 'METRO') else 350.0
                        dm = hav(node['lat'], node['lon'], nb['lat'], nb['lon'])
                        if dm <= lim:
                            seen_nb.add(nb_sid)
                            walk_m = max(25, round(dm * 1.25))
                            # Reasonable minimum transfer buffer: walk time + 90s buffer
                            walk_s = max(120, int(walk_m / 1.25) + 90)
                            self.footpaths[sid].append((nb_sid, walk_m, walk_s, False))
            # Prefer shortest nearby connections first
            self.footpaths[sid].sort(key=lambda x: x[1])
            if len(self.footpaths[sid]) > 24:
                # Keep all explicit Metro links plus nearest bus stops
                explicit = [x for x in self.footpaths[sid] if x[3] or x[0] in metro_sids]
                other = [x for x in self.footpaths[sid] if not x[3] and x[0] not in metro_sids][:18]
                self.footpaths[sid] = explicit + other

        # 5. Precompute per-stop departure arrays for O(log T) binary-search trip lookup
        for pat in self.patterns:
            trips = pat['trips']
            cols: List[Tuple[Tuple[int, ...], Tuple[Tuple[str, Tuple[int, ...], Tuple[int, ...]], ...]]] = []
            for pos in range(len(pat['stops'])):
                paired = sorted(
                    ((t[1][pos], idx, t) for idx, t in enumerate(trips)),
                    key=lambda item: (item[0], item[1]),
                )
                cols.append((tuple(item[0] for item in paired), tuple(item[2] for item in paired)))
            pat['dep_cols'] = cols

    def nearby_graph_stops(
        self,
        lat: float,
        lon: float,
        max_walk_m: int,
        allow_bus: bool,
        allow_metro: bool,
        detour_factor: float = 1.20,
    ) -> List[Tuple[str, int, int]]:
        """Return ALL reachable stops `(sid, est_walk_m, est_walk_s)` within `max_walk_m` via spatial grid."""
        self.ensure_built()
        straight_cap = max_walk_m / detour_factor + 25.0
        cell_r = int(math.ceil(straight_cap / 420.0)) + 1
        ci, cj = self._grid_cell(lat, lon)
        out: List[Tuple[str, int, int]] = []
        seen_cands: Set[str] = set()
        for di in range(-cell_r, cell_r + 1):
            for dj in range(-cell_r, cell_r + 1):
                for sid in self.grid.get((ci + di, cj + dj), ()):
                    if sid in seen_cands:
                        continue
                    seen_cands.add(sid)
                    nd = self.stops[sid]
                    if nd['mode'] == 'BUS' and not allow_bus:
                        continue
                    if nd['mode'] == 'METRO' and not allow_metro:
                        continue
                    dm = hav(lat, lon, nd['lat'], nd['lon'])
                    est_m = round(dm * detour_factor)
                    if est_m <= max_walk_m:
                        est_s = max(15, int(est_m / 1.30))
                        out.append((sid, est_m, est_s))
        out.sort(key=lambda x: x[1])
        return out

    def nearest_stop_distance(self, lat: float, lon: float, mode_filter: Optional[str] = None) -> Optional[Tuple[str, str, int]]:
        """Find nearest stop (and estimated footpath m) across the network for diagnostics."""
        self.ensure_built()
        best: Optional[Tuple[float, str, str]] = None
        for sid, nd in self.stops.items():
            if mode_filter and nd['mode'] != mode_filter:
                continue
            dm = hav(lat, lon, nd['lat'], nd['lon'])
            if best is None or dm < best[0]:
                best = (dm, sid, nd['name'])
        if best is None:
            return None
        return best[1], best[2], round(best[0] * 1.20)

    def _service_active(self, pat: Dict[str, Any], weekday_idx: int) -> bool:
        cal = self.metro_calendar if pat['mode'] == 'METRO' else self.bus_calendar
        mask = cal.get(pat.get('service_id') or '')
        if mask and 0 <= weekday_idx < 7:
            return mask[weekday_idx] == 1
        return True

    def _earliest_trip_at(
        self,
        pat: Dict[str, Any],
        stop_pos: int,
        min_dep_sec: int,
        max_wait_sec: int = 7200,
    ) -> Optional[Tuple[str, Tuple[int, ...], Tuple[int, ...]]]:
        """Find earliest chronological trip on pattern departing `stop_pos` within `[min_dep_sec, min_dep_sec + max_wait_sec]`."""
        cutoff = min_dep_sec + max_wait_sec
        dep_cols = pat.get('dep_cols')
        if dep_cols is not None and 0 <= stop_pos < len(dep_cols):
            deps, ordered_trips = dep_cols[stop_pos]
            idx = bisect.bisect_left(deps, min_dep_sec)
            if idx < len(deps) and deps[idx] <= cutoff:
                return ordered_trips[idx]
            return None
        for trip in pat['trips']:
            dep = trip[1][stop_pos]
            if dep >= min_dep_sec:
                if dep <= cutoff:
                    return trip
                return None
        return None

    def run_raptor(
        self,
        orig_stops: List[Tuple[str, int, int]],
        dest_stops: Dict[str, Tuple[int, int]],
        dep_sec: int,
        max_transfers: int,
        max_walk_m: int,
        allowed_modes: Set[str],
        weekday_idx: int = 0,
        allow_walk_xfers: bool = True,
        require_modes: Optional[Set[str]] = None,
        round_modes: Optional[List[Set[str]]] = None,
    ) -> List[Dict[str, Any]]:
        """Run schedule-based RAPTOR up to `max_transfers` rounds, extracting diverse Pareto itineraries."""
        self.ensure_built()
        if not orig_stops or not dest_stops or not allowed_modes:
            return []

        k_rounds = max(1, min(4, max_transfers + 1))
        # Per-stop best arrival seen across any round (for strict pruning)
        best_overall: Dict[str, int] = collections.defaultdict(lambda: INF_TIME)
        # tau[r][sid] = (arr_sec, total_walk_m, backptr)
        # backptr = ('WALK_INIT', o_walk_m, o_walk_s) | ('TRANSIT', pidx, trip_tup, b_pos, a_pos, b_sid, prev_r, xfer_tuple_or_None)
        tau: List[Dict[str, Tuple[int, int, Any]]] = [{} for _ in range(k_rounds + 1)]
        marked: Set[str] = set()

        for o_sid, w_m, w_s in orig_stops:
            if w_m > max_walk_m:
                continue
            arr0 = dep_sec + w_s
            prev = tau[0].get(o_sid)
            if prev is None or arr0 < prev[0]:
                tau[0][o_sid] = (arr0, w_m, ('WALK_INIT', w_m, w_s))
                best_overall[o_sid] = min(best_overall[o_sid], arr0)
                marked.add(o_sid)

        raw_solutions: List[Tuple[int, str, int]] = []  # (final_arr_sec, d_sid, round_idx)

        for r in range(1, k_rounds + 1):
            if not marked:
                break
            prev_round = tau[r - 1]
            cur_round: Dict[str, Tuple[int, int, Any]] = {}

            # Queue routes served by marked stops, tracking earliest board position along each route
            r_modes = round_modes[r - 1] if (round_modes and (r - 1) < len(round_modes)) else allowed_modes
            q_routes: Dict[int, int] = {}
            for sid in marked:
                for pidx, pos in self.stop_routes.get(sid, ()):
                    pat = self.patterns[pidx]
                    if pat['mode'] not in r_modes or not self._service_active(pat, weekday_idx):
                        continue
                    prev_pos = q_routes.get(pidx)
                    if prev_pos is None or pos < prev_pos:
                        q_routes[pidx] = pos

            newly_marked: Set[str] = set()
            for pidx, start_pos in q_routes.items():
                pat = self.patterns[pidx]
                stops_seq = pat['stops']
                active_trip = None
                board_pos = -1
                board_sid = ''
                board_walk_m = 0

                for pos in range(start_pos, len(stops_seq)):
                    sid = stops_seq[pos]
                    # Check if we can alight active trip at `pos`
                    if active_trip is not None and pos > board_pos:
                        arr_at_pos = active_trip[2][pos]
                        best_cur = cur_round.get(sid)
                        best_all = best_overall[sid]
                        # Slightly relax global pruning (+120s) inside destination area or walk-conserving options
                        is_dest = sid in dest_stops
                        if arr_at_pos < best_all or (is_dest and (best_cur is None or arr_at_pos < best_cur[0])):
                            if best_cur is None or arr_at_pos < best_cur[0]:
                                cur_round[sid] = (
                                    arr_at_pos,
                                    board_walk_m,
                                    ('TRANSIT', pidx, active_trip, board_pos, pos, board_sid, r - 1, None),
                                )
                                newly_marked.add(sid)
                            if arr_at_pos < best_all:
                                best_overall[sid] = arr_at_pos

                    # Check if we can board an earlier trip from `prev_round[sid]`
                    prev_lbl = prev_round.get(sid)
                    if prev_lbl is not None:
                        extra_buf = 120 if (r > 1 and prev_lbl[2][0] != 'WALK_XFER') else 0
                        board_ready_t = prev_lbl[0] + extra_buf
                        # Prevent degenerate re-boarding of the exact same route number across consecutive legs
                        prev_route_key = None
                        pbp = prev_lbl[2]
                        if pbp and pbp[0] == 'TRANSIT':
                            pp = self.patterns[pbp[1]]
                            prev_route_key = (pp['mode'], pp['short_name'])
                        elif pbp and pbp[0] == 'WALK_XFER' and pbp[6] and pbp[6][0] == 'TRANSIT':
                            pp = self.patterns[pbp[6][1]]
                            prev_route_key = (pp['mode'], pp['short_name'])
                        if prev_route_key == (pat['mode'], pat['short_name']):
                            continue
                        if active_trip is None or board_ready_t < active_trip[1][pos]:
                            wait_lim = 7200 if r == 1 else 3600
                            cand_trip = self._earliest_trip_at(pat, pos, board_ready_t, max_wait_sec=wait_lim)
                            if cand_trip is not None:
                                if active_trip is None or cand_trip[1][pos] < active_trip[1][pos]:
                                    active_trip = cand_trip
                                    board_pos = pos
                                    board_sid = sid
                                    board_walk_m = prev_lbl[1]

            tau[r].update(cur_round)

            # Record any direct destination reaches at end of transit round `r`
            for d_sid, (eg_m, eg_s) in dest_stops.items():
                lbl = tau[r].get(d_sid)
                if lbl is not None and lbl[1] + eg_m <= max_walk_m:
                    raw_solutions.append((lbl[0] + eg_s, d_sid, r))

            # Expand walking transfers / Metro CVC interchange cleanly for next round `r + 1`
            next_marked: Set[str] = set(newly_marked)
            if r < k_rounds:
                for sid in list(newly_marked):
                    base_lbl = tau[r].get(sid)
                    if base_lbl is None:
                        continue
                    base_arr, base_walk, base_bp = base_lbl
                    for to_sid, fp_m, fp_s, is_metro_ic in self.footpaths.get(sid, ()):
                        if not is_metro_ic and not allow_walk_xfers:
                            if fp_m > 250:
                                continue
                        to_node = self.stops[to_sid]
                        if to_node['mode'] not in allowed_modes:
                            continue
                        new_walk = base_walk + fp_m
                        if new_walk > max_walk_m:
                            continue
                        new_arr = base_arr + fp_s
                        cur_to = tau[r].get(to_sid)
                        if cur_to is None or new_arr < cur_to[0]:
                            # Wrap transfer inside a footpath step pointing to transit stop `sid`
                            tau[r][to_sid] = (new_arr, new_walk, ('WALK_XFER', sid, to_sid, fp_m, fp_s, is_metro_ic, base_bp))
                            next_marked.add(to_sid)
            marked = next_marked

        # Reconstruct itineraries from valid end-of-round destination reaches
        built: List[Dict[str, Any]] = []
        seen_sigs: Set[Tuple[Any, ...]] = set()
        raw_solutions.sort(key=lambda x: x[0])

        for final_arr, end_sid, end_r in raw_solutions[:48]:
            chain = self._backtrack(tau, end_r, end_sid, dest_stops[end_sid])
            if not chain:
                continue
            if require_modes:
                modes_in = {step['mode'] for step in chain if step['mode'] in ('BUS', 'METRO')}
                if not require_modes.issubset(modes_in):
                    continue
            # Reject redundant consecutive legs on the exact same service (e.g. Aqua -> Aqua or Bus 5 -> Bus 5)
            t_seq = [s['pattern'] for s in chain if s['mode'] in ('BUS', 'METRO')]
            if any((t_seq[i]['mode'], t_seq[i]['short_name']) == (t_seq[i + 1]['mode'], t_seq[i + 1]['short_name']) for i in range(len(t_seq) - 1)):
                continue
            sig = tuple(
                (s['mode'], s['pattern']['short_name'] if 'pattern' in s else None)
                for s in chain if s['mode'] in ('BUS', 'METRO')
            )
            if not sig or sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            built.append({
                'dep_sec': dep_sec,
                'arr_sec': final_arr,
                'steps': chain,
                'total_minutes': max(1, round((final_arr - dep_sec) / 60.0)),
            })

        return built

    def _backtrack(
        self,
        tau: List[Dict[str, Tuple[int, int, Any]]],
        end_r: int,
        end_sid: str,
        egress_pair: Tuple[int, int],
    ) -> Optional[List[Dict[str, Any]]]:
        """Reconstruct ordered sequence of RAW transit + walk steps from RAPTOR labels."""
        steps_rev: List[Dict[str, Any]] = [{
            'mode': 'WALK',
            'kind': 'egress',
            'from_sid': end_sid,
            'to_sid': None,
            'walk_m': egress_pair[0],
            'walk_s': egress_pair[1],
        }]
        cur_r = end_r
        cur_sid = end_sid
        guard = 0
        while cur_r >= 0 and guard < 12:
            guard += 1
            lbl = tau[cur_r].get(cur_sid)
            if lbl is None:
                return None
            bp = lbl[2]
            kind = bp[0]
            if kind == 'WALK_INIT':
                steps_rev.append({
                    'mode': 'WALK',
                    'kind': 'access',
                    'from_sid': None,
                    'to_sid': cur_sid,
                    'walk_m': bp[1],
                    'walk_s': bp[2],
                })
                break
            elif kind == 'WALK_XFER':
                # ('WALK_XFER', src_sid, dst_sid, fp_m, fp_s, is_metro_ic, inner_transit_bp)
                _, src_sid, dst_sid, fp_m, fp_s, is_metro_ic, inner_bp = bp
                if not is_metro_ic:
                    steps_rev.append({
                        'mode': 'WALK',
                        'kind': 'transfer',
                        'from_sid': src_sid,
                        'to_sid': dst_sid,
                        'walk_m': fp_m,
                        'walk_s': fp_s,
                    })
                cur_sid = src_sid
                # Continue unpacking the actual TRANSIT label that reached src_sid at cur_r
                bp = inner_bp
                if bp is None or bp[0] != 'TRANSIT':
                    return None
                kind = 'TRANSIT'

            if kind == 'TRANSIT':
                _, pidx, trip_tup, b_pos, a_pos, b_sid, prev_r, _ = bp
                pat = self.patterns[pidx]
                steps_rev.append({
                    'mode': pat['mode'],
                    'pattern': pat,
                    'trip': trip_tup,
                    'b_pos': b_pos,
                    'a_pos': a_pos,
                    'from_sid': b_sid,
                    'to_sid': pat['stops'][a_pos],
                })
                cur_r = prev_r
                cur_sid = b_sid
            else:
                return None

        steps = list(reversed(steps_rev))
        transit_count = sum(1 for s in steps if s['mode'] in ('BUS', 'METRO'))
        if transit_count == 0:
            return None
        return steps

    def slice_track(
        self,
        track: Optional[List[List[float]]],
        lat1: float,
        lon1: float,
        lat2: float,
        lon2: float,
    ) -> List[List[float]]:
        if not track or len(track) < 2:
            return []
        i0 = min(range(len(track)), key=lambda i: hav(lat1, lon1, track[i][1], track[i][0]))
        if i0 + 1 < len(track):
            i1_fwd = min(range(i0, len(track)), key=lambda i: hav(lat2, lon2, track[i][1], track[i][0]))
            fwd_d = hav(lat2, lon2, track[i1_fwd][1], track[i1_fwd][0])
        else:
            i1_fwd, fwd_d = i0, float('inf')
        i1_all = min(range(len(track)), key=lambda i: hav(lat2, lon2, track[i][1], track[i][0]))
        all_d = hav(lat2, lon2, track[i1_all][1], track[i1_all][0])
        i1 = i1_fwd if (fwd_d <= 300.0 or fwd_d <= all_d * 1.15) else i1_all

        seg = track[i0:i1 + 1] if i0 <= i1 else list(reversed(track[i1:i0 + 1]))
        out = [list(pt) for pt in seg]
        sp, ep = [round(lon1, 6), round(lat1, 6)], [round(lon2, 6), round(lat2, 6)]
        if not out:
            return [sp, ep]
        if hav(lat1, lon1, out[0][1], out[0][0]) > 15.0:
            out.insert(0, sp)
        if hav(lat2, lon2, out[-1][1], out[-1][0]) > 15.0:
            out.append(ep)
        return out if len(out) >= 2 else [sp, ep]

    def materialize_itinerary(
        self,
        cand: Dict[str, Any],
        orig_lat: float,
        orig_lon: float,
        dest_lat: float,
        dest_lon: float,
        walk_fn: Callable[[float, float, float, float, bool], Dict[str, Any]],
        pack_fn: Callable[[List[Dict[str, Any]], int, int], Dict[str, Any]],
        allow_osrm: bool = True,
        pax_cat: str = 'adult',
        as_of_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Convert a candidate RAPTOR path into full frontend/AI itinerary JSON with real geometry and fares."""
        legs: List[Dict[str, Any]] = []
        raw_steps = cand['steps']

        # Compute actual Metro interchange group fares cleanly (e.g. Purple -> CVC -> Aqua = 1 ticket)
        metro_indices = [i for i, s in enumerate(raw_steps) if s['mode'] == 'METRO']
        metro_group_fares: Dict[int, Dict[str, Any]] = {}
        mi = 0
        while mi < len(metro_indices):
            s_idx = metro_indices[mi]
            e_idx = s_idx
            while mi + 1 < len(metro_indices) and metro_indices[mi + 1] <= e_idx + 2:
                # Check only walk/interchange between consecutive Metro legs (<= 1 intermediate step)
                between = raw_steps[e_idx + 1 : metro_indices[mi + 1]]
                if all(b['mode'] == 'WALK' for b in between):
                    e_idx = metro_indices[mi + 1]
                    mi += 1
                else:
                    break
            first_st = self.stops[raw_steps[s_idx]['from_sid']]
            last_st = self.stops[raw_steps[e_idx]['to_sid']]
            mf = pune_metro_fares.calculate_metro_fare(
                first_st.get('metro_code') or first_st['name'],
                last_st.get('metro_code') or last_st['name'],
            )
            metro_group_fares[s_idx] = mf
            for k in range(s_idx + 1, e_idx + 1):
                if raw_steps[k]['mode'] == 'METRO':
                    metro_group_fares[k] = {
                        'fare_inr': 0,
                        'status': mf.get('status'),
                        'source_url': mf.get('source_url'),
                        'included_in_interchange_ticket': True,
                    }
            mi += 1

        real_walk_total_s = 0
        for s_idx, st in enumerate(raw_steps):
            mode = st['mode']
            if mode == 'WALK':
                kind = st['kind']
                if kind == 'access':
                    to_nd = self.stops[st['to_sid']]
                    w = walk_fn(orig_lat, orig_lon, to_nd['lat'], to_nd['lon'], allow_osrm)
                    to_lbl = f"{to_nd['name']} Metro Station" if to_nd['mode'] == 'METRO' else to_nd['name']
                    leg = {
                        'mode': 'WALK',
                        'from_name': 'Origin',
                        'to_name': to_lbl,
                        'distance_m': w['distance_m'],
                        'duration_min': max(1, round(w['duration_s'] / 60)),
                        'walking_basis': w['walking_basis'],
                        'coords': w['coords'],
                    }
                    real_walk_total_s += w['duration_s']
                elif kind == 'egress':
                    fr_nd = self.stops[st['from_sid']]
                    w = walk_fn(fr_nd['lat'], fr_nd['lon'], dest_lat, dest_lon, allow_osrm)
                    fr_lbl = f"{fr_nd['name']} Metro Station" if fr_nd['mode'] == 'METRO' else fr_nd['name']
                    leg = {
                        'mode': 'WALK',
                        'from_name': fr_lbl,
                        'to_name': 'Destination',
                        'distance_m': w['distance_m'],
                        'duration_min': max(1, round(w['duration_s'] / 60)),
                        'walking_basis': w['walking_basis'],
                        'coords': w['coords'],
                    }
                    real_walk_total_s += w['duration_s']
                else:
                    fr_nd, to_nd = self.stops[st['from_sid']], self.stops[st['to_sid']]
                    w = walk_fn(fr_nd['lat'], fr_nd['lon'], to_nd['lat'], to_nd['lon'], False)
                    leg = {
                        'mode': 'WALK',
                        'from_name': fr_nd['name'],
                        'to_name': to_nd['name'],
                        'distance_m': w['distance_m'],
                        'duration_min': max(1, round(w['duration_s'] / 60)),
                        'walking_basis': w['walking_basis'],
                        'coords': w['coords'],
                        'is_transfer_walk': True,
                    }
                legs.append(leg)
            elif mode == 'BUS':
                pat = st['pattern']
                tid, deps, arrs = st['trip']
                b_pos, a_pos = st['b_pos'], st['a_pos']
                b_nd = self.stops[pat['stops'][b_pos]]
                a_nd = self.stops[pat['stops'][a_pos]]
                b_dep, a_arr = deps[b_pos], arrs[a_pos]
                seg_km = max(0.2, (pat['cum_dists'][a_pos] - pat['cum_dists'][b_pos]) / 1000.0)
                svc = pune_fares.service_type_for_route(pat['short_name'], pat['category'])
                fare_info = pune_fares.calculate_segment_fare(seg_km, service_type=svc, passenger_category=pax_cat, as_of_date=as_of_date)

                inter = [
                    {
                        'stop_id': sid,
                        'name': self.stops[sid]['name'],
                        'lat': self.stops[sid]['lat'],
                        'lon': self.stops[sid]['lon'],
                    }
                    for sid in pat['stops'][b_pos + 1 : a_pos]
                    if sid in self.stops
                ]
                coords = self.slice_track(self.bus_geoms.get(pat['route_id']), b_nd['lat'], b_nd['lon'], a_nd['lat'], a_nd['lon'])
                if len(coords) < 2:
                    coords = (
                        [[round(b_nd['lon'], 6), round(b_nd['lat'], 6)]]
                        + [[round(m['lon'], 6), round(m['lat'], 6)] for m in inter]
                        + [[round(a_nd['lon'], 6), round(a_nd['lat'], 6)]]
                    )
                legs.append({
                    'mode': 'BUS',
                    'route_id': pat['route_id'],
                    'short_name': pat['short_name'],
                    'category': pat['category'],
                    'trip_id': tid,
                    'from_stop_id': b_nd['sid'],
                    'from_name': b_nd['name'],
                    'from_lat': b_nd['lat'],
                    'from_lon': b_nd['lon'],
                    'to_stop_id': a_nd['sid'],
                    'to_name': a_nd['name'],
                    'to_lat': a_nd['lat'],
                    'to_lon': a_nd['lon'],
                    'dep_sec': b_dep,
                    'arr_sec': a_arr,
                    'dep_hhmm': _fmt_hhmm(b_dep),
                    'arr_hhmm': _fmt_hhmm(a_arr),
                    'duration_min': max(1, round((a_arr - b_dep) / 60)),
                    'stops_count': a_pos - b_pos,
                    'intermediate_stops': inter,
                    'coords': coords,
                    'distance_km': round(seg_km, 2),
                    'fare': fare_info,
                    'schedule_basis': 'SCHEDULED',
                })
            elif mode == 'METRO':
                pat = st['pattern']
                tid, deps, arrs = st['trip']
                b_pos, a_pos = st['b_pos'], st['a_pos']
                b_nd = self.stops[pat['stops'][b_pos]]
                a_nd = self.stops[pat['stops'][a_pos]]
                b_dep, a_arr = deps[b_pos], arrs[a_pos]
                seg_km = max(0.3, (pat['cum_dists'][a_pos] - pat['cum_dists'][b_pos]) / 1000.0)
                mf = metro_group_fares.get(s_idx) or pune_metro_fares.calculate_metro_fare(
                    b_nd.get('metro_code') or b_nd['name'], a_nd.get('metro_code') or a_nd['name']
                )
                inter = [
                    {
                        'stop_id': sid,
                        'name': self.stops[sid]['name'],
                        'lat': self.stops[sid]['lat'],
                        'lon': self.stops[sid]['lon'],
                    }
                    for sid in pat['stops'][b_pos + 1 : a_pos]
                    if sid in self.stops
                ]
                coords = self.slice_track(self.metro_geoms.get(pat['route_id']), b_nd['lat'], b_nd['lon'], a_nd['lat'], a_nd['lon'])
                if len(coords) < 2:
                    coords = [[round(b_nd['lon'], 6), round(b_nd['lat'], 6)]] + [
                        [round(m['lon'], 6), round(m['lat'], 6)] for m in inter
                    ] + [[round(a_nd['lon'], 6), round(a_nd['lat'], 6)]]
                legs.append({
                    'mode': 'METRO',
                    'operator': 'Pune Metro (Maha Metro)',
                    'route_id': pat['route_id'],
                    'short_name': pat['short_name'],
                    'route_color': pat['category'],
                    'from_stop_id': b_nd['sid'],
                    'from_code': b_nd.get('metro_code') or '',
                    'from_name': b_nd['name'],
                    'from_lat': b_nd['lat'],
                    'from_lon': b_nd['lon'],
                    'to_stop_id': a_nd['sid'],
                    'to_code': a_nd.get('metro_code') or '',
                    'to_name': a_nd['name'],
                    'to_lat': a_nd['lat'],
                    'to_lon': a_nd['lon'],
                    'dep_sec': b_dep,
                    'arr_sec': a_arr,
                    'dep_hhmm': _fmt_hhmm(b_dep),
                    'arr_hhmm': _fmt_hhmm(a_arr),
                    'duration_min': max(1, round((a_arr - b_dep) / 60)),
                    'stops_count': a_pos - b_pos,
                    'intermediate_stops': inter,
                    'coords': coords,
                    'distance_km': round(seg_km, 2),
                    'fare': {
                        'fare': mf.get('fare_inr'),
                        'status': mf.get('status'),
                        'service': 'Pune Metro',
                        'source': mf.get('source_url'),
                        'included_in_interchange_ticket': bool(mf.get('included_in_interchange_ticket')),
                    },
                    'schedule_basis': 'MAHA_METRO_OFFICIAL_TIMETABLE',
                })

        transit_legs = [l for l in legs if l['mode'] in ('BUS', 'METRO')]
        transfers = max(0, len(transit_legs) - 1)
        last_transit_arr = transit_legs[-1]['arr_sec']
        first_transit_dep = transit_legs[0]['dep_sec']
        acc_w_s = int(round(legs[0]['duration_min'] * 60)) if (legs and legs[0]['mode'] == 'WALK') else 0
        eg_w_s = int(round(legs[-1]['duration_min'] * 60)) if (legs and legs[-1]['mode'] == 'WALK') else 0
        total_sec = (last_transit_arr + eg_w_s) - max(cand['dep_sec'], first_transit_dep - acc_w_s)
        total_min = max(1, round(total_sec / 60.0))
        return pack_fn(legs, transfers, total_min)
