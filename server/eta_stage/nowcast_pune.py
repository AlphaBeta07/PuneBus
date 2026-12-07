#!/usr/bin/env python3
"""Stage 1-2 Physics Nowcast & Historical Speed Aggregation for Pune PMPML.

Direct adaptation of `bus-eta/serve/nowcast.py` and `mtc-bus-map/server/nowcast.py`.
- Stage 1-2 (ACTIVE): Empirical stop-to-stop segment speeds + stop dwell medians
  aggregated from local Pune GPS archives (`model.json` / `speeds.json`), falling
  back transparently to calibrated city-wide defaults (`CITY_SPEED_MPS = 5.5`,
  `CITY_DWELL_S = 14.0`).
- Stage 3-4 (GATED): LightGBM/XGBoost log-ratio residual training + conformal
  prediction bands remain strictly gated until >= 7 distinct days of verified
  Pune GPS archives exist and pass walk-forward causal evaluation. Chennai
  weights (`bus-eta/models/`) are NEVER applied to Pune.
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import math
import os
import time
from typing import Any, Dict, List, Optional, Tuple

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DEFAULT_SPEED_MPS = 5.5   # 19.8 km/h conservative urban bus running baseline
DEFAULT_DWELL_S = 14.0
DEFAULT_P_STOP = 0.55
MIN_N = 5


class PuneNowcastModel:
    """Physics segment-by-segment ETA estimator aligned with bus-eta/serve/nowcast.py."""

    def __init__(self, model_path: Optional[str] = None, speeds_path: Optional[str] = None, dwell_path: Optional[str] = None):
        self.model_path = model_path
        self.speeds_path = speeds_path
        self.dwell_path = dwell_path
        self.seg: Dict[str, Any] = {}
        self.dwell_tbl: Dict[str, Any] = {}
        self.city_v: List[float] = [DEFAULT_SPEED_MPS] * 24
        self.city_dwell: float = DEFAULT_DWELL_S
        self.city_p_stop: float = DEFAULT_P_STOP
        self.city_now_mps: Optional[float] = None
        self.live_seg: Dict[str, float] = {}
        self.empirical_available = False
        self.reload()

    def reload(self) -> None:
        if self.model_path and os.path.exists(self.model_path):
            try:
                with open(self.model_path, encoding='utf-8') as fh:
                    m = json.load(fh)
                self.seg = m.get('seg') or {}
                self.dwell_tbl = m.get('dwell') or {}
                city = m.get('city') or {}
                if len(city.get('v') or []) == 24:
                    self.city_v = [float(x or DEFAULT_SPEED_MPS) for x in city['v']]
                self.city_dwell = float(city.get('dwell') or DEFAULT_DWELL_S)
                self.city_p_stop = float(city.get('p_stop') or DEFAULT_P_STOP)
                self.empirical_available = bool(self.seg)
            except Exception:
                pass

        if self.speeds_path and os.path.exists(self.speeds_path):
            try:
                with open(self.speeds_path, encoding='utf-8') as fh:
                    sp = json.load(fh)
                now_kmh = (sp.get('city') or {}).get('now')
                if isinstance(now_kmh, (int, float)) and now_kmh > 3:
                    self.city_now_mps = float(now_kmh) / 3.6
                for k, row in (sp.get('s') or {}).items():
                    if isinstance(row, list) and row and isinstance(row[0], (int, float)) and row[0] > 3:
                        self.live_seg[k] = max(1.5, min(18.0, float(row[0]) / 3.6))
                if self.live_seg:
                    self.empirical_available = True
            except Exception:
                pass

        if self.dwell_path and os.path.exists(self.dwell_path) and not self.dwell_tbl:
            try:
                with open(self.dwell_path, encoding='utf-8') as fh:
                    dw = json.load(fh)
                for sid, sec in (dw.get('stop') or {}).items():
                    if isinstance(sec, (int, float)) and 0 <= sec <= 300:
                        self.dwell_tbl[str(sid)] = [MIN_N, self.city_p_stop, float(sec), []]
            except Exception:
                pass

    def run_v(self, ab: str, ba: str, hour: int) -> Tuple[float, str]:
        """Expected effective speed (m/s) along stop-to-stop chord, with basis tag."""
        if ab in self.live_seg:
            return self.live_seg[ab], 'NOWCAST_LIVE_SEG'
        if ba in self.live_seg:
            return self.live_seg[ba], 'NOWCAST_LIVE_SEG'
        row = self.seg.get(ab) or self.seg.get(ba)
        if row and row[0] >= MIN_N:
            hv = row[2][hour] if len(row) > 2 and len(row[2]) > hour else -1
            if hv and hv > 1.0:
                return float(hv), 'NOWCAST_HIST_HOUR'
            return float(row[1]), 'NOWCAST_HIST_DAY'
        if self.city_now_mps is not None:
            return self.city_now_mps, 'NOWCAST_CITY_LIVE'
        return self.city_v[hour % 24], 'PHYSICS_DEFAULT'

    def dwell_s(self, stop_id: str, hour: int) -> float:
        d = self.dwell_tbl.get(str(stop_id))
        if d and d[0] >= MIN_N:
            p = float(d[1])
            hd = d[3][hour] if len(d) > 3 and len(d[3]) > hour else -1
            sec = float(hd if hd and hd > 0 else d[2])
            return p * sec
        return self.city_p_stop * self.city_dwell

    def predict_stops(
        self,
        ids: List[str],
        ds: List[int],
        s_obs: float,
        t_obs: float,
        k_next: int,
        pace: float = 1.0,
        max_stops: int = 12,
    ) -> Tuple[List[int], str]:
        """Forward integrate physics arrival times [stopIdx, dt_after_fix_s, ...]."""
        if not ids or len(ds) != len(ids) or k_next >= len(ids):
            return [], 'PHYSICS_DEFAULT'
        hour = dt.datetime.fromtimestamp(t_obs, IST).hour
        t_acc = 0.0
        here = float(s_obs)
        pace_clamped = max(0.6, min(1.6, float(pace or 1.0)))
        flat: List[int] = []
        bases = set()

        for i in range(max(1, k_next), len(ids)):
            if len(flat) >= max_stops * 2:
                break
            seg_len = max(0.0, float(ds[i]) - here)
            ab = f'{ids[i - 1]}|{ids[i]}'
            ba = f'{ids[i]}|{ids[i - 1]}'
            v, basis = self.run_v(ab, ba, hour)
            bases.add(basis)
            if seg_len > 0:
                t_acc += (seg_len / max(v * pace_clamped, 1.5))
                here = float(ds[i])
            flat.extend([i, max(5, int(round(t_acc)))])
            if i < len(ids) - 1:
                t_acc += self.dwell_s(ids[i], hour) / pace_clamped

        eta_basis = 'NOWCAST' if any(b.startswith('NOWCAST') for b in bases) else 'PHYSICS_DEFAULT'
        return flat, eta_basis


class Pace:
    """Per bus: smoothed observed pace compared to baseline expected travel time."""

    def __init__(self, alpha: float = 0.3):
        self.a = alpha
        self.p: Dict[str, float] = {}

    def update(self, reg: str, expected_s: float, actual_s: float) -> float:
        if actual_s < 15 or expected_s <= 0:
            return self.get(reg)
        r = max(0.5, min(2.0, expected_s / actual_s))
        old = self.p.get(reg, 1.0)
        self.p[reg] = old + self.a * (r - old)
        return self.p[reg]

    def get(self, reg: str) -> float:
        p = self.p.get(reg, 1.0)
        return max(0.6, min(1.6, 1.0 + (p - 1.0) * 0.8))


def check_ml_stage_readiness(archive_dir: str, min_days: int = 7, min_obs: int = 100000) -> Dict[str, Any]:
    """Check whether Stage 3-4 (Pune ML residual + conformal bands) can be trained."""
    obs_files = sorted(glob.glob(os.path.join(archive_dir, 'obs-*.jsonl*'))) if archive_dir and os.path.exists(archive_dir) else []
    spd_files = sorted(glob.glob(os.path.join(archive_dir, 'speed-*.jsonl*'))) if archive_dir and os.path.exists(archive_dir) else []
    obs_lines = 0
    for fp in obs_files:
        try:
            with open(fp, 'rb') as fh:
                obs_lines += sum(1 for _ in fh)
        except Exception:
            pass
    ready = len(obs_files) >= min_days and len(spd_files) >= min_days and obs_lines >= min_obs
    return {
        'active_stage': 'stage1_2_physics_nowcast',
        'ml_stage_ready': ready,
        'archived_days': len(obs_files),
        'archived_speed_days': len(spd_files),
        'archived_observations': obs_lines,
        'required_days': min_days,
        'required_observations': min_obs,
        'chennai_weights_applied': False,
        'note': (
            'Pune Stage 1-2 active (physics nowcast + empirical GPS segment speeds when available). '
            'Stage 3-4 LightGBM/XGBoost + conformal calibration awaits >=7 days causal Pune validation.'
        ),
    }
