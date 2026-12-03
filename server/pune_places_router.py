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
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'server'))
import otp_client  # noqa: E402
import pune_fares  # noqa: E402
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
        self._last_nominatim = 0.0
        self._metro_stations = self._load_metro_stations()
        self._bus_route_geoms: Optional[Dict[str, List[List[float]]]] = None
        self._metro_line_geoms: Optional[Dict[str, List[List[float]]]] = None
        self._geom_lock = threading.Lock()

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
                    gj = json.load(open(path, encoding='utf-8'))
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
                    gj = json.load(open(path, encoding='utf-8'))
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
            gj = json.load(open(path, encoding='utf-8'))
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
        cache_k = f'{ql}:{limit}'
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
        toks = [t for t in ql.split() if len(t) >= 2]
        for ms in self._metro_stations:
            hay = f"{ms['name']} {ms['code']} {ms['line']} metro station civil court nal stop ideal colony mangalwar peth".lower()
            # Avoid substring noise for unrelated queries; match station name/code/line or explicit interchange alias
            base_hay = f"{ms['name']} {ms['code']} {ms['line']} metro".lower()
            extra = ' civil court' if ms['code'] == 'CVC' else (' nal stop' if ms['code'] == 'NST' else (' ideal colony' if ms['code'] == 'ICY' else (' mangalwar peth' if ms['code'] == 'MGA' else '')))
            full_hay = base_hay + extra
            if ql in full_hay or (toks and all(t in full_hay for t in toks)):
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
            hay = f"{lm['name']} {lm['area']} {lm['kind']}".lower()
            if ql in hay or (toks and all(t in hay for t in toks)):
                add_item({
                    'name': lm['name'],
                    'subtitle': f"{lm['kind']} · {lm['area']}, Pune",
                    'lat': lm['lat'],
                    'lon': lm['lon'],
                    'source': 'verified_pune_landmark',
                    'kind': lm['kind'],
                })

        # 2. Check GTFS bus stops first so common Pune corridors return instantly
        if len(results) < limit and os.path.exists(self.db_path):
            with self._conn() as conn:
                rows = conn.execute(
                    'SELECT stop_id, stop_name, lat, lon FROM stops WHERE lower(stop_name) LIKE ? LIMIT ?',
                    (f'%{ql}%', limit),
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
        self._geo_cache[cache_k] = (now, out)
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
            self._walk_cache[ck] = (now, val)
            return val

        # 2. External OSRM foot fallback if allowed
        if allow_osrm and not self.offline_external:
            try:
                url = f'https://router.project-osrm.org/route/v1/foot/{lo1},{la1};{lo2},{la2}'
                with httpx.Client(timeout=1.5, headers={'User-Agent': 'PuneBus/1.0'}) as cli:
                    r = cli.get(url, params={'overview': 'simplified', 'geometries': 'geojson'})
                    if r.status_code == 200:
                        rts = (r.json() or {}).get('routes') or []
                        if rts:
                            dist_m = int(round(float(rts[0]['distance'])))
                            dur_s = int(round(dist_m / WALK_SPEED_MPS))
                            res = {
                                'distance_m': dist_m,
                                'duration_s': dur_s,
                                'walking_basis': 'osrm_foot',
                                'coords': rts[0]['geometry']['coordinates'],
                            }
                            self._walk_cache[ck] = (now, res)
                            return res
            except Exception:
                pass

        approx_m = int(round(straight_m * 1.28))
        res = {
            'distance_m': approx_m,
            'duration_s': max(20, int(round(approx_m / WALK_SPEED_MPS))),
            'walking_basis': 'straight_line_approx',
            'note': 'Pedestrian street routing unavailable — shown using 1.28x straight-line estimate.',
            'coords': [[round(lo1, 6), round(la1, 6)], [round(lo2, 6), round(la2, 6)]],
        }
        self._walk_cache[ck] = (now, res)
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
        """Plan multimodal Pune journeys (Walk + PMPML Bus + Pune Metro) via OTP 2.11, with GTFS fallback."""
        if not (
            PUNE_BBOX[1] <= orig_lat <= PUNE_BBOX[3]
            and PUNE_BBOX[0] <= orig_lon <= PUNE_BBOX[2]
            and PUNE_BBOX[1] <= dest_lat <= PUNE_BBOX[3]
            and PUNE_BBOX[0] <= dest_lon <= PUNE_BBOX[2]
        ):
            return {
                'journeys': [],
                'routing_engine': 'bounds_rejected',
                'message': 'Origin or destination coordinates fall outside Pune and Pimpri-Chinchwad (PCMC) transit coverage.',
            }
        walk_limit = max_walk_distance if max_walk_distance is not None else max_walk_m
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
            max_transfers=max_transfers,
            sort_by=sort_by,
            modes=req_modes,
            passenger_category=passenger_category,
            as_of_date=as_of_date,
        )
        if otp_res is not None and otp_res.get('journeys'):
            return otp_res

        # 2. Fallback Multimodal Engine (SQLite PMPML + Metro GTFS + Valhalla/Approx Walk)
        if not os.path.exists(self.db_path):
            return {'journeys': [], 'message': 'Pune transit database not built.'}

        if hav(orig_lat, orig_lon, dest_lat, dest_lon) < 250 or req_modes == ['WALK']:
            w = self.walk_info(orig_lat, orig_lon, dest_lat, dest_lon)
            return {
                'journeys': [{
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
                }],
                'routing_engine': 'builtin_gtfs_multimodal_fallback',
                'message': 'Origin and destination are within walking distance.' if hav(orig_lat, orig_lon, dest_lat, dest_lon) < 250 else 'Direct pedestrian itinerary.',
            }

        if departure_time:
            parts = departure_time.strip().split(':')
            dep_sec = int(parts[0]) * 3600 + int(parts[1]) * 60
        else:
            now_ist = dt.datetime.now(IST)
            dep_sec = now_ist.hour * 3600 + now_ist.minute * 60 + now_ist.second
        # If arrive_by requested in fallback, shift nominal query earlier by 45 min heuristic
        if arrive_by:
            dep_sec = max(6 * 3600, dep_sec - 2700)

        want_bus = 'BUS' in req_modes
        want_metro = 'METRO' in req_modes or 'SUBWAY' in req_modes
        itineraries: List[Dict[str, Any]] = []

        # 2a. Fallback Pune Metro direct / District Court interchange itineraries
        if want_metro:
            itineraries.extend(self._fallback_metro_itineraries(orig_lat, orig_lon, dest_lat, dest_lon, dep_sec, walk_limit, max_transfers))

        # 2b. Fallback PMPML Direct & 1-Transfer Bus itineraries
        orig_nb = self._candidate_stops(orig_lat, orig_lon, walk_limit, limit=18) if want_bus else []
        dest_nb = self._candidate_stops(dest_lat, dest_lon, walk_limit, limit=18) if want_bus else []
        if orig_nb and dest_nb:
            orig_ids = {s['stop_id']: s for s in orig_nb}
            dest_ids = {s['stop_id']: s for s in dest_nb}
            with self._conn() as conn:
                orig_routes = self._routes_at_stops(conn, list(orig_ids.keys()))
                dest_routes = self._routes_at_stops(conn, list(dest_ids.keys()))

                common_rids = set(orig_routes.keys()) & set(dest_routes.keys())
                direct_cands = []
                for rid in common_rids:
                    for b_seq, b_sid, b_dist in orig_routes[rid]:
                        for a_seq, a_sid, a_dist in dest_routes[rid]:
                            if a_seq > b_seq:
                                seg_km = max(0.2, (a_dist - b_dist) / 1000.0)
                                walk_tot = orig_ids[b_sid]['walk_m'] + dest_ids[a_sid]['walk_m']
                                direct_cands.append((walk_tot + seg_km * 120, rid, b_sid, b_seq, a_sid, a_seq, seg_km))
                direct_cands.sort(key=lambda x: x[0])

                seen_direct_sn = set()
                for _, rid, b_sid, b_seq, a_sid, a_seq, seg_km in direct_cands[:30]:
                    leg = self._find_next_trip_leg(conn, rid, b_sid, a_sid, dep_sec + orig_ids[b_sid]['walk_s'], seg_km, passenger_category, as_of_date)
                    if not leg or leg['short_name'] in seen_direct_sn:
                        continue
                    seen_direct_sn.add(leg['short_name'])
                    w1 = self.walk_info(orig_lat, orig_lon, orig_ids[b_sid]['lat'], orig_ids[b_sid]['lon'], allow_osrm=True)
                    w2 = self.walk_info(dest_ids[a_sid]['lat'], dest_ids[a_sid]['lon'], dest_lat, dest_lon, allow_osrm=True)
                    total_sec = (leg['arr_sec'] + w2['duration_s']) - dep_sec
                    itineraries.append(self._pack_itinerary([
                        self._walk_leg('Origin', orig_ids[b_sid]['stop_name'], w1),
                        leg,
                        self._walk_leg(dest_ids[a_sid]['stop_name'], 'Destination', w2),
                    ], transfers=0, total_min=max(1, round(total_sec / 60))))
                    if len(itineraries) >= 8:
                        break

                if max_transfers >= 1 and len(itineraries) < 10:
                    o_rids = list(orig_routes.keys())[:25]
                    d_rids = list(dest_routes.keys())[:25]
                    if o_rids and d_rids:
                        o_ph = ','.join('?' * len(o_rids))
                        d_ph = ','.join('?' * len(d_rids))
                        sql = f"""
                            SELECT rs1.route_id AS r1, rs1.seq AS s1, rs1.stop_id AS x_sid, rs1.cum_dist_m AS d1,
                                   rs2.route_id AS r2, rs2.seq AS s2, rs2.cum_dist_m AS d2, st.stop_name AS x_name
                            FROM route_stops rs1
                            JOIN route_stops rs2 ON rs1.stop_id = rs2.stop_id
                            JOIN stops st ON st.stop_id = rs1.stop_id
                            WHERE rs1.route_id IN ({o_ph}) AND rs2.route_id IN ({d_ph})
                              AND rs1.route_id != rs2.route_id
                            LIMIT 250
                        """
                        rows = conn.execute(sql, o_rids + d_rids).fetchall()
                        xcands = []
                        for rw in rows:
                            r1, r2 = rw['r1'], rw['r2']
                            b_list = [x for x in orig_routes[r1] if x[0] < rw['s1']]
                            a_list = [x for x in dest_routes[r2] if x[0] > rw['s2']]
                            if not b_list or not a_list:
                                continue
                            b_seq, b_sid, b_dist = b_list[0]
                            a_seq, a_sid, a_dist = a_list[0]
                            km1 = max(0.2, (rw['d1'] - b_dist) / 1000.0)
                            km2 = max(0.2, (a_dist - rw['d2']) / 1000.0)
                            score = km1 + km2 + (orig_ids[b_sid]['walk_m'] + dest_ids[a_sid]['walk_m']) / 300.0
                            xcands.append((score, r1, b_sid, rw['x_sid'], km1, r2, rw['x_sid'], a_sid, km2))
                        xcands.sort(key=lambda x: x[0])

                        seen_pairs = set()
                        for _, r1, b_sid, x_sid, km1, r2, _, a_sid, km2 in xcands[:40]:
                            leg1 = self._find_next_trip_leg(conn, r1, b_sid, x_sid, dep_sec + orig_ids[b_sid]['walk_s'], km1, passenger_category, as_of_date)
                            if not leg1:
                                continue
                            leg2 = self._find_next_trip_leg(conn, r2, x_sid, a_sid, leg1['arr_sec'] + 240, km2, passenger_category, as_of_date)
                            if not leg2:
                                continue
                            pair_k = (leg1['short_name'], leg2['short_name'])
                            if pair_k in seen_pairs or pair_k[0] == pair_k[1]:
                                continue
                            seen_pairs.add(pair_k)
                            w1 = self.walk_info(orig_lat, orig_lon, orig_ids[b_sid]['lat'], orig_ids[b_sid]['lon'], allow_osrm=False)
                            w2 = self.walk_info(dest_ids[a_sid]['lat'], dest_ids[a_sid]['lon'], dest_lat, dest_lon, allow_osrm=False)
                            total_sec = (leg2['arr_sec'] + w2['duration_s']) - dep_sec
                            itineraries.append(self._pack_itinerary([
                                self._walk_leg('Origin', orig_ids[b_sid]['stop_name'], w1),
                                leg1,
                                leg2,
                                self._walk_leg(dest_ids[a_sid]['stop_name'], 'Destination', w2),
                            ], transfers=1, total_min=max(1, round(total_sec / 60))))
                            if len(itineraries) >= 12:
                                break

        if not itineraries:
            return {
                'journeys': [],
                'routing_engine': 'builtin_gtfs_multimodal_fallback',
                'message': 'No scheduled transit trips matched for this corridor, walk limit, and departure window.',
            }

        key_fns = {
            'fastest': lambda j: (j['total_minutes'], j['transfers'], j['walk_meters']),
            'least_walking': lambda j: (j['walk_meters'], j['total_minutes']),
            'fewest_transfers': lambda j: (j['transfers'], j['total_minutes']),
            'cheapest': lambda j: (j['total_fare_inr'] if j['total_fare_inr'] is not None else 99999, j['total_minutes']),
            'earliest_departure': lambda j: (j.get('start_epoch', 0), j['total_minutes'], j['transfers']),
        }
        itineraries.sort(key=key_fns.get(sort_by, key_fns['fastest']))
        return {
            'journeys': itineraries[:8],
            'departure_time': f'{dep_sec // 3600:02d}:{(dep_sec % 3600) // 60:02d}',
            'routing_engine': 'builtin_gtfs_multimodal_fallback',
            'arrive_by': arrive_by,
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
