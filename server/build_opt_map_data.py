"""Build derived, map-optimized GeoJSON/JSON datasets under web/data/opt/.

Source datasets in web/data/ (pmpml_routes.geojson, routes_lite.geojson,
bus_stops.geojson, bus_stop_sides.geojson, bus_termini.geojson, seg_geo.json)
remain completely untouched for backend routers, GTFS verification, and tests.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Sequence

LAT_REF = 18.5204
M_PER_LAT = 111132.0
M_PER_LON = 111320.0 * math.cos(math.radians(LAT_REF))

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / 'web' / 'data'
OPT_DIR = DATA_DIR / 'opt'


def _pt_seg_dist_m(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx = (bx - ax) * M_PER_LON
    dy = (by - ay) * M_PER_LAT
    rx = (px - ax) * M_PER_LON
    ry = (py - ay) * M_PER_LAT
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return math.hypot(rx, ry)
    t = max(0.0, min(1.0, (rx * dx + ry * dy) / seg_len_sq))
    cx = ax * M_PER_LON + t * dx
    cy = ay * M_PER_LAT + t * dy
    return math.hypot(px * M_PER_LON - cx, py * M_PER_LAT - cy)


def douglas_peucker_m(coords: Sequence[Sequence[float]], tol_m: float) -> List[List[float]]:
    n = len(coords)
    if n <= 2 or tol_m <= 0.0:
        return [[round(c[0], 5), round(c[1], 5)] for c in coords]
    keep = bytearray(n)
    keep[0] = 1
    keep[n - 1] = 1
    stack = [(0, n - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi - lo <= 1:
            continue
        ax, ay = coords[lo][0], coords[lo][1]
        bx, by = coords[hi][0], coords[hi][1]
        best_i = -1
        best_d = 0.0
        for i in range(lo + 1, hi):
            d = _pt_seg_dist_m(coords[i][0], coords[i][1], ax, ay, bx, by)
            if d > best_d:
                best_d = d
                best_i = i
        if best_d > tol_m and best_i != -1:
            keep[best_i] = 1
            stack.append((lo, best_i))
            stack.append((best_i, hi))
    return [[round(coords[i][0], 5), round(coords[i][1], 5)] for i in range(n) if keep[i]]


def _round_point(coords: Sequence[float]) -> List[float]:
    return [round(float(coords[0]), 5), round(float(coords[1]), 5)]


def _simplify_geom(geom: Dict[str, Any], tol_m: float) -> Dict[str, Any]:
    gtype = geom.get('type')
    coords = geom.get('coordinates') or []
    if gtype == 'LineString':
        return {'type': 'LineString', 'coordinates': douglas_peucker_m(coords, tol_m) if coords else []}
    if gtype == 'MultiLineString':
        return {
            'type': 'MultiLineString',
            'coordinates': [douglas_peucker_m(line, tol_m) for line in coords if line],
        }
    return geom


def _vert_count(fc_or_list: Any) -> int:
    feats = fc_or_list.get('features', []) if isinstance(fc_or_list, dict) else fc_or_list
    tot = 0
    for f in feats:
        g = f.get('geometry') or {}
        c = g.get('coordinates') or []
        gt = g.get('type')
        if gt == 'Point':
            tot += 1
        elif gt == 'LineString':
            tot += len(c)
        elif gt == 'MultiLineString':
            tot += sum(len(x) for x in c)
    return tot


def build_all() -> Dict[str, Any]:
    OPT_DIR.mkdir(parents=True, exist_ok=True)
    summary: Dict[str, Any] = {}

    # 1. Routes background layer: ONLY main==1 features from routes_lite.geojson
    #    Simplified with 6.0m topology-preserving Douglas-Peucker + 5-decimal coords
    #    for fast MapLibre worker tiling and low line vertex overdraw across zooms.
    routes_lite = json.loads((DATA_DIR / 'routes_lite.geojson').read_text('utf-8'))
    routes_full = json.loads((DATA_DIR / 'pmpml_routes.geojson').read_text('utf-8'))
    main_feats = []
    for f in routes_lite.get('features', []):
        p = f.get('properties') or {}
        g = f.get('geometry') or {}
        if p.get('main') == 1 and g.get('coordinates'):
            main_feats.append({
                'type': 'Feature',
                'properties': {
                    'sn': p.get('sn') or p.get('route_name'),
                    'route_name': p.get('route_name'),
                    'code': p.get('code'),
                    'main': 1,
                },
                'geometry': _simplify_geom(g, 10.0),
            })

    # Fast compact fallback for lazy all-workings selection (4.0m DP, stripped bloat)
    all_opt_feats = []
    for f in routes_full.get('features', []):
        p = f.get('properties') or {}
        g = f.get('geometry') or {}
        if g.get('coordinates'):
            all_opt_feats.append({
                'type': 'Feature',
                'properties': {
                    'route_name': p.get('route_name'),
                    'sn': p.get('sn') or p.get('route_name'),
                    'code': p.get('code'),
                    'category': p.get('category'),
                    'trips': p.get('trips', 0),
                    'source': p.get('source', ''),
                    'destinatio': p.get('destinatio', ''),
                    'nstops': p.get('nstops', 0),
                    'direction_id': p.get('direction_id', 0),
                    'main': p.get('main', 0),
                },
                'geometry': _simplify_geom(g, 4.0),
            })

    meta_rows = []
    for f in routes_full.get('features', []):
        p = f.get('properties') or {}
        meta_rows.append({
            'route_name': p.get('route_name'),
            'sn': p.get('sn'),
            'code': p.get('code'),
            'category': p.get('category'),
            'trips': p.get('trips', 0),
            'source': p.get('source', ''),
            'destinatio': p.get('destinatio', ''),
            'nstops': p.get('nstops', 0),
            'direction_id': p.get('direction_id', 0),
            'main': p.get('main', 0),
        })

    routes_map_fc = {'type': 'FeatureCollection', 'features': main_feats}
    routes_map_path = OPT_DIR / 'routes_map.geojson'
    routes_map_path.write_text(json.dumps(routes_map_fc, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')

    routes_all_fc = {'type': 'FeatureCollection', 'features': all_opt_feats}
    routes_all_path = OPT_DIR / 'routes_all_map.geojson'
    routes_all_path.write_text(json.dumps(routes_all_fc, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')

    routes_meta_path = OPT_DIR / 'routes_meta.json'
    routes_meta_path.write_text(json.dumps(meta_rows, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')
    summary['routes_map'] = {
        'src_kb': round((DATA_DIR / 'pmpml_routes.geojson').stat().st_size / 1024, 1),
        'opt_kb': round(routes_map_path.stat().st_size / 1024, 1),
        'all_opt_kb': round(routes_all_path.stat().st_size / 1024, 1),
        'meta_kb': round(routes_meta_path.stat().st_size / 1024, 1),
        'src_features': len(routes_full.get('features', [])),
        'opt_features': len(main_feats),
        'src_verts': _vert_count(routes_full),
        'opt_verts': _vert_count(routes_map_fc),
        'all_opt_verts': _vert_count(routes_all_fc),
    }

    # 2. Clustered bus_stops map GeoJSON (5-decimal coords, exact click/popup properties kept)
    stops_raw = json.loads((DATA_DIR / 'bus_stops.geojson').read_text('utf-8'))
    stops_opt_feats = []
    for f in stops_raw.get('features', []):
        p = f.get('properties') or {}
        g = f.get('geometry') or {}
        if g.get('type') != 'Point':
            continue
        props = {
            'Stop Name': p.get('Stop Name', ''),
            'route name': p.get('route name', '[]'),
            'stop_id': p.get('stop_id', ''),
            'ids': p.get('ids', ''),
        }
        if p.get('alt'):
            props['alt'] = p['alt']
        stops_opt_feats.append({
            'type': 'Feature',
            'properties': props,
            'geometry': {'type': 'Point', 'coordinates': _round_point(g['coordinates'])},
        })
    stops_map_path = OPT_DIR / 'bus_stops_map.geojson'
    stops_map_path.write_text(
        json.dumps({'type': 'FeatureCollection', 'features': stops_opt_feats}, separators=(',', ':'), ensure_ascii=False),
        encoding='utf-8',
    )
    summary['stops_map'] = {
        'src_kb': round((DATA_DIR / 'bus_stops.geojson').stat().st_size / 1024, 1),
        'opt_kb': round(stops_map_path.stat().st_size / 1024, 1),
        'features': len(stops_opt_feats),
    }

    # 3. Stop sides bay pins GeoJSON (5-decimal coords, compact JSON)
    sides_raw = json.loads((DATA_DIR / 'bus_stop_sides.geojson').read_text('utf-8'))
    sides_opt_feats = []
    for f in sides_raw.get('features', []):
        p = f.get('properties') or {}
        g = f.get('geometry') or {}
        if g.get('type') != 'Point':
            continue
        sides_opt_feats.append({
            'type': 'Feature',
            'properties': {
                'Stop Name': p.get('Stop Name', ''),
                'route name': p.get('route name', '[]'),
                'stop_id': p.get('stop_id', ''),
                'ids': p.get('ids', ''),
            },
            'geometry': {'type': 'Point', 'coordinates': _round_point(g['coordinates'])},
        })
    sides_map_path = OPT_DIR / 'bus_stop_sides_map.geojson'
    sides_map_path.write_text(
        json.dumps({'type': 'FeatureCollection', 'features': sides_opt_feats}, separators=(',', ':'), ensure_ascii=False),
        encoding='utf-8',
    )
    summary['stop_sides_map'] = {
        'src_kb': round((DATA_DIR / 'bus_stop_sides.geojson').stat().st_size / 1024, 1),
        'opt_kb': round(sides_map_path.stat().st_size / 1024, 1),
        'features': len(sides_opt_feats),
    }

    # 4. Traffic segment geometries (5-decimal coords + 5m topology-preserving DP)
    seg_path = DATA_DIR / 'seg_geo.json'
    if seg_path.exists():
        seg_raw = json.loads(seg_path.read_text('utf-8'))
        seg_feats_in = seg_raw.get('features', []) if isinstance(seg_raw, dict) else []
        seg_opt_feats = []
        for f in seg_feats_in:
            g = f.get('geometry') or {}
            if not g.get('coordinates'):
                continue
            seg_opt_feats.append({
                'type': 'Feature',
                'properties': f.get('properties') or {},
                'geometry': _simplify_geom(g, 5.0),
            })
        seg_out = {'type': 'FeatureCollection', 'features': seg_opt_feats}
        seg_out_path = OPT_DIR / 'seg_geo_map.json'
        seg_out_path.write_text(json.dumps(seg_out, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')
        summary['seg_geo_map'] = {
            'src_kb': round(seg_path.stat().st_size / 1024, 1),
            'opt_kb': round(seg_out_path.stat().st_size / 1024, 1),
            'src_verts': _vert_count(seg_raw),
            'opt_verts': _vert_count(seg_out),
        }

    return summary


if __name__ == '__main__':
    print(json.dumps(build_all(), indent=2))
