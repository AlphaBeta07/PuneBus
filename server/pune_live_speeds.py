#!/usr/bin/env python3
"""Aggregate Pune GPS segment speeds & stop dwells into traffic.js feeds.

Direct adaptation of `mtc-bus-map/server/live_speeds.py` for Pune PMPML.
Reads `archive/speed-YYYY-MM-DD.jsonl` and emits `live/speeds.json` ONLY when
genuine archived Pune observations exist (never fabricates traffic speeds).
"""
from __future__ import annotations

import collections
import datetime as dt
import glob
import json
import os
import statistics
import time
from typing import Any, Dict, List, Optional

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW_WINDOW_S = 3600
DAYS_LOOKBACK = 7


def _iter_speed_records(archive_dir: str, days: int = DAYS_LOOKBACK):
    today = dt.datetime.now(IST).date()
    for n in range(days - 1, -1, -1):
        day_s = (today - dt.timedelta(days=n)).isoformat()
        path = os.path.join(archive_dir, f'speed-{day_s}.jsonl')
        if not os.path.exists(path):
            continue
        with open(path, 'r', encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except Exception:
                    continue


def rebuild_speeds(archive_dir: str, route_stops_path: str, out_path: str) -> Optional[Dict[str, Any]]:
    if not os.path.exists(route_stops_path):
        return None
    with open(route_stops_path, encoding='utf-8') as fh:
        rs = json.load(fh)
    stop_ids = {code: [str(s[0]) for s in ((entry.get('d') or [{}])[0].get('s') or [])] for code, entry in rs.items()}

    now = time.time()
    cutoff_now = now - NOW_WINDOW_S
    now_city: List[float] = []
    hour_city: List[List[float]] = [[] for _ in range(24)]
    seg_now: Dict[str, List[float]] = collections.defaultdict(list)
    seg_hour: Dict[str, List[List[float]]] = collections.defaultdict(lambda: [[] for _ in range(24)])

    count = 0
    for rec in _iter_speed_records(archive_dir):
        v = float(rec.get('v') or 0)
        if not (2.0 <= v <= 75.0):
            continue
        t = int(rec.get('t') or 0)
        ids = stop_ids.get(str(rec.get('r') or ''))
        if not ids:
            continue
        i0 = int(rec.get('i0') or 0)
        i1 = int(rec.get('i1') or i0)
        hr = dt.datetime.fromtimestamp(t, IST).hour
        hour_city[hr].append(v)
        if t >= cutoff_now:
            now_city.append(v)
        count += 1
        for k in range(max(0, i0), min(len(ids) - 1, i1 + 1)):
            a, b = ids[k], ids[k + 1]
            key = f'{a}|{b}' if a < b else f'{b}|{a}'
            seg_hour[key][hr].append(v)
            if t >= cutoff_now:
                seg_now[key].append(v)

    if count == 0:
        return None

    def med(vals: List[float]) -> Optional[float]:
        return round(statistics.median(vals), 1) if vals else None

    seg_out = {}
    for key, hours in seg_hour.items():
        all_h = [v for hv in hours for v in hv]
        now_v = med(seg_now.get(key) or [])
        base_v = now_v if now_v is not None else (med(all_h) or -1)
        row = [base_v, len(seg_now.get(key) or all_h)]
        row.extend(round(statistics.median(hv), 1) if len(hv) >= 2 else -1 for hv in hours)
        seg_out[key] = row

    payload = {
        't': int(now),
        'days': DAYS_LOOKBACK,
        'now_min': NOW_WINDOW_S // 60,
        'source': 'pune_local_archive',
        'city': {
            'now': med(now_city),
            'h': [med(hv) for hv in hour_city],
        },
        's': seg_out,
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, separators=(',', ':'))
    os.replace(tmp, out_path)
    return payload
