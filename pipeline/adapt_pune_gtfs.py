#!/usr/bin/env python3
"""Build Pune PMPML web/data/* and SQLite routing assets directly from India_GTFS.

Consumes `India_GTFS/maharashtra/pune/bus.zip` without modifying it and emits
exact `mtc-bus-map` compatible schemas into `pune-adaptation/web/data/` plus a
fast indexed SQLite store (`pune-adaptation/data/pune_transit.db`) for search
and journey planning, plus `docs/PUNE_GTFS_VALIDATION.md`.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sqlite3
import statistics
import sys
import zipfile
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WS_ROOT = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(ROOT, 'server'))
import pune_fares  # noqa: E402

_LOCAL_GTFS = os.path.join(ROOT, 'data', 'bus.zip')
_WS_GTFS = os.path.join(WS_ROOT, 'India_GTFS', 'maharashtra', 'pune', 'bus.zip')
DEFAULT_GTFS = _LOCAL_GTFS if os.path.exists(_LOCAL_GTFS) else _WS_GTFS

_LOCAL_METRO = os.path.join(ROOT, 'web', 'data', 'metro_lines.geojson')
_WS_METRO = os.path.join(WS_ROOT, 'data', 'processed', 'metro_lines.geojson')
DEFAULT_METRO = _WS_METRO if os.path.exists(_WS_METRO) else _LOCAL_METRO

DEFAULT_OUT = os.path.join(ROOT, 'web', 'data')
DEFAULT_DB = os.path.join(ROOT, 'data', 'pune_transit.db')
_WS_DOCS = os.path.join(WS_ROOT, 'docs')
DEFAULT_REPORT = (
    os.path.join(_WS_DOCS, 'PUNE_GTFS_VALIDATION.md')
    if os.path.isdir(_WS_DOCS)
    else os.path.join(ROOT, 'data', 'PUNE_GTFS_VALIDATION.md')
)

# Physical bus stop bay merge thresholds aligned with build_map_layers.py
SAME_NAME_M = 85.0
STACKED_M = 35.0
SAME_PLACE_M = 80.0
EARTH_K = 111320.0
PUNE_BBOX = (73.35, 18.05, 74.55, 18.95)  # (W, S, E, N) enclosing full PMRDA span in bus.zip


def hav(la1: float, lo1: float, la2: float, lo2: float) -> float:
    p = math.pi / 180.0
    a = (
        math.sin((la2 - la1) * p / 2) ** 2
        + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2
    )
    return 12742000.0 * math.asin(math.sqrt(min(1.0, a)))


def cum_dist_m(coords: list[list[float]]) -> list[float]:
    d = [0.0]
    for i in range(1, len(coords)):
        d.append(d[-1] + hav(coords[i - 1][1], coords[i - 1][0], coords[i][1], coords[i][0]))
    return d


def simplify_dp(coords: list[list[float]], tol_m: float = 12.0) -> list[list[float]]:
    """Douglas-Peucker simplification in local equirectangular metres."""
    if len(coords) <= 2:
        return coords
    lat0 = coords[len(coords) // 2][1]
    cx = math.cos(math.radians(lat0)) * EARTH_K
    pts = [(c[0] * cx, c[1] * EARTH_K) for c in coords]

    keep = [False] * len(coords)
    keep[0] = keep[-1] = True
    stack = [(0, len(coords) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy
        best_i, best_d = -1, -1.0
        for i in range(a + 1, b):
            px, py = pts[i][0] - ax, pts[i][1] - ay
            t = max(0.0, min(1.0, (px * vx + py * vy) / l2)) if l2 else 0.0
            d = math.hypot(px - t * vx, py - t * vy)
            if d > best_d:
                best_d, best_i = d, i
        if best_d > tol_m and best_i > 0:
            keep[best_i] = True
            stack.append((a, best_i))
            stack.append((best_i, b))
    return [c for c, k in zip(coords, keep) if k]


def project_monotonic(
    shape_coords: list[list[float]],
    shape_cum: list[float],
    stops_ll: list[tuple[float, float]],
) -> tuple[list[int], list[int]]:
    """Project ordered route stops monotonically along a shape polyline.

    Returns (cum_dist_metres, shape_vertex_indices) matching each stop.
    """
    if len(shape_coords) < 2 or not stops_ll:
        return [0] * len(stops_ll), [0] * len(stops_ll)

    n = len(shape_coords)
    dists: list[int] = []
    vidxs: list[int] = []
    min_seg = 0
    for s_idx, (lat, lon) in enumerate(stops_ll):
        cx = math.cos(math.radians(lat)) * EARTH_K
        best_d = float('inf')
        best_pos = float(shape_cum[min_seg])
        best_seg = min_seg

        # Local forward search window from previous matched vertex, with global fallback
        hi = min(n - 1, min_seg + max(30, n // 2)) if s_idx > 0 else n - 1
        for pass_range in (range(min_seg, hi), range(min_seg, n - 1)):
            for i in pass_range:
                ax, ay = shape_coords[i]
                bx, by = shape_coords[i + 1]
                vx, vy = (bx - ax) * cx, (by - ay) * EARTH_K
                px, py = (lon - ax) * cx, (lat - ay) * EARTH_K
                l2 = vx * vx + vy * vy
                t = max(0.0, min(1.0, (px * vx + py * vy) / l2)) if l2 else 0.0
                off = math.hypot(px - t * vx, py - t * vy)
                if off < best_d:
                    best_d = off
                    best_seg = i
                    best_pos = shape_cum[i] + t * (shape_cum[i + 1] - shape_cum[i])
            if best_d <= 120.0:
                break

        if dists and best_pos < dists[-1]:
            best_pos = float(dists[-1])
        dists.append(int(round(best_pos)))
        vidxs.append(best_seg)
        min_seg = best_seg

    return dists, vidxs


def parse_hms(s: str) -> int:
    h, m, sec = (int(x) for x in s.strip().split(':')[:3])
    return h * 3600 + m * 60 + sec


def fmt_hhmm(sec: int) -> str:
    return f'{(sec // 3600) % 24:02d}:{(sec % 3600) // 60:02d}'


def norm_name(s: str) -> str:
    return re.sub(r'[^a-z0-9 ]+', '', re.sub(r'\s+', ' ', (s or '').lower().strip()))


def name_tokens(s: str) -> set[str]:
    stopw = {'bus', 'stop', 'stand', 'chowk', 'phata', 'gaon', 'nagar', 'colony', 'gate', 'road', 'rd', 'to'}
    return {w for w in norm_name(s).split() if len(w) > 2 and w not in stopw}


def clean_route_endpoints(ln: str, stops_list: list[list]) -> tuple[str, str]:
    cleaned = re.sub(r'\s*\((?:UP|DOWN)\)\s*$', '', ln or '', flags=re.I).strip()
    parts = re.split(r'\s+\bto\b\s+', cleaned, maxsplit=1, flags=re.I)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(), parts[1].strip()
    if stops_list:
        return stops_list[0][1], stops_list[-1][1]
    return cleaned or '?', '?'


def category_of(sn: str) -> str:
    u = (sn or '').strip().upper()
    if u.startswith('METRO SHUTTLE'):
        return 'Metro feeder'
    if u.startswith('RATRANI'):
        return 'Night'
    if u.startswith('AP'):
        return 'Airport'
    return 'PMPML'


def build_pune_data(gtfs_zip: str, metro_src: str, out_dir: str, db_path: str, report_path: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(report_path)), exist_ok=True)

    # Remove Chennai-only artifacts inside adapted web/data if present
    for stale in ('mtc_routes.geojson', 'mtc_fares_official.json'):
        sp = os.path.join(out_dir, stale)
        if os.path.exists(sp):
            os.remove(sp)

    with zipfile.ZipFile(gtfs_zip, 'r') as z:
        def read_csv(fn: str):
            return list(csv.DictReader(io.StringIO(z.read(fn).decode('utf-8-sig'))))

        agency = read_csv('agency.txt')
        calendar = read_csv('calendar.txt')
        feed_info = read_csv('feed_info.txt')
        routes_raw = read_csv('routes.txt')
        stops_raw = read_csv('stops.txt')
        trips_raw = read_csv('trips.txt')
        shapes_raw = read_csv('shapes.txt')
        stop_times_raw = read_csv('stop_times.txt')

    stops_by_id = {
        s['stop_id'].strip(): (
            s['stop_name'].strip(),
            float(s['stop_lat']),
            float(s['stop_lon']),
        )
        for s in stops_raw
    }

    shapes_pts: dict[str, list[tuple[int, float, float]]] = defaultdict(list)
    for row in shapes_raw:
        shapes_pts[row['shape_id'].strip()].append((
            int(row['shape_pt_sequence']),
            round(float(row['shape_pt_lon']), 5),
            round(float(row['shape_pt_lat']), 5),
        ))
    shapes_line: dict[str, list[list[float]]] = {}
    for sid, pts in shapes_pts.items():
        pts.sort(key=lambda x: x[0])
        shapes_line[sid] = [[lon, lat] for _, lon, lat in pts]

    stop_times_by_trip: dict[str, list[tuple[int, str, str, str]]] = defaultdict(list)
    for row in stop_times_raw:
        stop_times_by_trip[row['trip_id'].strip()].append((
            int(row['stop_sequence']),
            row['stop_id'].strip(),
            row['arrival_time'].strip(),
            row['departure_time'].strip(),
        ))
    for tid in stop_times_by_trip:
        stop_times_by_trip[tid].sort(key=lambda x: x[0])

    trips_by_route: dict[str, list[dict]] = defaultdict(list)
    for t in trips_raw:
        trips_by_route[t['route_id'].strip()].append(t)

    sn_counts = Counter(r['route_short_name'].strip() for r in routes_raw)

    pmpml_features = []
    lite_features = []
    route_stops_out: dict[str, dict] = {}
    stop_dist_out: dict[str, list[int]] = {}
    timings_out: dict[str, dict] = {}
    seg_accum: dict[str, tuple[list[list[float]], float]] = {}
    share_routes: dict[str, list] = {}
    share_services: dict[str, list[str]] = defaultdict(list)
    route_fare_summaries: dict[str, dict] = {}
    used_stop_routes: dict[str, set[str]] = defaultdict(set)
    terminus_stop_ids: set[str] = set()
    zero_trip_routes = 0

    for r in routes_raw:
        code = r['route_id'].strip()
        sn = r['route_short_name'].strip()
        ln = r['route_long_name'].strip()
        cat = category_of(sn)
        r_trips = trips_by_route.get(code, [])
        if not r_trips:
            zero_trip_routes += 1
            continue

        # Choose canonical longest trip (tie-break: earliest departure)
        scored = []
        dep_secs = []
        for t in r_trips:
            sts = stop_times_by_trip.get(t['trip_id'].strip(), [])
            if not sts:
                continue
            dep_secs.append(parse_hms(sts[0][3] or sts[0][2]))
            scored.append((len(sts), t.get('shape_id', '').strip(), t, sts))
        if not scored:
            continue
        scored.sort(key=lambda x: (-x[0], x[2]['trip_id']))
        _, shape_id, best_trip, best_sts = scored[0]
        direction_id = int(best_trip.get('direction_id') or 0)
        dep_secs.sort()

        s_coords = shapes_line.get(shape_id)
        ordered_stops = []
        ordered_ll = []
        for _, sid, _, _ in best_sts:
            st = stops_by_id.get(sid)
            if not st:
                continue
            name, lat, lon = st
            ordered_stops.append([sid, name, round(lat, 6), round(lon, 6)])
            ordered_ll.append((lat, lon))
            used_stop_routes[sid].add(sn)
        if not ordered_stops:
            continue

        terminus_stop_ids.add(ordered_stops[0][0])
        terminus_stop_ids.add(ordered_stops[-1][0])

        if not s_coords or len(s_coords) < 2:
            s_coords = [[s[3], s[2]] for s in ordered_stops]

        s_cum = cum_dist_m(s_coords)
        s_dists, s_vidxs = project_monotonic(s_coords, s_cum, ordered_ll)
        km = round(s_cum[-1] / 1000.0, 2)

        src_name, dst_name = clean_route_endpoints(ln, ordered_stops)
        n_works = sn_counts[sn]
        rname = f'{sn} ({n_works})' if n_works > 1 else sn
        props = {
            'route_name': rname,
            'sn': sn,
            'code': code,
            'category': cat,
            'agency': 'PMPML',
            'ln': f'{src_name} to {dst_name}',
            'intercity': False,
            'trips': len(r_trips),
            'source': src_name,
            'destinatio': dst_name,
            'nstops': len(ordered_stops),
            'shape_id': shape_id,
            'direction_id': direction_id,
            'main': 0,
            'snapped': True,
            'km': km,
        }
        pmpml_features.append({'type': 'Feature', 'geometry': {'type': 'LineString', 'coordinates': s_coords}, 'properties': props})
        lite_coords = simplify_dp(s_coords, tol_m=15.0)
        lite_features.append({'type': 'Feature', 'geometry': {'type': 'LineString', 'coordinates': lite_coords}, 'properties': dict(props)})

        route_stops_out[code] = {
            'sn': sn,
            'd': [{'o': ordered_stops[0][1], 'e': ordered_stops[-1][1], 's': ordered_stops}],
        }
        stop_dist_out[code] = s_dists

        # Stop-to-stop road slices for BUSCABLES + traffic.js
        for i in range(len(ordered_stops) - 1):
            a_id, b_id = ordered_stops[i][0], ordered_stops[i + 1][0]
            if a_id == b_id:
                continue
            k_ab = f'{a_id}|{b_id}' if a_id < b_id else f'{b_id}|{a_id}'
            if k_ab not in seg_accum:
                i0, i1 = s_vidxs[i], max(s_vidxs[i] + 1, min(len(s_coords) - 1, s_vidxs[i + 1] + 1))
                slice_c = [[ordered_stops[i][3], ordered_stops[i][2]]] + s_coords[i0:i1 + 1] + [[ordered_stops[i + 1][3], ordered_stops[i + 1][2]]]
                if a_id > b_id:
                    slice_c.reverse()
                seg_m = max(1, s_dists[i + 1] - s_dists[i])
                seg_accum[k_ab] = (simplify_dp(slice_c, tol_m=6.0), seg_m)

        # Timings summary from real GTFS departures
        gaps = [b - a for a, b in zip(dep_secs, dep_secs[1:]) if b > a]
        head_min = round(statistics.median(gaps) / 60.0) if gaps else None
        hours_cnt = Counter((t // 3600) % 24 for t in dep_secs)
        timings_out[code] = {
            'sn': sn,
            'first': fmt_hhmm(dep_secs[0]),
            'last': fmt_hhmm(dep_secs[-1]),
            'freq': f'every ~{head_min} min' if head_min else 'one trip a day',
            'trips': len(dep_secs),
            'tiers': {'PMPML': len(dep_secs)},
            'hours': [hours_cnt.get(h, 0) for h in range(24)],
        }

        share_routes[code] = [
            sn, src_name, dst_name, len(ordered_stops), len(dep_secs),
            timings_out[code]['first'], timings_out[code]['last'],
            [[round(c[0], 4), round(c[1], 4)] for c in simplify_dp(s_coords, tol_m=28.0)],
            cat,
        ]
        share_services[sn].append(code)
        route_fare_summaries[code] = pune_fares.route_fare_summary(sn, cat, km)

    for sn in share_services:
        share_services[sn].sort(key=lambda c: (-share_routes[c][3], -share_routes[c][4], c))

    # Mark exactly one primary ('main': 1) directional working per service number so the
    # base map draws each route once (346 clean corridors instead of 689 stacked UP+DOWN
    # duplicates), while secondary workings keep empty geometry in routes_lite.geojson
    # and full geometry in pmpml_routes.geojson for route direction toggling / bus tracking.
    primary_codes = {codes[0] for codes in share_services.values() if codes}
    for feat in pmpml_features:
        feat['properties']['main'] = 1 if feat['properties']['code'] in primary_codes else 0
    for feat in lite_features:
        is_main = feat['properties']['code'] in primary_codes
        feat['properties']['main'] = 1 if is_main else 0
        if not is_main:
            feat['geometry']['coordinates'] = []

    # Build bus_stop_sides.geojson (all GTFS bays) & clustered physical bus_stops.geojson
    stop_sides_feats = []
    nodes = []
    for sid, (name, lat, lon) in stops_by_id.items():
        rs = sorted(used_stop_routes.get(sid, set()), key=lambda x: (re.sub(r'\D', '', x) or '9999', x))
        if not rs:
            continue
        stop_sides_feats.append({
            'type': 'Feature',
            'geometry': {'type': 'Point', 'coordinates': [round(lon, 6), round(lat, 6)]},
            'properties': {
                'stop_id': sid,
                'ids': sid,
                'Stop Name': name,
                'route name': ', '.join(rs),
                'nroutes': len(rs),
                'terminus': sid in terminus_stop_ids,
            },
        })
        nodes.append((sid, name, lat, lon, set(rs), sid in terminus_stop_ids))

    # Spatial grid union-find clustering (physical stops within 35m or <=80m with shared tokens)
    n_nodes = len(nodes)
    parent = list(range(n_nodes))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, (_, _, lat, lon, _, _) in enumerate(nodes):
        grid[(round(lon, 3), round(lat, 3))].append(idx)

    for (gx, gy), idxs in grid.items():
        near = []
        for dx in (-0.001, 0.0, 0.001):
            for dy in (-0.001, 0.0, 0.001):
                near.extend(grid.get((round(gx + dx, 3), round(gy + dy, 3)), ()))
        for i in idxs:
            _, nm_i, la_i, lo_i, _, _ = nodes[i]
            tok_i = name_tokens(nm_i)
            for j in near:
                if j <= i:
                    continue
                _, nm_j, la_j, lo_j, _, _ = nodes[j]
                dm = hav(la_i, lo_i, la_j, lo_j)
                if dm > SAME_NAME_M:
                    continue
                same_nm = norm_name(nm_i) == norm_name(nm_j)
                if dm <= STACKED_M or same_nm or (dm <= SAME_PLACE_M and (tok_i & name_tokens(nm_j))):
                    ai, bi = find(i), find(j)
                    if ai != bi:
                        parent[ai] = bi

    groups: dict[int, list[int]] = defaultdict(list)
    for idx in range(n_nodes):
        groups[find(idx)].append(idx)

    stops_feats = []
    termini_feats = []
    share_stops = []
    for members in groups.values():
        names = Counter()
        rs_all: set[str] = set()
        ids_all: list[str] = []
        is_term = False
        lon = sum(nodes[i][3] for i in members) / len(members)
        lat = sum(nodes[i][2] for i in members) / len(members)
        for i in members:
            sid, nm, _, _, rs, term = nodes[i]
            names[nm] += 1
            rs_all |= rs
            ids_all.append(sid)
            is_term = is_term or term
        primary = sorted(names.items(), key=lambda kv: (-kv[1], len(kv[0])))[0][0]
        alts = sorted({nm for nm in names if nm != primary})
        rs_sorted = sorted(rs_all, key=lambda x: (int(re.sub(r'\D', '', x) or '99999'), x))
        props = {
            'Stop Name': primary,
            'stop_id': ids_all[0],
            'ids': ','.join(ids_all),
            'route name': ', '.join(rs_sorted),
            'nroutes': len(rs_sorted),
        }
        if alts:
            props['alt'] = ', '.join(alts)
        stops_feats.append({
            'type': 'Feature',
            'geometry': {'type': 'Point', 'coordinates': [round(lon, 6), round(lat, 6)]},
            'properties': props,
        })
        share_stops.append([round(lon, 5), round(lat, 5), primary, rs_sorted])
        if is_term:
            termini_feats.append({
                'type': 'Feature',
                'geometry': {'type': 'Point', 'coordinates': [round(lon, 6), round(lat, 6)]},
                'properties': {
                    'Name of th': primary,
                    'Stop Name': primary,
                    'Ownership': 'PMPML',
                    'route_name': ', '.join(rs_sorted),
                    'nroutes': len(rs_sorted),
                },
            })

    seg_feats = [
        {
            'type': 'Feature',
            'properties': {'k': k, 'm': int(round(m))},
            'geometry': {'type': 'LineString', 'coordinates': coords},
        }
        for k, (coords, m) in seg_accum.items()
    ]

    # Copy verified Pune Metro lines & extract verified metro-named GTFS interchange stops
    metro_lines_fc = {'type': 'FeatureCollection', 'features': []}
    if os.path.exists(metro_src):
        metro_lines_fc = json.load(open(metro_src, encoding='utf-8'))

    metro_stations_feats = [
        {
            'type': 'Feature',
            'geometry': {'type': 'Point', 'coordinates': f['geometry']['coordinates']},
            'properties': {
                'name': f['properties']['Stop Name'],
                'line': 'Pune Metro Bus Interchange',
                'nroutes': f['properties']['nroutes'],
            },
        }
        for f in stops_feats if 'metro' in f['properties']['Stop Name'].lower()
    ]

    def write_json(fn: str, obj: dict) -> None:
        p = os.path.join(out_dir, fn)
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(obj, fh, ensure_ascii=False, separators=(',', ':'))
        os.replace(tmp, p)

    write_json('pmpml_routes.geojson', {'type': 'FeatureCollection', 'features': pmpml_features})
    write_json('routes_lite.geojson', {'type': 'FeatureCollection', 'features': lite_features})
    write_json('bus_stops.geojson', {'type': 'FeatureCollection', 'features': stops_feats})
    write_json('bus_stop_sides.geojson', {'type': 'FeatureCollection', 'features': stop_sides_feats})
    write_json('bus_termini.geojson', {'type': 'FeatureCollection', 'features': termini_feats})
    write_json('route_stops.json', route_stops_out)
    write_json('stop_dist.json', stop_dist_out)
    write_json('timings.json', timings_out)
    write_json('seg_geo.json', {'type': 'FeatureCollection', 'features': seg_feats})
    write_json('share_index.json', {
        'routes': share_routes, 'services': share_services,
        'stops': share_stops, 'sea': [], 'lakes': [],
    })
    write_json('metro_lines.geojson', metro_lines_fc)
    write_json('metro_stations.geojson', {'type': 'FeatureCollection', 'features': metro_stations_feats})
    pune_fares.export_official_json(os.path.join(out_dir, 'pmpml_fares_official.json'), route_fare_summaries)

    # Populate indexed SQLite store for sub-50ms server search + RAPTOR journey planner
    _build_sqlite(db_path, routes_raw, stops_by_id, trips_by_route, stop_times_by_trip, route_stops_out, stop_dist_out, route_fare_summaries)

    # Emit GTFS Validation Report
    lats = [s[1] for s in stops_by_id.values()]
    lons = [s[2] for s in stops_by_id.values()]
    oob_stops = sum(1 for _, la, lo in stops_by_id.values() if not (PUNE_BBOX[1] <= la <= PUNE_BBOX[3] and PUNE_BBOX[0] <= lo <= PUNE_BBOX[2]))
    now_ist = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).isoformat(timespec='seconds')
    sizes = {fn: os.path.getsize(os.path.join(out_dir, fn)) for fn in sorted(os.listdir(out_dir)) if fn.endswith(('json', 'geojson'))}
    report = f"""# Pune GTFS Pipeline & Data Validation Report

Generated: `{now_ist}`
Source GTFS: `{gtfs_zip}`

## 1. Feed Provenance & Schedule Window
- Agency: `{agency[0]['agency_name']}` (`{agency[0]['agency_url']}`)
- Calendar window: `{calendar[0]['start_date']}` to `{calendar[0]['end_date']}`
- Feed publisher metadata: `{feed_info[0]['feed_publisher_name']}` (`{feed_info[0]['feed_publisher_url']}`)

## 2. Integrity & Completeness Checks
| Check | Result |
|---|---:|
| Routes parsed (`pmpml_routes.geojson`) | `{len(pmpml_features)}` / `{len(routes_raw)}` |
| Unique service numbers | `{len(share_services)}` |
| Routes with 0 trips skipped | `{zero_trip_routes}` |
| Raw GTFS stop bays (`bus_stop_sides.geojson`) | `{len(stop_sides_feats)}` |
| Clustered physical stop pins (`bus_stops.geojson`) | `{len(stops_feats)}` |
| Terminus pins (`bus_termini.geojson`) | `{len(termini_feats)}` |
| Stop-to-stop road segments (`seg_geo.json`) | `{len(seg_feats)}` |
| Route-level working timings (`timings.json`) | `{len(timings_out)}` |
| Stops latitude span | `{min(lats):.5f}` – `{max(lats):.5f}` |
| Stops longitude span | `{min(lons):.5f}` – `{max(lons):.5f}` |
| Stops outside Greater Pune bbox | `{oob_stops}` |
| Routes with verified official PMPML stage fare bounds | `{sum(1 for v in route_fare_summaries.values() if v['status'] == 'VERIFIED')}` |
| Routes marked `UNVERIFIED` / `UNAVAILABLE` fare | `{sum(1 for v in route_fare_summaries.values() if v['status'] != 'VERIFIED')}` |

## 3. Generated Data Sizes (`pune-adaptation/web/data/`)
""" + '\n'.join(f'- `{fn}`: {sz / 1024:.1f} KB' for fn, sz in sizes.items()) + f"""
- `pune_transit.db`: {os.path.getsize(db_path) / (1024 * 1024):.2f} MB
"""
    with open(report_path, 'w', encoding='utf-8') as fh:
        fh.write(report)
    print(f'Built Pune GTFS artifacts cleanly -> {out_dir} ({len(pmpml_features)} routes, {len(stops_feats)} stops)')


def _build_sqlite(
    db_path: str,
    routes_raw: list[dict],
    stops_by_id: dict[str, tuple[str, float, float]],
    trips_by_route: dict[str, list[dict]],
    stop_times_by_trip: dict[str, list[tuple[int, str, str, str]]],
    route_stops_out: dict[str, dict],
    stop_dist_out: dict[str, list[int]],
    route_fare_summaries: dict[str, dict],
) -> None:
    tmp = db_path + '.tmp'
    if os.path.exists(tmp):
        os.remove(tmp)
    conn = sqlite3.connect(tmp)
    try:
        cur = conn.cursor()
        cur.executescript("""
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            CREATE TABLE stops (
                stop_id TEXT PRIMARY KEY,
                stop_name TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL
            );
            CREATE INDEX idx_stops_lat_lon ON stops (lat, lon);

            CREATE TABLE routes (
                route_id TEXT PRIMARY KEY,
                short_name TEXT NOT NULL,
                long_name TEXT NOT NULL,
                category TEXT NOT NULL,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                km REAL NOT NULL,
                nstops INTEGER NOT NULL,
                trips_count INTEGER NOT NULL,
                fare_status TEXT NOT NULL,
                fare_min INTEGER,
                fare_max INTEGER
            );
            CREATE INDEX idx_routes_sn ON routes (short_name);

            CREATE TABLE route_stops (
                route_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                stop_id TEXT NOT NULL,
                cum_dist_m INTEGER NOT NULL,
                PRIMARY KEY (route_id, seq)
            );
            CREATE INDEX idx_rs_stop ON route_stops (stop_id, route_id);

            CREATE TABLE trips (
                trip_id TEXT PRIMARY KEY,
                route_id TEXT NOT NULL,
                direction_id INTEGER NOT NULL,
                headsign TEXT NOT NULL
            );
            CREATE INDEX idx_trips_route ON trips (route_id);

            CREATE TABLE stop_times (
                trip_id TEXT NOT NULL,
                stop_sequence INTEGER NOT NULL,
                stop_id TEXT NOT NULL,
                dep_sec INTEGER NOT NULL,
                arr_sec INTEGER NOT NULL,
                PRIMARY KEY (trip_id, stop_sequence)
            );
            CREATE INDEX idx_st_stop_dep ON stop_times (stop_id, dep_sec);
        """)
        cur.executemany(
            'INSERT INTO stops (stop_id, stop_name, lat, lon) VALUES (?, ?, ?, ?)',
            [(sid, nm, la, lo) for sid, (nm, la, lo) in stops_by_id.items()],
        )
        route_rows = []
        rs_rows = []
        trip_rows = []
        st_rows = []
        for r in routes_raw:
            code = r['route_id'].strip()
            rs = route_stops_out.get(code)
            if not rs:
                continue
            sn = r['route_short_name'].strip()
            cat = category_of(sn)
            fs = route_fare_summaries[code]
            stops_seq = rs['d'][0]['s']
            route_rows.append((
                code, sn, r['route_long_name'].strip(), cat,
                stops_seq[0][1], stops_seq[-1][1], fs.get('km') or 0.0, len(stops_seq),
                len(trips_by_route.get(code, ())), fs['status'], fs.get('min'), fs.get('max'),
            ))
            sd = stop_dist_out[code]
            for seq_i, s_entry in enumerate(stops_seq):
                rs_rows.append((code, seq_i, s_entry[0], sd[seq_i]))
            for t in trips_by_route.get(code, ()):
                tid = t['trip_id'].strip()
                trip_rows.append((tid, code, int(t.get('direction_id') or 0), t.get('trip_headsign', '').strip()))
                for seq, sid, arr_s, dep_s in stop_times_by_trip.get(tid, ()):
                    a_sec = parse_hms(arr_s or dep_s)
                    d_sec = parse_hms(dep_s or arr_s)
                    st_rows.append((tid, seq, sid, d_sec, a_sec))

        cur.executemany('INSERT INTO routes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', route_rows)
        cur.executemany('INSERT INTO route_stops VALUES (?, ?, ?, ?)', rs_rows)
        cur.executemany('INSERT INTO trips VALUES (?, ?, ?, ?)', trip_rows)
        cur.executemany('INSERT INTO stop_times VALUES (?, ?, ?, ?, ?)', st_rows)
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp, db_path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--gtfs', default=DEFAULT_GTFS)
    ap.add_argument('--metro', default=DEFAULT_METRO)
    ap.add_argument('--out', default=DEFAULT_OUT)
    ap.add_argument('--db', default=DEFAULT_DB)
    ap.add_argument('--report', default=DEFAULT_REPORT)
    args = ap.parse_args()
    build_pune_data(args.gtfs, args.metro, args.out, args.db, args.report)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
