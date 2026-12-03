"""OpenTripPlanner 2.11 GraphQL + Valhalla Pedestrian Client for PuneBus.

Combines:
- OpenTripPlanner GTFS GraphQL v1 (`planConnection`) over Pune OSM PBF +
  `pmpml_gtfs_compat.zip` + `pune_metro_gtfs.zip`
- Valhalla (`/route` pedestrian costing) for genuine OSM street walking paths
- Official Maha Metro fare lookup (`pune_metro_fares`) & PMPML stage fares (`pune_fares`)
  with continuous Metro interchange consolidation at District Court (no free bus<->metro transfer).
"""

from __future__ import annotations

import datetime as dt
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx

import pune_fares
import pune_metro_fares

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OTP_URL = os.environ.get("PUNEBUS_OTP_URL", "http://127.0.0.1:18080/otp/gtfs/v1")
VALHALLA_URL = os.environ.get("PUNEBUS_VALHALLA_URL", "http://127.0.0.1:18002")
_VALHALLA_CLI: Optional[httpx.Client] = None
_OTP_DEAD_UNTIL: float = 0.0
_VALHALLA_DEAD_UNTIL: float = 0.0


def _get_valhalla_client(timeout: float = 1.5) -> httpx.Client:
    global _VALHALLA_CLI
    if _VALHALLA_CLI is None or _VALHALLA_CLI.is_closed:
        _VALHALLA_CLI = httpx.Client(timeout=timeout, limits=httpx.Limits(max_connections=16, max_keepalive_connections=8))
    return _VALHALLA_CLI

PLAN_CONNECTION_QUERY = """
query PlanJourney(
  $origin: PlanLabeledLocationInput!
  $destination: PlanLabeledLocationInput!
  $dateTime: PlanDateTimeInput!
  $modes: PlanModesInput
  $preferences: PlanPreferencesInput
  $first: Int
  $searchWindow: Duration
) {
  planConnection(
    origin: $origin
    destination: $destination
    dateTime: $dateTime
    modes: $modes
    preferences: $preferences
    first: $first
    searchWindow: $searchWindow
  ) {
    routingErrors {
      code
      description
      inputField
    }
    edges {
      node {
        start
        end
        duration
        walkDistance
        walkTime
        numberOfTransfers
        legs {
          mode
          transitLeg
          duration
          distance
          headsign
          interlineWithPreviousLeg
          start { scheduledTime }
          end { scheduledTime }
          from {
            name
            lat
            lon
            stop { gtfsId name code }
          }
          to {
            name
            lat
            lon
            stop { gtfsId name code }
          }
          route {
            gtfsId
            shortName
            longName
            mode
            color
            agency { gtfsId name }
          }
          intermediatePlaces {
            name
            lat
            lon
            stop { gtfsId name code }
          }
          legGeometry {
            points
            length
          }
          steps {
            distance
            relativeDirection
            absoluteDirection
            streetName
            lat
            lon
          }
        }
      }
    }
  }
}
"""


def decode_polyline(encoded: Optional[str], precision: int = 5) -> List[List[float]]:
    """Decode Google/OTP (precision=5) or Valhalla (precision=6) polyline to [[lon, lat], ...]."""
    if not encoded:
        return []
    pts: List[List[float]] = []
    idx = 0
    lat = 0
    lon = 0
    scale = float(10 ** precision)
    n = len(encoded)
    while idx < n:
        for axis in (0, 1):
            shift = 0
            result = 0
            while idx < n:
                b = ord(encoded[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            d = ~(result >> 1) if (result & 1) else (result >> 1)
            if axis == 0:
                lat += d
            else:
                lon += d
        pts.append([round(lon / scale, 6), round(lat / scale, 6)])
    return pts


def valhalla_walk(
    la1: float,
    lo1: float,
    la2: float,
    lo2: float,
    timeout: float = 1.5,
) -> Optional[Dict[str, Any]]:
    """Query local Valhalla container for genuine OSM pedestrian geometry, distance, and duration."""
    if os.environ.get("PUNEBUS_DISABLE_VALHALLA", "0") == "1":
        return None
    global _VALHALLA_DEAD_UNTIL
    is_local_val = VALHALLA_URL.startswith(("http://127.0.0.1:", "http://localhost:"))
    if is_local_val and time.time() < _VALHALLA_DEAD_UNTIL:
        return None
    try:
        payload = {
            "locations": [{"lat": la1, "lon": lo1}, {"lat": la2, "lon": lo2}],
            "costing": "pedestrian",
            "directions_options": {"units": "kilometers"},
        }
        req_timeout = httpx.Timeout(timeout, connect=0.25) if is_local_val else timeout
        cli = _get_valhalla_client(timeout=timeout)
        r = cli.post(f"{VALHALLA_URL.rstrip('/')}/route", json=payload, timeout=req_timeout)
        if r.status_code != 200:
            return None
        trip = (r.json() or {}).get("trip") or {}
        legs = trip.get("legs") or []
        if not legs:
            return None
        leg = legs[0]
        summary = leg.get("summary") or {}
        dist_m = int(round(float(summary.get("length", 0.0)) * 1000.0))
        dur_s = int(round(float(summary.get("time", 0.0))))
        coords = decode_polyline(leg.get("shape"), precision=6)
        steps = [
            {
                "streetName": m.get("instruction", ""),
                "distance": int(round(float(m.get("length", 0.0)) * 1000.0)),
                "duration_s": int(round(float(m.get("time", 0.0)))),
            }
            for m in (leg.get("maneuvers") or [])
        ]
        return {
            "distance_m": dist_m,
            "duration_s": max(1, dur_s),
            "walking_basis": "valhalla_osm_pedestrian",
            "coords": coords or [[round(lo1, 6), round(la1, 6)], [round(lo2, 6), round(la2, 6)]],
            "steps": steps,
        }
    except httpx.ConnectError:
        if is_local_val:
            _VALHALLA_DEAD_UNTIL = time.time() + 15.0
        return None
    except Exception:
        return None


def _iso_to_hhmm(iso_str: Optional[str]) -> str:
    if not iso_str:
        return ""
    m = re.search(r"T(\d{2}:\d{2})", iso_str)
    return m.group(1) if m else ""


def _iso_to_epoch(iso_str: Optional[str]) -> int:
    if not iso_str:
        return 0
    try:
        return int(dt.datetime.fromisoformat(iso_str).timestamp())
    except Exception:
        return 0


def _normalize_otp_mode(m: str) -> str:
    mu = (m or "WALK").upper()
    if mu in ("SUBWAY", "RAIL", "METRO", "TRAM", "MONORAIL"):
        return "METRO"
    if mu in ("BUS", "COACH"):
        return "BUS"
    return "WALK"


def _clean_gtfs_id(gtfs_id: Optional[str]) -> str:
    if not gtfs_id:
        return ""
    return gtfs_id.split(":", 1)[1] if ":" in gtfs_id else gtfs_id


def _is_district_court_station(name: Optional[str], stop_id: Optional[str]) -> bool:
    code = pune_metro_fares.resolve_metro_station_code(stop_id) or pune_metro_fares.resolve_metro_station_code(name)
    return code == "CVC"


def _metro_line_meta(route_gtfs_id: Optional[str], route_short: Optional[str]) -> Tuple[str, str]:
    txt = f"{route_gtfs_id or ''} {route_short or ''}".lower()
    if "aqua" in txt:
        return "Aqua Line", "#0284c7"
    return "Purple Line", "#7e22ce"


def _normalize_otp_node(
    node: Dict[str, Any],
    passenger_category: str = "adult",
    as_of_date: Optional[str] = None,
) -> Dict[str, Any]:
    raw_legs = node.get("legs") or []
    legs: List[Dict[str, Any]] = []
    bus_fare_total = 0
    bus_fares_verified = True
    has_bus = False
    has_metro = False

    # Identify continuous Metro groups (e.g. Purple -> walk indoor CVC -> Aqua = 1 ticket in Maha Metro)
    metro_segments_indices: List[List[int]] = []
    current_group: List[int] = []
    for idx, rl in enumerate(raw_legs):
        norm_m = _normalize_otp_mode(rl.get("mode", ""))
        if norm_m == "METRO":
            current_group.append(idx)
        elif norm_m == "WALK" and current_group:
            # Check if this walk is an indoor / station interchange walk inside District Court or tiny transfer < 250m
            next_is_metro = idx + 1 < len(raw_legs) and _normalize_otp_mode(raw_legs[idx + 1].get("mode", "")) == "METRO"
            f_stop = (rl.get("from") or {}).get("stop") or {}
            t_stop = (rl.get("to") or {}).get("stop") or {}
            is_cvc_xfer = _is_district_court_station((rl.get("from") or {}).get("name"), f_stop.get("gtfsId")) and _is_district_court_station((rl.get("to") or {}).get("name"), t_stop.get("gtfsId"))
            if next_is_metro and (is_cvc_xfer or float(rl.get("distance") or 0) <= 220):
                continue
            metro_segments_indices.append(current_group)
            current_group = []
        else:
            if current_group:
                metro_segments_indices.append(current_group)
                current_group = []
    if current_group:
        metro_segments_indices.append(current_group)

    metro_group_fares: Dict[int, Dict[str, Any]] = {}
    for grp in metro_segments_indices:
        first_rl = raw_legs[grp[0]]
        last_rl = raw_legs[grp[-1]]
        f_sid = _clean_gtfs_id(((first_rl.get("from") or {}).get("stop") or {}).get("gtfsId")) or (first_rl.get("from") or {}).get("name")
        t_sid = _clean_gtfs_id(((last_rl.get("to") or {}).get("stop") or {}).get("gtfsId")) or (last_rl.get("to") or {}).get("name")
        mf = pune_metro_fares.calculate_metro_fare(f_sid, t_sid, ticket_type="token")
        metro_group_fares[grp[0]] = mf
        for k in grp[1:]:
            metro_group_fares[k] = {
                **mf,
                "fare_inr": 0,
                "included_in_interchange_ticket": True,
                "note": f"Covered by continuous Metro ticket {mf.get('from_name', '')} -> {mf.get('to_name', '')}",
            }

    metro_fare_total = 0
    metro_fares_verified = True

    for idx, rl in enumerate(raw_legs):
        mode = _normalize_otp_mode(rl.get("mode", ""))
        fr = rl.get("from") or {}
        to = rl.get("to") or {}
        f_stop = fr.get("stop") or {}
        t_stop = to.get("stop") or {}
        f_sid = _clean_gtfs_id(f_stop.get("gtfsId"))
        t_sid = _clean_gtfs_id(t_stop.get("gtfsId"))
        rt = rl.get("route") or {}
        dist_m = int(round(float(rl.get("distance") or 0.0)))
        dur_s = int(round(float(rl.get("duration") or 0.0)))
        dur_min = max(1, round(dur_s / 60.0))
        dep_iso = (rl.get("start") or {}).get("scheduledTime")
        arr_iso = (rl.get("end") or {}).get("scheduledTime")
        coords = decode_polyline((rl.get("legGeometry") or {}).get("points"), precision=5)
        if not coords and fr.get("lat") and to.get("lat"):
            coords = [[round(float(fr["lon"]), 6), round(float(fr["lat"]), 6)], [round(float(to["lon"]), 6), round(float(to["lat"]), 6)]]

        if mode == "WALK":
            steps = [
                {
                    "streetName": st.get("streetName") or "Footpath / Street",
                    "distance_m": int(round(float(st.get("distance") or 0))),
                    "relativeDirection": st.get("relativeDirection"),
                    "absoluteDirection": st.get("absoluteDirection"),
                }
                for st in (rl.get("steps") or [])
            ]
            # Label transfer walk cleanly
            is_transfer_walk = 0 < idx < len(raw_legs) - 1
            legs.append({
                "mode": "WALK",
                "is_transfer_walk": is_transfer_walk,
                "from_name": fr.get("name") or "Origin",
                "to_name": to.get("name") or "Destination",
                "from_lat": fr.get("lat"),
                "from_lon": fr.get("lon"),
                "to_lat": to.get("lat"),
                "to_lon": to.get("lon"),
                "distance_m": dist_m,
                "duration_min": dur_min,
                "duration_s": dur_s,
                "dep_hhmm": _iso_to_hhmm(dep_iso),
                "arr_hhmm": _iso_to_hhmm(arr_iso),
                "walking_basis": "otp_osm_street",
                "coords": coords,
                "steps": steps,
            })
        elif mode == "BUS":
            has_bus = True
            sn = rt.get("shortName") or _clean_gtfs_id(rt.get("gtfsId")) or "PMPML"
            long_name = rt.get("longName") or ""
            svc = pune_fares.service_type_for_route(sn, long_name)
            seg_km = max(0.2, dist_m / 1000.0)
            fare_info = pune_fares.calculate_segment_fare(
                seg_km,
                service_type=svc,
                passenger_category=passenger_category,
                as_of_date=as_of_date,
                distance_basis="otp_gtfs_transit_segment",
            )
            if fare_info.get("status") == "VERIFIED" and fare_info.get("fare") is not None:
                bus_fare_total += int(fare_info["fare"])
            else:
                bus_fares_verified = False

            inter = [
                {
                    "stop_id": _clean_gtfs_id((p.get("stop") or {}).get("gtfsId")),
                    "name": p.get("name"),
                    "lat": p.get("lat"),
                    "lon": p.get("lon"),
                }
                for p in (rl.get("intermediatePlaces") or [])
            ]
            legs.append({
                "mode": "BUS",
                "operator": "PMPML",
                "route_id": _clean_gtfs_id(rt.get("gtfsId")),
                "short_name": sn,
                "long_name": long_name,
                "headsign": rl.get("headsign") or long_name,
                "route_color": "#2563eb",
                "from_stop_id": f_sid,
                "from_name": fr.get("name"),
                "from_lat": fr.get("lat"),
                "from_lon": fr.get("lon"),
                "to_stop_id": t_sid,
                "to_name": to.get("name"),
                "to_lat": to.get("lat"),
                "to_lon": to.get("lon"),
                "dep_hhmm": _iso_to_hhmm(dep_iso),
                "arr_hhmm": _iso_to_hhmm(arr_iso),
                "duration_min": dur_min,
                "duration_s": dur_s,
                "stops_count": len(inter) + 1,
                "intermediate_stops": inter,
                "distance_km": round(seg_km, 2),
                "coords": coords,
                "fare": fare_info,
                "schedule_basis": "SCHEDULED_GTFS",
            })
        elif mode == "METRO":
            has_metro = True
            line_label, hex_col = _metro_line_meta(rt.get("gtfsId"), rt.get("shortName"))
            mf = metro_group_fares.get(idx) or pune_metro_fares.calculate_metro_fare(f_sid or fr.get("name"), t_sid or to.get("name"))
            if not mf.get("verified") or mf.get("fare_inr") is None:
                metro_fares_verified = False
            else:
                metro_fare_total += int(mf["fare_inr"])
            inter = [
                {
                    "stop_id": _clean_gtfs_id((p.get("stop") or {}).get("gtfsId")),
                    "name": p.get("name"),
                    "lat": p.get("lat"),
                    "lon": p.get("lon"),
                }
                for p in (rl.get("intermediatePlaces") or [])
            ]
            legs.append({
                "mode": "METRO",
                "operator": "Pune Metro (Maha Metro)",
                "route_id": _clean_gtfs_id(rt.get("gtfsId")),
                "short_name": line_label,
                "line_name": line_label,
                "route_color": hex_col,
                "headsign": rl.get("headsign") or line_label,
                "from_stop_id": f_sid,
                "from_code": pune_metro_fares.resolve_metro_station_code(f_sid or fr.get("name")),
                "from_name": (fr.get("name") or "").replace(" Metro Station", ""),
                "from_lat": fr.get("lat"),
                "from_lon": fr.get("lon"),
                "to_stop_id": t_sid,
                "to_code": pune_metro_fares.resolve_metro_station_code(t_sid or to.get("name")),
                "to_name": (to.get("name") or "").replace(" Metro Station", ""),
                "to_lat": to.get("lat"),
                "to_lon": to.get("lon"),
                "dep_hhmm": _iso_to_hhmm(dep_iso),
                "arr_hhmm": _iso_to_hhmm(arr_iso),
                "duration_min": dur_min,
                "duration_s": dur_s,
                "stops_count": len(inter) + 1,
                "intermediate_stops": inter,
                "distance_km": round(dist_m / 1000.0, 2),
                "coords": coords,
                "fare": {
                    "fare": mf.get("fare_inr"),
                    "status": mf.get("status"),
                    "service": "Pune Metro",
                    "ticket_type": mf.get("ticket_type"),
                    "source": mf.get("source_url"),
                    "included_in_interchange_ticket": mf.get("included_in_interchange_ticket", False),
                },
                "schedule_basis": "MAHA_METRO_OFFICIAL_TIMETABLE",
            })

    transit_legs = [l for l in legs if l["mode"] in ("BUS", "METRO")]
    transfers = max(0, len(transit_legs) - 1)
    walk_meters = sum(l.get("distance_m", 0) for l in legs if l["mode"] == "WALK")
    total_sec = int(round(float(node.get("duration") or 0)))
    total_min = max(1, round(total_sec / 60.0))

    if not transit_legs:
        jtype = "WALK_ONLY"
    elif has_bus and has_metro:
        jtype = "MULTIMODAL_BUS_METRO"
    elif has_metro:
        jtype = "METRO_TRANSIT"
    else:
        jtype = "BUS_DIRECT" if transfers == 0 else "BUS_TRANSFER"

    modes_used = []
    if any(l["mode"] == "WALK" and l["distance_m"] > 0 for l in legs):
        modes_used.append("WALK")
    if has_bus:
        modes_used.append("BUS")
    if has_metro:
        modes_used.append("METRO")

    all_verified = ((not has_bus) or bus_fares_verified) and ((not has_metro) or metro_fares_verified)
    total_fare = (bus_fare_total + metro_fare_total) if all_verified else None

    fare_breakdown = []
    if has_bus:
        fare_breakdown.append({"mode": "PMPML Bus", "fare_inr": bus_fare_total if bus_fares_verified else None, "verified": bus_fares_verified})
    if has_metro:
        fare_breakdown.append({"mode": "Pune Metro", "fare_inr": metro_fare_total if metro_fares_verified else None, "verified": metro_fares_verified})

    pass_hint = None
    if has_bus and bus_fares_verified and bus_fare_total >= 70:
        pass_hint = "PMPML City Daily Pass (Rs 70) may save money for multiple bus rides today (does not cover Pune Metro)."

    transfer_points: List[Dict[str, Any]] = []
    for i in range(len(legs) - 1):
        cur_l, nxt_l = legs[i], legs[i + 1]
        if cur_l["mode"] in ("BUS", "METRO") and nxt_l["mode"] in ("BUS", "METRO"):
            transfer_points.append({
                "name": cur_l.get("to_name") or nxt_l.get("from_name"),
                "lat": cur_l.get("to_lat") or nxt_l.get("from_lat"),
                "lon": cur_l.get("to_lon") or nxt_l.get("from_lon"),
                "from_mode": cur_l["mode"],
                "to_mode": nxt_l["mode"],
                "from_route": cur_l.get("short_name"),
                "to_route": nxt_l.get("short_name"),
                "walk_m": 0,
            })
        elif cur_l["mode"] in ("BUS", "METRO") and nxt_l["mode"] == "WALK" and i + 2 < len(legs) and legs[i + 2]["mode"] in ("BUS", "METRO"):
            aft_l = legs[i + 2]
            transfer_points.append({
                "name": f"{cur_l.get('to_name')} -> {aft_l.get('from_name')}" if cur_l.get("to_name") != aft_l.get("from_name") else cur_l.get("to_name"),
                "lat": aft_l.get("from_lat") or cur_l.get("to_lat"),
                "lon": aft_l.get("from_lon") or cur_l.get("to_lon"),
                "from_mode": cur_l["mode"],
                "to_mode": aft_l["mode"],
                "from_route": cur_l.get("short_name"),
                "to_route": aft_l.get("short_name"),
                "walk_m": nxt_l.get("distance_m", 0),
            })

    return {
        "type": jtype,
        "modes_used": modes_used,
        "transfers": transfers,
        "transfer_points": transfer_points,
        "total_minutes": total_min,
        "total_seconds": total_sec,
        "walk_meters": walk_meters,
        "start_iso": node.get("start"),
        "end_iso": node.get("end"),
        "start_hhmm": _iso_to_hhmm(node.get("start")),
        "end_hhmm": _iso_to_hhmm(node.get("end")),
        "start_epoch": _iso_to_epoch(node.get("start")),
        "fare_status": "VERIFIED" if all_verified else "UNVERIFIED",
        "total_fare_inr": total_fare,
        "total_bus_fare_inr": bus_fare_total if has_bus and bus_fares_verified else (0 if not has_bus else None),
        "total_metro_fare_inr": metro_fare_total if has_metro and metro_fares_verified else (0 if not has_metro else None),
        "fare_breakdown": fare_breakdown,
        "transfer_fare_policy": "Separate PMPML and Pune Metro tickets required (no free bus-metro transfer)." if (has_bus and has_metro) else None,
        "pass_recommendation": pass_hint,
        "engine": "opentripplanner_2.11",
        "walk_engine": "otp_osm_street",
        "legs": legs,
    }


def _query_otp(
    cli: httpx.Client,
    orig_lat: float,
    orig_lon: float,
    dest_lat: float,
    dest_lon: float,
    iso_dt: str,
    arrive_by: bool,
    transit_modes: Sequence[str],
    max_transfers: int,
    direct_only: bool = False,
    first: int = 8,
    search_window: str = "PT2H",
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    dt_input = {"latestArrival": iso_dt} if arrive_by else {"earliestDeparture": iso_dt}
    if direct_only:
        modes_input: Dict[str, Any] = {"directOnly": True, "direct": ["WALK"]}
    else:
        tm_list = [{"mode": "SUBWAY" if m.upper() in ("METRO", "SUBWAY") else m.upper()} for m in transit_modes]
        modes_input = {
            "transitOnly": False,
            "direct": ["WALK"],
            "transit": {
                "access": ["WALK"],
                "egress": ["WALK"],
                "transfer": ["WALK"],
                "transit": tm_list,
            },
        }
    variables = {
        "origin": {"location": {"coordinate": {"latitude": orig_lat, "longitude": orig_lon}}},
        "destination": {"location": {"coordinate": {"latitude": dest_lat, "longitude": dest_lon}}},
        "dateTime": dt_input,
        "modes": modes_input,
        "preferences": {
            "transit": {
                "transfer": {"maximumTransfers": max(0, min(4, int(max_transfers)))}
            }
        },
        "first": first,
        "searchWindow": search_window,
    }
    r = cli.post(OTP_URL, json={"query": PLAN_CONNECTION_QUERY, "variables": variables})
    r.raise_for_status()
    data = r.json()
    if data.get("errors"):
        return [], data["errors"]
    pc = ((data.get("data") or {}).get("planConnection") or {})
    edges = pc.get("edges") or []
    return [e["node"] for e in edges if e and e.get("node")], pc.get("routingErrors") or []


def _itinerary_sig(j: Dict[str, Any]) -> Tuple[Any, ...]:
    transit_sig = tuple(
        (l["mode"], l.get("short_name"), l.get("from_stop_id") or l.get("from_name"), l.get("to_stop_id") or l.get("to_name"))
        for l in j["legs"]
        if l["mode"] != "WALK"
    )
    if not transit_sig:
        return ("WALK_ONLY", j["walk_meters"])
    return transit_sig


def plan_with_otp(
    orig_lat: float,
    orig_lon: float,
    dest_lat: float,
    dest_lon: float,
    departure_time: Optional[str] = None,
    arrive_by: bool = False,
    max_walk_distance: int = 1200,
    max_transfers: int = 2,
    sort_by: str = "fastest",
    modes: Optional[Sequence[str]] = None,
    passenger_category: str = "adult",
    as_of_date: Optional[str] = None,
    timeout: float = 10.0,
) -> Optional[Dict[str, Any]]:
    """Plan multimodal Pune journeys via OpenTripPlanner 2.11. Returns None if OTP is unreachable."""
    if os.environ.get("PUNEBUS_DISABLE_OTP", "0") == "1":
        return None
    global _OTP_DEAD_UNTIL
    is_local_default = OTP_URL.startswith(("http://127.0.0.1:", "http://localhost:"))
    if is_local_default and time.time() < _OTP_DEAD_UNTIL:
        return None

    date_str = as_of_date or dt.datetime.now(IST).strftime("%Y-%m-%d")
    if departure_time and re.match(r"^\d{1,2}:\d{2}$", departure_time.strip()):
        hh, mm = departure_time.strip().split(":")
        time_str = f"{int(hh):02d}:{int(mm):02d}:00"
    elif departure_time and "T" in departure_time:
        # Handle ISO input cleanly
        iso_dt = departure_time
    else:
        now_ist = dt.datetime.now(IST)
        time_str = now_ist.strftime("%H:%M:%S")
    if not (departure_time and "T" in departure_time):
        iso_dt = f"{date_str}T{time_str}+05:30"

    req_modes = [m.upper() for m in (modes or ["WALK", "BUS", "METRO"])]
    transit_modes: List[str] = []
    if "BUS" in req_modes:
        transit_modes.append("BUS")
    if "METRO" in req_modes or "SUBWAY" in req_modes:
        transit_modes.append("SUBWAY")
    want_walk_only = req_modes == ["WALK"] or (orig_lat == dest_lat and orig_lon == dest_lon)

    try:
        cli_timeout = httpx.Timeout(timeout, connect=0.35) if is_local_default else timeout
        with httpx.Client(timeout=cli_timeout) as cli:
            raw_nodes: List[Dict[str, Any]] = []
            if want_walk_only:
                nodes, _ = _query_otp(cli, orig_lat, orig_lon, dest_lat, dest_lon, iso_dt, arrive_by, [], 0, direct_only=True, first=2)
                raw_nodes.extend(nodes)
            else:
                nodes, _ = _query_otp(cli, orig_lat, orig_lon, dest_lat, dest_lon, iso_dt, arrive_by, transit_modes, max_transfers, first=8, search_window="PT2H")
                raw_nodes.extend(nodes)
                # Ensure multimodal mode diversity across BUS, SUBWAY, and BUS+SUBWAY when both are enabled
                has_subway = any(any(l.get("mode") == "SUBWAY" for l in n.get("legs") or []) for n in raw_nodes)
                has_bus = any(any(l.get("mode") == "BUS" for l in n.get("legs") or []) for n in raw_nodes)
                has_mixed = any(
                    any(l.get("mode") == "BUS" for l in n.get("legs") or [])
                    and any(l.get("mode") == "SUBWAY" for l in n.get("legs") or [])
                    for n in raw_nodes
                )
                if "BUS" in transit_modes and not has_bus:
                    bus_nodes, _ = _query_otp(cli, orig_lat, orig_lon, dest_lat, dest_lon, iso_dt, arrive_by, ["BUS"], max_transfers, first=4, search_window="PT2H")
                    raw_nodes.extend(bus_nodes)
                if "SUBWAY" in transit_modes and not has_subway:
                    metro_nodes, _ = _query_otp(cli, orig_lat, orig_lon, dest_lat, dest_lon, iso_dt, arrive_by, ["SUBWAY"], max_transfers, first=3, search_window="PT2H")
                    raw_nodes.extend(metro_nodes)
                if "BUS" in transit_modes and "SUBWAY" in transit_modes and max_transfers >= 1 and not has_mixed:
                    orig_hubs, dest_hubs = _nearest_metro_probes(orig_lat, orig_lon, dest_lat, dest_lon)
                    for p_lat, p_lon in (orig_hubs[:1] + dest_hubs[:1]):
                        leg_a, _ = _query_otp(cli, orig_lat, orig_lon, p_lat, p_lon, iso_dt, arrive_by, ["BUS"], max(0, max_transfers - 1), first=2, search_window="PT1H")
                        if leg_a:
                            base_iso = (leg_a[0].get("end") or iso_dt) if not arrive_by else iso_dt
                            leg_b, _ = _query_otp(cli, p_lat, p_lon, dest_lat, dest_lon, base_iso, arrive_by, ["SUBWAY", "BUS"] if max_transfers >= 2 else ["SUBWAY"], max(0, max_transfers - 1), first=2, search_window="PT1H")
                            if leg_b and any(l.get("mode") == "SUBWAY" for l in leg_b[0].get("legs") or []):
                                stitched = _stitch_nodes(leg_a[0], leg_b[0])
                                if stitched:
                                    raw_nodes.append(stitched)
                    if not arrive_by:
                        for p_lat, p_lon in dest_hubs[:2]:
                            leg_a, _ = _query_otp(cli, orig_lat, orig_lon, p_lat, p_lon, iso_dt, False, ["SUBWAY"], max(0, max_transfers - 1), first=2, search_window="PT1H")
                            if leg_a and any(l.get("mode") == "SUBWAY" for l in leg_a[0].get("legs") or []):
                                base_iso = leg_a[0].get("end") or iso_dt
                                leg_b, _ = _query_otp(cli, p_lat, p_lon, dest_lat, dest_lon, base_iso, False, ["BUS"], max(0, max_transfers - 1), first=2, search_window="PT1H")
                                if leg_b and any(l.get("mode") == "BUS" for l in leg_b[0].get("legs") or []):
                                    stitched = _stitch_nodes(leg_a[0], leg_b[0])
                                    if stitched:
                                        raw_nodes.append(stitched)
    except httpx.ConnectError:
        if is_local_default:
            _OTP_DEAD_UNTIL = time.time() + 15.0
        return None
    except Exception:
        return None

    dedup: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    for nd in raw_nodes:
        j = _normalize_otp_node(nd, passenger_category=passenger_category, as_of_date=as_of_date)
        if j["transfers"] > max_transfers and j["type"] != "WALK_ONLY":
            continue
        sig = _itinerary_sig(j)
        prev = dedup.get(sig)
        if prev is None or (j["total_minutes"], j["start_epoch"]) < (prev["total_minutes"], prev["start_epoch"]):
            dedup[sig] = j

    itins = list(dedup.values())
    # Filter walk distance when strictly feasible; cap transit fallback walk so multi-km walks aren't suggested
    within_walk = [j for j in itins if j["walk_meters"] <= max_walk_distance]
    if within_walk:
        itins = within_walk
    elif not want_walk_only:
        max_fallback_walk = max(int(max_walk_distance * 1.6), 2200)
        sane_walk = [j for j in itins if j["walk_meters"] <= max_fallback_walk]
        itins = sane_walk
        for j in itins:
            j["exceeds_max_walk"] = True
            j["walk_note"] = f"Total walk ({j['walk_meters']} m) exceeds {max_walk_distance} m limit — no shorter walk connection found."

    try:
        dep_hour = int(_iso_to_hhmm(iso_dt).split(":", 1)[0])
        outside_metro_hours = dep_hour < 6 or dep_hour >= 23
    except Exception:
        outside_metro_hours = False

    key_fns = {
        "fastest": lambda j: (j["total_minutes"], j["transfers"], j["walk_meters"]),
        "cheapest": lambda j: (j["total_fare_inr"] if j["total_fare_inr"] is not None else 999999, j["total_minutes"], j["transfers"]),
        "least_walking": lambda j: (j["walk_meters"], j["total_minutes"], j["transfers"]),
        "fewest_transfers": lambda j: (j["transfers"], j["total_minutes"], j["walk_meters"]),
        "earliest_departure": lambda j: (j["start_epoch"], j["total_minutes"], j["transfers"]),
    }
    itins.sort(key=key_fns.get(sort_by, key_fns["fastest"]))
    return {
        "journeys": itins[:8],
        "departure_time": _iso_to_hhmm(iso_dt),
        "arrive_by": arrive_by,
        "modes": req_modes,
        "outside_metro_hours": outside_metro_hours,
        "routing_engine": "opentripplanner_2.11",
        "walk_engine": "otp_osm_street",
    }


def _nearest_metro_probes(la1: float, lo1: float, la2: float, lo2: float) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """Return high-value Pune Metro interchange hubs closest to origin and destination."""
    hubs = [
        (18.526753, 73.857323),  # District Court interchange
        (18.532172, 73.849660),  # Shivaji Nagar Metro
        (18.499745, 73.857460),  # Swargate Metro
        (18.529751, 73.872597),  # Pune Railway Station Metro
        (18.507185, 73.805195),  # Vanaz Metro
        (18.557028, 73.908563),  # Ramwadi Metro
        (18.516448, 73.844446),  # Deccan Gymkhana Metro
        (18.629319, 73.803286),  # PCMC Metro
        (18.609303, 73.820097),  # Nashik Phata Metro
        (18.544481, 73.905698),  # Kalyani Nagar Metro
    ]
    def _d2(a: Tuple[float, float], lat: float, lon: float) -> float:
        return (a[0] - lat) ** 2 + (a[1] - lon) ** 2
    return sorted(hubs, key=lambda h: _d2(h, la1, lo1)), sorted(hubs, key=lambda h: _d2(h, la2, lo2))


def _stitch_nodes(n1: Dict[str, Any], n2: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Combine a verified feeder leg node + metro trunk leg node when wait time is realistic (<= 30 min)."""
    legs1 = [dict(l) for l in (n1.get("legs") or [])]
    legs2 = [dict(l) for l in (n2.get("legs") or [])]
    if not legs1 or not legs2:
        return None
    # Adjust n2 departure offset against feeder arrival without dropping transfer walk geometry
    e1 = _iso_to_epoch(n1.get("end"))
    s2 = _iso_to_epoch(n2.get("start"))
    if s2 < e1 or (s2 - e1) > 1800:
        return None
    if legs1[-1].get("mode") == "WALK" and legs2[0].get("mode") == "WALK":
        # Merge feeder egress walk + trunk access walk into one continuous transfer walk
        w1, w2 = legs1[-1], legs2[0]
        c1 = list(((w1.get("legGeometry") or {}).get("points") or ""))
        merged_walk = {
            **w1,
            "to": w2.get("to") or w1.get("to"),
            "end": w2.get("end") or w1.get("end"),
            "duration": float(w1.get("duration") or 0) + float(w2.get("duration") or 0),
            "distance": float(w1.get("distance") or 0) + float(w2.get("distance") or 0),
            "steps": list(w1.get("steps") or []) + list(w2.get("steps") or []),
            "legGeometry": w1.get("legGeometry") if c1 else w2.get("legGeometry"),
        }
        legs1 = legs1[:-1] + [merged_walk]
        legs2 = legs2[1:]
    combined = legs1 + legs2
    tot_dur = max(60, _iso_to_epoch(n2.get("end")) - _iso_to_epoch(n1.get("start")))
    walk_d = sum(float(l.get("distance") or 0) for l in combined if l.get("mode") == "WALK")
    return {
        "start": n1.get("start"),
        "end": n2.get("end"),
        "duration": tot_dur,
        "walkDistance": walk_d,
        "legs": combined,
    }
