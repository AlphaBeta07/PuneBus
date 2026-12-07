#!/usr/bin/env python3
"""Pune Location Search, Nearest PMPML Stops, Pedestrian Walk Paths & O-D Planner.

Runs directly over `pune-adaptation/data/pune_transit.db` + official `pune_fares.py`.
- Geocoding: OpenStreetMap Photon / Nominatim bounded to Pune, with verified
  landmark catalog fallback for offline resilience & rate-limit protection.
- Nearby Stops: progressive spatial scan (500 m -> 1 km -> 2 km) + OSRM foot
  walking distance/geometry when reachable (explicitly labelled `osrm_foot` or
  `straight_line_approx` when falling back so straight-line is never mislabelled).
- Journey Planner: Direct (`0`-transfer) & `1`-transfer scheduled bus itineraries
  from real `pune.zip` `stop_times`, per-leg official PMPML fares & pass comparison.
"""
from __future__ import annotations

import collections
import concurrent.futures
import contextlib
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import zipfile
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'server'))
import otp_client  # noqa: E402
import pune_fares  # noqa: E402
import pune_gtfs_raptor  # noqa: E402
import pune_metro_fares  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
EARTH_K = 111320.0
WALK_SPEED_MPS = 1.30  # 4.68 km/h pedestrian pace
PUNE_BBOX = (73.45, 18.10, 74.45, 18.92)  # W, S, E, N

# Curated verified public Pune landmarks & neighborhoods (fallback + instant boost before external rate-limited call)
VERIFIED_LANDMARKS: List[Dict[str, Any]] = [
    {'name': 'Hexaware Technologies Hinjawadi Phase 3', 'lat': 18.5809, 'lon': 73.6881, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 3'},
    {'name': 'Infosys Limited Hinjawadi Phase 2', 'lat': 18.5934, 'lon': 73.7080, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 2'},
    {'name': 'Infosys Limited Hinjawadi Phase 1', 'lat': 18.5861, 'lon': 73.7337, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 1'},
    {'name': 'TCS Sahyadri Park Hinjawadi Phase 3', 'lat': 18.5811, 'lon': 73.6877, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 3'},
    {'name': 'Wipro Circle Hinjawadi Phase 2', 'lat': 18.5968, 'lon': 73.7182, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 2'},
    {'name': 'Hinjawadi Phase 1 Chowk', 'lat': 18.5913, 'lon': 73.7389, 'kind': 'IT Park', 'area': 'Hinjawadi'},
    {'name': 'Sunbeam Infotech Hinjawadi', 'lat': 18.5924, 'lon': 73.7368, 'kind': 'Institute', 'area': 'Hinjawadi'},
    {'name': 'Sunbeam Institute Karve Nagar / Gultekdi', 'lat': 18.4945, 'lon': 73.8687, 'kind': 'Institute', 'area': 'Market Yard'},
    {'name': 'Pune Railway Station (Pune Junction)', 'lat': 18.5289, 'lon': 73.8744, 'kind': 'Railway Station', 'area': 'Pune Station'},
    {'name': 'Pune International Airport Lohegaon', 'lat': 18.5822, 'lon': 73.9197, 'kind': 'Airport', 'area': 'Lohegaon'},
    {'name': 'Swargate Bus Stand', 'lat': 18.5018, 'lon': 73.8636, 'kind': 'Transit Hub', 'area': 'Swargate'},
    {'name': 'Shivajinagar Bus Stand', 'lat': 18.5308, 'lon': 73.8475, 'kind': 'Transit Hub', 'area': 'Shivajinagar'},
    {'name': 'Civil Court / District Court Pune', 'lat': 18.5268, 'lon': 73.8573, 'kind': 'Interchange Hub', 'area': 'Shivajinagar'},
    {'name': 'Deccan Gymkhana', 'lat': 18.5158, 'lon': 73.8414, 'kind': 'Commercial Hub', 'area': 'Deccan'},
    {'name': 'Viman Nagar (Datta Mandir Chowk)', 'lat': 18.5679, 'lon': 73.9143, 'kind': 'Neighborhood', 'area': 'Viman Nagar'},
    {'name': 'Phoenix Marketcity Viman Nagar', 'lat': 18.5621, 'lon': 73.9167, 'kind': 'Mall', 'area': 'Viman Nagar'},
    {'name': 'Symbiosis Campus Viman Nagar', 'lat': 18.5656, 'lon': 73.9082, 'kind': 'University', 'area': 'Viman Nagar'},
    {'name': 'Kothrud Depot / Karve Road', 'lat': 18.5067, 'lon': 73.8065, 'kind': 'Transit Hub', 'area': 'Kothrud'},
    {'name': 'Kothrud Stand (Karve Statue)', 'lat': 18.4998, 'lon': 73.8136, 'kind': 'Neighborhood', 'area': 'Kothrud'},
    {'name': 'MIT WPU Kothrud', 'lat': 18.5177, 'lon': 73.8148, 'kind': 'University', 'area': 'Kothrud'},
    {'name': 'Katraj Chowk / PMPML Terminus', 'lat': 18.4475, 'lon': 73.8585, 'kind': 'Transit Hub', 'area': 'Katraj'},
    {'name': 'Bharati Vidyapeeth Katraj', 'lat': 18.4575, 'lon': 73.8508, 'kind': 'University', 'area': 'Katraj'},
    {'name': 'Magarpatta Cybercity', 'lat': 18.5142, 'lon': 73.9276, 'kind': 'IT Park', 'area': 'Hadapsar'},
    {'name': 'EON IT Park Kharadi', 'lat': 18.5522, 'lon': 73.9519, 'kind': 'IT Park', 'area': 'Kharadi'},
    {'name': 'Seasons Mall Magarpatta', 'lat': 18.5196, 'lon': 73.9314, 'kind': 'Mall', 'area': 'Hadapsar'},
    {'name': 'Savitribai Phule Pune University (SPPU)', 'lat': 18.5529, 'lon': 73.8247, 'kind': 'University', 'area': 'Ganeshkhind'},
    {'name': 'COEP Technological University', 'lat': 18.5293, 'lon': 73.8565, 'kind': 'College', 'area': 'Shivajinagar'},
    {'name': 'Ruby Hall Clinic', 'lat': 18.5335, 'lon': 73.8774, 'kind': 'Hospital', 'area': 'Bund Garden'},
    {'name': 'Sassoon General Hospital', 'lat': 18.5257, 'lon': 73.8707, 'kind': 'Hospital', 'area': 'Pune Station'},
    {'name': 'Deenanath Mangeshkar Hospital', 'lat': 18.5023, 'lon': 73.8327, 'kind': 'Hospital', 'area': 'Erandwane'},
    {'name': 'Nigdi Bhakti Shakti Chowk', 'lat': 18.6584, 'lon': 73.7679, 'kind': 'Transit Hub', 'area': 'Nigdi PCMC'},
    {'name': 'PCMC Bhavan Pimpri', 'lat': 18.6279, 'lon': 73.8007, 'kind': 'Civic Hub', 'area': 'Pimpri'},
    {'name': 'Pimpri Chowk', 'lat': 18.6270, 'lon': 73.8049, 'kind': 'Commercial Hub', 'area': 'Pimpri'},
    {'name': 'Chinchwad Station', 'lat': 18.6403, 'lon': 73.7917, 'kind': 'Railway Station', 'area': 'Chinchwad'},
    {'name': 'Aundh Parihar Chowk', 'lat': 18.5582, 'lon': 73.8075, 'kind': 'Neighborhood', 'area': 'Aundh'},
    {'name': 'Baner Balewadi Phata', 'lat': 18.5642, 'lon': 73.7798, 'kind': 'Neighborhood', 'area': 'Baner'},
    {'name': 'Wakad Bhumkar Chowk', 'lat': 18.6064, 'lon': 73.7517, 'kind': 'Transit Hub', 'area': 'Wakad'},
    {'name': 'Hadapsar Gadital', 'lat': 18.5008, 'lon': 73.9369, 'kind': 'Transit Hub', 'area': 'Hadapsar'},
    {'name': 'Koregaon Park (Lane 7 / Osho Ashram)', 'lat': 18.5362, 'lon': 73.8939, 'kind': 'Neighborhood', 'area': 'Koregaon Park'},
    {'name': 'MG Road Camp (Pulgate)', 'lat': 18.5094, 'lon': 73.8794, 'kind': 'Commercial Hub', 'area': 'Camp'},
    {'name': 'FC Road (Fergusson College)', 'lat': 18.5227, 'lon': 73.8412, 'kind': 'College', 'area': 'Shivajinagar'},
    {'name': 'Shaniwar Wada', 'lat': 18.5196, 'lon': 73.8553, 'kind': 'Landmark', 'area': 'Kasba Peth'},
    {'name': 'Warje Malwadi Chowk', 'lat': 18.4856, 'lon': 73.7995, 'kind': 'Neighborhood', 'area': 'Warje'},
    {'name': 'Kondhwa Khurd (NIBM Road)', 'lat': 18.4750, 'lon': 73.8942, 'kind': 'Neighborhood', 'area': 'Kondhwa'},
]


def hav(la1: float, lo1: float, la2: float, lo2: float) -> float:
    p = math.pi / 180.0
    a = (
        math.sin((la2 - la1) * p / 2) ** 2
        + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2
    )
    return 12742000.0 * math.asin(math.sqrt(min(1.0, a)))


class PunePlacesRouter:
    """Thread-safe SQLite transit query, geocode & multi-transfer O-D planner."""

    def __init__(self, db_path: str, offline_external: Optional[bool] = None):
        self.db_path = db_path
        self.offline_external = (
            offline_external if offline_external is not None
            else os.environ.get('PUNEBUS_OFFLINE', '0') == '1'
        )
        self._geo_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._walk_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._osrm_dead_until = 0.0
        self._last_nominatim = 0.0
        self._metro_stations = self._load_metro_stations()
        self._bus_route_geoms: Optional[Dict[str, List[List[float]]]] = None
        self._metro_line_geoms: Optional[Dict[str, List[List[float]]]] = None
        self._geom_lock = threading.Lock()
        self._raptor = pune_gtfs_raptor.PuneGtfsRaptor(ROOT, self.db_path)

    @staticmethod
    def _set_bounded_cache(cache: Dict[str, Any], key: str, value: Any, max_entries: int = 1024) -> None:
        if len(cache) >= max_entries:
            oldest_key = next(iter(cache))
            cache.pop(oldest_key, None)
        cache[key] = value

    def _get_bus_route_geoms(self) -> Dict[str, List[List[float]]]:
        if self._bus_route_geoms is not None:
            return self._bus_route_geoms
        with self._geom_lock:
            if self._bus_route_geoms is not None:
                return self._bus_route_geoms
            out: Dict[str, List[List[float]]] = {}
            for fname in ('pmpml_routes.geojson', 'routes_lite.geojson'):
                path = os.path.join(ROOT, 'web', 'data', fname)
                if not os.path.exists(path):
                    continue
                try:
                    with open(path, encoding='utf-8') as fh:
                        gj = json.load(fh)
                    for feat in gj.get('features') or []:
                        props = feat.get('properties') or {}
                        geom = feat.get('geometry') or {}
                        code = str(props.get('code') or '').strip()
                        if not code or code in out:
                            continue
                        gtype = geom.get('type')
                        raw = geom.get('coordinates') or []
                        coords = raw if gtype == 'LineString' else ([pt for seg in raw for pt in seg] if gtype == 'MultiLineString' else [])
                        if len(coords) >= 2:
                            out[code] = [[round(float(c[0]), 6), round(float(c[1]), 6)] for c in coords]
                except Exception:
                    pass
                if out:
                    break
            self._bus_route_geoms = out
            return self._bus_route_geoms

    def _get_metro_line_geoms(self) -> Dict[str, List[List[float]]]:
        if self._metro_line_geoms is not None:
            return self._metro_line_geoms
        with self._geom_lock:
            if self._metro_line_geoms is not None:
                return self._metro_line_geoms
            out: Dict[str, List[List[float]]] = {}
            path = os.path.join(ROOT, 'web', 'data', 'metro_lines.geojson')
            if os.path.exists(path):
                try:
                    with open(path, encoding='utf-8') as fh:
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
                            out[rid] = [[round(float(c[0]), 6), round(float(c[1]), 6)] for c in coords]
                except Exception:
                    pass
            self._metro_line_geoms = out
            return self._metro_line_geoms

    @staticmethod
    def _slice_track_coords(
        track: Optional[List[List[float]]],
        lat1: float,
        lon1: float,
        lat2: float,
        lon2: float,
    ) -> List[List[float]]:
        if not track or len(track) < 2:
            return []
        i0 = min(range(len(track)), key=lambda i: hav(lat1, lon1, track[i][1], track[i][0]))
        # Prefer downstream segment vertex matching working direction, falling back to full track if reversed
        if i0 + 1 < len(track):
            i1_fwd = min(range(i0, len(track)), key=lambda i: hav(lat2, lon2, track[i][1], track[i][0]))
            fwd_dist = hav(lat2, lon2, track[i1_fwd][1], track[i1_fwd][0])
        else:
            i1_fwd, fwd_dist = i0, float('inf')
        i1_all = min(range(len(track)), key=lambda i: hav(lat2, lon2, track[i][1], track[i][0]))
        all_dist = hav(lat2, lon2, track[i1_all][1], track[i1_all][0])
        i1 = i1_fwd if (fwd_dist <= 300.0 or fwd_dist <= all_dist * 1.15) else i1_all

        seg = track[i0:i1 + 1] if i0 <= i1 else list(reversed(track[i1:i0 + 1]))
        out = [list(pt) for pt in seg]
        start_pt = [round(lon1, 6), round(lat1, 6)]
        end_pt = [round(lon2, 6), round(lat2, 6)]
        if not out:
            return [start_pt, end_pt]
        if hav(lat1, lon1, out[0][1], out[0][0]) > 15.0:
            out.insert(0, start_pt)
        if hav(lat2, lon2, out[-1][1], out[-1][0]) > 15.0:
            out.append(end_pt)
        if len(out) < 2:
            return [start_pt, end_pt]
        return out

    def _load_metro_stations(self) -> List[Dict[str, Any]]:
        path = os.path.join(ROOT, 'web', 'data', 'metro_stations.geojson')
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding='utf-8') as fh:
                gj = json.load(fh)
            out = []
            for f in gj.get('features') or []:
                c = (f.get('geometry') or {}).get('coordinates') or []
                p = f.get('properties') or {}
                if len(c) >= 2 and p.get('name'):
                    out.append({
                        'code': p.get('code', ''),
                        'name': p['name'],
                        'line': p.get('line', 'Pune Metro'),
                        'color': p.get('color', '#0284c7'),
                        'is_interchange': bool(p.get('is_interchange')),
                        'lat': float(c[1]),
                        'lon': float(c[0]),
                    })
            return out
        except Exception:
            return []

    def _conn(self):
        c = sqlite3.connect(self.db_path, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return contextlib.closing(c)

    @staticmethod
    def _is_external_city_query(ql: str) -> bool:
        ext = (
            'london', 'new york', 'paris', 'tokyo', 'dubai', 'singapore',
            'mumbai', 'delhi', 'new delhi', 'bengaluru', 'bangalore',
            'chennai', 'hyderabad', 'kolkata', 'ahmedabad', 'surat', 'goa', 'nagpur', 'nashik',
        )
        if any(k in ql for k in ('pune', 'pcmc', 'road', 'marg', 'chowk', 'highway', 'expressway', 'bridge', 'nagar', 'peth', 'wadi', 'stop', 'station')):
            return False
        return any(re.search(rf'\b{re.escape(c)}\b', ql) for c in ext)

    def geocode(self, q: str, limit: int = 8) -> Dict[str, Any]:
        query = (q or '').strip()
        if len(query) < 2:
            return {'query': query, 'results': []}
        ql = query.lower()
        if self._is_external_city_query(ql):
            return {'query': query, 'results': [], 'outside_service_area': True}
        # Normalize punctuation and optional regional suffixes (", Pune", ", PCMC", ", Maharashtra")
        clean_ql = re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]+', ' ', ql)).strip()
        stripped_ql = re.sub(r'\b(?:pune|pcmc|pimpri chinchwad|maharashtra|india)\b', ' ', clean_ql)
        stripped_ql = re.sub(r'\s+', ' ', stripped_ql).strip()
        match_ql = stripped_ql if len(stripped_ql) >= 2 else clean_ql
        all_toks = [t for t in clean_ql.split() if len(t) >= 2]
        toks = [t for t in all_toks if t not in {'pune', 'pcmc', 'maharashtra', 'india'}] or all_toks

        cache_k = f'{clean_ql}:{limit}'
        now = time.time()
        hit = self._geo_cache.get(cache_k)
        if hit and now - hit[0] < 900:
            return {'query': query, 'results': hit[1], 'cached': True}

        results: List[Dict[str, Any]] = []
        seen_pts: List[Tuple[float, float]] = []

        def add_item(item: Dict[str, Any]) -> None:
            la, lo = float(item['lat']), float(item['lon'])
            if not (PUNE_BBOX[1] <= la <= PUNE_BBOX[3] and PUNE_BBOX[0] <= lo <= PUNE_BBOX[2]):
                return
            for sla, slo in seen_pts:
                if hav(la, lo, sla, slo) < 40.0 and item['name'].lower() in {r['name'].lower() for r in results}:
                    return
            seen_pts.append((la, lo))
            results.append(item)

        # 1a. Verified official Pune Metro stations
        for ms in self._metro_stations:
            # Avoid substring noise for unrelated queries; match station name/code/line or explicit interchange alias
            base_hay = f"{ms['name']} {ms['code']} {ms['line']} metro".lower()
            extra = ' civil court' if ms['code'] == 'CVC' else (' nal stop' if ms['code'] == 'NST' else (' ideal colony' if ms['code'] == 'ICY' else (' mangalwar peth' if ms['code'] == 'MGA' else '')))
            full_hay = re.sub(r'[^a-z0-9 ]+', ' ', base_hay + extra)
            if match_ql in full_hay or (toks and all(t in full_hay for t in toks)):
                add_item({
                    'name': f"{ms['name']} Metro Station",
                    'subtitle': f"Pune Metro · {ms['line']} ({ms['code']})",
                    'lat': ms['lat'],
                    'lon': ms['lon'],
                    'code': ms['code'],
                    'source': 'pune_metro_official',
                    'kind': 'Metro Station',
                })

        # 1b. Verified landmarks exact/substring match
        for lm in VERIFIED_LANDMARKS:
            hay = re.sub(r'[^a-z0-9 ]+', ' ', f"{lm['name']} {lm['area']} {lm['kind']}".lower())
            if match_ql in hay or (toks and all(t in hay for t in toks)):
                add_item({
                    'name': lm['name'],
                    'subtitle': f"{lm['kind']} · {lm['area']}, Pune",
                    'lat': lm['lat'],
                    'lon': lm['lon'],
                    'source': 'verified_pune_landmark',
                    'kind': lm['kind'],
                })

        # 2. Check GTFS bus stops (both normalized substring and multi-token match)
        if len(results) < limit and os.path.exists(self.db_path):
            with self._conn() as conn:
                rows = conn.execute(
                    'SELECT stop_id, stop_name, lat, lon FROM stops WHERE lower(stop_name) LIKE ? LIMIT ?',
                    (f'%{match_ql}%', limit),
                ).fetchall()
                if not rows and len(toks) > 1:
                    core_toks = [t for t in toks if t not in {'bus', 'stand', 'stop'}] or toks
                    cond = ' AND '.join('lower(stop_name) LIKE ?' for _ in core_toks[:4])
                    rows = conn.execute(
                        f'SELECT stop_id, stop_name, lat, lon FROM stops WHERE {cond} LIMIT ?',
                        [f'%{t}%' for t in core_toks[:4]] + [limit],
                    ).fetchall()
                for row in rows:
                    add_item({
                        'name': row['stop_name'],
                        'subtitle': f"PMPML Bus Stop (ID {row['stop_id']})",
                        'lat': row['lat'],
                        'lon': row['lon'],
                        'stop_id': row['stop_id'],
                        'source': 'gtfs_stop',
                        'kind': 'Bus Stop',
                    })

        # 3. External Photon (OSM) + Nominatim fallback when online and local matches are sparse
        if not self.offline_external and len(results) < 3:
            try:
                with httpx.Client(timeout=2.0, headers={'User-Agent': 'PuneBus/1.0 (contact: punebus-local)'}) as cli:
                    r = cli.get('https://photon.komoot.io/api/', params={
                        'q': query if 'pune' in ql or 'pimpri' in ql else f'{query} Pune',
                        'lat': 18.5204, 'lon': 73.8567,
                        'bbox': f'{PUNE_BBOX[0]},{PUNE_BBOX[1]},{PUNE_BBOX[2]},{PUNE_BBOX[3]}',
                        'limit': limit,
                    })
                    if r.status_code == 200:
                        for feat in (r.json() or {}).get('features') or []:
                            coords = (feat.get('geometry') or {}).get('coordinates') or []
                            props = feat.get('properties') or {}
                            if len(coords) >= 2 and props.get('name'):
                                parts = [props.get('district') or props.get('suburb'), props.get('city') or props.get('county'), 'Maharashtra']
                                sub = ', '.join(dict.fromkeys(p for p in parts if p))
                                add_item({
                                    'name': props['name'],
                                    'subtitle': sub or 'Pune, Maharashtra',
                                    'lat': round(float(coords[1]), 6),
                                    'lon': round(float(coords[0]), 6),
                                    'source': 'photon_osm',
                                    'kind': props.get('osm_value') or 'Place',
                                })
            except Exception:
                pass

            if len(results) == 0 and time.time() - self._last_nominatim >= 1.05:
                self._last_nominatim = time.time()
                try:
                    with httpx.Client(timeout=2.5, headers={'User-Agent': 'PuneBus/1.0 (contact: punebus-local)'}) as cli:
                        r = cli.get('https://nominatim.openstreetmap.org/search', params={
                            'q': query if 'pune' in ql else f'{query}, Pune, Maharashtra, India',
                            'format': 'jsonv2', 'bounded': 1,
                            'viewbox': f'{PUNE_BBOX[0]},{PUNE_BBOX[3]},{PUNE_BBOX[2]},{PUNE_BBOX[1]}',
                            'limit': min(5, limit),
                        })
                        if r.status_code == 200:
                            for row in r.json() or []:
                                add_item({
                                    'name': (row.get('display_name') or query).split(',')[0].strip(),
                                    'subtitle': ', '.join((row.get('display_name') or '').split(',')[1:4]).strip(),
                                    'lat': round(float(row['lat']), 6),
                                    'lon': round(float(row['lon']), 6),
                                    'source': 'nominatim_osm',
                                    'kind': row.get('type') or 'Place',
                                })
                except Exception:
                    pass

        out = results[:limit]
        self._set_bounded_cache(self._geo_cache, cache_k, (now, out))
        return {'query': query, 'results': out}

    def walk_info(self, la1: float, lo1: float, la2: float, lo2: float, allow_osrm: bool = True) -> Dict[str, Any]:
        """Compute pedestrian path via local Valhalla -> OSRM foot -> honestly labelled approximation."""
        straight_m = hav(la1, lo1, la2, lo2)
        if straight_m < 25:
            return {
                'distance_m': int(round(straight_m)),
                'duration_s': max(5, int(round(straight_m / WALK_SPEED_MPS))),
                'walking_basis': 'valhalla_osm_pedestrian' if os.environ.get('PUNEBUS_DISABLE_VALHALLA', '0') != '1' else 'straight_line_approx',
                'coords': [[round(lo1, 6), round(la1, 6)], [round(lo2, 6), round(la2, 6)]],
            }
        ck = f'{la1:.4f},{lo1:.4f}->{la2:.4f},{lo2:.4f}'
        now = time.time()
        cached = self._walk_cache.get(ck)
        if cached and now - cached[0] < 1800:
            return cached[1]

        # 1. Local OSM Valhalla pedestrian graph
        val = otp_client.valhalla_walk(la1, lo1, la2, lo2, timeout=1.2)
        if val is not None:
            self._set_bounded_cache(self._walk_cache, ck, (now, val))
            return val

        # 2. External OSRM foot fallback if allowed (with fast failure backoff & driving-loop guard)
        if allow_osrm and not self.offline_external and now >= getattr(self, '_osrm_dead_until', 0.0):
            try:
                url = f'https://router.project-osrm.org/route/v1/foot/{lo1},{la1};{lo2},{la2}'
                with httpx.Client(timeout=1.4, headers={'User-Agent': 'PuneBus/1.0'}) as cli:
                    r = cli.get(url, params={'overview': 'simplified', 'geometries': 'geojson'})
                    if r.status_code == 200:
                        rts = (r.json() or {}).get('routes') or []
                        if rts:
                            dist_m = int(round(float(rts[0]['distance'])))
                            # Guard against OSRM demo server's driving-profile U-turn loops for pedestrian links
                            if dist_m <= max(int(straight_m * 1.75), 350):
                                dur_s = int(round(dist_m / WALK_SPEED_MPS))
                                res = {
                                    'distance_m': dist_m,
                                    'duration_s': dur_s,
                                    'walking_basis': 'osrm_foot',
                                    'coords': rts[0]['geometry']['coordinates'],
                                }
                                self._set_bounded_cache(self._walk_cache, ck, (now, res))
                                return res
                    elif r.status_code == 429 or r.status_code >= 500:
                        self._osrm_dead_until = time.time() + 20.0
            except Exception:
                self._osrm_dead_until = time.time() + 20.0

        approx_m = int(round(straight_m * 1.28))
        res = {
            'distance_m': approx_m,
            'duration_s': max(20, int(round(approx_m / WALK_SPEED_MPS))),
            'walking_basis': 'straight_line_approx',
            'note': 'Pedestrian street routing unavailable — shown using 1.28x straight-line estimate.',
            'coords': [[round(lo1, 6), round(la1, 6)], [round(lo2, 6), round(la2, 6)]],
        }
        self._set_bounded_cache(self._walk_cache, ck, (now, res))
        return res

    def nearby_stops(self, lat: float, lon: float, radii_m: Tuple[int, ...] = (500, 1000, 2000), limit: int = 10) -> Dict[str, Any]:
        """Progressive 500m -> 1km -> 2km nearby PMPML stop lookup with serving routes."""
        if not os.path.exists(self.db_path):
            return {'stops': [], 'routes': [], 'radius_used_m': 0}

        with self._conn() as conn:
            chosen_stops = []
            radius_used = radii_m[-1]
            for rad in radii_m:
                dlat = rad / EARTH_K + 0.002
                dlon = rad / (math.cos(math.radians(lat)) * EARTH_K) + 0.002
                rows = conn.execute(
                    'SELECT stop_id, stop_name, lat, lon FROM stops WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?',
                    (lat - dlat, lat + dlat, lon - dlon, lon + dlon),
                ).fetchall()
                cands = []
                for row in rows:
                    dm = hav(lat, lon, row['lat'], row['lon'])
                    if dm <= rad:
                        cands.append((dm, dict(row)))
                cands.sort(key=lambda x: x[0])
                if cands:
                    # Deduplicate same physical stop cluster name across opposite bays/squares (normalized spaces, within 260m)
                    dedup = []
                    for dm, s in cands:
                        sn_norm = ' '.join((s.get('stop_name') or '').lower().split())
                        prev = next(
                            (
                                d for d in dedup
                                if ' '.join((d.get('stop_name') or '').lower().split()) == sn_norm
                                and hav(s['lat'], s['lon'], d['lat'], d['lon']) < 260
                            ),
                            None,
                        )
                        if prev is not None:
                            prev.setdefault('_bay_ids', [prev['stop_id']]).append(s['stop_id'])
                            continue
                        s['straight_m'] = round(dm)
                        s['_bay_ids'] = [s['stop_id']]
                        dedup.append(s)
                    chosen_stops = dedup[:limit]
                    radius_used = rad
                    if len(chosen_stops) >= 3 or rad == radii_m[-1]:
                        break

            # Pre-compute pedestrian paths concurrently across chosen stops & nearest Metro stations
            nearby_metro: List[Tuple[float, Dict[str, Any]]] = []
            for ms in self._metro_stations:
                dm = hav(lat, lon, ms['lat'], ms['lon'])
                if dm <= 3000:
                    nearby_metro.append((dm, ms))
            nearby_metro.sort(key=lambda x: x[0])
            top_metros = nearby_metro[:4]

            walk_jobs: List[Tuple[str, int, float, float, bool]] = []
            for idx, st in enumerate(chosen_stops):
                walk_jobs.append(('stop', idx, st['lat'], st['lon'], False))
            for idx, (_, ms) in enumerate(top_metros):
                walk_jobs.append(('metro', idx, ms['lat'], ms['lon'], False))

            walk_results: Dict[Tuple[str, int], Dict[str, Any]] = {}
            if walk_jobs:
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                    futs = {
                        pool.submit(self.walk_info, lat, lon, la2, lo2, allow_osrm=ao): (kind, idx)
                        for kind, idx, la2, lo2, ao in walk_jobs
                    }
                    for fut, key in futs.items():
                        walk_results[key] = fut.result()

            route_rank: Dict[str, Dict[str, Any]] = {}
            for idx, st in enumerate(chosen_stops):
                w = walk_results[('stop', idx)]
                st['walk_m'] = w['distance_m']
                st['walk_min'] = max(1, round(w['duration_s'] / 60))
                st['walking_basis'] = w['walking_basis']
                st['walk_coords'] = w['coords']

                bay_ids = st.pop('_bay_ids', [st['stop_id']])
                ph = ','.join('?' * len(bay_ids))
                r_rows = conn.execute(
                    f'SELECT DISTINCT r.route_id, r.short_name, r.category, r.origin, r.destination, r.trips_count '
                    f'FROM route_stops rs JOIN routes r ON r.route_id = rs.route_id '
                    f'WHERE rs.stop_id IN ({ph}) ORDER BY r.trips_count DESC',
                    bay_ids,
                ).fetchall()
                st['routes'] = [dict(rr) for rr in r_rows]
                for rr in st['routes']:
                    sn = rr['short_name']
                    cur = route_rank.get(sn)
                    score = (st['walk_m'] / 50.0) - math.log1p(rr['trips_count'] or 1)
                    if cur is None or score < cur['_score']:
                        route_rank[sn] = {
                            'short_name': sn,
                            'route_id': rr['route_id'],
                            'category': rr['category'],
                            'origin': rr['origin'],
                            'destination': rr['destination'],
                            'trips_count': rr['trips_count'],
                            'nearest_stop': st['stop_name'],
                            'nearest_stop_id': st['stop_id'],
                            'walk_m': st['walk_m'],
                            'walk_min': st['walk_min'],
                            '_score': score,
                        }

        ranked_routes = sorted(route_rank.values(), key=lambda x: x['_score'])[:20]
        for r in ranked_routes:
            r.pop('_score', None)

        metro_out: List[Dict[str, Any]] = []
        for idx, (dm, ms) in enumerate(top_metros):
            w = walk_results[('metro', idx)]
            metro_out.append({
                'code': ms['code'],
                'name': ms['name'],
                'line': ms['line'],
                'color': ms['color'],
                'is_interchange': ms['is_interchange'],
                'lat': ms['lat'],
                'lon': ms['lon'],
                'straight_m': round(dm),
                'walk_m': w['distance_m'],
                'walk_min': max(1, round(w['duration_s'] / 60)),
                'walking_basis': w['walking_basis'],
                'walk_coords': w['coords'],
            })

        return {
            'lat': lat,
            'lon': lon,
            'radius_used_m': radius_used,
            'stops': chosen_stops,
            'metro_stations': metro_out,
            'suitable_routes': ranked_routes,
        }

    def _sort_itineraries(self, items: List[Dict[str, Any]], sort_by: str) -> List[Dict[str, Any]]:
        key_fns = {
            'fastest': lambda j: (j['total_minutes'], j['transfers'], j['walk_meters']),
            'least_walking': lambda j: (j['walk_meters'], j['total_minutes'], j['transfers']),
            'fewest_transfers': lambda j: (j['transfers'], j['total_minutes'], j['walk_meters']),
            'cheapest': lambda j: (j['total_fare_inr'] if j['total_fare_inr'] is not None else 99999, j['total_minutes'], j['transfers']),
            'earliest_departure': lambda j: (j.get('start_epoch', 0), j['total_minutes'], j['transfers']),
        }
        out = list(items)
        out.sort(key=key_fns.get(sort_by, key_fns['fastest']))
        return out

    def _run_raptor_modes(
        self,
        orig_lat: float,
        orig_lon: float,
        dest_lat: float,
        dest_lon: float,
        dep_sec: int,
        walk_limit: int,
        max_transfers: int,
        want_bus: bool,
        want_metro: bool,
        want_walk: bool,
        weekday_idx: int,
        passenger_category: str,
        as_of_date: Optional[str],
        sort_by: str,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int, int]:
        """Execute multimodal RAPTOR scans across enabled modes, materialize top candidates, and check walk budgets."""
        self._raptor.ensure_built()
        access_cap = walk_limit if want_walk else min(walk_limit, 550)
        allow_walk_xfers = bool(want_walk)
        orig_stops = self._raptor.nearby_graph_stops(orig_lat, orig_lon, access_cap, want_bus, want_metro)
        dest_list = self._raptor.nearby_graph_stops(dest_lat, dest_lon, access_cap, want_bus, want_metro)
        dest_stops = {sid: (wm, ws) for sid, wm, ws in dest_list}

        if not orig_stops or not dest_stops:
            return [], [], len(orig_stops), len(dest_list)

        allowed: Set[str] = set()
        if want_bus:
            allowed.add('BUS')
        if want_metro:
            allowed.add('METRO')

        raw_pool: List[Dict[str, Any]] = []
        # 1. Unrestricted mix across enabled modes
        raw_pool.extend(self._raptor.run_raptor(
            orig_stops, dest_stops, dep_sec, max_transfers, walk_limit if want_walk else min(walk_limit, 1000),
            allowed, weekday_idx=weekday_idx, allow_walk_xfers=allow_walk_xfers,
        ))
        # 2. Dedicated mode & multimodal interchange sweeps so Bus, Metro, and Bus+Metro remain diverse
        if want_bus and want_metro:
            raw_pool.extend(self._raptor.run_raptor(
                orig_stops, dest_stops, dep_sec, max_transfers, walk_limit if want_walk else min(walk_limit, 1000),
                {'BUS'}, weekday_idx=weekday_idx, allow_walk_xfers=allow_walk_xfers,
            ))
            raw_pool.extend(self._raptor.run_raptor(
                orig_stops, dest_stops, dep_sec, max_transfers, walk_limit if want_walk else min(walk_limit, 1000),
                {'METRO'}, weekday_idx=weekday_idx, allow_walk_xfers=allow_walk_xfers,
            ))
            if max_transfers >= 1:
                for rm in ([{'METRO'}, {'BUS'}], [{'BUS'}, {'METRO'}]):
                    raw_pool.extend(self._raptor.run_raptor(
                        orig_stops, dest_stops, dep_sec, max_transfers, walk_limit if want_walk else min(walk_limit, 1000),
                        allowed, weekday_idx=weekday_idx, allow_walk_xfers=allow_walk_xfers,
                        require_modes={'BUS', 'METRO'}, round_modes=rm,
                    ))
            if max_transfers >= 2:
                for rm in (
                    [{'METRO'}, {'METRO'}, {'BUS'}],
                    [{'BUS'}, {'METRO'}, {'METRO'}],
                    [{'BUS'}, {'METRO'}, {'BUS'}],
                ):
                    raw_pool.extend(self._raptor.run_raptor(
                        orig_stops, dest_stops, dep_sec, max_transfers, walk_limit if want_walk else min(walk_limit, 1000),
                        allowed, weekday_idx=weekday_idx, allow_walk_xfers=allow_walk_xfers,
                        require_modes={'BUS', 'METRO'}, round_modes=rm,
                    ))

        # 3. Direct same-route bus scan across ALL reachable stops (prevents transfer shortcutting out direct cheaper buses)
        if want_bus:
            orig_walk_map = {sid: (wm, ws) for sid, wm, ws in orig_stops}
            direct_by_sn: Dict[str, Tuple[int, Dict[str, Any]]] = {}
            for o_sid, o_wm, o_ws in orig_stops:
                for pidx, b_pos in self._raptor.stop_routes.get(o_sid, ()):
                    pat = self._raptor.patterns[pidx]
                    if pat['mode'] != 'BUS' or not self._raptor._service_active(pat, weekday_idx):
                        continue
                    stops_seq = pat['stops']
                    for a_pos in range(b_pos + 1, len(stops_seq)):
                        d_sid = stops_seq[a_pos]
                        if d_sid not in dest_stops:
                            continue
                        eg_wm, eg_ws = dest_stops[d_sid]
                        if o_wm + eg_wm > walk_limit:
                            continue
                        trip = self._raptor._earliest_trip_at(pat, b_pos, dep_sec + o_ws)
                        if not trip:
                            continue
                        final_arr = trip[2][a_pos] + eg_ws
                        tot_min = max(1, round((final_arr - dep_sec) / 60.0))
                        sn = pat['short_name']
                        cur_best = direct_by_sn.get(sn)
                        score = tot_min * 1000 + o_wm + eg_wm
                        if cur_best is None or score < cur_best[0]:
                            direct_by_sn[sn] = (score, {
                                'dep_sec': dep_sec,
                                'arr_sec': final_arr,
                                'total_minutes': tot_min,
                                'steps': [
                                    {'mode': 'WALK', 'kind': 'access', 'from_sid': None, 'to_sid': o_sid, 'walk_m': o_wm, 'walk_s': o_ws},
                                    {'mode': 'BUS', 'pattern': pat, 'trip': trip, 'b_pos': b_pos, 'a_pos': a_pos, 'from_sid': o_sid, 'to_sid': d_sid},
                                    {'mode': 'WALK', 'kind': 'egress', 'from_sid': d_sid, 'to_sid': None, 'walk_m': eg_wm, 'walk_s': eg_ws},
                                ],
                            })
            direct_sorted = sorted(direct_by_sn.values(), key=lambda x: x[0])[:8]
            raw_pool.extend(item for _, item in direct_sorted)

        # Deduplicate raw pool across transit route signature (mode, route_short_name) so stops 1-hop apart don't flood top 8
        dedup_cands: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
        for cand in raw_pool:
            sig = tuple(
                (s['mode'], s['pattern']['short_name'] if 'pattern' in s else None)
                for s in cand['steps'] if s['mode'] in ('BUS', 'METRO')
            )
            if not sig:
                continue
            est_w = sum(s.get('walk_m', 0) for s in cand['steps'] if s['mode'] == 'WALK')
            prev = dedup_cands.get(sig)
            if prev is None or (cand['arr_sec'], est_w) < (prev['arr_sec'], sum(s.get('walk_m', 0) for s in prev['steps'] if s['mode'] == 'WALK')):
                dedup_cands[sig] = cand

        # Pick diverse shortlist across direct/bus/metro/multimodal before running real OSRM/Valhalla pedestrian geometry
        all_cands = list(dedup_cands.values())
        if not all_cands:
            return [], [], len(orig_stops), len(dest_list)

        def _cand_walk_est(c: Dict[str, Any]) -> int:
            return sum(s.get('walk_m', 0) for s in c['steps'] if s['mode'] == 'WALK')

        def _cand_xfers(c: Dict[str, Any]) -> int:
            return max(0, sum(1 for s in c['steps'] if s['mode'] in ('BUS', 'METRO')) - 1)

        shortlist: List[Dict[str, Any]] = []
        seen_short: Set[int] = set()
        for bucket in (
            sorted(all_cands, key=lambda c: (c['total_minutes'], _cand_xfers(c)))[:6],
            sorted(all_cands, key=lambda c: (_cand_xfers(c), c['total_minutes']))[:4],
            sorted(all_cands, key=lambda c: (_cand_walk_est(c), c['total_minutes']))[:4],
            sorted([c for c in all_cands if any(s['mode'] == 'METRO' for s in c['steps'])], key=lambda c: c['total_minutes'])[:4],
            sorted([c for c in all_cands if any(s['mode'] == 'BUS' for s in c['steps']) and any(s['mode'] == 'METRO' for s in c['steps'])], key=lambda c: c['total_minutes'])[:4],
        ):
            for c in bucket:
                cid = id(c)
                if cid not in seen_short:
                    seen_short.add(cid)
                    shortlist.append(c)

        allow_osrm = (not self.offline_external) and want_walk
        cands_eval = shortlist[:12]
        if allow_osrm and time.time() >= getattr(self, '_osrm_dead_until', 0.0):
            walk_pairs: Set[Tuple[float, float, float, float]] = set()
            for cand in cands_eval:
                for step in cand['steps']:
                    if step['mode'] != 'WALK':
                        continue
                    f_nd = self._raptor.stops.get(step.get('from_sid')) if step.get('from_sid') else {'lat': orig_lat, 'lon': orig_lon}
                    t_nd = self._raptor.stops.get(step.get('to_sid')) if step.get('to_sid') else {'lat': dest_lat, 'lon': dest_lon}
                    if f_nd and t_nd and hav(f_nd['lat'], f_nd['lon'], t_nd['lat'], t_nd['lon']) >= 25:
                        walk_pairs.add((round(f_nd['lat'], 5), round(f_nd['lon'], 5), round(t_nd['lat'], 5), round(t_nd['lon'], 5)))
            if walk_pairs:
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                    futs = [pool.submit(self.walk_info, a, b, c, d, allow_osrm=True) for a, b, c, d in list(walk_pairs)[:18]]
                    concurrent.futures.wait(futs, timeout=2.5)

        strict_out: List[Dict[str, Any]] = []
        overshoot_out: List[Dict[str, Any]] = []
        seen_mat_sigs: Set[Tuple[Any, ...]] = set()

        for cand in cands_eval:
            it = self._raptor.materialize_itinerary(
                cand, orig_lat, orig_lon, dest_lat, dest_lon,
                walk_fn=self.walk_info, pack_fn=self._pack_itinerary,
                allow_osrm=allow_osrm, pax_cat=passenger_category, as_of_date=as_of_date,
            )
            msig = tuple(
                (l['mode'], l.get('short_name'), l.get('from_name'), l.get('to_name'))
                for l in it['legs'] if l['mode'] in ('BUS', 'METRO')
            )
            if msig in seen_mat_sigs:
                continue
            seen_mat_sigs.add(msig)
            walk_check_cap = walk_limit if want_walk else max(900, min(walk_limit, 1200))
            if it['walk_meters'] <= walk_check_cap:
                strict_out.append(it)
            else:
                overshoot_out.append(it)

        return self._sort_itineraries(strict_out, sort_by), self._sort_itineraries(overshoot_out, sort_by), len(orig_stops), len(dest_list)

    def plan_journey(
        self,
        orig_lat: float,
        orig_lon: float,
        dest_lat: float,
        dest_lon: float,
        departure_time: Optional[str] = None,
        arrive_by: bool = False,
        max_walk_distance: Optional[int] = None,
        max_walk_m: int = 1200,
        max_transfers: int = 2,
        modes: Optional[Sequence[str]] = None,
        passenger_category: str = 'adult',
        sort_by: str = 'fastest',
        as_of_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Plan multimodal Pune journeys (Walk + PMPML Bus + Pune Metro) via OTP 2.11, with scheduled GTFS RAPTOR fallback."""
        if not (
            PUNE_BBOX[1] <= orig_lat <= PUNE_BBOX[3]
            and PUNE_BBOX[0] <= orig_lon <= PUNE_BBOX[2]
            and PUNE_BBOX[1] <= dest_lat <= PUNE_BBOX[3]
            and PUNE_BBOX[0] <= dest_lon <= PUNE_BBOX[2]
        ):
            return {
                'journeys': [],
                'routing_engine': 'bounds_rejected',
                'failure_code': 'OUTSIDE_SERVICE_AREA',
                'failure_title': 'Location outside Pune / PCMC',
                'message': 'Origin or destination coordinates fall outside Pune and Pimpri-Chinchwad (PCMC) transit coverage.',
            }
        walk_limit = max_walk_distance if max_walk_distance is not None else max_walk_m
        max_xfers = max(0, min(3, int(max_transfers)))
        req_modes = [m.upper() for m in (modes or ['WALK', 'BUS', 'METRO'])]

        # 1. Primary Multimodal Engine: OpenTripPlanner 2.11 (OSM PBF + PMPML GTFS + Pune Metro GTFS)
        otp_res = otp_client.plan_with_otp(
            orig_lat=orig_lat,
            orig_lon=orig_lon,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            departure_time=departure_time,
            arrive_by=arrive_by,
            max_walk_distance=walk_limit,
            max_transfers=max_xfers,
            sort_by=sort_by,
            modes=req_modes,
            passenger_category=passenger_category,
            as_of_date=as_of_date,
        )
        if otp_res is not None and otp_res.get('journeys'):
            otp_js = otp_res['journeys']
            if any(j.get('exceeds_max_walk') for j in otp_js):
                otp_res['constraint_relaxed'] = True
                otp_res['failure_code'] = 'WALK_LIMIT_TOO_RESTRICTIVE'
                otp_res['relaxation_note'] = f"No option fits within {walk_limit} m walking; showing closest alternatives requiring extra walking."
            return otp_res

        # 2. Scheduled Multimodal GTFS + Pune Metro RAPTOR Engine
        if not os.path.exists(self.db_path):
            return {
                'journeys': [],
                'routing_engine': 'builtin_gtfs_multimodal_fallback',
                'failure_code': 'GTFS_SCHEDULE_UNAVAILABLE',
                'failure_title': 'GTFS schedule unavailable',
                'message': 'Pune GTFS transit schedule database is unavailable or not yet built.',
            }

        want_bus = 'BUS' in req_modes
        want_metro = 'METRO' in req_modes or 'SUBWAY' in req_modes
        want_walk = 'WALK' in req_modes

        if (hav(orig_lat, orig_lon, dest_lat, dest_lon) < 250 and want_walk) or req_modes == ['WALK']:
            w = self.walk_info(orig_lat, orig_lon, dest_lat, dest_lon, allow_osrm=not self.offline_external)
            exceeds = w['distance_m'] > walk_limit and req_modes == ['WALK']
            j_walk: Dict[str, Any] = {
                'type': 'WALK_ONLY',
                'modes_used': ['WALK'],
                'transfers': 0,
                'transfer_points': [],
                'total_minutes': max(1, round(w['duration_s'] / 60)),
                'walk_meters': w['distance_m'],
                'fare_status': 'VERIFIED',
                'total_fare_inr': 0,
                'total_bus_fare_inr': 0,
                'total_metro_fare_inr': 0,
                'engine': 'builtin_gtfs_multimodal_fallback',
                'walk_engine': w['walking_basis'],
                'legs': [{
                    'mode': 'WALK', 'from_name': 'Origin', 'to_name': 'Destination',
                    'distance_m': w['distance_m'], 'duration_min': max(1, round(w['duration_s'] / 60)),
                    'walking_basis': w['walking_basis'], 'coords': w['coords'],
                }],
            }
            if exceeds:
                j_walk['exceeds_max_walk'] = True
                j_walk['walk_note'] = f"Direct pedestrian walk is {w['distance_m']} m (exceeds your {walk_limit} m walking preference)."
            return {
                'journeys': [j_walk],
                'constraint_relaxed': exceeds,
                'routing_engine': 'builtin_gtfs_multimodal_fallback',
                'message': 'Origin and destination are within walking distance.' if hav(orig_lat, orig_lon, dest_lat, dest_lon) < 250 else 'Direct pedestrian itinerary.',
            }

        if departure_time:
            parts = departure_time.strip().split(':')
            target_sec = int(parts[0]) * 3600 + int(parts[1]) * 60
        else:
            now_ist = dt.datetime.now(IST)
            target_sec = now_ist.hour * 3600 + now_ist.minute * 60 + now_ist.second

        try:
            ref_date = dt.date.fromisoformat(as_of_date) if as_of_date else dt.datetime.now(IST).date()
        except Exception:
            ref_date = dt.datetime.now(IST).date()
        weekday_idx = ref_date.weekday()
        dep_hhmm = f'{(target_sec // 3600) % 24:02d}:{(target_sec % 3600) // 60:02d}'

        def _query_window(w_lim: int, xf_lim: int, b_flag: bool, m_flag: bool, q_dep_sec: int, is_arr_by: bool) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int, int]:
            if not is_arr_by:
                return self._run_raptor_modes(
                    orig_lat, orig_lon, dest_lat, dest_lon,
                    q_dep_sec, w_lim, xf_lim, b_flag, m_flag, want_walk, weekday_idx, passenger_category, as_of_date, sort_by,
                )
            best_strict: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
            best_over: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
            on_cnt = dn_cnt = 0
            for offset_s in (5400, 3600, 2700, 1800, 900):
                probe_dep = max(5 * 3600, q_dep_sec - offset_s)
                s_list, o_list, on_cnt, dn_cnt = self._run_raptor_modes(
                    orig_lat, orig_lon, dest_lat, dest_lon,
                    probe_dep, w_lim, xf_lim, b_flag, m_flag, want_walk, weekday_idx, passenger_category, as_of_date, sort_by,
                )
                for it in s_list:
                    tlegs = [l for l in it['legs'] if l['mode'] in ('BUS', 'METRO')]
                    eg_s = int(round(it['legs'][-1]['duration_min'] * 60)) if it['legs'] and it['legs'][-1]['mode'] == 'WALK' else 0
                    end_s = (tlegs[-1]['arr_sec'] + eg_s) if tlegs else (probe_dep + it['total_minutes'] * 60)
                    if end_s <= q_dep_sec + 180:
                        sig = tuple((l['mode'], l.get('short_name'), l.get('from_name'), l.get('to_name')) for l in tlegs)
                        best_strict[sig] = it
                for it in o_list:
                    tlegs = [l for l in it['legs'] if l['mode'] in ('BUS', 'METRO')]
                    sig = tuple((l['mode'], l.get('short_name'), l.get('from_name'), l.get('to_name')) for l in tlegs)
                    best_over[sig] = it
            return self._sort_itineraries(list(best_strict.values()), sort_by), self._sort_itineraries(list(best_over.values()), sort_by), on_cnt, dn_cnt

        # Pass 1: Strict user preferences
        strict_j, overshoot_j, orig_cnt, dest_cnt = _query_window(walk_limit, max_xfers, want_bus, want_metro, target_sec, arrive_by)
        if strict_j:
            return {
                'journeys': strict_j[:8],
                'departure_time': dep_hhmm,
                'routing_engine': 'builtin_gtfs_multimodal_fallback',
                'arrive_by': arrive_by,
                'modes': req_modes,
                'constraint_relaxed': False,
            }

        # Pass 2: Smart Constraint-Relaxation Fallbacks (explicitly labeled; never silent)
        def _mark_walk_relaxed(items: List[Dict[str, Any]], note_tpl: str) -> List[Dict[str, Any]]:
            for j in items:
                j['exceeds_max_walk'] = True
                j['relaxed_constraint'] = 'walk_distance'
                j['walk_note'] = note_tpl.format(wm=j['walk_meters'])
            return items

        def _mark_xfer_relaxed(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            for j in items:
                j['exceeds_max_transfers'] = True
                j['relaxed_constraint'] = 'max_transfers'
                j['constraint_note'] = f"Requires {j['transfers']} transfers (exceeds your ≤ {max_xfers} transfer setting)."
                if j['walk_meters'] > walk_limit:
                    j['exceeds_max_walk'] = True
                    j['walk_note'] = f"Total walk ({j['walk_meters']} m) exceeds {walk_limit} m limit."
            return items

        # 2a. Tight road-footpath overshoot on current transfer limit (e.g. OSRM path slightly above Euclidean walk_limit)
        tight_cap = max(int(walk_limit * 1.25), walk_limit + 250)
        tight_overshoot = [j for j in overshoot_j if j['walk_meters'] <= tight_cap]
        if tight_overshoot and want_walk:
            _mark_walk_relaxed(tight_overshoot, f"Total walk ({{wm}} m) slightly exceeds {walk_limit} m limit along road footpaths.")
            return {
                'journeys': tight_overshoot[:6],
                'departure_time': dep_hhmm,
                'routing_engine': 'builtin_gtfs_multimodal_fallback',
                'arrive_by': arrive_by,
                'modes': req_modes,
                'constraint_relaxed': True,
                'failure_code': 'WALK_LIMIT_TOO_RESTRICTIVE',
                'failure_title': 'Walking limit too restrictive',
                'relaxation_note': f"No route fits inside {walk_limit} m walk. Showing closest verified paths with minor extra walking.",
                'suggested_actions': [{'label': f'Allow Walk ≤ {max(2500, walk_limit + 1000)} m', 'max_walk_distance': max(2500, walk_limit + 1000)}],
            }

        # 2b. Transfer limit too low within user's walking limit (e.g. user picked Direct or <=1 transfer, corridor needs <=2 transfers)
        xf_o_saved: List[Dict[str, Any]] = []
        if max_xfers < 2:
            xf_s, xf_o, _, _ = _query_window(walk_limit, 2, want_bus, want_metro, target_sec, arrive_by)
            xf_o_saved = xf_o
            if xf_s:
                _mark_xfer_relaxed(xf_s)
                return {
                    'journeys': xf_s[:6],
                    'departure_time': dep_hhmm,
                    'routing_engine': 'builtin_gtfs_multimodal_fallback',
                    'arrive_by': arrive_by,
                    'modes': req_modes,
                    'constraint_relaxed': True,
                    'failure_code': 'MAX_TRANSFERS_EXCEEDED',
                    'failure_title': 'Maximum transfer limit exceeded',
                    'relaxation_note': f"No direct or ≤{max_xfers}-transfer route exists within {walk_limit} m walk. Showing verified ≤2-transfer options.",
                    'suggested_actions': [{'label': 'Allow ≤ 2 transfers', 'max_transfers': 2}],
                }

        # 2c. Wider walk radius while preserving current max_transfers (or larger road-path overshoot)
        relaxed_walk = max(walk_limit + 1000, 2600) if walk_limit < 2600 else walk_limit
        if overshoot_j and want_walk:
            _mark_walk_relaxed(overshoot_j, f"Total walk ({{wm}} m) exceeds {walk_limit} m limit — closest stop requires a longer walk.")
            return {
                'journeys': overshoot_j[:6],
                'departure_time': dep_hhmm,
                'routing_engine': 'builtin_gtfs_multimodal_fallback',
                'arrive_by': arrive_by,
                'modes': req_modes,
                'constraint_relaxed': True,
                'failure_code': 'WALK_LIMIT_TOO_RESTRICTIVE',
                'failure_title': 'Walking limit too restrictive',
                'relaxation_note': f"No route fits inside {walk_limit} m walk. Showing closest verified paths with extra walking.",
                'suggested_actions': [{'label': f'Allow Walk ≤ {max(2500, walk_limit + 1000)} m', 'max_walk_distance': max(2500, walk_limit + 1000)}],
            }

        if orig_cnt == 0 or dest_cnt == 0 or relaxed_walk > walk_limit:
            rel_s, rel_o, _, _ = _query_window(relaxed_walk, max_xfers, want_bus, want_metro, target_sec, arrive_by)
            cand_rel = rel_s or rel_o
            if cand_rel:
                _mark_walk_relaxed(cand_rel, f"Total walk ({{wm}} m) exceeds your {walk_limit} m setting.")
                return {
                    'journeys': cand_rel[:6],
                    'departure_time': dep_hhmm,
                    'routing_engine': 'builtin_gtfs_multimodal_fallback',
                    'arrive_by': arrive_by,
                    'modes': req_modes,
                    'constraint_relaxed': True,
                    'failure_code': 'WALK_LIMIT_TOO_RESTRICTIVE',
                    'failure_title': 'Walking limit too restrictive',
                    'relaxation_note': f"No boarding/alighting stops connected within {walk_limit} m. Showing closest routes up to {relaxed_walk} m walk.",
                    'suggested_actions': [{'label': 'Increase walk limit to 2.5 km', 'max_walk_distance': 2500}],
                }

        # 2d. Both walk and transfer limits needed relaxation (e.g. Direct only + tight 400 m walk)
        if max_xfers < 2:
            both_cands = xf_o_saved
            if not both_cands and relaxed_walk > walk_limit:
                bs, bo, _, _ = _query_window(relaxed_walk, 2, want_bus, want_metro, target_sec, arrive_by)
                both_cands = bs or bo
            if both_cands:
                _mark_xfer_relaxed(both_cands)
                return {
                    'journeys': both_cands[:6],
                    'departure_time': dep_hhmm,
                    'routing_engine': 'builtin_gtfs_multimodal_fallback',
                    'arrive_by': arrive_by,
                    'modes': req_modes,
                    'constraint_relaxed': True,
                    'failure_code': 'MAX_TRANSFERS_EXCEEDED',
                    'failure_title': 'Transfer and walk limits exceeded',
                    'relaxation_note': f"No direct or ≤{max_xfers}-transfer route exists inside {walk_limit} m walk. Showing ≤2-transfer options.",
                    'suggested_actions': [{'label': 'Allow ≤ 2 transfers & 2.5 km walk', 'max_transfers': 2, 'max_walk_distance': max(2500, walk_limit)}],
                }

        # Pass 3: Structured Honest Failure Diagnostics (do NOT fabricate or silently enable excluded modes)
        self._raptor.ensure_built()
        # First check if late-night / early-morning departure time fell outside service window for the selected modes
        if target_sec >= 22 * 3600 + 1800 or target_sec < 6 * 3600:
            day_s, _, _, _ = _query_window(walk_limit, max(max_xfers, 2), want_bus, want_metro, 9 * 3600, False)
            if day_s:
                return {
                    'journeys': [],
                    'departure_time': dep_hhmm,
                    'routing_engine': 'builtin_gtfs_multimodal_fallback',
                    'failure_code': 'NO_SCHEDULED_SERVICES',
                    'failure_title': 'No scheduled services found',
                    'message': f"No scheduled GTFS departures operate around {dep_hhmm} IST. Daytime transit runs (~06:00–22:30 IST).",
                    'suggested_actions': [{'label': 'Search 09:00 AM schedule', 'departure_time': '09:00'}],
                }

        # Check if enabling other transit modes connects (e.g. Metro-only user trying to reach Hinjawadi)
        if not (want_bus and want_metro and want_walk):
            alt_s, _, _, _ = _query_window(max(walk_limit, 1500), max(max_xfers, 2), True, True, target_sec, False)
            if alt_s:
                mode_lbl = 'Pune Metro only' if (want_metro and not want_bus) else ('PMPML Bus only' if (want_bus and not want_metro) else 'current mode filter')
                return {
                    'journeys': [],
                    'departure_time': dep_hhmm,
                    'routing_engine': 'builtin_gtfs_multimodal_fallback',
                    'failure_code': 'NO_CONNECTED_ROUTE_FOR_MODES',
                    'failure_title': 'No connected transit route available for selected modes',
                    'message': f"No route connects using {mode_lbl} under current constraints. Combining Bus + Metro + Walking has {len(alt_s)} scheduled option(s).",
                    'suggested_actions': [{'label': 'Try Bus + Metro + Walk', 'modes': ['BUS', 'METRO', 'WALK'], 'max_transfers': 2, 'max_walk_distance': max(walk_limit, 1500)}],
                }

        # Nearest stop explanation when stops themselves are too far
        mode_hint = 'METRO' if (want_metro and not want_bus) else ('BUS' if (want_bus and not want_metro) else None)
        no_pt = self._raptor.nearest_stop_distance(orig_lat, orig_lon, mode_hint)
        nd_pt = self._raptor.nearest_stop_distance(dest_lat, dest_lon, mode_hint)
        if (no_pt and no_pt[2] > walk_limit) or (nd_pt and nd_pt[2] > walk_limit):
            far_msg = []
            if no_pt and no_pt[2] > walk_limit:
                far_msg.append(f"nearest origin stop ({no_pt[1]}) is ~{no_pt[2]} m away")
            if nd_pt and nd_pt[2] > walk_limit:
                far_msg.append(f"nearest destination stop ({nd_pt[1]}) is ~{nd_pt[2]} m away")
            return {
                'journeys': [],
                'departure_time': dep_hhmm,
                'routing_engine': 'builtin_gtfs_multimodal_fallback',
                'failure_code': 'WALK_LIMIT_TOO_RESTRICTIVE',
                'failure_title': 'Walking limit too restrictive',
                'message': f"Walking limit ({walk_limit} m) is too tight: {'; '.join(far_msg)}.",
                'suggested_actions': [{'label': 'Try Walk ≤ 2.5 km', 'max_walk_distance': 2500}] if walk_limit < 2500 else [],
            }

        return {
            'journeys': [],
            'departure_time': dep_hhmm,
            'routing_engine': 'builtin_gtfs_multimodal_fallback',
            'failure_code': 'NO_CONNECTED_ROUTE',
            'failure_title': 'No connected transit route available',
            'message': 'No connected transit trip was found in the GTFS schedule for this origin, destination, and preference window.',
            'suggested_actions': [],
        }

    def _fallback_metro_itineraries(
        self,
        orig_lat: float,
        orig_lon: float,
        dest_lat: float,
        dest_lon: float,
        dep_sec: int,
        max_walk_m: int,
        max_transfers: int,
    ) -> List[Dict[str, Any]]:
        """Lightweight Metro GTFS fallback for offline/OTP-less environments."""
        metro_zip = os.path.join(ROOT, 'data', 'pune_metro_gtfs.zip')
        if not os.path.exists(metro_zip) or not self._metro_stations:
            return []
        o_cands = sorted([(hav(orig_lat, orig_lon, s['lat'], s['lon']), s) for s in self._metro_stations], key=lambda x: x[0])
        d_cands = sorted([(hav(dest_lat, dest_lon, s['lat'], s['lon']), s) for s in self._metro_stations], key=lambda x: x[0])
        if not o_cands or not d_cands:
            return []
        o_dm, o_st = o_cands[0]
        d_dm, d_st = d_cands[0]
        if o_dm * 1.25 > max_walk_m or d_dm * 1.25 > max_walk_m or o_st['code'] == d_st['code']:
            return []

        o_code = 'CVC_P' if o_st['code'] == 'CVC' and 'Aqua' not in d_st['line'] else ('CVC_A' if o_st['code'] == 'CVC' else o_st['code'])
        d_code = 'CVC_P' if d_st['code'] == 'CVC' and 'Aqua' not in o_st['line'] else ('CVC_A' if d_st['code'] == 'CVC' else d_st['code'])
        same_line = (o_st['line'] == d_st['line']) or 'Interchange' in o_st['line'] or 'Interchange' in d_st['line']
        if not same_line and max_transfers < 1:
            return []

        def parse_hhmmss(s: str) -> int:
            h, m, sec = map(int, s.split(':'))
            return h * 3600 + m * 60 + sec

        with zipfile.ZipFile(metro_zip) as z:
            trips_map = {}
            for r in csv.DictReader(io.StringIO(z.read('trips.txt').decode('utf-8'))):
                trips_map[r['trip_id']] = r['route_id']
            by_trip = collections.defaultdict(dict)
            for r in csv.DictReader(io.StringIO(z.read('stop_times.txt').decode('utf-8'))):
                by_trip[r['trip_id']][r['stop_id']] = (int(r['stop_sequence']), parse_hhmmss(r['arrival_time']), parse_hhmmss(r['departure_time']))

        metro_geoms = self._get_metro_line_geoms()
        allow_osrm_walk = not self.offline_external
        w1 = self.walk_info(orig_lat, orig_lon, o_st['lat'], o_st['lon'], allow_osrm=allow_osrm_walk)
        w2 = self.walk_info(d_st['lat'], d_st['lon'], dest_lat, dest_lon, allow_osrm=allow_osrm_walk)
        board_min_sec = dep_sec + w1['duration_s']

        def find_metro_seg(sid_a: str, sid_b: str, after_sec: int):
            best = None
            for tid, stops in by_trip.items():
                if sid_a in stops and sid_b in stops:
                    sq1, _a1, d1 = stops[sid_a]
                    sq2, a2, _d2 = stops[sid_b]
                    if sq2 > sq1 and d1 >= after_sec:
                        if best is None or a2 < best[2]:
                            best = (tid, d1, a2, trips_map[tid], sq2 - sq1)
            return best

        def pack_metro_leg(tid, d1, a2, rid, hops, st_from, st_to, fare_override=None):
            lbl, hcol = ('Aqua Line', '#0284c7') if rid == 'PM_AQUA' else ('Purple Line', '#7e22ce')
            mf = pune_metro_fares.calculate_metro_fare(st_from['code'], st_to['code'])
            f_obj = {
                'fare': 0 if fare_override is not None else mf.get('fare_inr'),
                'status': mf.get('status'),
                'service': 'Pune Metro',
                'source': mf.get('source_url'),
                'included_in_interchange_ticket': fare_override is not None,
            }
            line_tok = 'Aqua' if rid == 'PM_AQUA' else 'Purple'
            line_stations = [
                s for s in self._metro_stations
                if line_tok in str(s.get('line') or '') or bool(s.get('is_interchange'))
            ]
            # Order along direction of travel from st_from to st_to using coordinates along track
            track = metro_geoms.get(rid)
            coords = self._slice_track_coords(track, st_from['lat'], st_from['lon'], st_to['lat'], st_to['lon'])
            if len(coords) < 2:
                coords = [[st_from['lon'], st_from['lat']], [st_to['lon'], st_to['lat']]]
            inter: List[Dict[str, Any]] = []
            if track and line_stations:
                idx_a = min(range(len(track)), key=lambda i: hav(st_from['lat'], st_from['lon'], track[i][1], track[i][0]))
                idx_b = min(range(len(track)), key=lambda i: hav(st_to['lat'], st_to['lon'], track[i][1], track[i][0]))
                lo_i, hi_i = min(idx_a, idx_b), max(idx_a, idx_b)
                ranked_mid = []
                for ms in line_stations:
                    if ms['code'] in (st_from['code'], st_to['code']):
                        continue
                    mi = min(range(len(track)), key=lambda i: hav(ms['lat'], ms['lon'], track[i][1], track[i][0]))
                    if lo_i < mi < hi_i:
                        pos = mi - idx_a if idx_a <= idx_b else idx_a - mi
                        ranked_mid.append((pos, {
                            'stop_id': f"METRO_{ms['code']}",
                            'name': ms['name'],
                            'lat': ms['lat'],
                            'lon': ms['lon'],
                        }))
                ranked_mid.sort(key=lambda x: x[0])
                inter = [item for _, item in ranked_mid]

            return {
                'mode': 'METRO',
                'operator': 'Pune Metro (Maha Metro)',
                'route_id': rid,
                'short_name': lbl,
                'route_color': hcol,
                'from_stop_id': f"METRO_{st_from['code']}",
                'from_code': st_from['code'],
                'from_name': st_from['name'],
                'from_lat': st_from['lat'],
                'from_lon': st_from['lon'],
                'to_stop_id': f"METRO_{st_to['code']}",
                'to_code': st_to['code'],
                'to_name': st_to['name'],
                'to_lat': st_to['lat'],
                'to_lon': st_to['lon'],
                'dep_sec': d1,
                'arr_sec': a2,
                'dep_hhmm': f"{(d1 // 3600) % 24:02d}:{(d1 % 3600) // 60:02d}",
                'arr_hhmm': f"{(a2 // 3600) % 24:02d}:{(a2 % 3600) // 60:02d}",
                'duration_min': max(1, round((a2 - d1) / 60)),
                'stops_count': hops,
                'intermediate_stops': inter,
                'coords': coords,
                'fare': f_obj,
                'schedule_basis': 'MAHA_METRO_OFFICIAL_TIMETABLE',
            }

        out: List[Dict[str, Any]] = []
        if same_line:
            seg = find_metro_seg(f'METRO_{o_code}', f'METRO_{d_code}', board_min_sec)
            if seg:
                leg = pack_metro_leg(*seg, o_st, d_st)
                tot_sec = (leg['arr_sec'] + w2['duration_s']) - dep_sec
                out.append(self._pack_itinerary([
                    self._walk_leg('Origin', f"{o_st['name']} Metro Station", w1),
                    leg,
                    self._walk_leg(f"{d_st['name']} Metro Station", 'Destination', w2),
                ], transfers=0, total_min=max(1, round(tot_sec / 60))))
        else:
            cvc_st = next((s for s in self._metro_stations if s['code'] == 'CVC'), None)
            if cvc_st:
                mid1 = 'METRO_CVC_P' if 'Purple' in o_st['line'] else 'METRO_CVC_A'
                mid2 = 'METRO_CVC_A' if mid1 == 'METRO_CVC_P' else 'METRO_CVC_P'
                seg1 = find_metro_seg(f'METRO_{o_code}', mid1, board_min_sec)
                if seg1:
                    seg2 = find_metro_seg(mid2, f'METRO_{d_code}', seg1[2] + 180)
                    if seg2:
                        mf_full = pune_metro_fares.calculate_metro_fare(o_st['code'], d_st['code'])
                        leg1 = pack_metro_leg(*seg1, o_st, cvc_st)
                        leg1['fare']['fare'] = mf_full.get('fare_inr')
                        leg2 = pack_metro_leg(*seg2, cvc_st, d_st, fare_override=0)
                        tot_sec = (leg2['arr_sec'] + w2['duration_s']) - dep_sec
                        out.append(self._pack_itinerary([
                            self._walk_leg('Origin', f"{o_st['name']} Metro Station", w1),
                            leg1,
                            leg2,
                            self._walk_leg(f"{d_st['name']} Metro Station", 'Destination', w2),
                        ], transfers=1, total_min=max(1, round(tot_sec / 60))))
        return out

    def _candidate_stops(self, lat: float, lon: float, max_walk_m: int, limit: int = 18) -> List[Dict[str, Any]]:
        dlat = max_walk_m / EARTH_K + 0.002
        dlon = max_walk_m / (math.cos(math.radians(lat)) * EARTH_K) + 0.002
        with self._conn() as conn:
            rows = conn.execute(
                'SELECT stop_id, stop_name, lat, lon FROM stops WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?',
                (lat - dlat, lat + dlat, lon - dlon, lon + dlon),
            ).fetchall()
        out = []
        for r in rows:
            dm = hav(lat, lon, r['lat'], r['lon'])
            if dm <= max_walk_m:
                est_m = round(dm * 1.25)
                out.append({
                    **dict(r), 'walk_m': est_m, 'walk_s': max(30, int(est_m / WALK_SPEED_MPS)),
                })
        out.sort(key=lambda x: x['walk_m'])
        return out[:limit]

    def _routes_at_stops(self, conn: sqlite3.Connection, stop_ids: List[str]) -> Dict[str, List[Tuple[int, str, int]]]:
        ph = ','.join('?' * len(stop_ids))
        rows = conn.execute(
            f'SELECT route_id, seq, stop_id, cum_dist_m FROM route_stops WHERE stop_id IN ({ph})',
            stop_ids,
        ).fetchall()
        out: Dict[str, List[Tuple[int, str, int]]] = collections.defaultdict(list)
        for r in rows:
            out[r['route_id']].append((r['seq'], r['stop_id'], r['cum_dist_m']))
        return out

    def _find_next_trip_leg(
        self,
        conn: sqlite3.Connection,
        route_id: str,
        board_sid: str,
        alight_sid: str,
        earliest_dep_sec: int,
        seg_km: float,
        pax_cat: str,
        as_of_date: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        row = conn.execute(
            """
            SELECT r.short_name, r.category, r.origin, r.destination,
                   t.trip_id, st1.dep_sec AS b_dep, st2.arr_sec AS a_arr,
                   st1.stop_sequence AS b_seq, st2.stop_sequence AS a_seq,
                   s1.stop_name AS b_name, s1.lat AS b_lat, s1.lon AS b_lon,
                   s2.stop_name AS a_name, s2.lat AS a_lat, s2.lon AS a_lon,
                   (st2.stop_sequence - st1.stop_sequence) AS hop_stops
            FROM trips t
            JOIN routes r ON r.route_id = t.route_id
            JOIN stop_times st1 ON st1.trip_id = t.trip_id AND st1.stop_id = ?
            JOIN stop_times st2 ON st2.trip_id = t.trip_id AND st2.stop_id = ?
            JOIN stops s1 ON s1.stop_id = ?
            JOIN stops s2 ON s2.stop_id = ?
            WHERE t.route_id = ?
              AND st2.stop_sequence > st1.stop_sequence
              AND st1.dep_sec >= ?
            ORDER BY st1.dep_sec ASC
            LIMIT 1
            """,
            (board_sid, alight_sid, board_sid, alight_sid, route_id, earliest_dep_sec),
        ).fetchone()
        if not row:
            return None
        mid_rows = conn.execute(
            """
            SELECT st.stop_id, s.stop_name, s.lat, s.lon
            FROM stop_times st
            JOIN stops s ON s.stop_id = st.stop_id
            WHERE st.trip_id = ? AND st.stop_sequence > ? AND st.stop_sequence < ?
            ORDER BY st.stop_sequence ASC
            """,
            (row['trip_id'], row['b_seq'], row['a_seq']),
        ).fetchall()
        inter = [
            {
                'stop_id': r['stop_id'],
                'name': r['stop_name'],
                'lat': r['lat'],
                'lon': r['lon'],
            }
            for r in mid_rows
        ]
        bus_geom = self._get_bus_route_geoms().get(str(route_id))
        coords = self._slice_track_coords(bus_geom, row['b_lat'], row['b_lon'], row['a_lat'], row['a_lon'])
        if len(coords) < 2:
            coords = (
                [[round(row['b_lon'], 6), round(row['b_lat'], 6)]]
                + [[round(m['lon'], 6), round(m['lat'], 6)] for m in inter]
                + [[round(row['a_lon'], 6), round(row['a_lat'], 6)]]
            )
        svc = pune_fares.service_type_for_route(row['short_name'], row['category'])
        fare_info = pune_fares.calculate_segment_fare(seg_km, service_type=svc, passenger_category=pax_cat, as_of_date=as_of_date)
        return {
            'mode': 'BUS',
            'route_id': route_id,
            'short_name': row['short_name'],
            'category': row['category'],
            'trip_id': row['trip_id'],
            'from_stop_id': board_sid,
            'from_name': row['b_name'],
            'from_lat': row['b_lat'],
            'from_lon': row['b_lon'],
            'to_stop_id': alight_sid,
            'to_name': row['a_name'],
            'to_lat': row['a_lat'],
            'to_lon': row['a_lon'],
            'dep_sec': row['b_dep'],
            'arr_sec': row['a_arr'],
            'dep_hhmm': f"{(row['b_dep'] // 3600) % 24:02d}:{(row['b_dep'] % 3600) // 60:02d}",
            'arr_hhmm': f"{(row['a_arr'] // 3600) % 24:02d}:{(row['a_arr'] % 3600) // 60:02d}",
            'duration_min': max(1, round((row['a_arr'] - row['b_dep']) / 60)),
            'stops_count': row['hop_stops'],
            'intermediate_stops': inter,
            'coords': coords,
            'distance_km': round(seg_km, 2),
            'fare': fare_info,
            'schedule_basis': 'SCHEDULED',
        }

    def _walk_leg(self, from_name: str, to_name: str, w: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'mode': 'WALK',
            'from_name': from_name,
            'to_name': to_name,
            'distance_m': w['distance_m'],
            'duration_min': max(1, round(w['duration_s'] / 60)),
            'walking_basis': w['walking_basis'],
            'coords': w['coords'],
        }

    def _pack_itinerary(self, legs: List[Dict[str, Any]], transfers: int, total_min: int) -> Dict[str, Any]:
        bus_legs = [l for l in legs if l['mode'] == 'BUS']
        metro_legs = [l for l in legs if l['mode'] == 'METRO']
        walk_m = sum(l['distance_m'] for l in legs if l['mode'] == 'WALK')
        bus_ok = all(l['fare']['status'] == 'VERIFIED' and l['fare']['fare'] is not None for l in bus_legs)
        metro_ok = all(l['fare']['status'] == 'VERIFIED' and l['fare']['fare'] is not None for l in metro_legs)
        bus_fare = sum(int(l['fare']['fare']) for l in bus_legs) if (bus_legs and bus_ok) else (0 if not bus_legs else None)
        metro_fare = sum(int(l['fare']['fare']) for l in metro_legs) if (metro_legs and metro_ok) else (0 if not metro_legs else None)
        all_ok = ((not bus_legs) or bus_ok) and ((not metro_legs) or metro_ok)
        total_fare = ((bus_fare or 0) + (metro_fare or 0)) if all_ok else None

        modes_used = []
        if any(l['mode'] == 'WALK' and l.get('distance_m', 0) > 0 for l in legs):
            modes_used.append('WALK')
        if bus_legs:
            modes_used.append('BUS')
        if metro_legs:
            modes_used.append('METRO')

        if bus_legs and metro_legs:
            jtype = 'MULTIMODAL_BUS_METRO'
        elif metro_legs:
            jtype = 'METRO_TRANSIT'
        else:
            jtype = 'DIRECT' if transfers == 0 else 'TRANSFER'

        t_legs = [l for l in legs if l['mode'] in ('BUS', 'METRO')]
        start_hhmm = t_legs[0].get('dep_hhmm', '') if t_legs else ''
        end_hhmm = t_legs[-1].get('arr_hhmm', '') if t_legs else ''
        start_sec = t_legs[0].get('dep_sec', 0) if t_legs else 0

        pass_hint = None
        if bus_fare is not None and bus_fare >= 70:
            pass_hint = 'City Daily Pass (₹70) may be cheaper for multiple PMPML rides.'

        transfer_points: List[Dict[str, Any]] = []
        for idx in range(len(legs) - 1):
            cur_l, nxt_l = legs[idx], legs[idx + 1]
            if cur_l['mode'] in ('BUS', 'METRO') and nxt_l['mode'] in ('BUS', 'METRO'):
                transfer_points.append({
                    'name': cur_l.get('to_name') or nxt_l.get('from_name'),
                    'lat': cur_l.get('to_lat') or nxt_l.get('from_lat'),
                    'lon': cur_l.get('to_lon') or nxt_l.get('from_lon'),
                    'from_mode': cur_l['mode'],
                    'to_mode': nxt_l['mode'],
                    'from_route': cur_l.get('short_name'),
                    'to_route': nxt_l.get('short_name'),
                    'walk_m': 0,
                })
            elif cur_l['mode'] in ('BUS', 'METRO') and nxt_l['mode'] == 'WALK' and idx + 2 < len(legs) and legs[idx + 2]['mode'] in ('BUS', 'METRO'):
                aft_l = legs[idx + 2]
                transfer_points.append({
                    'name': f"{cur_l.get('to_name')} -> {aft_l.get('from_name')}" if cur_l.get('to_name') != aft_l.get('from_name') else cur_l.get('to_name'),
                    'lat': aft_l.get('from_lat') or cur_l.get('to_lat'),
                    'lon': aft_l.get('from_lon') or cur_l.get('to_lon'),
                    'from_mode': cur_l['mode'],
                    'to_mode': aft_l['mode'],
                    'from_route': cur_l.get('short_name'),
                    'to_route': aft_l.get('short_name'),
                    'walk_m': nxt_l.get('distance_m', 0),
                })

        return {
            'type': jtype,
            'modes_used': modes_used,
            'transfers': transfers,
            'transfer_points': transfer_points,
            'total_minutes': total_min,
            'walk_meters': walk_m,
            'start_hhmm': start_hhmm,
            'end_hhmm': end_hhmm,
            'start_epoch': start_sec,
            'fare_status': 'VERIFIED' if all_ok else 'UNVERIFIED',
            'total_fare_inr': total_fare,
            'total_bus_fare_inr': bus_fare,
            'total_metro_fare_inr': metro_fare,
            'transfer_fare_policy': 'Separate PMPML and Pune Metro tickets required (no free bus-metro transfer).' if (bus_legs and metro_legs) else None,
            'pass_recommendation': pass_hint,
            'engine': 'builtin_gtfs_multimodal_fallback',
            'walk_engine': legs[0].get('walking_basis', 'straight_line_approx') if legs else 'straight_line_approx',
            'legs': legs,
        }
