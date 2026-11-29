#!/usr/bin/env python3
"""Official verified PMPML ticket fare calculator and stage rule registry.

All rules come directly from official PMPML circulars & press notes saved in
docs/FARES.md (never estimated or extrapolated):
- Revision `2025-06-01`: 11-stage distance table 0.0-80.0 km (`pmpml.org`
  Press Note, BOD Res. No. 6 / Pune RTA 75/2025, Implementation Circular 30/05/2025)
- Daily & Monthly Passes (`2025-06-01` pass circular)
- Senior Citizen (60+) 50% single-ticket concession effective `2026-11-01`
  (Implementation Circular dt. 31/10/2026)
- Airport Special, Premium AC, and single walk-up Student tickets remain
  explicitly UNVERIFIED (`fare = None`). Distances > 80.0 km return UNAVAILABLE.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
from typing import Any, Dict, List, Optional

VERIFICATION_DATE = '2026-11-27'
RULE_VERSION = '2025-06-01+2026-11-01-senior'
SENIOR_EFFECTIVE_DATE = '2026-11-01'

SOURCES = {
    'stage_table_press_note': 'https://pmpml.org/assets/media_center/1747203823ee519dc1c6ec36703096d9a608504757.pdf',
    'bod_resolution': 'https://pmpml.org/assets/media_center/1752667283c33f8d08f19270230784bbe11139240f.pdf',
    'implementation_circular': 'https://pmpml.org/assets/media_center/1748602187f2ca3bf0fe943d1dac8508bf92491765.pdf',
    'pass_circular': 'https://pmpml.org/assets/media_center/1752138114b512d643d15dfbcfebb15b63468b4850.pdf',
    'senior_concession_circular': 'https://pmpml.org/assets/media_center/1793439744d13766f4e55c3dde20c3853b76e50784.pdf',
}

# Verified 11-stage PMPML table (0.0 - 80.0 km, effective 2025-06-01)
# Tuple: (stage, min_km, max_km, adult_inr, child_inr, senior_inr_from_2026_11_01)
STAGES: List[Dict[str, Any]] = [
    {'stage': 1,  'min_km': 0.0,  'max_km': 5.0,  'adult': 10,  'child': 5,  'senior': 5},
    {'stage': 2,  'min_km': 5.0,  'max_km': 10.0, 'adult': 20,  'child': 10, 'senior': 10},
    {'stage': 3,  'min_km': 10.0, 'max_km': 15.0, 'adult': 30,  'child': 15, 'senior': 15},
    {'stage': 4,  'min_km': 15.0, 'max_km': 20.0, 'adult': 40,  'child': 20, 'senior': 20},
    {'stage': 5,  'min_km': 20.0, 'max_km': 25.0, 'adult': 50,  'child': 25, 'senior': 25},
    {'stage': 6,  'min_km': 25.0, 'max_km': 30.0, 'adult': 60,  'child': 30, 'senior': 30},
    {'stage': 7,  'min_km': 30.0, 'max_km': 40.0, 'adult': 70,  'child': 35, 'senior': 35},
    {'stage': 8,  'min_km': 40.0, 'max_km': 50.0, 'adult': 80,  'child': 40, 'senior': 40},
    {'stage': 9,  'min_km': 50.0, 'max_km': 60.0, 'adult': 90,  'child': 45, 'senior': 45},
    # Stage 10 official Press Note PDF row 10 explicitly prints ₹120 Adult / ₹60 Child.
    {'stage': 10, 'min_km': 60.0, 'max_km': 70.0, 'adult': 120, 'child': 60, 'senior': 60},
    {'stage': 11, 'min_km': 70.0, 'max_km': 80.0, 'adult': 120, 'child': 60, 'senior': 60},
]

PASSES: List[Dict[str, Any]] = [
    {'id': 'daily_city', 'name': 'City Daily Pass (PMC + PCMC)', 'price_inr': 70, 'scope': 'PMC + PCMC', 'effective_from': '2025-06-01', 'source': SOURCES['pass_circular']},
    {'id': 'daily_pmrda', 'name': 'Full Operational / PMRDA Daily Pass', 'price_inr': 150, 'scope': 'All PMPML incl. PMRDA', 'effective_from': '2025-06-01', 'source': SOURCES['pass_circular']},
    {'id': 'daily_senior', 'name': 'Senior Citizen Daily Pass (60+)', 'price_inr': 35, 'scope': 'Senior 60+ with valid ID', 'effective_from': '2026-11-01', 'source': SOURCES['senior_concession_circular']},
    {'id': 'monthly_city', 'name': 'City Monthly Pass (PMC + PCMC)', 'price_inr': 1500, 'scope': 'PMC + PCMC', 'effective_from': '2025-06-01', 'source': SOURCES['pass_circular']},
    {'id': 'monthly_pmrda', 'name': 'Full Operational Monthly Pass', 'price_inr': 2700, 'scope': 'Full PMPML area (excl. special services)', 'effective_from': '2025-06-01', 'source': SOURCES['pass_circular']},
    {'id': 'monthly_senior', 'name': 'Senior Citizen Monthly Pass (60+)', 'price_inr': 500, 'scope': 'Age 60+ with valid ID', 'effective_from': '2025-06-01', 'source': SOURCES['pass_circular']},
    {'id': 'monthly_student', 'name': 'Student Monthly Punching Pass', 'price_inr': 750, 'scope': 'Student Punching Pass', 'effective_from': '2025-06-01', 'source': SOURCES['pass_circular']},
]

VERIFIED_SERVICE_TYPES = {'ordinary', 'metro_feeder', 'night', 'pmpml'}
UNVERIFIED_SERVICE_TYPES = {'airport_special', 'ac_premium'}


def service_type_for_route(route_short_name: str, category: str = '') -> str:
    """Map PMPML route identifier cleanly without fabricating AC/special tiers."""
    sn = (route_short_name or '').strip().upper()
    cat = (category or '').strip().lower()
    if sn.startswith('AP') or 'AIRPORT' in cat:
        return 'airport_special'
    if sn.startswith('RATRANI') or cat == 'night':
        return 'night'
    if sn.startswith('METRO SHUTTLE') or 'feeder' in cat:
        return 'metro_feeder'
    return 'ordinary'


def _today_ist() -> str:
    ist = _dt.timezone(_dt.timedelta(hours=5, minutes=30))
    return _dt.datetime.now(ist).date().isoformat()


def validate_stage_table(stages: Optional[List[Dict[str, Any]]] = None) -> None:
    """Validate ascending stages and non-negative monotonic verified bounds."""
    rows = stages if stages is not None else STAGES
    if not rows:
        raise ValueError('Stage table is empty')
    prev_max = 0.0
    prev_adult = 0
    for idx, row in enumerate(rows, 1):
        if row['stage'] != idx:
            raise ValueError(f'Non-sequential stage {row["stage"]} at index {idx}')
        if row['min_km'] != prev_max or row['max_km'] <= row['min_km']:
            raise ValueError(f'Discontinuous bounds at stage {idx}')
        if row['adult'] < prev_adult or row['child'] <= 0 or row['senior'] <= 0:
            raise ValueError(f'Invalid fare monotonicity at stage {idx}')
        prev_max = row['max_km']
        prev_adult = row['adult']


def calculate_segment_fare(
    distance_km: Optional[float],
    service_type: str = 'ordinary',
    passenger_category: str = 'adult',
    as_of_date: Optional[str] = None,
    distance_basis: str = 'gtfs_transit_segment',
) -> Dict[str, Any]:
    """Compute official PMPML ticket fare from verified stage tables only."""
    as_of = as_of_date or _today_ist()
    svc = (service_type or 'ordinary').strip().lower()
    pax = (passenger_category or 'adult').strip().lower()

    base_meta = {
        'currency': 'INR',
        'service_type': svc,
        'passenger_category': pax,
        'as_of_date': as_of,
        'distance_km': round(distance_km, 2) if distance_km is not None else None,
        'distance_basis': distance_basis,
        'verification_date': VERIFICATION_DATE,
        'version': RULE_VERSION,
        'source': 'PMPML Official Tariff (pmpml.org)',
        'source_url': SOURCES['stage_table_press_note'],
        'distance_basis_note': (
            'Measured along official GTFS route geometry/stop sequence; actual ETIM '
            'conductor stage boundaries may vary near 5/10/15 km checkpoints.'
        ),
    }

    if svc in UNVERIFIED_SERVICE_TYPES or svc not in VERIFIED_SERVICE_TYPES:
        return {
            **base_meta,
            'status': 'UNVERIFIED',
            'fare': None,
            'stage': None,
            'note': 'Special/Airport/Premium AC post-June 2025 fare table not published by PMPML — confirm with conductor.',
        }

    if pax == 'student':
        return {
            **base_meta,
            'status': 'UNVERIFIED',
            'fare': None,
            'stage': None,
            'note': 'Student 50% concession applies to monthly punching passes (₹750/mo), not walk-up single tickets.',
        }

    if pax not in {'adult', 'child', 'senior_citizen'}:
        return {
            **base_meta,
            'status': 'UNVERIFIED',
            'fare': None,
            'stage': None,
            'note': f'Unsupported passenger category: {pax}',
        }

    if distance_km is None or distance_km < 0:
        return {
            **base_meta,
            'status': 'UNAVAILABLE',
            'fare': None,
            'stage': None,
            'note': 'Fare information unavailable — missing verified transit distance.',
        }

    if distance_km > 80.0:
        return {
            **base_meta,
            'status': 'UNAVAILABLE',
            'fare': None,
            'stage': None,
            'note': 'Distance exceeds the published 80.0 km PMPML single-ticket stage table — please confirm with PMPML.',
        }

    matched = None
    for row in STAGES:
        if distance_km <= row['max_km']:
            matched = row
            break
    if matched is None:
        return {**base_meta, 'status': 'UNAVAILABLE', 'fare': None, 'stage': None, 'note': 'Outside stage bounds.'}

    note = 'Official PMPML stage fare effective 2025-06-01.'
    if pax == 'adult':
        amount = matched['adult']
    elif pax == 'child':
        amount = matched['child']
        note = 'Official 50% child (3–12 yrs) concession fare.'
    else:  # senior_citizen
        if as_of >= SENIOR_EFFECTIVE_DATE:
            amount = matched['senior']
            note = 'Official 50% senior citizen (60+) concession effective 2026-11-01.'
            base_meta['source_url'] = SOURCES['senior_concession_circular']
        else:
            amount = matched['adult']
            note = 'Senior 50% ticket concession effective from 2026-11-01; adult fare applied for requested earlier date.'

    return {
        **base_meta,
        'status': 'VERIFIED',
        'fare': amount,
        'stage': matched['stage'],
        'stage_range_km': f'{matched["min_km"]:g}–{matched["max_km"]:g}',
        'note': note,
    }


def route_fare_summary(route_short_name: str, category: str, km: Optional[float]) -> Dict[str, Any]:
    """Compute verified min/max stage fare summary for an entire route direction."""
    svc = service_type_for_route(route_short_name, category)
    if svc in UNVERIFIED_SERVICE_TYPES:
        return {
            'status': 'UNVERIFIED',
            'service_type': svc,
            'min': None,
            'max': None,
            'km': round(km, 2) if km is not None else None,
            'src': SOURCES['stage_table_press_note'],
            'note': 'Special service fare unverified — confirm with PMPML',
        }
    end_res = calculate_segment_fare(km, service_type=svc, passenger_category='adult')
    if end_res['status'] != 'VERIFIED':
        return {
            'status': end_res['status'],
            'service_type': svc,
            'min': None,
            'max': None,
            'km': round(km, 2) if km is not None else None,
            'src': end_res['source_url'],
            'note': end_res['note'],
        }
    return {
        'status': 'VERIFIED',
        'service_type': svc,
        'min': STAGES[0]['adult'],
        'max': end_res['fare'],
        'stage_max': end_res['stage'],
        'km': round(km, 2) if km is not None else None,
        'src': end_res['source_url'],
        'verification_date': VERIFICATION_DATE,
        'version': RULE_VERSION,
    }


def export_official_json(out_path: str, route_summaries: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Write validated pmpml_fares_official.json consumed by frontend and API."""
    validate_stage_table()
    payload = {
        'agency': 'PMPML',
        'version': RULE_VERSION,
        'effective_from': '2025-06-01',
        'senior_effective_from': SENIOR_EFFECTIVE_DATE,
        'verification_date': VERIFICATION_DATE,
        'sources': SOURCES,
        'stages': STAGES,
        'passes': PASSES,
        'unverified_services': sorted(UNVERIFIED_SERVICE_TYPES),
        'routes': route_summaries or {},
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, out_path)
    return payload


if __name__ == '__main__':
    validate_stage_table()
    default_out = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        'web', 'data', 'pmpml_fares_official.json',
    )
    export_official_json(default_out)
    print(f'Wrote {default_out} ({len(STAGES)} verified stages, {len(PASSES)} passes)')
