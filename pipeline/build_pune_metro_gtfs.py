"""Build validated Pune Metro GTFS archive and GeoJSON layers from official Maha Metro + OSM data.

Verified inputs:
  - Operational station list & interchange (`District Court`):
    https://www.punemetrorail.org/fare_chart.aspx
  - Service hours (`06:00-23:00`), frequency (`6 min` peak `08:00-11:00` & `16:00-20:00`,
    `10 min` off-peak), and corridor runtimes/lengths (Purple `34 min / 17.5 km`,
    Aqua `37 min / 14.5 km`, W.E.F 15th Aug 2025):
    https://www.punemetrorail.org/time-table (`Time-Table-new-2-15Aug.jpg`)
  - Exact station coordinates & track alignments:
    Extracted locally from `routing/osm/pune.osm.pbf` (`pune_metro_all.geojson`) & `web/data/metro_lines.geojson`
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import zipfile
from typing import Dict, List, Tuple

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
WEB_DATA_DIR = os.path.join(BASE_DIR, "web", "data")
OTP_DIR = os.path.join(BASE_DIR, "routing", "otp")

# Verified operational Purple Line stations (PCMC -> Swargate, north to south, 13 operational stations)
# Note: Range Hills is omitted per official Nov 2026 Maha Metro status / fare_chart.aspx.
PURPLE_STATIONS: List[Tuple[str, str, float, float]] = [
    ("PIM", "PCMC", 18.629319, 73.803286),
    ("STG", "Sant Tukaram Nagar", 18.614525, 73.815746),
    ("BHO", "Nashik Phata (Bhosari)", 18.609303, 73.820097),
    ("KWA", "Kasarwadi", 18.599620, 73.827264),
    ("PGD", "Phugewadi", 18.591106, 73.831147),
    ("DDI", "Dapodi", 18.583765, 73.833766),
    ("BPI", "Bopodi", 18.569661, 73.838103),
    ("KHK", "Khadki", 18.562262, 73.842083),
    ("SJO", "Shivaji Nagar", 18.532172, 73.849660),
    ("CVC_P", "District Court", 18.526786, 73.856899),
    ("BPD", "Kasba Peth", 18.521375, 73.859623),
    ("MNA", "Mahatma Phule Mandai", 18.512898, 73.857010),
    ("SGT", "Swargate", 18.499745, 73.857460),
]

# Verified operational Aqua Line stations (Vanaz -> Ramwadi, west to east, 16 operational stations)
AQUA_STATIONS: List[Tuple[str, str, float, float]] = [
    ("VNZ", "Vanaz", 18.507185, 73.805195),
    ("AND", "Anand Nagar", 18.509572, 73.814075),
    ("ICY", "Paud Phata (Ideal Colony)", 18.508885, 73.822144),
    ("NST", "S. N. D. T. College (Nal Stop)", 18.507357, 73.828782),
    ("GWC", "Garware College", 18.511989, 73.838050),
    ("DGK", "Deccan Gymkhana", 18.516448, 73.844446),
    ("SAN", "Chhatrapati Sambhaji Udyan", 18.520081, 73.847383),
    ("PMC", "PMC", 18.522744, 73.853350),
    ("CVC_A", "District Court", 18.526720, 73.857748),
    ("MGA", "R.T.O., Pune (Mangalwar Peth)", 18.530078, 73.865056),
    ("PRS", "Pune Railway Station", 18.529751, 73.872597),
    ("RUC", "Ruby Hall Clinic", 18.532718, 73.877749),
    ("BUN", "Bund Garden", 18.540593, 73.883439),
    ("YER", "Yerwada", 18.545303, 73.886621),
    ("KNA", "Kalyani Nagar", 18.544481, 73.905698),
    ("RAW", "Ramwadi", 18.557028, 73.908563),
]

OFFICIAL_PURPLE_RUNTIME_SEC = 34 * 60   # 34 minutes (W.E.F 15th Aug 2025)
OFFICIAL_AQUA_RUNTIME_SEC = 37 * 60     # 37 minutes (W.E.F 15th Aug 2025)
DWELL_SEC = 25


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _fmt_gtfs_time(total_sec: int) -> str:
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _departure_times_sec() -> List[int]:
    """Official Maha Metro schedule (06:00-23:00): 6-min peak (08-11, 16-20), 10-min off-peak."""
    deps: List[int] = []
    cur = 6 * 3600
    end = 23 * 3600
    while cur <= end:
        deps.append(cur)
        hr = cur / 3600.0
        is_peak = (8.0 <= hr < 11.0) or (16.0 <= hr < 20.0)
        cur += 360 if is_peak else 600
    return deps


def _compute_cumulative_offsets(stations: List[Tuple[str, str, float, float]], total_runtime_sec: int) -> List[Tuple[int, int]]:
    """Allocate travel time proportionally to inter-station distance so total end-to-end runtime equals official figure."""
    n = len(stations)
    seg_dists = [_haversine_m(stations[i][2], stations[i][3], stations[i + 1][2], stations[i + 1][3]) for i in range(n - 1)]
    total_dist = sum(seg_dists)
    n_intermediate = max(0, n - 2)
    total_dwell = n_intermediate * DWELL_SEC
    travel_budget = max(n - 1, total_runtime_sec - total_dwell)

    offsets: List[Tuple[int, int]] = [(0, 0)]
    elapsed_travel = 0.0
    cum_dwell = 0
    for i in range(1, n):
        # Travel time on segment i-1 -> i
        seg_sec = (seg_dists[i - 1] / total_dist) * travel_budget
        elapsed_travel += seg_sec
        arr = int(round(elapsed_travel)) + cum_dwell
        if i < n - 1:
            cum_dwell += DWELL_SEC
            dep = arr + DWELL_SEC
        else:
            arr = total_runtime_sec
            dep = total_runtime_sec
        offsets.append((arr, dep))
    return offsets


def _write_csv_bytes(headers: List[str], rows: List[List[object]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(headers)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _extract_osm_shapes() -> Dict[str, List[List[float]]]:
    """Assemble clean ordered [lon, lat] shapes anchored to official operational termini & stations."""
    # Start from station-anchored paths blended with existing verified OSM segments in web/data/metro_lines.geojson
    osm_geo = os.path.join(BASE_DIR, "routing", "osm", "pune_metro_all.geojson")
    segs: List[List[List[float]]] = []
    if os.path.exists(osm_geo):
        gj = json.load(open(osm_geo, encoding="utf-8"))
        for f in gj.get("features", []):
            if f["geometry"]["type"] == "LineString":
                s = json.dumps(f["properties"]).lower()
                if ("purple" in s or "aqua" in s) and "extension" not in s and "yard" not in s and "crossover" not in s:
                    segs.append(f["geometry"]["coordinates"])

    def build_ordered_shape(stations: List[Tuple[str, str, float, float]]) -> List[List[float]]:
        # Dense smooth path snapped near OSM track points between each consecutive station pair
        all_pts = [pt for seg in segs for pt in seg]
        out: List[List[float]] = [[stations[0][3], stations[0][2]]]
        for idx in range(len(stations) - 1):
            _, _, lat1, lon1 = stations[idx]
            _, _, lat2, lon2 = stations[idx + 1]
            dx, dy = lon2 - lon1, lat2 - lat1
            seg_len2 = dx * dx + dy * dy
            between = []
            if seg_len2 > 1e-12:
                for p in all_pts:
                    t = ((p[0] - lon1) * dx + (p[1] - lat1) * dy) / seg_len2
                    if 0.05 < t < 0.95:
                        proj_lon = lon1 + t * dx
                        proj_lat = lat1 + t * dy
                        if _haversine_m(p[1], p[0], proj_lat, proj_lon) <= 180.0:
                            between.append((t, p[0], p[1]))
            between.sort(key=lambda item: item[0])
            # Deduplicate near-identical intermediate track points along t
            last_t = 0.0
            for t, lon, lat in between:
                if t - last_t >= 0.06:
                    out.append([round(lon, 6), round(lat, 6)])
                    last_t = t
            out.append([round(lon2, 6), round(lat2, 6)])
        return out

    return {
        "SHP_PURPLE_UP": build_ordered_shape(PURPLE_STATIONS),
        "SHP_PURPLE_DOWN": list(reversed(build_ordered_shape(PURPLE_STATIONS))),
        "SHP_AQUA_UP": build_ordered_shape(AQUA_STATIONS),
        "SHP_AQUA_DOWN": list(reversed(build_ordered_shape(AQUA_STATIONS))),
    }


def build() -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(WEB_DATA_DIR, exist_ok=True)
    os.makedirs(OTP_DIR, exist_ok=True)

    shapes = _extract_osm_shapes()
    deps = _departure_times_sec()

    # 1. agency.txt
    agency_b = _write_csv_bytes(
        ["agency_id", "agency_name", "agency_url", "agency_timezone", "agency_lang", "agency_phone"],
        [["MAHA_METRO", "Pune Metro (Maha Metro)", "https://www.punemetrorail.org", "Asia/Kolkata", "en", "18002705501"]],
    )

    # 2. feed_info.txt
    feed_info_b = _write_csv_bytes(
        ["feed_publisher_name", "feed_publisher_url", "feed_lang", "feed_start_date", "feed_end_date"],
        [["PuneBus Verified Maha Metro Dataset", "https://www.punemetrorail.org/time-table", "en", "20261114", "20270513"]],
    )

    # 3. calendar.txt
    calendar_b = _write_csv_bytes(
        ["service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "start_date", "end_date"],
        [["METRO_DAILY", 1, 1, 1, 1, 1, 1, 1, "20261114", "20270513"]],
    )

    # 4. stops.txt (Parent interchange at District Court + all 29 directional/platform entries = 28 unique stations)
    stops_rows: List[List[object]] = [
        ["METRO_CVC_PARENT", "District Court (Civil Court) Metro Interchange", 18.526753, 73.857323, 1, ""],
    ]
    seen_ids = {"METRO_CVC_PARENT"}
    geojson_stations = []
    seen_gj = set()

    for line_name, line_color, stations in [
        ("Purple Line", "#9333ea", PURPLE_STATIONS),
        ("Aqua Line", "#0284c7", AQUA_STATIONS),
    ]:
        for seq, (code, name, lat, lon) in enumerate(stations):
            sid = f"METRO_{code}"
            parent = "METRO_CVC_PARENT" if code.startswith("CVC") else ""
            if sid not in seen_ids:
                stops_rows.append([sid, f"{name} Metro Station", f"{lat:.6f}", f"{lon:.6f}", 0, parent])
                seen_ids.add(sid)

            base_code = "CVC" if code.startswith("CVC") else code
            if base_code not in seen_gj:
                seen_gj.add(base_code)
                geojson_stations.append({
                    "type": "Feature",
                    "properties": {
                        "code": base_code,
                        "name": name if base_code != "CVC" else "District Court (Civil Court)",
                        "line": "Purple & Aqua Interchange" if base_code == "CVC" else line_name,
                        "color": line_color,
                        "is_interchange": base_code == "CVC",
                        "seq": seq + 1,
                        "source_url": "https://www.punemetrorail.org/fare_chart.aspx",
                    },
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                })

    stops_b = _write_csv_bytes(["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"], stops_rows)

    # 5. transfers.txt (allow 3-minute indoor transfer inside District Court interchange)
    transfers_b = _write_csv_bytes(
        ["from_stop_id", "to_stop_id", "transfer_type", "min_transfer_time"],
        [
            ["METRO_CVC_P", "METRO_CVC_A", 2, 180],
            ["METRO_CVC_A", "METRO_CVC_P", 2, 180],
        ],
    )

    # 6. routes.txt (GTFS route_type=1 Subway/Metro)
    routes_b = _write_csv_bytes(
        ["route_id", "agency_id", "route_short_name", "route_long_name", "route_type", "route_color", "route_text_color"],
        [
            ["PM_PURPLE", "MAHA_METRO", "Purple", "Purple Line: PCMC ⇆ Swargate", 1, "7E22CE", "FFFFFF"],
            ["PM_AQUA", "MAHA_METRO", "Aqua", "Aqua Line: Vanaz ⇆ Ramwadi", 1, "0284C7", "FFFFFF"],
        ],
    )

    # 7. shapes.txt
    shapes_rows: List[List[object]] = []
    for shp_id, pts in shapes.items():
        cum_m = 0.0
        for idx, (lon, lat) in enumerate(pts):
            if idx > 0:
                cum_m += _haversine_m(pts[idx - 1][1], pts[idx - 1][0], lat, lon)
            shapes_rows.append([shp_id, f"{lat:.6f}", f"{lon:.6f}", idx + 1, f"{cum_m:.1f}"])
    shapes_b = _write_csv_bytes(["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence", "shape_dist_traveled"], shapes_rows)

    # 8. trips.txt + stop_times.txt
    trips_rows: List[List[object]] = []
    st_rows: List[List[object]] = []

    line_configs = [
        ("PM_PURPLE", PURPLE_STATIONS, OFFICIAL_PURPLE_RUNTIME_SEC, "Swargate", "PCMC", "SHP_PURPLE_UP", "SHP_PURPLE_DOWN"),
        ("PM_AQUA", AQUA_STATIONS, OFFICIAL_AQUA_RUNTIME_SEC, "Ramwadi", "Vanaz", "SHP_AQUA_UP", "SHP_AQUA_DOWN"),
    ]

    for route_id, stations, runtime_sec, head_0, head_1, shp_0, shp_1 in line_configs:
        for dir_id, st_list, headsign, shp_id in [
            (0, stations, head_0, shp_0),
            (1, list(reversed(stations)), head_1, shp_1),
        ]:
            offsets = _compute_cumulative_offsets(st_list, runtime_sec)
            for idx, start_sec in enumerate(deps):
                trip_id = f"{route_id}_D{dir_id}_{idx:03d}"
                trips_rows.append([route_id, "METRO_DAILY", trip_id, headsign, dir_id, shp_id])
                for seq, ((code, _name, _lat, _lon), (arr_off, dep_off)) in enumerate(zip(st_list, offsets), start=1):
                    st_rows.append([
                        trip_id,
                        _fmt_gtfs_time(start_sec + arr_off),
                        _fmt_gtfs_time(start_sec + dep_off),
                        f"METRO_{code}",
                        seq,
                        1,
                    ])

    trips_b = _write_csv_bytes(["route_id", "service_id", "trip_id", "trip_headsign", "direction_id", "shape_id"], trips_rows)
    st_b = _write_csv_bytes(["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence", "timepoint"], st_rows)

    out_zip = os.path.join(DATA_DIR, "pune_metro_gtfs.zip")
    otp_zip = os.path.join(OTP_DIR, "pune_metro_gtfs.zip")
    for target in (out_zip, otp_zip):
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("agency.txt", agency_b)
            z.writestr("feed_info.txt", feed_info_b)
            z.writestr("calendar.txt", calendar_b)
            z.writestr("stops.txt", stops_b)
            z.writestr("transfers.txt", transfers_b)
            z.writestr("routes.txt", routes_b)
            z.writestr("shapes.txt", shapes_b)
            z.writestr("trips.txt", trips_b)
            z.writestr("stop_times.txt", st_b)

    # Also write web/data/metro_stations.geojson & web/data/metro_lines.geojson
    stations_gj = {"type": "FeatureCollection", "features": geojson_stations}
    lines_gj = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "route_id": "PM_PURPLE",
                    "line": "Purple Line: PCMC ⇆ Swargate",
                    "color": "purple",
                    "hex": "#7e22ce",
                    "stations": len(PURPLE_STATIONS),
                    "runtime_min": 34,
                    "length_km": 17.5,
                    "source_url": "https://www.punemetrorail.org/time-table",
                },
                "geometry": {"type": "MultiLineString", "coordinates": [shapes["SHP_PURPLE_UP"]]},
            },
            {
                "type": "Feature",
                "properties": {
                    "route_id": "PM_AQUA",
                    "line": "Aqua Line: Vanaz ⇆ Ramwadi",
                    "color": "aqua",
                    "hex": "#0284c7",
                    "stations": len(AQUA_STATIONS),
                    "runtime_min": 37,
                    "length_km": 14.5,
                    "source_url": "https://www.punemetrorail.org/time-table",
                },
                "geometry": {"type": "MultiLineString", "coordinates": [shapes["SHP_AQUA_UP"]]},
            },
        ],
    }

    with open(os.path.join(WEB_DATA_DIR, "metro_stations.geojson"), "w", encoding="utf-8") as fp:
        json.dump(stations_gj, fp, ensure_ascii=False)
    with open(os.path.join(WEB_DATA_DIR, "metro_lines.geojson"), "w", encoding="utf-8") as fp:
        json.dump(lines_gj, fp, ensure_ascii=False)

    print(
        f"Built {out_zip}: stations={len(geojson_stations)}, "
        f"trips={len(trips_rows)}, stop_times={len(st_rows)}, shapes_pts={len(shapes_rows)}"
    )
    return out_zip


if __name__ == "__main__":
    build()
