"""Automated integration & unit test suite for PuneBus adapted codebase."""
import json
import os
import sqlite3
import sys
import tempfile
import time

from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'server'))
sys.path.insert(0, os.path.join(ROOT, 'server', 'eta_stage'))

import nowcast_pune  # noqa: E402
import pune_fares  # noqa: E402
import pune_live_collector  # noqa: E402
import pune_places_router  # noqa: E402
import serve_pune  # noqa: E402


def test_pune_gtfs_artifacts_present_and_valid():
    data_dir = os.path.join(ROOT, 'web', 'data')
    assert not os.path.exists(os.path.join(data_dir, 'mtc_routes.geojson'))
    assert not os.path.exists(os.path.join(data_dir, 'mtc_fares_official.json'))

    routes = json.load(open(os.path.join(data_dir, 'pmpml_routes.geojson'), encoding='utf-8'))
    routes_lite = json.load(open(os.path.join(data_dir, 'routes_lite.geojson'), encoding='utf-8'))
    stops = json.load(open(os.path.join(data_dir, 'bus_stops.geojson'), encoding='utf-8'))
    rs = json.load(open(os.path.join(data_dir, 'route_stops.json'), encoding='utf-8'))
    timings = json.load(open(os.path.join(data_dir, 'timings.json'), encoding='utf-8'))
    fares = json.load(open(os.path.join(data_dir, 'pmpml_fares_official.json'), encoding='utf-8'))

    assert len(routes['features']) == 689
    assert len(routes_lite['features']) == 689
    main_count = sum(1 for f in routes['features'] if f['properties'].get('main') == 1)
    assert main_count == 346
    assert sum(1 for f in routes_lite['features'] if f['geometry']['coordinates']) == 346
    assert len(stops['features']) == 4214
    assert len(rs) == 689
    assert len(timings) == 689
    assert len(fares['stages']) == 11
    for feat in stops['features']:
        lon, lat = feat['geometry']['coordinates']
        assert 18.0 <= lat <= 19.0
        assert 73.3 <= lon <= 74.6


def test_official_pmpml_fare_rules_and_honesty():
    pune_fares.validate_stage_table()
    # Verified Stage 1..11 rules (2025-06-01)
    assert pune_fares.calculate_segment_fare(3.2)['fare'] == 10
    assert pune_fares.calculate_segment_fare(8.4)['fare'] == 20
    assert pune_fares.calculate_segment_fare(26.2)['fare'] == 60
    assert pune_fares.calculate_segment_fare(64.0)['fare'] == 120
    # Child 50% concession
    c = pune_fares.calculate_segment_fare(12.0, passenger_category='child')
    assert c['status'] == 'VERIFIED' and c['fare'] == 15
    # Senior 60+ effective Nov 1, 2026 vs pre-Nov-2026 fallback
    s_on = pune_fares.calculate_segment_fare(12.0, passenger_category='senior_citizen', as_of_date='2026-11-20')
    s_before = pune_fares.calculate_segment_fare(12.0, passenger_category='senior_citizen', as_of_date='2026-10-15')
    assert s_on['fare'] == 15 and s_before['fare'] == 30
    # Unverified rules MUST NOT fabricate fares
    assert pune_fares.calculate_segment_fare(10.0, service_type='airport_special')['status'] == 'UNVERIFIED'
    assert pune_fares.calculate_segment_fare(10.0, service_type='airport_special')['fare'] is None
    assert pune_fares.calculate_segment_fare(5.0, passenger_category='student')['status'] == 'UNVERIFIED'
    assert pune_fares.calculate_segment_fare(85.0)['status'] == 'UNAVAILABLE'


def test_nowcast_stage1_2_and_non_chennai_ml_gate():
    with tempfile.TemporaryDirectory() as tmp:
        readiness = nowcast_pune.check_ml_stage_readiness(tmp)
        assert readiness['active_stage'] == 'stage1_2_physics_nowcast'
        assert readiness['ml_stage_ready'] is False
        assert readiness['chennai_weights_applied'] is False

        m = nowcast_pune.PuneNowcastModel()
        flat, basis = m.predict_stops(['10', '20', '30'], [0, 550, 1320], 100.0, time.time(), 1)
        assert len(flat) >= 4
        assert flat[0] == 1 and flat[1] > 0
        assert basis == 'PHYSICS_DEFAULT'


def test_collector_validates_bbox_and_never_fabricates_offline():
    with tempfile.TemporaryDirectory() as tmp:
        c = pune_live_collector.PuneLiveCollector(
            data_dir=os.path.join(ROOT, 'web', 'data'),
            live_dir=os.path.join(tmp, 'live'),
            archive_dir=os.path.join(tmp, 'arch'),
            offline_mode=False,
        )
        now_t = int(time.time())
        snap = c._normalize_and_enrich({
            't': now_t,
            'fmt': 2,
            'v': [
                ['MH12TEST1', '6', 18.56, 73.84, 90, now_t - 10, 'a', []],
                ['TN01CHENNAI', '6', 13.08, 80.27, 90, now_t - 10, '', []],  # out of Pune bbox!
            ],
        }, 'test_provider')
        assert len(snap['v']) == 1
        assert snap['v'][0][0] == 'MH12TEST1'
        assert snap['v'][0][6] == 'a'
        assert c.last_status['rejected_bbox'] == 1

        # Offline mode MUST return 0 vehicles rather than fabricating
        c_off = pune_live_collector.PuneLiveCollector(
            data_dir=os.path.join(ROOT, 'web', 'data'),
            live_dir=os.path.join(tmp, 'live2'),
            archive_dir=os.path.join(tmp, 'arch2'),
            offline_mode=True,
        )
        off_snap = c_off.poll_once(force=True)
        assert off_snap['v'] == []
        assert c_off.last_status['status'] == 'OFFLINE'


def test_fastapi_endpoints_places_nearby_fares_and_journey_planner():
    app = serve_pune.create_app(offline_mode=True, enable_bg_poll=False)
    client = TestClient(app)

    r_fare = client.get('/api/fares/route/6')
    assert r_fare.status_code == 200
    assert r_fare.json()['status'] == 'VERIFIED'
    assert r_fare.json()['min_fare'] == 10

    r_geo = client.get('/api/geocoding/search', params={'q': 'Hexaware'})
    assert r_geo.status_code == 200
    hits = r_geo.json()['results']
    assert hits and 'Hexaware' in hits[0]['name']

    r_nb = client.get('/api/places/nearby-stops', params={'lat': hits[0]['lat'], 'lon': hits[0]['lon']})
    assert r_nb.status_code == 200
    assert len(r_nb.json()['stops']) >= 1
    assert r_nb.json()['stops'][0]['walking_basis'] == 'straight_line_approx'

    # Journey plan: Swargate -> Shivajinagar at 09:00 IST
    r_jp = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5018, 'lon': 73.8636, 'name': 'Swargate'},
        'destination': {'lat': 18.5308, 'lon': 73.8475, 'name': 'Shivajinagar'},
        'departure_time': '09:00',
        'passenger_category': 'adult',
    })
    assert r_jp.status_code == 200
    js = r_jp.json()['journeys']
    assert len(js) >= 1
    assert js[0]['fare_status'] == 'VERIFIED'
    assert js[0]['total_fare_inr'] >= 10

    # Deep-link redirect supporting both /pune-bus/ and ?pune-bus=
    r_dl = client.get('/pune-bus/MH12TEST', follow_redirects=False)
    assert r_dl.status_code in (302, 307)
    assert 'pune-bus=MH12TEST' in r_dl.headers['location']
