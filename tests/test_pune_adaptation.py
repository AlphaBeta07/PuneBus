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
import pune_metro_fares  # noqa: E402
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
        assert 'a' in snap['v'][0][6]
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
        assert c_off.last_status['status'].lower() == 'offline'


def test_real_provider_probe_gtfs_matching_and_status_state_machine():
    from backend.app.providers import ReclaimProvider, ApliPMPMLProvider, ChartrProvider, FallbackProvider

    # Verify auth-gated adapters stay cleanly inactive until authorized creds are set
    assert not ApliPMPMLProvider(vehicle_url='').is_configured()
    assert not ChartrProvider(base_url='', api_key='').is_configured()

    with tempfile.TemporaryDirectory() as tmp:
        c = pune_live_collector.PuneLiveCollector(
            data_dir=os.path.join(ROOT, 'web', 'data'),
            live_dir=os.path.join(tmp, 'live'),
            archive_dir=os.path.join(tmp, 'arch'),
            offline_mode=False,
        )
        # 1. Active GTFS calendar + full trip_id match vs unmatched route honesty
        active_sids = c.matcher.active_service_ids()
        assert len(active_sids) >= 1
        assert c.matcher.gtfs_trips and c.matcher.gtfs_routes

        now_t = int(time.time())
        sample_tid = next(iter(c.matcher.gtfs_trips.keys()))
        from backend.app.providers.base_provider import VehicleObservation
        m_trip = c.matcher.match_vehicle('', sample_tid, 18.52, 73.85)
        assert m_trip['matched'] and m_trip['match_method'] == 'gtfs_trip_id'
        m_none = c.matcher.match_vehicle('c:UNLISTED999', '', 18.52, 73.85)
        assert not m_none['matched'] and m_none['code'] == ''

        # 2. Deduplication, partial matching, delayed stale freeze, and HTTP 200-stale-to-offline rule
        obs_fresh_partial = {
            't': now_t,
            'raw_count': 2,
            'observations': [
                VehicleObservation(vehicle_id='MH12DUP1', registration='MH12DUP1', lat=18.520, lon=73.856, route_id='6', fix_timestamp=now_t - 60, ac=True),
                VehicleObservation(vehicle_id='MH12DUP1', registration='MH12DUP1', lat=18.521, lon=73.857, route_id='6', fix_timestamp=now_t - 10, ac=True),
                VehicleObservation(vehicle_id='MH12UNM2', registration='MH12UNM2', lat=18.530, lon=73.860, route_id='c:NONE', fix_timestamp=now_t - 15),
            ],
        }
        snap_p = c._normalize_and_enrich(obs_fresh_partial, 'unit_check', write_disk=True)
        assert c.last_status['vehicles_valid'] == 2  # deduplicated MH12DUP1
        assert c.last_status['vehicles_matched'] == 1
        assert c.last_status['status'] == 'partial'
        assert snap_p['vehicles'][1]['route_unavailable'] is True

        # Delayed window (181s..1800s old) -> status='delayed' and vehicles flagged 's' (STALE)
        t_delayed = now_t - 600
        snap_d = c._normalize_and_enrich({'t': t_delayed, 'v': [['MH12DEL1', '6', 18.52, 73.85, 90, t_delayed, '', []]]}, 'unit_check', write_disk=True)
        assert c.last_status['status'] == 'delayed'
        assert 's' in snap_d['v'][0][6]
        assert FallbackProvider(os.path.join(tmp, 'live', 'vehicles.json')).get_vehicle_positions() is not None

        # 3. Live probe of REAL ReclaimProvider endpoint (zero fake coordinates)
        rp = ReclaimProvider(timeout=10.0)
        real_raw = rp.get_vehicle_positions()
        assert rp.last_fetch_epoch is not None
        if real_raw and real_raw.get('observations'):
            assert all(pune_live_collector.in_pune_bbox(o.lat, o.lon) for o in real_raw['observations'])
            snap_real = c._normalize_and_enrich(real_raw, rp.name, write_disk=False)
            assert c.last_status['status'] in ('online', 'partial', 'delayed', 'stale', 'offline')
            assert c.last_status['last_gps_update'] is not None
            assert c.last_status['records_received'] == len(real_raw['observations'])
            if c.last_status['status'] in ('offline', 'stale'):
                assert snap_real['v'] == []
                assert c.last_status['rendered_vehicles'] == 0
                assert c.last_status['stale_vehicles'] == c.last_status['valid_coordinates']
                assert c.last_status['rejected_stale'] == c.last_status['stale_vehicles'] + c.last_status['unknown_freshness_vehicles']


def test_live_api_endpoints_contracts():
    app = serve_pune.create_app(offline_mode=False, enable_bg_poll=False)
    client = TestClient(app)
    r_v = client.get('/api/live/vehicles')
    assert r_v.status_code == 200
    r_s = client.get('/api/live/status')
    assert r_s.status_code == 200
    st = r_s.json()
    for k in (
        'provider', 'status', 'records_received', 'valid_coordinates',
        'fresh_vehicles', 'stale_vehicles', 'matched_vehicles', 'rendered_vehicles',
        'feed_age_seconds', 'last_successful_fetch', 'last_gps_update',
        'last_vehicle_timestamp', 'vehicles_received', 'vehicles_valid', 'vehicles_matched', 'error',
    ):
        assert k in st
    assert st['status'] in ('online', 'partial', 'delayed', 'stale', 'offline')
    r_tu = client.get('/api/live/trip-updates')
    assert r_tu.status_code == 200
    assert 'trip_updates' in r_tu.json()


def test_fastapi_endpoints_places_nearby_fares_and_journey_planner():
    app = serve_pune.create_app(offline_mode=True, enable_bg_poll=False)
    client = TestClient(app)

    assert client.get('/ping').status_code == 200
    assert client.head('/ping').status_code == 200
    assert client.get('/health').status_code == 200
    assert client.head('/health').status_code == 200
    assert client.get('/api/health').status_code == 200
    assert client.head('/api/health').status_code == 200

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
    assert r_nb.json()['stops'][0]['walking_basis'] in ('valhalla_osm_pedestrian', 'otp_osm_street', 'straight_line_approx')

    # Check honest straight-line fallback label when street routers disabled
    old_val = os.environ.get('PUNEBUS_DISABLE_VALHALLA')
    os.environ['PUNEBUS_DISABLE_VALHALLA'] = '1'
    try:
        r_off_w = client.get('/api/walk/route', params={'from_lat': 18.5289, 'from_lon': 73.8744, 'to_lat': 18.5268, 'to_lon': 73.8573})
        assert r_off_w.status_code == 200
        assert r_off_w.json()['walking_basis'] == 'straight_line_approx'
    finally:
        if old_val is None:
            os.environ.pop('PUNEBUS_DISABLE_VALHALLA', None)
        else:
            os.environ['PUNEBUS_DISABLE_VALHALLA'] = old_val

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


def test_pune_metro_fares_and_gtfs_dataset():
    import zipfile
    metro_zip = os.path.join(ROOT, 'data', 'pune_metro_gtfs.zip')
    assert os.path.exists(metro_zip)
    with zipfile.ZipFile(metro_zip) as z:
        assert {'agency.txt', 'stops.txt', 'routes.txt', 'trips.txt', 'stop_times.txt', 'transfers.txt', 'calendar.txt'}.issubset(set(z.namelist()))
    gj = json.load(open(os.path.join(ROOT, 'web', 'data', 'metro_stations.geojson'), encoding='utf-8'))
    assert len(gj['features']) == 28
    codes = {f['properties']['code'] for f in gj['features']}
    assert 'CVC' in codes and 'PIM' in codes and 'SGT' in codes and 'VNZ' in codes and 'RAW' in codes
    assert 'RANGE HILL' not in {f['properties']['name'].upper() for f in gj['features']}

    assert pune_metro_fares.calculate_metro_fare('PIM', 'SGT')['fare_inr'] == 30
    assert pune_metro_fares.calculate_metro_fare('VNZ', 'RAW')['fare_inr'] == 30
    assert pune_metro_fares.calculate_metro_fare('CVC', 'PRS')['fare_inr'] == 10
    assert pune_metro_fares.calculate_metro_fare('PIM', 'RAW')['fare_inr'] == 35
    ncmc = pune_metro_fares.calculate_metro_fare('PIM', 'SGT', ticket_type='ncmc')
    assert ncmc['fare_inr'] == 27
    assert pune_metro_fares.calculate_metro_fare('UNKNOWN_XYZ', 'SGT')['verified'] is False


def test_six_multimodal_corridors_and_sort_modes():
    app = serve_pune.create_app(offline_mode=True, enable_bg_poll=False)
    client = TestClient(app)

    assert len(client.get('/api/metro/stations').json()['stations']) == 28
    assert client.get('/api/metro/fares', params={'from_station': 'Deccan Gymkhana', 'to_station': 'Ramwadi'}).json()['fare_inr'] == 25

    corridors = [
        (18.5289, 73.8744, 18.5913, 73.7389),  # Pune Railway Station <-> Hinjawadi
        (18.5018, 73.8636, 18.5679, 73.9143),  # Swargate <-> Viman Nagar
        (18.5308, 73.8475, 18.4998, 73.8136),  # Shivajinagar <-> Kothrud
        (18.5913, 73.7389, 18.5268, 73.8573),  # Hinjawadi <-> Civil Court
        (18.4475, 73.8585, 18.5289, 73.8744),  # Katraj <-> Pune Railway Station
        (18.5158, 73.8414, 18.5570, 73.9086),  # Deccan Gymkhana <-> Ramwadi
    ]
    for la1, lo1, la2, lo2 in corridors:
        r = client.post('/api/journey/plan', json={
            'origin': {'lat': la1, 'lon': lo1},
            'destination': {'lat': la2, 'lon': lo2},
            'departure_time': '09:00',
            'max_walk_distance': 1500,
            'max_transfers': 2,
        })
        assert r.status_code == 200
        d = r.json()
        assert len(d['journeys']) >= 1
        j0 = d['journeys'][0]
        assert j0['total_minutes'] > 0
        assert j0['fare_status'] == 'VERIFIED'

    # Continuous Purple->Aqua Metro interchange through District Court = Rs 35 single ticket
    r_x = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.6293, 'lon': 73.8033},
        'destination': {'lat': 18.5570, 'lon': 73.9086},
        'departure_time': '09:15',
        'modes': ['WALK', 'METRO'],
        'max_transfers': 2,
    })
    j_x = r_x.json()['journeys'][0]
    assert any(l['mode'] == 'METRO' for l in j_x['legs'])
    assert j_x['total_metro_fare_inr'] == 35
    assert j_x['total_fare_inr'] == 35

    # Built-in fallback test when OTP disabled
    old_otp = os.environ.get('PUNEBUS_DISABLE_OTP')
    os.environ['PUNEBUS_DISABLE_OTP'] = '1'
    try:
        r_fb = client.post('/api/journey/plan', json={
            'origin': {'lat': 18.5164, 'lon': 73.8444},
            'destination': {'lat': 18.5570, 'lon': 73.9086},
            'departure_time': '09:00',
            'modes': ['WALK', 'METRO'],
        })
        assert r_fb.status_code == 200
        d_fb = r_fb.json()
        assert d_fb['routing_engine'] == 'builtin_gtfs_multimodal_fallback'
        assert d_fb['journeys'][0]['total_metro_fare_inr'] == 25
    finally:
        if old_otp is None:
            os.environ.pop('PUNEBUS_DISABLE_OTP', None)
        else:
            os.environ['PUNEBUS_DISABLE_OTP'] = old_otp


def test_live_pipeline_timestamp_variants_and_unmatched_preservation():
    """Verify ms/ISO timestamps, c: prefix handling, delayed cutoff tolerance, and unmatched GPS display."""
    from backend.app.providers import ApliPMPMLProvider, ChartrProvider, ReclaimProvider
    from backend.app.providers.base_provider import parse_epoch_seconds

    now_t = int(time.time())
    assert parse_epoch_seconds(now_t * 1000) == now_t
    assert parse_epoch_seconds(dt_str := time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now_t))) == now_t, dt_str

    rp = ReclaimProvider()
    obs_c = rp.normalize_vehicle(['MH12C1', 'c:C-1', 18.5204, 73.8567, 45, now_t * 1000, 'a', []], now_t)
    assert obs_c is not None and obs_c.route_short_name == 'C-1' and obs_c.fix_timestamp == now_t

    apli = ApliPMPMLProvider(vehicle_url='https://example.invalid/rt')
    obs_a = apli.normalize_vehicle({'vehicleId': 'MH12A1', 'lat': '18.531', 'lng': '73.845', 'heading': 120, 'route_no': '100', 'timestamp': now_t * 1000}, now_t)
    assert obs_a is not None and obs_a.vehicle_id == 'MH12A1' and obs_a.lon == 73.845 and obs_a.bearing == 120

    ch = ChartrProvider(base_url='https://example.invalid', api_key='x')
    obs_ch = ch.normalize_vehicle({'id': 'MH12CH1', 'latitude': 18.501, 'longitude': 73.863, 'heading': 270, 'route': '71', 'timestamp': now_t}, now_t)
    assert obs_ch is not None and obs_ch.bearing == 270 and obs_ch.route_short_name == '71'

    with tempfile.TemporaryDirectory() as tmp:
        c = pune_live_collector.PuneLiveCollector(
            data_dir=os.path.join(ROOT, 'web', 'data'),
            live_dir=os.path.join(tmp, 'live'),
            archive_dir=os.path.join(tmp, 'arch'),
            offline_mode=False,
        )
        # Preserve genuine unmatched route (reported_route in API + row[8] in fmt:2) & accept delayed 1500s fix
        snap = c._normalize_and_enrich({
            't': now_t,
            'v': [
                ['MH12GEN1', '6', 18.5204, 73.8567, 90, now_t - 20, '', []],
                ['MH12UNK1', 'c:109RING', 18.5601, 73.8012, 180, now_t - 25, 'a', []],
                ['MH12DEL2', '71', 18.6608, 73.8483, 16, now_t - 1500, '', []],
                ['BAD_ROW'],
            ],
        }, 'test_variant', write_disk=False)
        assert c.last_status['vehicles_valid'] == 3
        assert c.last_status['vehicles_matched'] == 2
        assert c.last_status['vehicles_unmatched'] == 1
        assert c.last_status['rejected_parse'] == 1
        unk_row = next(r for r in snap['v'] if r[0] == 'MH12UNK1')
        assert unk_row[1] == '' and 'n' in unk_row[6] and len(unk_row) == 9 and unk_row[8] == '109RING'
        unk_obj = next(o for o in snap['vehicles'] if o['vehicle_id'] == 'MH12UNK1')
        assert unk_obj['route_unavailable'] is True and unk_obj['reported_route'] == '109RING'


def test_live_freshness_thresholds_recovery_and_all_8_scenarios():
    """Verify all 8 live pipeline failure/recovery scenarios required by Section 9."""
    from unittest.mock import patch
    from backend.app.providers import FallbackProvider, ReclaimProvider

    now_t = int(time.time())
    with tempfile.TemporaryDirectory() as tmp:
        c = pune_live_collector.PuneLiveCollector(
            data_dir=os.path.join(ROOT, 'web', 'data'),
            live_dir=os.path.join(tmp, 'live'),
            archive_dir=os.path.join(tmp, 'arch'),
            offline_mode=False,
        )

        # 1. Fresh provider response -> ONLINE
        snap_on = c._normalize_and_enrich({
            't': now_t - 5,
            'v': [['MH12F1', '6', 18.5204, 73.8567, 90, now_t - 5, 'a', []]],
        }, 'unit_live', write_disk=False)
        assert c.last_status['status'] == 'online'
        assert c.last_status['fresh_vehicles'] == 1
        assert c.last_status['rendered_vehicles'] == 1
        assert c.last_status['matched_vehicles'] == 1
        assert len(snap_on['v']) == 1

        # 2. Stale provider response (128,400s old) -> STALE with 0 rendered live, include_stale inspects frozen
        old_t = now_t - 128400
        snap_stale = c._normalize_and_enrich({
            't': old_t,
            'v': [
                ['MH12ST1', '6', 18.5204, 73.8567, 90, old_t - 30, '', []],
                ['MH12ST2', '71', 18.6608, 73.8483, 15, old_t - 20, 'a', []],
            ],
        }, 'reclaim_pmpml_live', write_disk=True)
        assert c.last_status['status'] == 'stale'
        assert c.last_status['records_received'] == 2
        assert c.last_status['valid_coordinates'] == 2
        assert c.last_status['fresh_vehicles'] == 0
        assert c.last_status['stale_vehicles'] == 2
        assert c.last_status['rejected_stale'] == 2
        assert c.last_status['rendered_vehicles'] == 0
        assert c.last_status['error'] is None
        assert snap_stale['v'] == []
        inspected = c.get_vehicles_payload(include_stale=True)
        assert len(inspected['v']) == 2
        assert all('s' in r[6] for r in inspected['v'])

        # 3. Old cached response on disk (> DELAYED_THRESHOLD_S) rejected by FallbackProvider
        old_cache = os.path.join(tmp, 'live', 'old_cache.json')
        json.dump({'t': now_t - 3600, 'v': [['MH12OC1', '6', 18.52, 73.85, 0, now_t - 3600, '', []]]}, open(old_cache, 'w'))
        assert FallbackProvider(old_cache).get_vehicle_positions() is None

        # 4 & 5. Missing vehicle timestamp -> UNKNOWN freshness (never uses time.time()); Invalid coords rejected
        c._normalize_and_enrich({
            't': now_t,
            'v': [
                ['MH12NOTS', '6', 18.5204, 73.8567, 90, None, '', []],
                ['MH12EMPTY', '6', 18.5204, 73.8567, 90, '', '', []],
                ['KA01BLR', '6', 12.9716, 77.5946, 90, now_t - 5, '', []],  # Bengaluru rejected!
                ['BADLAT', '6', 'not_a_float', 73.85, 0, now_t - 5, '', []],
            ],
        }, 'unit_missing', write_disk=False)
        assert c.last_status['records_received'] == 4
        assert c.last_status['valid_coordinates'] == 2
        assert c.last_status['unknown_freshness_vehicles'] == 2
        assert c.last_status['rejected_bbox'] == 1
        assert c.last_status['rejected_parse'] == 1
        assert c.last_status['fresh_vehicles'] == 0
        assert c.last_status['rendered_vehicles'] == 0
        assert c.last_status['status'] == 'offline'

        # 8. Partial vehicle updates: mix of fresh matched, fresh unmatched, stale, missing ts, Chennai out-of-bbox
        snap_part = c._normalize_and_enrich({
            't': now_t,
            'v': [
                ['MH12FR1', '6', 18.5204, 73.8567, 45, now_t - 20, 'a', []],
                ['MH12FR2', 'c:109RING', 18.5310, 73.8440, 120, now_t - 30, '', []],
                ['MH12OLD', '71', 18.6608, 73.8483, 10, now_t - 5000, '', []],
                ['MH12NOTS2', '6', 18.5100, 73.8500, 10, 0, '', []],
                ['TN01BAD', '6', 13.0827, 80.2707, 10, now_t - 10, '', []],
            ],
        }, 'unit_partial', write_disk=False)
        assert c.last_status['status'] == 'partial'
        assert c.last_status['records_received'] == 5
        assert c.last_status['valid_coordinates'] == 4
        assert c.last_status['fresh_vehicles'] == 2
        assert c.last_status['stale_vehicles'] == 1
        assert c.last_status['unknown_freshness_vehicles'] == 1
        assert c.last_status['rendered_vehicles'] == 2  # stale & unknown excluded cleanly!
        assert c.last_status['matched_vehicles'] == 1
        assert c.last_status['rejected_bbox'] == 1
        assert len(snap_part['v']) == 2

        # 6 & 7. Provider HTTP error -> offline, followed by automatic recovery to ONLINE on fresh update
        c.chartr_live_provider.disabled = True
        with patch.object(ReclaimProvider, 'get_vehicle_positions', return_value=None):
            c.reclaim_provider.last_error = 'HTTP 503 from upstream'
            c.poll_once(force=True)
            assert c.last_status['status'] == 'offline'
            assert c.last_status['rendered_vehicles'] == 0
            assert '503' in (c.last_status['error'] or '')

        fresh_payload = {'t': now_t, 'raw_count': 1, 'v': [['MH12REC1', '6', 18.5204, 73.8567, 90, now_t - 3, '', []]]}
        with patch.object(ReclaimProvider, 'get_vehicle_positions', return_value=fresh_payload), \
             patch.object(ReclaimProvider, 'fetch_aux', return_value=None):
            c.poll_once(force=True)
            assert c.last_status['status'] == 'online'
            assert c.last_status['fresh_vehicles'] == 1
            assert c.last_status['rendered_vehicles'] == 1
            assert c.last_status['error'] is None


def test_chartr_live_provider_normalization_and_live_probe():
    """Verify ChartrLiveProvider normalizes string coords, preserves timestamp honesty, and fetches live Pune buses."""
    from backend.app.providers import ChartrLiveProvider, in_pune_bbox

    prov = ChartrLiveProvider(min_poll_interval_s=0.0)
    now_t = int(time.time())

    # Unit normalization: string lat/lon, AC & near_depot flags, missing timestamp rejected from FRESH
    obs_ok = prov.normalize_vehicle({
        'id': 'MH12XX0001',
        'lat': '18.5204',
        'lon': '73.8567',
        'orientation': 135,
        'ac': 'ac',
        'near_depot': True,
        'route': '120DOWN',
        'route_id': '70',
        'timestamp': now_t - 12,
    }, now_t)
    assert obs_ok is not None
    assert obs_ok.freshness == 'FRESH'
    assert obs_ok.ac is True
    assert 'a' in obs_ok.flags and 'p' in obs_ok.flags
    assert obs_ok.bearing == 135
    assert obs_ok.route_id == '70'

    obs_nots = prov.normalize_vehicle({
        'id': 'MH12XX0002',
        'lat': '18.5300',
        'lon': '73.8500',
        'timestamp': None,
    }, now_t)
    assert obs_nots is not None
    assert obs_nots.fix_timestamp == 0
    assert obs_nots.freshness == 'UNKNOWN'

    assert prov.normalize_vehicle({'id': 'BAD', 'lat': '0', 'lon': '0', 'timestamp': now_t}, now_t) is None

    # Live integration against https://pmpml-live-web.chartr.in/api/buses
    res = prov.get_vehicle_positions()
    assert res is not None, f"ChartrLiveProvider fetch failed: {prov.last_error}"
    assert prov.last_http_status == 200
    assert prov.requires_auth is False
    obs_list = res['observations']
    assert len(obs_list) > 100
    fresh = [o for o in obs_list if o.freshness == 'FRESH']
    assert len(fresh) > 50
    assert all(in_pune_bbox(o.lat, o.lon) for o in obs_list)

    with tempfile.TemporaryDirectory() as tmp:
        c = pune_live_collector.PuneLiveCollector(
            data_dir=os.path.join(ROOT, 'web', 'data'),
            live_dir=os.path.join(tmp, 'live'),
            archive_dir=os.path.join(tmp, 'arch'),
            offline_mode=False,
        )
        snap = c.poll_once(force=True)
        assert c.last_status['provider'] == 'chartr_live_web'
        assert c.last_status['status'] in ('online', 'partial')
        assert c.last_status['fresh_vehicles'] > 50
        assert c.last_status['matched_vehicles'] > 50
        assert c.last_status['rendered_vehicles'] > 50
        assert len(snap['v']) == c.last_status['rendered_vehicles']


def test_audit_fixes_infosys_proximity_bounds_and_security_headers():
    """Verify IT park landmark accuracy, opposite-bay stop dedup, external bounds rejection, and security headers."""
    from fastapi.testclient import TestClient
    import serve_pune

    client = TestClient(serve_pune.app)

    # 1. External city query rejected cleanly before geocoding Pune streets
    r_lon = client.get('/api/geocoding/search', params={'q': 'London'})
    assert r_lon.status_code == 200
    assert r_lon.json()['results'] == []
    assert r_lon.json().get('outside_service_area') is True

    # 2. Out-of-bounds coordinates rejected in journey planner
    r_mum = client.post('/api/journey/plan', json={
        'origin': {'lat': 19.0760, 'lon': 72.8777, 'name': 'Mumbai'},
        'destination': {'lat': 18.5289, 'lon': 73.8744, 'name': 'Pune Station'},
    })
    assert r_mum.status_code == 200
    assert r_mum.json()['journeys'] == []
    assert r_mum.json().get('routing_engine') == 'bounds_rejected'

    # 3. Infosys Hinjawadi Phase 2 aligns closely with Infosys Phase 2 GTFS stop without duplicate Wipro bay entries
    r_inf = client.get('/api/geocoding/search', params={'q': 'Infosys'})
    top = r_inf.json()['results'][0]
    assert 'Infosys' in top['name']
    nb = client.get('/api/places/nearby-stops', params={'lat': top['lat'], 'lon': top['lon'], 'limit': 5}).json()
    stops = nb.get('stops') or []
    assert stops and 'Infosys' in stops[0]['stop_name']
    assert stops[0]['straight_m'] < 100
    stop_names = [s['stop_name'] for s in stops]
    assert len(stop_names) == len(set(stop_names))

    # 4. Security headers present on responses
    r_ping = client.get('/ping')
    assert r_ping.status_code == 200
    assert r_ping.headers.get('X-Content-Type-Options') == 'nosniff'
    assert r_ping.headers.get('X-Frame-Options') == 'SAMEORIGIN'


def test_map_config_and_honest_traffic_endpoints():
    """Verify Google-style layer backend config never leaks secrets and reports traffic honestly."""
    from fastapi.testclient import TestClient
    import serve_pune

    client = TestClient(serve_pune.app)
    r_cfg = client.get('/api/map/config')
    assert r_cfg.status_code == 200
    cfg = r_cfg.json()
    assert 'satellite' in cfg and 'traffic' in cfg
    assert cfg['satellite']['tile_url']
    assert 'GEMINI' not in json.dumps(cfg)

    r_tf = client.get('/api/map/traffic-status')
    assert r_tf.status_code == 200
    tf = r_tf.json()
    assert tf['external_status'] in ('ONLINE', 'UNAVAILABLE')
    assert 'pmpml_observed_speeds' in tf
    if not tf['external_live_provider_configured']:
        assert tf['external_status'] == 'UNAVAILABLE'
        assert client.get('/api/tiles/traffic/12/2888/1825').status_code == 404


def test_root_health_endpoint_lightweight_and_side_effect_free(monkeypatch):
    """Verify GET/HEAD /health stays fast, side-effect free, and safe for repeated monitor polls."""
    import datetime as dt
    import logging
    from fastapi.testclient import TestClient
    import serve_pune

    app = serve_pune.create_app(offline_mode=True, enable_bg_poll=False)
    called = {'poll': 0, 'plan': 0, 'geo': 0, 'gemini': 0}

    monkeypatch.setattr(app.state.collector, 'poll_once', lambda *a, **kw: called.__setitem__('poll', called['poll'] + 1))
    monkeypatch.setattr(app.state.places, 'plan_journey', lambda *a, **kw: called.__setitem__('plan', called['plan'] + 1))
    monkeypatch.setattr(app.state.places, 'geocode', lambda *a, **kw: called.__setitem__('geo', called['geo'] + 1))
    monkeypatch.setattr(app.state.ai_assistant.gemini, 'health_summary', lambda *a, **kw: called.__setitem__('gemini', called['gemini'] + 1))

    client = TestClient(app)
    timestamps = []
    for _ in range(10):
        resp = client.get('/health', follow_redirects=False)
        assert resp.status_code == 200
        assert resp.headers.get('cache-control') == 'no-store'
        assert resp.headers.get('X-Content-Type-Options') == 'nosniff'
        body = resp.json()
        assert body['application'] == 'PuneBus'
        assert body['status'] == 'healthy'
        ts = body['timestamp']
        parsed = dt.datetime.fromisoformat(ts.replace('Z', '+00:00'))
        assert parsed.tzinfo is not None
        timestamps.append(ts)

        head_resp = client.head('/health', follow_redirects=False)
        assert head_resp.status_code == 200
        assert head_resp.headers.get('cache-control') == 'no-store'

    assert called == {'poll': 0, 'plan': 0, 'geo': 0, 'gemini': 0}

    # Verify log filter suppresses 200 GET/HEAD /health noise while passing 500 or other routes
    flt = serve_pune._HealthAccessLogFilter()
    rec_get_ok = logging.LogRecord('uvicorn.access', logging.INFO, '', 0, '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1', 'GET', '/health', '1.1', 200), None)
    rec_head_ok = logging.LogRecord('uvicorn.access', logging.INFO, '', 0, '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1', 'HEAD', '/health', '1.1', 200), None)
    rec_err = logging.LogRecord('uvicorn.access', logging.INFO, '', 0, '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1', 'GET', '/health', '1.1', 503), None)
    rec_other = logging.LogRecord('uvicorn.access', logging.INFO, '', 0, '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1', 'GET', '/api/live/status', '1.1', 200), None)
    assert flt.filter(rec_get_ok) is False
    assert flt.filter(rec_head_ok) is False
    assert flt.filter(rec_err) is True
    assert flt.filter(rec_other) is True


def test_journey_plan_preserves_gtfs_road_and_metro_geometry_and_transfers():
    """Ensure fallback GTFS router attaches sliced road/metro coords, intermediate stops, and transfer points."""
    from fastapi.testclient import TestClient
    import serve_pune

    app = serve_pune.create_app(offline_mode=True, enable_bg_poll=False)
    client = TestClient(app)

    r = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5018, 'lon': 73.8636, 'name': 'Swargate Bus Stand'},
        'destination': {'lat': 18.5570, 'lon': 73.9086, 'name': 'Ramwadi Metro Station'},
        'departure_time': '09:00',
        'sort_by': 'fastest',
    })
    assert r.status_code == 200
    js = r.json()['journeys']
    assert len(js) >= 5

    bus_js = [j for j in js if 'BUS' in (j.get('modes_used') or [])]
    metro_js = [j for j in js if 'METRO' in (j.get('modes_used') or [])]
    assert bus_js, 'Expected at least one PMPML bus journey option'
    assert metro_js, 'Expected at least one Pune Metro journey option'

    first_bus_leg = next(l for l in bus_js[0]['legs'] if l['mode'] == 'BUS')
    assert len(first_bus_leg['coords']) > 5, 'Bus leg should contain sliced GTFS street polyline'
    assert len(first_bus_leg.get('intermediate_stops') or []) >= 1

    first_metro = metro_js[0]
    metro_legs = [l for l in first_metro['legs'] if l['mode'] == 'METRO']
    assert any(len(l['coords']) > 5 for l in metro_legs), 'Metro leg should use curved track polyline, not straight 2-point line'
    if first_metro.get('transfers', 0) >= 1:
        assert len(first_metro.get('transfer_points') or []) >= 1


def _build_offline_client():
    from fastapi.testclient import TestClient
    import serve_pune

    app = serve_pune.create_app(offline_mode=True, enable_bg_poll=False)
    return TestClient(app)


def test_swargate_to_sunbeam_hinjawadi_and_pune_suffix_geocoding():
    """Verify ', Pune' suffix geocoding and Swargate -> Sunbeam Infotech Hinjawadi multimodal routing."""
    client = _build_offline_client()

    for query in (
        'Swargate Bus Stand, Pune',
        'Sunbeam Infotech Hinjawadi, Pune',
        'Viman Nagar, Pune',
        'Deccan Gymkhana, Pune',
    ):
        gr = client.get('/api/geocoding/search', params={'q': query, 'limit': 5})
        assert gr.status_code == 200
        results = gr.json().get('results') or []
        assert results, f'Expected geocoding match for {query}'

    o = client.get('/api/geocoding/search', params={'q': 'Swargate Bus Stand, Pune'}).json()['results'][0]
    d = client.get('/api/geocoding/search', params={'q': 'Sunbeam Infotech Hinjawadi, Pune'}).json()['results'][0]

    r = client.post('/api/journey/plan', json={
        'origin': {'lat': o['lat'], 'lon': o['lon'], 'name': o['name']},
        'destination': {'lat': d['lat'], 'lon': d['lon'], 'name': d['name']},
        'departure_time': '09:00',
        'max_walk_distance': 1500,
        'max_transfers': 2,
        'modes': ['BUS', 'METRO', 'WALK'],
        'sort_by': 'fastest',
    })
    assert r.status_code == 200
    body = r.json()
    assert body.get('constraint_relaxed') is False
    js = body.get('journeys') or []
    assert len(js) >= 5, f'Expected multiple Swargate -> Sunbeam journeys, got {len(js)}'
    for j in js:
        assert j['walk_meters'] <= 1500
        assert j['transfers'] <= 2
        assert j['fare_status'] == 'VERIFIED'
    assert any('METRO' in (j.get('modes_used') or []) and 'BUS' in (j.get('modes_used') or []) for j in js), (
        'Expected at least one Bus + Metro multimodal itinerary on Swargate -> Sunbeam Hinjawadi'
    )


def test_multimodal_corridors_and_deccan_viman_trunk_access():
    """Verify major Pune Bus, Metro, and Bus+Metro corridors return connected GTFS journeys."""
    client = _build_offline_client()
    corridors = [
        ('Swargate -> Infosys Phase 2', (18.5018, 73.8636), (18.5934, 73.7080), True),
        ('Pune Railway Stn -> Sunbeam Hinjawadi', (18.5289, 73.8744), (18.5924, 73.7368), True),
        ('Deccan Gymkhana -> Ramwadi', (18.5158, 73.8414), (18.5570, 73.9086), False),
        ('Swargate -> Viman Nagar', (18.5018, 73.8636), (18.5679, 73.9143), False),
        ('Deccan Gymkhana -> Viman Nagar', (18.5158, 73.8414), (18.5679, 73.9143), True),
        ('Shivajinagar -> Sunbeam Hinjawadi', (18.5308, 73.8475), (18.5924, 73.7368), False),
        ('Pune Railway Stn -> Swargate', (18.5289, 73.8744), (18.5018, 73.8636), False),
    ]
    for label, orig, dest, expect_metro_mix in corridors:
        r = client.post('/api/journey/plan', json={
            'origin': {'lat': orig[0], 'lon': orig[1], 'name': label.split(' -> ')[0]},
            'destination': {'lat': dest[0], 'lon': dest[1], 'name': label.split(' -> ')[1]},
            'departure_time': '09:00',
            'max_walk_distance': 1500,
            'max_transfers': 2,
            'modes': ['BUS', 'METRO', 'WALK'],
        })
        assert r.status_code == 200
        js = r.json().get('journeys') or []
        assert js, f'Corridor {label} returned no journeys: {r.json().get("message")}'
        if expect_metro_mix:
            assert any('METRO' in (j.get('modes_used') or []) for j in js), f'Expected Metro option on {label}'


def test_mode_filtering_exclusion_and_honest_diagnostics():
    """Ensure mode selections strictly exclude deselected modes and emit actionable errors when unconnected."""
    client = _build_offline_client()

    # Bus + Walk only must exclude Metro legs
    r_bus = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5018, 'lon': 73.8636, 'name': 'Swargate'},
        'destination': {'lat': 18.5924, 'lon': 73.7368, 'name': 'Sunbeam Hinjawadi'},
        'departure_time': '09:00',
        'max_walk_distance': 1500,
        'max_transfers': 2,
        'modes': ['BUS', 'WALK'],
    })
    assert r_bus.status_code == 200
    b_js = r_bus.json().get('journeys') or []
    assert b_js
    for j in b_js:
        assert all(l['mode'] != 'METRO' for l in j['legs'])

    # Metro + Walk only to Hinjawadi must NOT fabricate bus legs or Metro teleportation
    r_metro = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5018, 'lon': 73.8636, 'name': 'Swargate'},
        'destination': {'lat': 18.5924, 'lon': 73.7368, 'name': 'Sunbeam Hinjawadi'},
        'departure_time': '09:00',
        'max_walk_distance': 1500,
        'max_transfers': 2,
        'modes': ['METRO', 'WALK'],
    })
    assert r_metro.status_code == 200
    m_body = r_metro.json()
    assert m_body['journeys'] == []
    assert m_body.get('failure_code') == 'NO_CONNECTED_ROUTE_FOR_MODES'
    assert m_body.get('suggested_actions')

    # Walk-only returns a pedestrian itinerary
    r_walk = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5158, 'lon': 73.8414, 'name': 'Deccan'},
        'destination': {'lat': 18.5268, 'lon': 73.8573, 'name': 'Civil Court'},
        'modes': ['WALK'],
    })
    assert r_walk.status_code == 200
    w_js = r_walk.json().get('journeys') or []
    assert len(w_js) == 1
    assert w_js[0]['modes_used'] == ['WALK']


def test_constraint_relaxation_labels_late_night_and_arrive_by():
    """Verify explicit walk/transfer relaxation flags, late-night coverage check, and arrive_by planning."""
    client = _build_offline_client()

    # Tight walking limit (150 m) triggers explicit WALK_LIMIT_TOO_RESTRICTIVE relaxation
    r_tight_walk = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5018, 'lon': 73.8636, 'name': 'Swargate'},
        'destination': {'lat': 18.5924, 'lon': 73.7368, 'name': 'Sunbeam Hinjawadi'},
        'departure_time': '09:00',
        'max_walk_distance': 150,
        'max_transfers': 2,
        'modes': ['BUS', 'METRO', 'WALK'],
    })
    assert r_tight_walk.status_code == 200
    tw = r_tight_walk.json()
    assert tw.get('constraint_relaxed') is True
    assert tw.get('failure_code') == 'WALK_LIMIT_TOO_RESTRICTIVE'
    assert tw.get('journeys') and all(j.get('exceeds_max_walk') for j in tw['journeys'])

    # Direct-only (max_transfers=0) inside 1.5km walk relaxes transfers before expanding walk radius
    r_direct = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5018, 'lon': 73.8636, 'name': 'Swargate'},
        'destination': {'lat': 18.5924, 'lon': 73.7368, 'name': 'Sunbeam Hinjawadi'},
        'departure_time': '09:00',
        'max_walk_distance': 1500,
        'max_transfers': 0,
        'modes': ['BUS', 'METRO', 'WALK'],
    })
    assert r_direct.status_code == 200
    dr = r_direct.json()
    assert dr.get('constraint_relaxed') is True
    assert dr.get('failure_code') == 'MAX_TRANSFERS_EXCEEDED'
    assert dr.get('journeys') and all(j.get('exceeds_max_transfers') for j in dr['journeys'])

    # Late-night Metro request (02:00 AM) reports NO_SCHEDULED_SERVICES instead of generic error
    r_night = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5158, 'lon': 73.8414, 'name': 'Deccan'},
        'destination': {'lat': 18.5570, 'lon': 73.9086, 'name': 'Ramwadi'},
        'departure_time': '02:00',
        'max_walk_distance': 1500,
        'max_transfers': 2,
        'modes': ['METRO', 'WALK'],
    })
    assert r_night.status_code == 200
    ng = r_night.json()
    assert ng['journeys'] == []
    assert ng.get('failure_code') == 'NO_SCHEDULED_SERVICES'
    assert any(a.get('departure_time') == '09:00' for a in (ng.get('suggested_actions') or []))

    # Arrive-by 09:30 finds earlier departures reaching destination on time
    r_arr = client.post('/api/journey/plan', json={
        'origin': {'lat': 18.5018, 'lon': 73.8636, 'name': 'Swargate'},
        'destination': {'lat': 18.5924, 'lon': 73.7368, 'name': 'Sunbeam Hinjawadi'},
        'departure_time': '09:30',
        'arrive_by': True,
        'max_walk_distance': 1500,
        'max_transfers': 2,
        'modes': ['BUS', 'METRO', 'WALK'],
    })
    assert r_arr.status_code == 200
    assert r_arr.json().get('journeys')


def test_audit_coordinate_validation_and_db_redirect():
    """Verify invalid/NaN/out-of-range coordinates return 400 and legacy /db/ redirects to PuneBus."""
    client = TestClient(serve_pune.create_app(offline_mode=True, enable_bg_poll=False))

    assert client.get('/api/places/nearby-stops?lat=nan&lon=73.86').status_code == 400
    assert client.get('/api/places/nearby-stops?lat=999&lon=999').status_code == 400
    assert client.get('/api/walk/route?from_lat=nan&from_lon=73.86&to_lat=18.5&to_lon=73.86').status_code == 400
    assert client.get('/api/walk/route?from_lat=99&from_lon=73.86&to_lat=18.5&to_lon=73.86').status_code == 400
    assert client.get('/api/tiles/traffic/12/999999/1').status_code == 400

    for path in ('/db', '/db/'):
        r_db = client.get(path, follow_redirects=False)
        assert r_db.status_code == 307
        assert r_db.headers.get('location') == '/#live'

    r_deep = client.get('/r/100?w=100%20test', follow_redirects=False)
    assert r_deep.status_code == 307
    assert '%20' in (r_deep.headers.get('location') or '')


def test_audit_chartr_stale_and_collector_preservation():
    """Verify ChartrLiveProvider marks stale feeds inactive and collector preserves honest stale status."""
    from backend.app.providers.base_provider import BaseLiveProvider, VehicleObservation
    from backend.app.providers.chartr_live_provider import ChartrLiveProvider

    stale_ts = int(time.time()) - 7200
    prov = ChartrLiveProvider(url='https://example.invalid/buses')
    prov._fetch_raw_json = lambda: [
        {
            'id': 'MH12TR0001',
            'route': '100 UP',
            'lat': 18.5204,
            'lon': 73.8567,
            'speed': 15.0,
            'bearing': 90,
            'timestamp': stale_ts,
        }
    ]
    res = prov.get_vehicle_positions()
    assert res is not None and len(res['observations']) == 1
    assert prov.active is False
    assert prov.last_error and 'aged' in prov.last_error

    class _SecondaryDownProvider(BaseLiveProvider):
        name = 'secondary_down'
        requires_auth = False

        def is_configured(self) -> bool:
            return True

        def get_vehicle_positions(self):
            self.active = False
            self.last_error = 'HTTP 503'
            return None

        def get_trip_updates(self):
            return None

        def normalize_vehicle(self, raw_rec, now_epoch):
            return None

    with tempfile.TemporaryDirectory() as tmpdir:
        live_d = os.path.join(tmpdir, 'live')
        arch_d = os.path.join(tmpdir, 'archive')
        os.makedirs(live_d, exist_ok=True)
        os.makedirs(arch_d, exist_ok=True)
        col = pune_live_collector.PuneLiveCollector(
            data_dir=os.path.join(ROOT, 'web', 'data'),
            live_dir=live_d,
            archive_dir=arch_d,
            offline_mode=False,
        )
        col.providers = [prov, _SecondaryDownProvider()]
        snap = col.poll_once(force=True)
        assert snap['status'] == 'stale'
        assert col.last_status['status'] == 'stale'
        assert col.last_status['stale_vehicles'] >= 1


def test_audit_raptor_cache_and_binary_search():
    """Verify thread-safe graph cache reuse across instances and bisect trip lookup parity."""
    import pune_gtfs_raptor

    db_p = os.path.join(ROOT, 'data', 'pune_transit.db')
    r1 = pune_gtfs_raptor.PuneGtfsRaptor(ROOT, db_p)
    r2 = pune_gtfs_raptor.PuneGtfsRaptor(ROOT, db_p)
    r1.ensure_built()
    r2.ensure_built()
    assert r1.patterns is r2.patterns
    assert r1.stops is r2.stops
    sample_pat = next(p for p in r1.patterns if len(p['trips']) >= 4)
    dep_sample = sample_pat['trips'][1][1][0]
    found = r1._earliest_trip_at(sample_pat, 0, dep_sample)
    assert found is not None and found[1][0] == dep_sample


def test_uptime_archive_cap_and_async_health():
    """Verify archive disk cap prunes oldest daily logs while preserving active today logs and async /health."""
    import inspect

    with tempfile.TemporaryDirectory() as tmpdir:
        live_d = os.path.join(tmpdir, 'live')
        arch_d = os.path.join(tmpdir, 'archive')
        os.makedirs(live_d, exist_ok=True)
        os.makedirs(arch_d, exist_ok=True)
        col = pune_live_collector.PuneLiveCollector(
            data_dir=os.path.join(ROOT, 'web', 'data'),
            live_dir=live_d,
            archive_dir=arch_d,
            offline_mode=True,
        )
        old_day = (pune_live_collector.dt.datetime.now(pune_live_collector.IST).date() - pune_live_collector.dt.timedelta(days=3)).strftime('%Y-%m-%d')
        old_obs = os.path.join(arch_d, f'obs-{old_day}.jsonl')
        with open(old_obs, 'wb') as fh:
            fh.write(b'x' * (5 * 1024 * 1024))
        col._append_archive([{'t': int(time.time()), 'reg': 'MH12TEST'}], [], max_archive_mb=4)
        assert not os.path.exists(old_obs), 'Expected old oversized archive log to be evicted under max_archive_mb'
        today_day = pune_live_collector.dt.datetime.now(pune_live_collector.IST).strftime('%Y-%m-%d')
        assert os.path.exists(os.path.join(arch_d, f'obs-{today_day}.jsonl'))

    app = serve_pune.create_app(offline_mode=True, enable_bg_poll=False)
    health_route = next(r for r in app.routes if getattr(r, 'path', None) == '/health')
    assert inspect.iscoroutinefunction(health_route.endpoint)
    client = TestClient(app)
    r = client.get('/health')
    assert r.status_code == 200
    assert r.json()['application'] == 'PuneBus'
    assert r.json()['status'] == 'healthy'
    assert r.json()['timestamp'].endswith('Z')



