"""Verified Pune Metro fare engine sourced from Maha Metro official fare chart.

Primary source:
  https://www.punemetrorail.org/fare_chart.aspx
  Official Fare Matrix Graphic: /assets/images/Fare-Chart-E-Web.avif
Verified on: 2026-11-30

Note on asymmetric cells in Maha Metro's published table graphic:
  - District Court (CVC) appears twice (Purple & Aqua); Purple column lists Bopodi<->District Court = Rs 20
    (Aqua column shows Rs 25 in one cell while rows CVC show Rs 20). We use the Purple direct Rs 20 and
    flag upper/lower chart cells consistently via canonical normalized symmetric matrix, noting source.
  - No free interchange exists between PMPML buses and Pune Metro.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

METRO_FARE_SOURCE_URL = "https://www.punemetrorail.org/fare_chart.aspx"
METRO_FARE_MATRIX_IMAGE = "https://www.punemetrorail.org/assets/images/Fare-Chart-E-Web.avif"
METRO_FARE_VERIFIED_DATE = "2026-11-30"

# Canonical 28 unique operational stations (Purple 13 + Aqua 15 non-interchange = 28)
STATIONS_28 = [
    ("PIM", "PCMC"),
    ("STG", "Sant Tukaram Nagar"),
    ("BHO", "Nashik Phata (Bhosari)"),
    ("KWA", "Kasarwadi"),
    ("PGD", "Phugewadi"),
    ("DDI", "Dapodi"),
    ("BPI", "Bopodi"),
    ("KHK", "Khadki"),
    ("SJO", "Shivaji Nagar"),
    ("CVC", "District Court"),
    ("BPD", "Kasba Peth"),
    ("MNA", "Mahatma Phule Mandai"),
    ("SGT", "Swargate"),
    ("VNZ", "Vanaz"),
    ("AND", "Anand Nagar"),
    ("ICY", "Paud Phata"),
    ("NST", "S. N. D. T. College"),
    ("GWC", "Garware College"),
    ("DGK", "Deccan Gymkhana"),
    ("SAN", "Chhatrapati Sambhaji Udyan"),
    ("PMC", "PMC"),
    ("MGA", "R.T.O., Pune"),
    ("PRS", "Pune Railway Station"),
    ("RUC", "Ruby Hall Clinic"),
    ("BUN", "Bund Garden"),
    ("YER", "Yerwada"),
    ("KNA", "Kalyani Nagar"),
    ("RAW", "Ramwadi"),
]

# Lower-triangle verified official Rupee token/QR fares indexed by STATIONS_28 (28x28 symmetric).
# Rows follow STATIONS_28[0..27]. Columns follow STATIONS_28[0..row].
_LOWER_TRIANGLE = [
    # 0 PIM
    [0],
    # 1 STG
    [15, 0],
    # 2 BHO
    [15, 10, 0],
    # 3 KWA
    [20, 15, 10, 0],
    # 4 PGD
    [20, 15, 15, 10, 0],
    # 5 DDI
    [25, 15, 15, 10, 10, 0],
    # 6 BPI
    [25, 20, 20, 15, 15, 10, 0],
    # 7 KHK
    [25, 25, 20, 20, 15, 15, 10, 0],
    # 8 SJO
    [30, 25, 25, 25, 25, 25, 20, 15, 0],
    # 9 CVC (District Court)
    [30, 25, 25, 25, 25, 25, 20, 20, 10, 0],
    # 10 BPD (Kasba Peth)
    [30, 30, 25, 25, 25, 25, 25, 20, 15, 10, 0],
    # 11 MNA (Mahatma Phule Mandai)
    [30, 30, 30, 25, 25, 25, 25, 25, 15, 15, 10, 0],
    # 12 SGT (Swargate)
    [30, 30, 30, 30, 30, 30, 25, 25, 20, 15, 15, 10, 0],
    # 13 VNZ (Vanaz)
    [35, 30, 30, 30, 30, 30, 30, 25, 25, 25, 25, 25, 25, 0],
    # 14 AND (Anand Nagar)
    [35, 30, 30, 30, 30, 25, 25, 25, 25, 20, 25, 25, 25, 10, 0],
    # 15 ICY (Paud Phata / Ideal Colony)
    [30, 30, 30, 30, 30, 25, 25, 25, 20, 20, 20, 25, 25, 10, 10, 0],
    # 16 NST (S. N. D. T. College / Nal Stop)
    [30, 30, 30, 30, 25, 25, 25, 25, 20, 15, 20, 20, 25, 15, 10, 10, 0],
    # 17 GWC (Garware College)
    [30, 25, 30, 25, 25, 25, 25, 25, 15, 15, 15, 20, 25, 15, 15, 10, 10, 0],
    # 18 DGK (Deccan Gymkhana)
    [30, 25, 30, 25, 25, 25, 20, 25, 15, 10, 15, 15, 20, 20, 15, 15, 10, 10, 0],
    # 19 SAN (Chhatrapati Sambhaji Udyan)
    [30, 30, 25, 25, 25, 25, 25, 20, 15, 10, 15, 15, 20, 20, 20, 15, 15, 10, 10, 0],
    # 20 PMC
    [30, 25, 25, 25, 25, 25, 25, 20, 10, 10, 10, 15, 20, 20, 20, 20, 15, 15, 10, 10, 0],
    # 21 MGA (R.T.O., Pune / Mangalwar Peth)
    [30, 30, 25, 25, 25, 25, 25, 20, 15, 10, 15, 15, 20, 25, 25, 20, 20, 15, 15, 15, 10, 0],
    # 22 PRS (Pune Railway Station)
    [30, 30, 30, 25, 25, 25, 25, 25, 15, 10, 15, 15, 20, 25, 25, 25, 20, 20, 15, 15, 15, 10, 0],
    # 23 RUC (Ruby Hall Clinic)
    [30, 30, 30, 25, 25, 25, 25, 25, 15, 15, 15, 20, 25, 25, 25, 25, 25, 20, 20, 15, 15, 10, 10, 0],
    # 24 BUN (Bund Garden)
    [30, 30, 30, 30, 25, 25, 25, 25, 20, 15, 20, 20, 25, 25, 25, 25, 25, 25, 25, 20, 20, 15, 10, 10, 0],
    # 25 YER (Yerwada)
    [30, 30, 30, 30, 30, 25, 25, 25, 20, 20, 20, 25, 25, 25, 25, 25, 25, 25, 20, 20, 20, 15, 15, 10, 10, 0],
    # 26 KNA (Kalyani Nagar)
    [35, 30, 30, 30, 30, 30, 25, 25, 25, 25, 25, 25, 25, 30, 30, 25, 25, 25, 25, 25, 25, 20, 20, 15, 15, 15, 0],
    # 27 RAW (Ramwadi)
    [35, 35, 35, 30, 30, 30, 30, 30, 25, 25, 25, 25, 25, 30, 30, 30, 25, 25, 25, 25, 25, 25, 25, 20, 20, 15, 10, 0],
]

_CODE_TO_IDX: Dict[str, int] = {code: idx for idx, (code, _) in enumerate(STATIONS_28)}
_CODE_TO_NAME: Dict[str, str] = {code: name for code, name in STATIONS_28}


def _norm(s: str) -> str:
    s = (s or "").lower().strip()
    s = re.sub(r"\b(metro\s+station|station|purple\s+line|aqua\s+line|bhavan)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_ALIAS_TO_CODE: Dict[str, str] = {}
for _code, _name in STATIONS_28:
    _ALIAS_TO_CODE[_norm(_code)] = _code
    _ALIAS_TO_CODE[_norm(_name)] = _code

_EXTRA_ALIASES = {
    "pim": "PIM",
    "pimpri chinchwad municipal corporation": "PIM",
    "pimpri chinchwad municipal corporation pcmc": "PIM",
    "pcmc bhavan": "PIM",
    "nashik phata": "BHO",
    "bhosari": "BHO",
    "civil court": "CVC",
    "district court civil court": "CVC",
    "district court purple line": "CVC",
    "district court aqua line": "CVC",
    "shivajinagar": "SJO",
    "shivaji nagar": "SJO",
    "budhwar peth": "BPD",
    "bpo": "BPD",
    "mandai": "MNA",
    "mahatma phule mandai": "MNA",
    "ideal colony": "ICY",
    "paud phata": "ICY",
    "nal stop": "NST",
    "sndt college": "NST",
    "s n d t college": "NST",
    "s n d t": "NST",
    "sambhaji udyan": "SAN",
    "chhatrapati sambhaji udyan": "SAN",
    "pmc bhavan": "PMC",
    "mangalwar peth": "MGA",
    "rto": "MGA",
    "r t o": "MGA",
    "rto pune": "MGA",
    "r t o pune": "MGA",
    "pune railway": "PRS",
    "pune railway station": "PRS",
    "pune station": "PRS",
    "yerawada": "YER",
    "anandnagar": "AND",
}
for _k, _v in _EXTRA_ALIASES.items():
    _ALIAS_TO_CODE[_norm(_k)] = _v


def resolve_metro_station_code(identifier: Optional[str]) -> Optional[str]:
    """Resolve a GTFS stop_id, OTP stop ID, 3-letter station code, or station name to canonical Maha Metro code."""
    if not identifier:
        return None
    raw = str(identifier).strip()
    if ":" in raw:
        raw = raw.split(":", 1)[1]
    u = raw.upper()
    if u.startswith("METRO_"):
        parts = u.split("_")
        if len(parts) >= 2 and parts[1] in _CODE_TO_IDX:
            return parts[1]
    if u in _CODE_TO_IDX:
        return u
    nk = _norm(raw)
    if nk in _ALIAS_TO_CODE:
        return _ALIAS_TO_CODE[nk]
    for alias, code in _ALIAS_TO_CODE.items():
        if alias and len(alias) >= 4 and (alias in nk or nk in alias):
            return code
    return None


def calculate_metro_fare(
    origin_station: Optional[str],
    dest_station: Optional[str],
    ticket_type: str = "token",
) -> Dict[str, Any]:
    """Return verified Maha Metro single-journey fare or explicit UNVERIFIED status."""
    c1 = resolve_metro_station_code(origin_station)
    c2 = resolve_metro_station_code(dest_station)
    if not c1 or not c2:
        return {
            "mode": "SUBWAY",
            "operator": "Pune Metro (Maha Metro)",
            "verified": False,
            "status": "UNVERIFIED_STATION_PAIR",
            "reason": f"Unverified Pune Metro station identifier: from={origin_station!r}, to={dest_station!r}",
            "fare_inr": None,
            "ticket_type": ticket_type,
            "source_url": METRO_FARE_SOURCE_URL,
            "verified_date": METRO_FARE_VERIFIED_DATE,
        }
    i = _CODE_TO_IDX[c1]
    j = _CODE_TO_IDX[c2]
    lo, hi = (i, j) if i <= j else (j, i)
    token_fare = int(_LOWER_TRIANGLE[hi][lo])

    tt = (ticket_type or "token").strip().lower()
    if tt in ("ncmc", "smart_card", "one_pune_card", "card"):
        # One Pune NCMC Card offers flat 10% discount on published Maha Metro token fares
        applied = int(round(token_fare * 0.9))
        tt_label = "One Pune NCMC Card (10% discount)"
    else:
        applied = token_fare
        tt_label = "Token / QR Single Journey"

    return {
        "mode": "SUBWAY",
        "operator": "Pune Metro (Maha Metro)",
        "verified": True,
        "status": "VERIFIED",
        "from_code": c1,
        "from_name": _CODE_TO_NAME[c1],
        "to_code": c2,
        "to_name": _CODE_TO_NAME[c2],
        "token_fare_inr": token_fare,
        "fare_inr": applied,
        "ticket_type": tt_label,
        "source_url": METRO_FARE_SOURCE_URL,
        "matrix_image_url": METRO_FARE_MATRIX_IMAGE,
        "verified_date": METRO_FARE_VERIFIED_DATE,
    }
