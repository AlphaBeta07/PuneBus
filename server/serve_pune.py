#!/usr/bin/env python3
"""Unified local PuneBus server preserving mtc-bus-map static/API contracts.

Mounts:
- `/` and `/web/` -> `pune-adaptation/web/` (including `data/`, `live/`, `pwa/`)
- `/assets/` -> `pune-adaptation/assets/`
- `/api/watch`, `/api/report`, `/api/recent` (matching mtc-bus-map/server/report_api.py)
- `/api/live/status`, `/api/live/refresh`
- `/api/fares`, `/api/fares/stages`, `/api/fares/route/{route_id}`, `/api/fares/calculate`
- `/api/geocoding/search`, `/api/places/resolve`, `/api/places/nearby-stops`, `/api/journey/plan`
- `/r/{sn}`, `/s/{coord}`, `/b/{reg}`, `/pune-bus/{reg}` deep-link redirects
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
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

sys.path.insert(0, os.path.join(ROOT, 'server'))
import pune_fares  # noqa: E402
import pune_live_collector  # noqa: E402
import pune_live_speeds  # noqa: E402
import pune_places_router  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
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
    max_walk_distance: int = 1200
    max_transfers: int = 1
    sort_by: str = 'fastest'
    passenger_category: str = 'adult'
    as_of_date: Optional[str] = None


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
    watching: Dict[str, float] = {}
    salt_state = {'day': None, 'v': ''}
    rate_hits: Dict[str, collections.deque] = collections.defaultdict(collections.deque)
    lock = threading.Lock()
    stop_event = threading.Event()

    def day_salt() -> str:
        d = dt.datetime.now(IST).date().isoformat()
        if salt_state['day'] != d:
            salt_state['day'], salt_state['v'] = d, secrets.token_hex(16)
        return str(salt_state['v'])

    def bg_loop() -> None:
        speed_tick = 0
        while not stop_event.is_set():
            collector.poll_once(force=False)
            speed_tick += 1
            if speed_tick % 10 == 0:
                pune_live_speeds.rebuild_speeds(
                    ARCHIVE_DIR,
                    os.path.join(DATA_DIR, 'route_stops.json'),
                    os.path.join(LIVE_DIR, 'speeds.json'),
                )
            stop_event.wait(25.0)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Immediate synchronous single poll only if offline or cached vehicles absent/stale
        vp = os.path.join(LIVE_DIR, 'vehicles.json')
        if not os.path.exists(vp) or (time.time() - os.path.getmtime(vp) > 120):
            collector.poll_once(force=True)
        th = None
        if enable_bg_poll and not collector.offline_mode:
            th = threading.Thread(target=bg_loop, daemon=True)
            th.start()
        yield
        stop_event.set()
        if th is not None:
            th.join(timeout=2.0)

    app = FastAPI(title='PuneBus Adapted API', version='1.0.0', lifespan=lifespan)

    @app.get('/api/health')
    def health():
        return {'ok': True, 'live': collector.last_status}

    @app.get('/api/live/status')
    def live_status():
        return collector.last_status

    @app.post('/api/live/refresh')
    def live_refresh():
        snap = collector.poll_once(force=False)
        return {'status': collector.last_status, 'count': len(snap.get('v') or []), 't': snap.get('t')}

    # ── Rider Watch & Reports (mtc-bus-map report_api.py compatible) ──
    @app.post('/api/watch')
    async def api_watch(req: Request):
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
            j = json.load(open(p, encoding='utf-8'))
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
        with sqlite3.connect(DB_PATH) as conn:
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
        with sqlite3.connect(DB_PATH) as conn:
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
        return places.nearby_stops(lat, lon, limit=limit)

    @app.post('/api/journey/plan')
    def journey_plan(req: JourneyPlanReq):
        return places.plan_journey(
            orig_lat=req.origin.lat, orig_lon=req.origin.lon,
            dest_lat=req.destination.lat, dest_lon=req.destination.lon,
            departure_time=req.departure_time,
            max_walk_m=max(200, min(3000, req.max_walk_distance)),
            max_transfers=max(0, min(1, req.max_transfers)),
            passenger_category=req.passenger_category,
            sort_by=req.sort_by,
            as_of_date=req.as_of_date,
        )

    # ── Share / Deep-link helpers ──
    @app.get('/r/{sn}')
    def deep_route(sn: str, w: Optional[str] = None):
        return RedirectResponse(url=f'/?route={sn}' + (f'&w={w}' if w else ''))

    @app.get('/s/{coord}')
    def deep_stop(coord: str):
        return RedirectResponse(url=f'/?stop={coord}')

    @app.get('/b/{reg}')
    @app.get('/pune-bus/{reg}')
    def deep_bus(reg: str):
        return RedirectResponse(url=f'/?pune-bus={reg}')

    # Static mounts preserving mtc-bus-map's `../assets/busmap/` and `/` = `web/`
    app.mount('/assets', StaticFiles(directory=ASSETS_DIR), name='assets')
    app.mount('/web', StaticFiles(directory=WEB_DIR, html=True), name='web')
    app.mount('/', StaticFiles(directory=WEB_DIR, html=True), name='root')

    return app


app = create_app()


def main() -> int:
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8010)
    ap.add_argument('--offline', action='store_true')
    args = ap.parse_args()
    application = create_app(offline_mode=args.offline)
    uvicorn.run(application, host=args.host, port=args.port, log_level='warning')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
