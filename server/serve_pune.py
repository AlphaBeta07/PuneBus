#!/usr/bin/env python3
"""Unified local PuneBus server preserving mtc-bus-map static/API contracts.

Mounts:
- `/` and `/web/` -> `pune-adaptation/web/` (including `data/`, `live/`, `pwa/`)
- `/assets/` -> `pune-adaptation/assets/`
- `/health`, `/ping`, `/api/health`
- `/api/watch`, `/api/report`, `/api/recent` (matching mtc-bus-map/server/report_api.py)
- `/api/live/status`, `/api/live/refresh`
- `/api/fares`, `/api/fares/stages`, `/api/fares/route/{route_id}`, `/api/fares/calculate`
- `/api/geocoding/search`, `/api/places/resolve`, `/api/places/nearby-stops`, `/api/journey/plan`
- `/r/{sn}`, `/s/{coord}`, `/b/{reg}`, `/pune-bus/{reg}` deep-link redirects
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import datetime as dt
import hashlib
import json
import logging
import math
import os
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, 'web')
ASSETS_DIR = os.path.join(ROOT, 'assets')
DATA_DIR = os.path.join(WEB_DIR, 'data')
LIVE_DIR = os.path.join(WEB_DIR, 'live')
ARCHIVE_DIR = os.path.join(ROOT, 'data', 'archive')
REPORTS_DIR = os.path.join(ROOT, 'data', 'reports')
DB_PATH = os.path.join(ROOT, 'data', 'pune_transit.db')

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'server'))
import pune_fares  # noqa: E402
import pune_metro_fares  # noqa: E402
import pune_live_collector  # noqa: E402
import pune_live_speeds  # noqa: E402
import pune_places_router  # noqa: E402
from backend.app.ai.gemini_client import GeminiClient  # noqa: E402
from backend.app.ai.journey_assistant import PuneJourneyAssistant  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LOGGER = logging.getLogger('punebus.server')
REPORT_KINDS = {
    'seats': {'free': ['many', 'some', 'few'], 'standing': ['some', 'crowded', 'packed'], 'full': ['boarded', 'squeezed', 'left_behind']},
    'timing': {'on_time': [''], 'late': ['lt5', '5_15', '15_30', 'gt30'], 'early': ['lt5', '5_15', 'gt15'], 'no_show': ['15', '30', '60'], 'skipped': ['did_not_stop', 'full']},
    'access': {'ramp_ok': [''], 'ramp_broken': [''], 'not_low_floor': ['']},
}

os.makedirs(REPORTS_DIR, exist_ok=True)
os.makedirs(LIVE_DIR, exist_ok=True)
os.makedirs(ARCHIVE_DIR, exist_ok=True)


class FareCalcReq(BaseModel):
    route_id: str
    boarding_stop_id: str
    alighting_stop_id: str
    passenger_category: str = 'adult'
    as_of_date: Optional[str] = None


class CoordPt(BaseModel):
    lat: float
    lon: float
    name: Optional[str] = None


class JourneyPlanReq(BaseModel):
    origin: CoordPt
    destination: CoordPt
    departure_time: Optional[str] = None
    arrive_by: bool = False
    max_walk_distance: int = 1500
    max_transfers: int = 2
    modes: Optional[List[str]] = None
    sort_by: str = 'fastest'
    passenger_category: str = 'adult'
    as_of_date: Optional[str] = None


class AiChatReq(BaseModel):
    query: str
    conversation_id: Optional[str] = None
    user_location: Optional[CoordPt] = None


def _validate_coord(lat: float, lon: float, label: str = 'coordinates') -> None:
    if not (math.isfinite(lat) and math.isfinite(lon)):
        raise HTTPException(status_code=400, detail=f'Invalid non-finite {label}')
    if lat < -90.0 or lat > 90.0 or lon < -180.0 or lon > 180.0:
        raise HTTPException(status_code=400, detail=f'Out-of-range {label}')


class _HealthAccessLogFilter(logging.Filter):
    """Suppress repetitive 2xx/3xx access log noise for lightweight /health probes."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = getattr(record, 'args', None)
        if isinstance(args, tuple) and len(args) >= 5:
            method = str(args[1]).upper()
            raw_path = str(args[2]).split('?', 1)[0]
            try:
                status_code = int(args[4])
            except (TypeError, ValueError):
                status_code = 200
            if method in ('GET', 'HEAD') and raw_path == '/health' and status_code < 400:
                return False
        return True


def _install_health_log_filter() -> None:
    access_logger = logging.getLogger('uvicorn.access')
    if not any(isinstance(flt, _HealthAccessLogFilter) for flt in access_logger.filters):
        access_logger.addFilter(_HealthAccessLogFilter())


def create_app(offline_mode: Optional[bool] = None, enable_bg_poll: bool = True) -> FastAPI:
    collector = pune_live_collector.PuneLiveCollector(
        data_dir=DATA_DIR,
        live_dir=LIVE_DIR,
        archive_dir=ARCHIVE_DIR,
        offline_mode=offline_mode,
    )
    places = pune_places_router.PunePlacesRouter(
        db_path=DB_PATH,
        offline_external=offline_mode,
    )
    ai_assistant = PuneJourneyAssistant(
        places_router=places,
        collector=collector,
        live_dir=LIVE_DIR,
        gemini_client=GeminiClient(reports_dir=REPORTS_DIR),
    )
    watching: Dict[str, float] = {}
    salt_state = {'day': None, 'v': ''}
    rate_hits: Dict[str, collections.deque] = collections.defaultdict(collections.deque)
    lock = threading.Lock()
    stop_event = threading.Event()
    wake_event = threading.Event()
    activity_state = {'last_live': time.time()}

    def mark_live_client() -> None:
        now_t = time.time()
        was_idle = (now_t - activity_state['last_live']) > 180.0
        activity_state['last_live'] = now_t
        if was_idle:
            wake_event.set()

    def day_salt() -> str:
        d = dt.datetime.now(IST).date().isoformat()
        if salt_state['day'] != d:
            salt_state['day'], salt_state['v'] = d, secrets.token_hex(16)
        return str(salt_state['v'])

    def bg_loop() -> None:
        speed_tick = 0
        # Populate initial live feed asynchronously so container health checks never block on cold start
        try:
            collector.poll_once(force=True)
        except Exception as exc:
            LOGGER.warning('Initial live poll failed: %s', exc)
        while not stop_event.is_set():
            idle_s = time.time() - activity_state['last_live']
            interval = 150.0 if idle_s > 180.0 else 25.0
            wake_event.wait(interval)
            wake_event.clear()
            if stop_event.is_set():
                break
            try:
                collector.poll_once(force=False)
            except Exception as exc:
                LOGGER.warning('Background live poll failed: %s', exc)
            speed_tick += 1
            if speed_tick % 10 == 0:
                try:
                    pune_live_speeds.rebuild_speeds(
                        ARCHIVE_DIR,
                        os.path.join(DATA_DIR, 'route_stops.json'),
                        os.path.join(LIVE_DIR, 'speeds.json'),
                    )
                except Exception as exc:
                    LOGGER.warning('Live speed rebuild failed: %s', exc)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        _install_health_log_filter()
        if collector.offline_mode or not enable_bg_poll:
            vp = os.path.join(LIVE_DIR, 'vehicles.json')
            if not os.path.exists(vp) or collector.offline_mode:
                collector.poll_once(force=True)
        th = None
        if enable_bg_poll and not collector.offline_mode:
            th = threading.Thread(target=bg_loop, daemon=True)
            th.start()
        yield
        stop_event.set()
        wake_event.set()
        if th is not None:
            th.join(timeout=2.0)

    raw_origins = (os.getenv('PUNEBUS_ALLOWED_ORIGINS') or '*').strip()
    allowed_origins = [o.strip() for o in raw_origins.split(',') if o.strip()] or ['*']
    app = FastAPI(title='PuneBus Adapted API', version='1.0.0', lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_methods=['GET', 'POST', 'HEAD', 'OPTIONS'],
        allow_headers=['*'],
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)

    @app.middleware('http')
    async def security_headers_middleware(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        if request.url.path.startswith(('/data/', '/web/data/', '/assets/')):
            resp.headers.setdefault('Cache-Control', 'public, max-age=3600')
        return resp

    @app.api_route('/health', methods=['GET', 'HEAD'])
    async def health_root(request: Request):
        """Lightweight operational health check for Render & external uptime monitors."""
        headers = {'cache-control': 'no-store'}
        if request.method == 'HEAD':
            return Response(status_code=200, headers=headers)
        return JSONResponse(
            {
                'application': 'PuneBus',
                'status': 'healthy',
                'timestamp': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
            },
            status_code=200,
            headers=headers,
        )

    @app.api_route('/ping', methods=['GET', 'HEAD'])
    async def ping(request: Request):
        headers = {'cache-control': 'no-store'}
        if request.method == 'HEAD':
            return Response(status_code=200, headers=headers)
        return JSONResponse({'ok': True, 'service': 'punebus'}, headers=headers)

    @app.api_route('/api/health', methods=['GET', 'HEAD'])
    def health(request: Request):
        headers = {'cache-control': 'no-store'}
        if request.method == 'HEAD':
            return Response(status_code=200, headers=headers)
        return JSONResponse({'ok': True, 'live': collector.last_status}, headers=headers)

    @app.get('/api/live/status')
    def live_status():
        mark_live_client()
        return JSONResponse(collector.last_status, headers={'cache-control': 'no-store'})

    @app.get('/api/live/vehicles')
    def live_vehicles(include_stale: bool = Query(False)):
        mark_live_client()
        snap = collector.get_vehicles_payload(include_stale=include_stale)
        payload = {
            **snap,
            'status': collector.last_status.get('status', 'offline'),
            'health': collector.last_status,
        }
        return JSONResponse(payload, headers={'cache-control': 'no-store'})

    @app.get('/api/live/trip-updates')
    def live_trip_updates():
        mark_live_client()
        tu = collector.last_trip_updates or {}
        items = tu.get('trip_updates') or []
        return JSONResponse({
            'provider': tu.get('provider') or collector.last_status.get('provider'),
            'status': collector.last_status.get('status', 'offline'),
            't': tu.get('t') or collector.last_status.get('feed_timestamp') or 0,
            'count': len(items),
            'trip_updates': items,
            'error': tu.get('error') or (
                None if items else 'No GTFS-Realtime TripUpdates feed active; bus-embedded ETA offsets (if any) are included in /api/live/vehicles.'
            ),
        }, headers={'cache-control': 'no-store'})

    @app.post('/api/live/refresh')
    def live_refresh():
        mark_live_client()
        snap = collector.poll_once(force=False)
        return {'status': collector.last_status, 'count': len(snap.get('v') or []), 't': snap.get('t')}

    # ── Rider Watch & Reports (mtc-bus-map report_api.py compatible) ──
    @app.post('/api/watch')
    async def api_watch(req: Request):
        mark_live_client()
        body = await req.json()
        sn = ''.join(ch for ch in str((body or {}).get('sn') or '')[:24] if ch.isalnum() or ch in ' -_').strip()
        if not sn:
            raise HTTPException(status_code=400, detail='sn required')
        now = time.time()
        with lock:
            watching[sn] = now
            for k in [k for k, t in watching.items() if now - t > 150]:
                watching.pop(k, None)
            tmp = os.path.join(REPORTS_DIR, 'watch.json.tmp')
            dst = os.path.join(REPORTS_DIR, 'watch.json')
            with open(tmp, 'w', encoding='utf-8') as fh:
                json.dump({'t': int(now), 'routes': list(watching.keys())[:8]}, fh)
            os.replace(tmp, dst)
        return {'ok': True, 'watching': len(watching)}

    @app.post('/api/report')
    async def api_report(req: Request):
        body = await req.json()
        kind = str((body or {}).get('kind') or '')
        val = str((body or {}).get('value') or '')
        detail = str((body or {}).get('detail') or '')
        if kind not in REPORT_KINDS or val not in REPORT_KINDS[kind] or detail not in REPORT_KINDS[kind][val]:
            raise HTTPException(status_code=400, detail='invalid report choice')
        ip = req.client.host if req.client else '127.0.0.1'
        now = time.time()
        with lock:
            if len(rate_hits) > 256:
                stale_ips = [ip_k for ip_k, dq in rate_hits.items() if not dq or now - dq[-1] > 3600]
                for ip_k in stale_ips:
                    rate_hits.pop(ip_k, None)
            q = rate_hits[ip]
            while q and now - q[0] > 3600:
                q.popleft()
            if len(q) >= 30:
                raise HTTPException(status_code=429, detail='rate limit')
            q.append(now)
            rec = {
                't': int(now),
                'k': kind, 'v': val, 'd': detail,
                'reg': str(body.get('reg') or '')[:24],
                'route': str(body.get('route') or '')[:24],
                'sn': str(body.get('sn') or '')[:24],
                'stop': str(body.get('stop') or '')[:24],
                'stop_name': str(body.get('stop_name') or '')[:80],
                'uid': hashlib.sha256(f'{day_salt()}:{ip}'.encode()).hexdigest()[:12],
            }
            day = dt.datetime.now(IST).date().isoformat()
            with open(os.path.join(REPORTS_DIR, f'reports-{day}.jsonl'), 'a', encoding='utf-8') as fh:
                fh.write(json.dumps(rec, separators=(',', ':')) + '\n')
        return {'ok': True}

    @app.get('/api/recent')
    def api_recent(reg: Optional[str] = None, stop: Optional[str] = None):
        now = time.time()
        cutoff = now - 5400
        out = []
        day = dt.datetime.now(IST).date().isoformat()
        path = os.path.join(REPORTS_DIR, f'reports-{day}.jsonl')
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    if r.get('t', 0) < cutoff:
                        continue
                    if reg and r.get('reg') == reg:
                        out.append([r['k'], r['v'], r['d'], max(0, int((now - r['t']) // 60)), r.get('sn', '')])
                    elif stop and r.get('stop') == stop:
                        out.append([r['k'], r['v'], r['d'], max(0, int((now - r['t']) // 60)), r.get('sn', '')])
        return {'reports': out[-20:]}

    # ── Official Verified PMPML Fares ──
    @app.get('/api/fares')
    def fares_overview():
        p = os.path.join(DATA_DIR, 'pmpml_fares_official.json')
        if os.path.exists(p):
            with open(p, encoding='utf-8') as fh:
                j = json.load(fh)
            return {k: v for k, v in j.items() if k != 'routes'}
        return {
            'agency': 'PMPML', 'version': pune_fares.RULE_VERSION,
            'verification_date': pune_fares.VERIFICATION_DATE,
            'sources': pune_fares.SOURCES, 'stages': pune_fares.STAGES, 'passes': pune_fares.PASSES,
        }

    @app.get('/api/fares/stages')
    def fares_stages(
        service_type: str = 'ordinary',
        passenger_category: str = 'adult',
        as_of_date: Optional[str] = None,
    ):
        if service_type in pune_fares.UNVERIFIED_SERVICE_TYPES or passenger_category == 'student':
            sample = pune_fares.calculate_segment_fare(3.0, service_type=service_type, passenger_category=passenger_category, as_of_date=as_of_date)
            return {'status': sample['status'], 'note': sample['note'], 'stages': []}
        rows = []
        for s in pune_fares.STAGES:
            calc = pune_fares.calculate_segment_fare(s['max_km'], service_type=service_type, passenger_category=passenger_category, as_of_date=as_of_date)
            rows.append({**s, 'applicable_fare': calc['fare'], 'status': calc['status'], 'note': calc['note']})
        return {'status': 'VERIFIED', 'version': pune_fares.RULE_VERSION, 'verification_date': pune_fares.VERIFICATION_DATE, 'stages': rows}

    @app.get('/api/fares/route/{route_id}')
    def fares_for_route(route_id: str, passenger_category: str = 'adult', as_of_date: Optional[str] = None):
        if not os.path.exists(DB_PATH):
            raise HTTPException(status_code=503, detail='Transit database missing')
        with contextlib.closing(sqlite3.connect(DB_PATH)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute('SELECT route_id, short_name, category, km FROM routes WHERE route_id = ?', (route_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Route not found')
        svc = pune_fares.service_type_for_route(row['short_name'], row['category'])
        min_res = pune_fares.calculate_segment_fare(1.0, service_type=svc, passenger_category=passenger_category, as_of_date=as_of_date)
        max_res = pune_fares.calculate_segment_fare(row['km'], service_type=svc, passenger_category=passenger_category, as_of_date=as_of_date)
        return {
            'route_id': row['route_id'], 'short_name': row['short_name'], 'km': row['km'],
            'service_type': svc, 'status': max_res['status'],
            'min_fare': min_res['fare'], 'max_fare': max_res['fare'],
            'note': max_res['note'], 'source_url': max_res['source_url'], 'verification_date': pune_fares.VERIFICATION_DATE,
        }

    @app.post('/api/fares/calculate')
    def fares_calculate(req: FareCalcReq):
        if not os.path.exists(DB_PATH):
            raise HTTPException(status_code=503, detail='Transit database missing')
        with contextlib.closing(sqlite3.connect(DB_PATH)) as conn:
            conn.row_factory = sqlite3.Row
            r = conn.execute('SELECT short_name, category FROM routes WHERE route_id = ?', (req.route_id,)).fetchone()
            if not r:
                raise HTTPException(status_code=404, detail='Route not found')
            rs1 = conn.execute('SELECT seq, cum_dist_m FROM route_stops WHERE route_id = ? AND stop_id = ?', (req.route_id, req.boarding_stop_id)).fetchone()
            rs2 = conn.execute('SELECT seq, cum_dist_m FROM route_stops WHERE route_id = ? AND stop_id = ?', (req.route_id, req.alighting_stop_id)).fetchone()
        if not rs1 or not rs2:
            raise HTTPException(status_code=404, detail='Boarding or alighting stop not on this route working')
        if rs2['seq'] <= rs1['seq']:
            raise HTTPException(status_code=400, detail='Alighting stop must follow boarding stop along route direction')
        dist_km = max(0.1, (rs2['cum_dist_m'] - rs1['cum_dist_m']) / 1000.0)
        svc = pune_fares.service_type_for_route(r['short_name'], r['category'])
        res = pune_fares.calculate_segment_fare(
            dist_km, service_type=svc, passenger_category=req.passenger_category,
            as_of_date=req.as_of_date, distance_basis='gtfs_transit_segment',
        )
        res.update({'route_id': req.route_id, 'short_name': r['short_name'], 'stops_traveled': rs2['seq'] - rs1['seq']})
        return res

    # ── Intelligent Place Search & Origin-Destination Journey Planner ──
    @app.get('/api/geocoding/search')
    def geocode_search(q: str = Query('', min_length=1), limit: int = Query(8, ge=1, le=15)):
        return places.geocode(q, limit=limit)

    @app.get('/api/places/resolve')
    def place_resolve(q: str = Query(..., min_length=2)):
        res = places.geocode(q, limit=1)
        if not res['results']:
            raise HTTPException(status_code=404, detail='Place not found in Pune region')
        return res['results'][0]

    @app.get('/api/places/nearby-stops')
    def nearby_stops(lat: float, lon: float, limit: int = Query(8, ge=1, le=20)):
        _validate_coord(lat, lon, 'query coordinates')
        return places.nearby_stops(lat, lon, limit=limit)

    @app.post('/api/journey/plan')
    def journey_plan(req: JourneyPlanReq):
        _validate_coord(req.origin.lat, req.origin.lon, 'origin coordinates')
        _validate_coord(req.destination.lat, req.destination.lon, 'destination coordinates')
        return places.plan_journey(
            orig_lat=req.origin.lat, orig_lon=req.origin.lon,
            dest_lat=req.destination.lat, dest_lon=req.destination.lon,
            departure_time=req.departure_time,
            arrive_by=req.arrive_by,
            max_walk_distance=max(200, min(4000, req.max_walk_distance)),
            max_transfers=max(0, min(3, req.max_transfers)),
            modes=req.modes,
            passenger_category=req.passenger_category,
            sort_by=req.sort_by,
            as_of_date=req.as_of_date,
        )

    @app.get('/api/metro/stations')
    def metro_stations():
        return {
            'operator': 'Pune Metro (Maha Metro)',
            'source_url': 'https://www.punemetrorail.org/time-table',
            'schedule': {
                'service_hours': '06:00 - 23:00 daily',
                'peak_hours': ['08:00 - 11:00', '16:00 - 20:00'],
                'peak_frequency_min': 6,
                'off_peak_frequency_min': 10,
                'effective_date': '2025-08-15',
            },
            'interchanges': [{'code': 'CVC', 'name': 'District Court (Civil Court)', 'lines': ['Purple Line', 'Aqua Line']}],
            'stations': places._metro_stations,
        }

    @app.get('/api/metro/fares')
    def metro_fares(
        from_station: str = Query(..., min_length=1),
        to_station: str = Query(..., min_length=1),
        ticket_type: str = Query('token'),
    ):
        return pune_metro_fares.calculate_metro_fare(from_station, to_station, ticket_type=ticket_type)

    # ── PuneBus AI Journey Assistant (Gemini + Backend Verified Grounding) ──
    @app.get('/api/ai/health')
    def ai_health():
        return {
            'ok': True,
            'service': 'PuneBus AI',
            'tools_registered': sorted(ai_assistant.ALLOWED_TOOLS),
            'gemini': ai_assistant.gemini.health_summary(),
        }

    @app.get('/api/ai/tools')
    def ai_tools():
        return {'tools': sorted(ai_assistant.ALLOWED_TOOLS)}

    @app.post('/api/ai/chat')
    def ai_chat(req: AiChatReq, request: Request):
        ip = request.client.host if request.client else '127.0.0.1'
        if req.user_location:
            _validate_coord(req.user_location.lat, req.user_location.lon, 'user_location coordinates')
        uloc = {'lat': req.user_location.lat, 'lon': req.user_location.lon} if req.user_location else None
        try:
            res = ai_assistant.handle_chat(
                query=req.query,
                conversation_id=req.conversation_id,
                user_location=uloc,
                client_ip=ip,
            )
            return JSONResponse(res, headers={'cache-control': 'no-store'})
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        except PermissionError as pe:
            raise HTTPException(status_code=429, detail=str(pe))

    @app.get('/api/walk/route')
    def walk_route(from_lat: float, from_lon: float, to_lat: float, to_lon: float):
        _validate_coord(from_lat, from_lon, 'origin coordinates')
        _validate_coord(to_lat, to_lon, 'destination coordinates')
        return places.walk_info(from_lat, from_lon, to_lat, to_lon)

    # ── Backend-Safe Map Style, Satellite & Traffic Provider Configuration ──
    def _traffic_summary() -> Dict[str, Any]:
        tomtom_key = (os.getenv('TOMTOM_API_KEY') or '').strip()
        here_key = (os.getenv('HERE_API_KEY') or '').strip()
        custom_tf = (os.getenv('TRAFFIC_FLOW_TILE_URL') or '').strip()
        ext_ok = bool(tomtom_key or here_key or custom_tf)
        ext_name = 'TomTom Traffic Flow' if tomtom_key else ('HERE Traffic Flow' if here_key else ('Custom Traffic Flow' if custom_tf else None))

        speeds_path = os.path.join(LIVE_DIR, 'speeds.json')
        speeds_meta: Dict[str, Any] = {'available': False, 'source': None, 'age_seconds': None, 'live_segments': 0, 'historical_segments': 0, 'city_median_kmh': None}
        if os.path.exists(speeds_path):
            try:
                with open(speeds_path, encoding='utf-8') as fh:
                    sp = json.load(fh)
                st = int(sp.get('t') or 0)
                age_s = max(0, int(time.time() - st)) if st else None
                segs = (sp.get('s') or {}).values()
                live_n = sum(1 for row in segs if isinstance(row, list) and len(row) > 0 and isinstance(row[0], (int, float)) and row[0] >= 0)
                hist_n = sum(1 for row in (sp.get('s') or {}).values() if isinstance(row, list) and len(row) > 2 and any(isinstance(x, (int, float)) and x >= 0 for x in row[2:]))
                speeds_meta = {
                    'available': True,
                    'source': sp.get('source') or 'pune_local_archive',
                    'timestamp': st,
                    'age_seconds': age_s,
                    'is_recent_window': bool(age_s is not None and age_s <= 3600 and live_n > 0),
                    'live_segments': live_n,
                    'historical_segments': hist_n,
                    'total_segments': len(sp.get('s') or {}),
                    'days_history': sp.get('days'),
                    'city_median_kmh': (sp.get('city') or {}).get('now'),
                }
            except Exception:
                pass
        return {
            'external_live_provider_configured': ext_ok,
            'external_provider_name': ext_name,
            'external_status': 'ONLINE' if ext_ok else 'UNAVAILABLE',
            'external_status_reason': None if ext_ok else 'No external road-traffic provider API key configured; never fabricating road car traffic.',
            'external_tile_url': '/api/tiles/traffic/{z}/{x}/{y}' if ext_ok else None,
            'pmpml_observed_speeds': speeds_meta,
        }

    @app.get('/api/map/config')
    def map_config():
        mt_key = (os.getenv('MAPTILER_API_KEY') or '').strip()
        sat_env = (os.getenv('SATELLITE_TILE_URL') or '').strip()
        proxied = bool(mt_key or sat_env)
        sat_cfg = {
            'provider': 'maptiler_satellite' if mt_key else ('custom_env_satellite' if sat_env else 'esri_world_imagery'),
            'tile_url': '/api/tiles/satellite/{z}/{x}/{y}' if proxied else 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
            'labels_tile_url': 'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
            'attribution': 'MapTiler Satellite' if mt_key else 'Imagery © Esri, Maxar, Earthstar Geographics, and the GIS User Community',
            'maxzoom': 19,
            'uses_backend_proxy': proxied,
        }
        return JSONResponse({'satellite': sat_cfg, 'traffic': _traffic_summary()}, headers={'cache-control': 'no-store'})

    @app.get('/api/map/traffic-status')
    def map_traffic_status():
        return JSONResponse(_traffic_summary(), headers={'cache-control': 'no-store'})

    def _validate_tile_xyz(z: int, x: int, y: int) -> None:
        if z < 0 or z > 20 or x < 0 or y < 0 or x >= (1 << z) or y >= (1 << z):
            raise HTTPException(status_code=400, detail='Invalid tile coordinates')

    def _proxy_tile(url_template: str, z: int, x: int, y: int) -> Response:
        import urllib.request
        _validate_tile_xyz(z, x, y)
        target = url_template.format(z=z, x=x, y=y)
        max_bytes = 4 * 1024 * 1024
        try:
            req = urllib.request.Request(target, headers={'User-Agent': 'PuneBus/1.0'})
            with urllib.request.urlopen(req, timeout=8) as r:
                ctype = r.headers.get('content-type') or 'image/jpeg'
                body = r.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise HTTPException(status_code=502, detail='Upstream tile payload too large')
                return Response(content=body, media_type=ctype, headers={'cache-control': 'public, max-age=3600'})
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=502, detail='Upstream tile fetch failed')

    @app.get('/api/tiles/satellite/{z}/{x}/{y}')
    def proxy_satellite_tile(z: int, x: int, y: int):
        _validate_tile_xyz(z, x, y)
        mt_key = (os.getenv('MAPTILER_API_KEY') or '').strip()
        sat_env = (os.getenv('SATELLITE_TILE_URL') or '').strip()
        if mt_key:
            return _proxy_tile(f'https://api.maptiler.com/tiles/satellite-v2/{{z}}/{{x}}/{{y}}.jpg?key={mt_key}', z, x, y)
        if sat_env:
            return _proxy_tile(sat_env, z, x, y)
        raise HTTPException(status_code=404, detail='No custom backend satellite key configured')

    @app.get('/api/tiles/traffic/{z}/{x}/{y}')
    def proxy_traffic_tile(z: int, x: int, y: int):
        _validate_tile_xyz(z, x, y)
        tomtom_key = (os.getenv('TOMTOM_API_KEY') or '').strip()
        here_key = (os.getenv('HERE_API_KEY') or '').strip()
        custom_tf = (os.getenv('TRAFFIC_FLOW_TILE_URL') or '').strip()
        if tomtom_key:
            return _proxy_tile(f'https://api.tomtom.com/traffic/map/4/tile/flow/relative0/{{z}}/{{x}}/{{y}}.png?key={tomtom_key}', z, x, y)
        if here_key:
            return _proxy_tile(f'https://traffic.maps.hereapi.com/v3/flow/mc/{{z}}/{{x}}/{{y}}/png8?apiKey={here_key}', z, x, y)
        if custom_tf:
            return _proxy_tile(custom_tf, z, x, y)
        raise HTTPException(status_code=404, detail='No live road traffic provider configured')

    # ── Share / Deep-link helpers ──
    @app.get('/r/{sn}')
    def deep_route(sn: str, w: Optional[str] = None):
        q_sn = urllib.parse.quote(sn, safe='')
        q_w = urllib.parse.quote(w, safe='') if w else ''
        return RedirectResponse(url=f'/?route={q_sn}' + (f'&w={q_w}' if q_w else ''))

    @app.get('/s/{coord}')
    def deep_stop(coord: str):
        return RedirectResponse(url=f'/?stop={urllib.parse.quote(coord, safe="")}')

    @app.get('/b/{reg}')
    @app.get('/pune-bus/{reg}')
    def deep_bus(reg: str):
        return RedirectResponse(url=f'/?pune-bus={urllib.parse.quote(reg, safe="")}')

    @app.get('/db')
    @app.get('/db/')
    def db_redirect():
        return RedirectResponse(url='/#live', status_code=307)

    # Static mounts preserving mtc-bus-map's `../assets/busmap/` and `/` = `web/`
    app.mount('/assets', StaticFiles(directory=ASSETS_DIR), name='assets')
    app.mount('/web', StaticFiles(directory=WEB_DIR, html=True), name='web')
    app.mount('/', StaticFiles(directory=WEB_DIR, html=True), name='root')

    app.state.places = places
    app.state.collector = collector
    app.state.ai_assistant = ai_assistant
    return app


app = create_app()


def main() -> int:
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8010)
    ap.add_argument('--offline', action='store_true')
    args = ap.parse_args()
    _install_health_log_filter()
    application = app if bool(args.offline) == bool(app.state.collector.offline_mode) else create_app(offline_mode=args.offline)
    uvicorn.run(application, host=args.host, port=args.port, log_level='warning', timeout_keep_alive=30)
    return 0

print("Server Running: http://localhost:8080/")

if __name__ == '__main__':
    raise SystemExit(main())
