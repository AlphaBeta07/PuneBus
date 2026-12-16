# Security Policy

## Reporting a Vulnerability

If you discover a security issue (such as credential exposure, SSRF/open redirect, XSS, or improper input validation), **please do not disclose it publicly in an issue before remediation**.

- Use **GitHub Private Vulnerability Reporting** (`Security` -> `Advisories` -> `Report a vulnerability`) if enabled on [`AlphaBeta07/PuneBus`](https://github.com/AlphaBeta07/PuneBus), or contact the repository maintainer directly.
- Please include reproduction steps, affected files or endpoints, and potential impact.

---

## Security Architecture & Built-In Controls

- **Server-Side Credential Isolation:** Third-party credentials (`GEMINI_API_KEY`, `MAPTILER_API_KEY`, `TOMTOM_API_KEY`, `HERE_API_KEY`, partner GTFS-RT/Chartr keys) are read strictly from server environment variables (`.env` is gitignored and excluded by `.dockerignore`). Tile requests are proxied server-side via `/api/tiles/satellite/{z}/{x}/{y}` and `/api/tiles/traffic/{z}/{x}/{y}`.
- **Coordinate, Tile & Bounds Validation:** All spatial APIs enforce finite WGS-84 coordinates (`_validate_coord`), bounded service areas (`PUNE_BBOX`), and valid Web Mercator tile indices (`_validate_tile_xyz`).
- **Rate Limiting & Abuse Protection:** Crowd/timing reports (`/api/report`) and AI chat requests (`/api/ai/chat`) enforce per-client rate limits with bounded memory cleanup.
- **HTTP Hardening:** Responses set `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, and `Referrer-Policy: strict-origin-when-cross-origin`, with configurable CORS via `PUNEBUS_ALLOWED_ORIGINS`.
- **Non-Root Container Execution:** Production Docker builds run as unprivileged user `appuser`.
- **HTML Escaping:** Dynamic transit names and search results rendered in the SPA are HTML-escaped (`esc()` in `web/app.js` and `web/pune_features.js`).
