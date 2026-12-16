# PMPML Official Fare Rules & Verification Record

Last verified against official PMPML sources: **2026-11-27**

---

## 1. Authoritative Sources

| Rule Set | Version | Effective From | Official Primary Source |
|---|---|---|---|
| Standard Stage Fare Revision (0–80 km) | `2025-06-01` | `2025-06-01` | [PMPML Press Note](https://pmpml.org/assets/media_center/1747203823ee519dc1c6ec36703096d9a608504757.pdf), [BOD Res. No. 6 / Pune RTA 75/2025](https://pmpml.org/assets/media_center/1752667283c33f8d08f19270230784bbe11139240f.pdf), [Implementation Circular dt. 30/05/2025](https://pmpml.org/assets/media_center/1748602187f2ca3bf0fe943d1dac8508bf92491765.pdf) |
| Official Daily & Monthly Passes | `2025-06-01` | `2025-06-01` | [PMPML Pass Revision Circular dt. 30/05/2025](https://pmpml.org/assets/media_center/1752138114b512d643d15dfbcfebb15b63468b4850.pdf) |
| Senior Citizen 50% Ticket Concession | `2026-11-01-senior` | `2026-11-01` | [PMPML Senior Concession Circular dt. 31/10/2026](https://pmpml.org/assets/media_center/1793439744d13766f4e55c3dde20c3853b76e50784.pdf) |
| Airport & Premium AC Special Services (`UNVERIFIED`) | `2025-06-01` | `2025-06-01` | Pre-2025 `pmpml.org` link (`airport_fare_table_04122020.pdf`) — post-June-2025 Airport/Premium AC matrix not published; returns `UNVERIFIED` |

---

## 2. Verified 11-Stage Ticket Table (`0.0 – 80.0 km`, effective `2025-06-01`)

Applies uniformly to `ordinary` (regular and standard AC electric buses), `metro_feeder`, and `night` (`RATRANI`) routes. Distances **exceeding 80.0 km** are outside the published chart and return `UNAVAILABLE` (`"Fare information unavailable — please confirm with PMPML."`).

| Stage | Distance (km) | Adult (INR) | Child 3–12 yrs (INR) | Senior 60+ (INR, eff. `2026-11-01`) |
|---:|---|---:|---:|---:|
| 1 | `0.0 – 5.0` | ₹10 | ₹5 | ₹5 |
| 2 | `5.1 – 10.0` | ₹20 | ₹10 | ₹10 |
| 3 | `10.1 – 15.0` | ₹30 | ₹15 | ₹15 |
| 4 | `15.1 – 20.0` | ₹40 | ₹20 | ₹20 |
| 5 | `20.1 – 25.0` | ₹50 | ₹25 | ₹25 |
| 6 | `25.1 – 30.0` | ₹60 | ₹30 | ₹30 |
| 7 | `30.1 – 40.0` | ₹70 | ₹35 | ₹35 |
| 8 | `40.1 – 50.0` | ₹80 | ₹40 | ₹40 |
| 9 | `50.1 – 60.0` | ₹90 | ₹45 | ₹45 |
| 10 | `60.1 – 70.0` | ₹120 | ₹60 | ₹60 |
| 11 | `70.1 – 80.0` | ₹120 | ₹60 | ₹60 |

> **Stage 10 Note**: The official Press Note PDF (`1747203823...pdf`) row 10 explicitly prints `₹120` (Adult) / `₹60` (Child) for `60.1–70 km`. Earlier informal summaries occasionally printed ₹100; PuneBus stores the primary circular value (`₹120`).

---

## 3. Concessions & Special Service Policy

- **Child (ages 3–12)**: Verified 50% concession matching the published two-column stage table.
- **Senior Citizen (age 60+)**: Verified 50% concession on all bus route single tickets starting `2026-11-01` (valid Aadhaar / PAN / PMPML Senior ID required). Requests evaluated with `as_of_date < 2026-11-01` fall back to adult single-ticket rules because the rule was not yet effective.
- **Student Walk-Up Single Ticket**: Official 50% student concession applies only via the Student Punching Pass, **not** walk-up single tickets -> `student` single-ticket queries return `UNVERIFIED`.
- **Airport Special (`airport_special`) & Premium AC (`ac_premium`)**: Marked `UNVERIFIED` (`fare_amount = None`) because `pmpml.org` currently publishes only a pre-2025 Airport chart and BOD Res. 6 delegated `1.5x` AC/express fares without a public route matrix. PuneBus refuses to fabricate fares and renders `"Fare information unavailable — please confirm with PMPML."`.

---

## 4. Daily & Monthly Passes (`2025-06-01` + `2026-11-01` Senior Daily)

| Pass | Scope | Price (INR) |
|---|---|---:|
| City Daily Pass (PMC + PCMC) | Unlimited PMC + PCMC bus travel for 1 calendar day | ₹70 |
| Full Operational / PMRDA Daily Pass | Unlimited PMPML network travel (incl. PMRDA) for 1 day | ₹150 |
| Senior Citizen Daily Pass (60+, eff. `2026-11-01`) | Valid with govt/PMPML senior ID | ₹35 |
| City Monthly Pass (PMC + PCMC) | Calendar month across PMC + PCMC limits | ₹1,500 |
| Full Operational Monthly Pass | Calendar month across full operational area (excl. special services) | ₹2,700 |
| Senior Citizen Monthly Pass | Age 60+ with valid ID | ₹500 |
| Student Monthly Pass | Student Punching Pass (also ₹2,000/qtr, ₹3,000/6mo, ₹5,000/yr) | ₹750 |

---

## 5. Transit Distance Measurement & Version Updates

- **Boarding-to-Alighting Segment Distance**: Calculated strictly along the ordered GTFS `route_stops` sequence and cumulative shape distance in [`server/pune_fares.py`](../server/pune_fares.py) (`distance_basis = "gtfs_transit_segment"`), never using user GPS distance, pedestrian walking distance, straight-line distance, or combined multi-transfer distance.
- **Multi-Transfer Journeys**: Each `BUS` leg is priced independently under PMPML rules (no free bus-to-bus ticket transfer) and summed; if any leg has an unverified/unavailable fare, the combined journey fare is marked accordingly rather than guessing.
- **Official Stage Boundary Disclaimer**: `bus.zip` does not ship `fare_attributes.txt` or `shape_dist_traveled`, so `distance_basis_note` explicitly explains minor ETIM conductor stage-boundary differences near 5/10/15 km cutoffs.
- **Fare Data Verification**: [`server/pune_fares.py`](../server/pune_fares.py) and `web/data/pmpml_fares_official.json` preserve the effective rule version (`2025-06-01`, `2026-11-01-senior`), verification date, source PDF URLs, and explicit `UNVERIFIED`/`UNAVAILABLE` handling.
