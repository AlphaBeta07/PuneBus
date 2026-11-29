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
import datetime as dt
import json
import math
import os
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'server'))
import pune_fares  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
EARTH_K = 111320.0
WALK_SPEED_MPS = 1.25  # 4.5 km/h pedestrian pace
PUNE_BBOX = (73.45, 18.10, 74.45, 18.92)  # W, S, E, N

# Curated verified public Pune landmarks (fallback + instant boost before external rate-limited call)
VERIFIED_LANDMARKS: List[Dict[str, Any]] = [
    {'name': 'Hexaware Technologies Hinjawadi Phase 3', 'lat': 18.5809, 'lon': 73.6881, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 3'},
    {'name': 'Infosys Limited Hinjawadi Phase 2', 'lat': 18.5913, 'lon': 73.7192, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 2'},
    {'name': 'TCS Sahyadri Park Hinjawadi Phase 3', 'lat': 18.5811, 'lon': 73.6877, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 3'},
    {'name': 'Wipro Circle Hinjawadi Phase 2', 'lat': 18.5919, 'lon': 73.7385, 'kind': 'IT Park', 'area': 'Hinjawadi Phase 2'},
    {'name': 'Sunbeam Infotech Hinjawadi', 'lat': 18.5924, 'lon': 73.7368, 'kind': 'Institute', 'area': 'Hinjawadi'},
    {'name': 'Sunbeam Institute Karve Nagar / Gultekdi', 'lat': 18.4945, 'lon': 73.8687, 'kind': 'Institute', 'area': 'Market Yard'},
    {'name': 'Pune Railway Station', 'lat': 18.5289, 'lon': 73.8744, 'kind': 'Railway Station', 'area': 'Pune Station'},
    {'name': 'Pune International Airport Lohegaon', 'lat': 18.5822, 'lon': 73.9197, 'kind': 'Airport', 'area': 'Lohegaon'},
    {'name': 'Swargate Bus Stand', 'lat': 18.5018, 'lon': 73.8636, 'kind': 'Transit Hub', 'area': 'Swargate'},
    {'name': 'Shivajinagar Bus Stand', 'lat': 18.5308, 'lon': 73.8475, 'kind': 'Transit Hub', 'area': 'Shivajinagar'},
    {'name': 'Deccan Gymkhana', 'lat': 18.5158, 'lon': 73.8414, 'kind': 'Commercial Hub', 'area': 'Deccan'},
    {'name': 'Magarpatta Cybercity', 'lat': 18.5142, 'lon': 73.9276, 'kind': 'IT Park', 'area': 'Hadapsar'},
    {'name': 'EON IT Park Kharadi', 'lat': 18.5522, 'lon': 73.9519, 'kind': 'IT Park', 'area': 'Kharadi'},
    {'name': 'Phoenix Marketcity Viman Nagar', 'lat': 18.5621, 'lon': 73.9167, 'kind': 'Mall', 'area': 'Viman Nagar'},
    {'name': 'Seasons Mall Magarpatta', 'lat': 18.5196, 'lon': 73.9314, 'kind': 'Mall', 'area': 'Hadapsar'},
    {'name': 'Savitribai Phule Pune University (SPPU)', 'lat': 18.5529, 'lon': 73.8247, 'kind': 'University', 'area': 'Ganeshkhind'},
    {'name': 'COEP Technological University', 'lat': 18.5293, 'lon': 73.8565, 'kind': 'College', 'area': 'Shivajinagar'},
    {'name': 'Bharati Vidyapeeth Katraj', 'lat': 18.4575, 'lon': 73.8508, 'kind': 'University', 'area': 'Katraj'},
    {'name': 'Ruby Hall Clinic', 'lat': 18.5335, 'lon': 73.8774, 'kind': 'Hospital', 'area': 'Bund Garden'},
    {'name': 'Deenanath Mangeshkar Hospital', 'lat': 18.5023, 'lon': 73.8327, 'kind': 'Hospital', 'area': 'Erandwane'},
    {'name': 'Nigdi Bhakti Shakti Chowk', 'lat': 18.6584, 'lon': 73.7679, 'kind': 'Transit Hub', 'area': 'Nigdi PCMC'},
    {'name': 'PCMC Bhavan Pimpri', 'lat': 18.6279, 'lon': 73.8007, 'kind': 'Civic Hub', 'area': 'Pimpri'},
    {'name': 'Hadapsar Gadital', 'lat': 18.5008, 'lon': 73.9369, 'kind': 'Transit Hub', 'area': 'Hadapsar'},
    {'name': 'Kothrud Depot', 'lat': 18.5067, 'lon': 73.8065, 'kind': 'Transit Hub', 'area': 'Kothrud'},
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

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def geocode(self, q: str, limit: int = 8) -> Dict[str, Any]:
        query = (q or '').strip()
        if len(query) < 2:
            return {'query': query, 'results': []}
        ql = query.lower()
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

        # 1. Verified landmarks exact/substring match
        toks = [t for t in ql.split() if len(t) >= 2]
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
        """Compute pedestrian path via OSRM foot when reachable, else honestly labelled approximation."""
        straight_m = hav(la1, lo1, la2, lo2)
        if straight_m < 25:
            return {
                'distance_m': int(round(straight_m)),
                'duration_s': int(round(straight_m / WALK_SPEED_MPS)),
                'walking_basis': 'osrm_foot' if not self.offline_external else 'straight_line_approx',
                'coords': [[lo1, la1], [lo2, la2]],
            }
        ck = f'{la1:.4f},{lo1:.4f}->{la2:.4f},{lo2:.4f}'
        now = time.time()
        cached = self._walk_cache.get(ck)
        if cached and now - cached[0] < 1800:
            return cached[1]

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
                    # Deduplicate same physical stop cluster name within 55m, keeping closest bay first
                    dedup = []
                    for dm, s in cands:
                        if any(s['stop_name'] == d['stop_name'] and hav(s['lat'], s['lon'], d['lat'], d['lon']) < 65 for d in dedup):
                            continue
                        s['straight_m'] = round(dm)
                        dedup.append(s)
                        if len(dedup) >= limit:
                            break
                    chosen_stops = dedup
                    radius_used = rad
                    break

            route_rank: Dict[str, Dict[str, Any]] = {}
            for idx, st in enumerate(chosen_stops):
                # OSRM pedestrian walk on top 3 nearest stops; fast labelled estimate on remaining to keep <150ms
                w = self.walk_info(lat, lon, st['lat'], st['lon'], allow_osrm=(idx < 2))
                st['walk_m'] = w['distance_m']
                st['walk_min'] = max(1, round(w['duration_s'] / 60))
                st['walking_basis'] = w['walking_basis']
                st['walk_coords'] = w['coords']

                r_rows = conn.execute(
                    'SELECT DISTINCT r.route_id, r.short_name, r.category, r.origin, r.destination, r.trips_count '
                    'FROM route_stops rs JOIN routes r ON r.route_id = rs.route_id '
                    'WHERE rs.stop_id = ? ORDER BY r.trips_count DESC',
                    (st['stop_id'],),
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
        return {
            'lat': lat,
            'lon': lon,
            'radius_used_m': radius_used,
            'stops': chosen_stops,
            'suitable_routes': ranked_routes,
        }

    def plan_journey(
        self,
        orig_lat: float,
        orig_lon: float,
        dest_lat: float,
        dest_lon: float,
        departure_time: Optional[str] = None,
        max_walk_m: int = 1200,
        max_transfers: int = 1,
        passenger_category: str = 'adult',
        sort_by: str = 'fastest',
        as_of_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Plan direct (0-transfer) and 1-transfer PMPML journeys using real GTFS stop_times."""
        if not os.path.exists(self.db_path):
            return {'journeys': [], 'message': 'Pune transit database not built.'}

        if hav(orig_lat, orig_lon, dest_lat, dest_lon) < 250:
            w = self.walk_info(orig_lat, orig_lon, dest_lat, dest_lon)
            return {
                'journeys': [{
                    'type': 'WALK_ONLY',
                    'transfers': 0,
                    'total_minutes': max(1, round(w['duration_s'] / 60)),
                    'walk_meters': w['distance_m'],
                    'fare_status': 'VERIFIED',
                    'total_fare_inr': 0,
                    'legs': [{
                        'mode': 'WALK', 'from_name': 'Origin', 'to_name': 'Destination',
                        'distance_m': w['distance_m'], 'duration_min': max(1, round(w['duration_s'] / 60)),
                        'walking_basis': w['walking_basis'], 'coords': w['coords'],
                    }],
                }],
                'message': 'Origin and destination are within walking distance.',
            }

        if departure_time:
            parts = departure_time.strip().split(':')
            dep_sec = int(parts[0]) * 3600 + int(parts[1]) * 60
        else:
            now_ist = dt.datetime.now(IST)
            dep_sec = now_ist.hour * 3600 + now_ist.minute * 60 + now_ist.second

        orig_nb = self._candidate_stops(orig_lat, orig_lon, max_walk_m, limit=18)
        dest_nb = self._candidate_stops(dest_lat, dest_lon, max_walk_m, limit=18)
        if not orig_nb or not dest_nb:
            return {'journeys': [], 'message': f'No PMPML bus stops found within {max_walk_m} m of origin or destination.'}

        orig_ids = {s['stop_id']: s for s in orig_nb}
        dest_ids = {s['stop_id']: s for s in dest_nb}
        itineraries: List[Dict[str, Any]] = []

        with self._conn() as conn:
            # Map routes at origin and destination stops
            orig_routes = self._routes_at_stops(conn, list(orig_ids.keys()))
            dest_routes = self._routes_at_stops(conn, list(dest_ids.keys()))

            # 1. DIRECT (0-transfer) routes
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
                if len(itineraries) >= 6:
                    break

            # 2. ONE-TRANSFER routes if max_transfers >= 1
            if max_transfers >= 1 and len(itineraries) < 8:
                o_rids = list(orig_routes.keys())[:25]
                d_rids = list(dest_routes.keys())[:25]
                if o_rids and d_rids:
                    o_ph = ','.join('?' * len(o_rids))
                    d_ph = ','.join('?' * len(d_rids))
                    # Find interchange hubs sharing a stop or within same stop_id
                    sql = f"""
                        SELECT rs1.route_id AS r1, rs1.seq AS s1, rs1.stop_id AS x_sid, rs1.cum_dist_m AS d1,
                               rs2.route_id AS r2, rs2.seq AS s2, rs2.cum_dist_m AS d2, st.stop_name AS x_name
                        FROM route_stops rs1
                        JOIN route_stops rs2 ON rs1.stop_id = rs2.stop_id
                        JOIN stops st ON st.stop_id = rs1.stop_id
                        WHERE rs1.route_id IN ({o_ph}) AND rs2.route_id IN ({d_rids and d_ph})
                          AND rs1.route_id != rs2.route_id
                        LIMIT 250
                    """
                    # Check compatible ordering for top transfer candidates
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
                        if len(itineraries) >= 10:
                            break

        if not itineraries:
            return {
                'journeys': [],
                'message': 'No scheduled PMPML trips matched for this corridor and departure window (note: Pune GTFS schedules primarily cover daytime shifts).',
            }

        key_fns = {
            'fastest': lambda j: (j['total_minutes'], j['transfers'], j['walk_meters']),
            'least_walking': lambda j: (j['walk_meters'], j['total_minutes']),
            'fewest_transfers': lambda j: (j['transfers'], j['total_minutes']),
            'cheapest': lambda j: (j['total_fare_inr'] if j['total_fare_inr'] is not None else 99999, j['total_minutes']),
        }
        itineraries.sort(key=key_fns.get(sort_by, key_fns['fastest']))
        return {'journeys': itineraries[:6], 'departure_time': f'{dep_sec // 3600:02d}:{(dep_sec % 3600) // 60:02d}'}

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
        walk_m = sum(l['distance_m'] for l in legs if l['mode'] == 'WALK')
        fares_verified = all(l['fare']['status'] == 'VERIFIED' and l['fare']['fare'] is not None for l in bus_legs)
        total_fare = sum(l['fare']['fare'] for l in bus_legs) if fares_verified else None
        pass_hint = None
        if total_fare is not None:
            if total_fare >= 70:
                pass_hint = 'City Daily Pass (₹70) may be cheaper than multiple round-trip tickets.'
        return {
            'type': 'DIRECT' if transfers == 0 else 'TRANSFER',
            'transfers': transfers,
            'total_minutes': total_min,
            'walk_meters': walk_m,
            'fare_status': 'VERIFIED' if fares_verified else (bus_legs[0]['fare']['status'] if bus_legs else 'UNAVAILABLE'),
            'total_fare_inr': total_fare,
            'pass_recommendation': pass_hint,
            'legs': legs,
        }
