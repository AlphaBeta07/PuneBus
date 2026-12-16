/* Live buses: every MTC bus MTC's own tracking (ITS) reports, moving on the map.

   Data: live/vehicles.json, rewritten every ~20 s on the server by
   mtcits_collector.py from MTC's ITS. A bus's GPS fix can be a minute or two
   old, but each bus also carries MTC's official predicted arrival at the
   stops ahead of it. A bus is therefore drawn by dead reckoning along its
   road-snapped route: from its last fix, through those predicted stop times.

   Two rules keep that honest (2026-10-20, after a field check that showed
   buses "confused about direction"):
     - a bus does not leave its fix before it has to. A bus waiting at a
       terminus for its next trip used to creep forward and then be pulled back
       by the next fix, sliding backwards on screen;
     - a bus is never drawn moving backwards. If a new fix shows the forecast
       ran ahead, the bus waits on the spot until reality catches up.
   On the archive, buses really do move along their listed working 71 % of the
   time and backwards only 1.4 %, so the route direction itself is right.

   Rendering is a WebGL custom layer, not a GeoJSON source: re-tiling a GeoJSON
   of thousands of points every frame is what made the page hot on phones.
   Positions are computed only for buses in (or near) view, the frame rate
   follows the zoom (a refresh every 2 s for the whole city, ~25 fps on a
   street), and nothing runs while the tab is hidden. Moving buses glow in
   their livery colour; AC buses carry a snowflake.

   Row (fmt 2): [reg, routeCode, lat, lon, bearing, fixEpoch, flags, [i, dt, i, dt, ...]]
   with dt seconds after the fix; older files carry [[i, etaEpoch], ...].
   i indexes ROUTE_STOPS[routeCode].d[0].s; flags a=AC e=electric l=low floor
   x=express p=premium u=waiting for its next trip,
     d=Deluxe fare class, s=small bus, w=ladies only (MTC's service type).
   An optional 9th field is the route number MTC shows on the bus.

   Loaded after app.js and buses.js; shares app.js's script scope (map,
   ROUTE_IDX, ROUTE_STOPS, openStop, selectRoute, showCard, tagHTML, $). */
'use strict';
(() => {
  const URL_ = 'api/live/vehicles', K = 111320;
  const FEEDSRC = null;
  const REPORTS = true;           // rider reports: the reports container behind /mapsv2/api
  const MOBILE = matchMedia('(pointer: coarse)').matches || (navigator.hardwareConcurrency || 8) <= 4;
  const SAVE = !!(navigator.connection && navigator.connection.saveData);
  const REDUCED_MQ = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  let CALM = REDUCED_MQ ? REDUCED_MQ.matches : false;
  const isCalm = () => CALM || Boolean(REDUCED_MQ && REDUCED_MQ.matches);
  const POLL_MS = SAVE ? 40000 : 15000;   // deltas are a few hundred bytes: phones too
  /* MTC's own service types, as its tracking names them on each bus (servicetype): Ordinary,
     LF Bus (D), Deluxe, Express, Small Bus, Ladies Only, Deluxe (EV), AC (EV), and Premium. Every
     AC bus MTC runs is electric. The collector folds the name into flags (mtcits_collector.flags_of);
     this reads them back. `m` is the bus model from the MTC Fleet Archive (/buses) that the map
     draws for the type. Ordinary buses carry the Vidiyal Payanam pink (women ride free). */
  const ST = {
    std: { name: 'Standard (Non-AC)', col: '#3e964b', lv: 'std' },
    ac:  { name: 'AC Bus',            col: '#2c7ec9', lv: 'ac'  },
  };
  const stOf = fl => (fl || '').includes('a') ? 'ac' : 'std';
  const lvOf = fl => ST[stOf(fl)].lv, lvCol = fl => ST[stOf(fl)].col;
  const GHOST_FRESH = 600;
  let HOMES = null;
  const ghostOf = v => (v[6] || '').includes('n');
  const homeOf = v => ghostOf(v) && now() - v[5] > GHOST_FRESH && HOMES ? HOMES[v[0]] || null : null;
  let on = (() => { try { return localStorage.getItem('pmpmlLive') !== '0'; } catch (e) { return true; } })();
  let FEED = null, pollT = null, running = false, CODE_FEAT = null;
  const fetchT0 = Date.now();
  let selReg = null, cardStop = null, cardBus = null, cardIds = null;
  let follow = false;                     // the map keeps the open bus in the middle (Follow this bus)
  let focusSn = null;                      // a route picked from search or the map: its buses stay in colour
  const LINE_GEO = new Map(), GEO = new Map(), TRACK = new Map();
  let geoEpoch = 0;
  // Full geometry upgrade arrives asynchronously: bump epoch so visible tracks upgrade gently
  // within per-frame budget without causing a single-frame spike across 1,400 vehicles.
  document.addEventListener('routes-full', () => {
    CODE_FEAT = null; LINE_GEO.clear(); GEO.clear(); geoEpoch++;
    if (cardBus && TRACK.has(cardBus)) showBusRoute(TRACK.get(cardBus).v[1]);
  });
  document.addEventListener('routes-ready', () => {
    CODE_FEAT = null; LINE_GEO.clear(); GEO.clear(); geoEpoch++;
    for (const tr of TRACK.values()) { tr.ready = false; tr.introReady = false; }
    startIntroIfReady();
  });
  const now = () => Date.now() / 1000;

  /* ── geometry: route lines as distance-along polylines ── */
  function codeFeat(code) {
    if (!CODE_FEAT) {
      if (!Object.keys(ROUTE_IDX).length) return null;
      CODE_FEAT = new Map();
      Object.values(ROUTE_IDX).forEach(e => e.works.forEach(w => CODE_FEAT.set(String(w.properties.code), w)));
    }
    return CODE_FEAT.get(code) || null;
  }
  function stopsOf(code) {
    const r = ROUTE_STOPS && ROUTE_STOPS[code];
    return r && r.d && r.d[0] ? r.d[0].s : null;
  }
  function prep(coords) {
    const cx = Math.cos(coords[0][1] * Math.PI / 180) * K;
    const n = coords.length, xs = new Float64Array(n), ys = new Float64Array(n), cum = new Float64Array(n);
    for (let i = 0; i < n; i++) { xs[i] = coords[i][0] * cx; ys[i] = coords[i][1] * K; if (i) cum[i] = cum[i - 1] + Math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1]); }
    return { xs, ys, cum, cx, n };
  }
  // nearest point on the line between vertices [i0, i1]; returns {d, off, i}
  function project(g, lon, lat, i0 = 0, i1 = g.n - 1) {
    const px = lon * g.cx, py = lat * K;
    let bd = 0, bo = Infinity, bi = i0;
    for (let i = Math.max(0, i0), e = Math.min(i1, g.n - 1); i < e; i++) {
      const ax = g.xs[i], ay = g.ys[i], dx = g.xs[i + 1] - ax, dy = g.ys[i + 1] - ay, L = dx * dx + dy * dy;
      const t = L ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / L)) : 0;
      const o = Math.hypot(ax + t * dx - px, ay + t * dy - py);
      if (o < bo) { bo = o; bd = g.cum[i] + t * Math.sqrt(L); bi = i; }
    }
    return { d: bd, off: bo, i: bi };
  }
  function xy(g, d, out) {
    const c = g.cum, n = g.n;
    d = d < 0 ? 0 : d > c[n - 1] ? c[n - 1] : d;
    let lo = 0, hi = n - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (c[m] <= d) lo = m; else hi = m; }
    const t = (d - c[lo]) / ((c[hi] - c[lo]) || 1);
    out[0] = g.xs[lo] + t * (g.xs[hi] - g.xs[lo]); out[1] = g.ys[lo] + t * (g.ys[hi] - g.ys[lo]);
  }
  /* Where the bus is and which way its nose points: the heading is taken over
     the road just behind to just ahead, so it swings through a bend instead of
     snapping at every vertex. Writes lon, lat, heading into out. */
  const _a = [0, 0], _b = [0, 0], _c = [0, 0];
  function at(g, d, out) {
    xy(g, d, _a); xy(g, d - 18, _b); xy(g, d + 32, _c);
    out[0] = _a[0] / g.cx; out[1] = _a[1] / K;
    out[2] = (Math.atan2(_c[0] - _b[0], _c[1] - _b[1]) * 180 / Math.PI + 360) % 360;
  }
  // Lightweight road polyline directly from loaded routes (before route_stops.json completes)
  function routeLine(code) {
    if (!code) return null;
    if (LINE_GEO.has(code)) return LINE_GEO.get(code);
    const f = codeFeat(code);
    if (!f || !CODE_FEAT) return null;
    let coords = f.geometry && (f.geometry.type === 'MultiLineString' ? f.geometry.coordinates.flat() : f.geometry.coordinates);
    if (!coords || coords.length < 2) {
      const st = stopsOf(code);
      if (st && st.length >= 2) coords = st.map(s => [s[3], s[2]]);
    }
    if (!coords || coords.length < 2) return null;
    const g = prep(coords);
    LINE_GEO.set(code, g);
    return g;
  }
  // route line + where along it each stop sits; only built for buses in view
  function geo(code) {
    if (GEO.has(code)) return GEO.get(code);
    const st = stopsOf(code);
    if (!st || st.length < 2 || !CODE_FEAT) return null;
    const g = routeLine(code) || prep(st.map(s => [s[3], s[2]]));
    let seg = 0, prev = 0;
    g.stopD = st.map(s => {
      // search a window ahead of the previous stop first; the whole line only if that misses
      let p = project(g, s[3], s[2], seg, seg + 400);
      if (p.off > 80) { const q = project(g, s[3], s[2]); if (q.off < p.off - 40) p = q; }
      const d = Math.max(prev, p.d); prev = d; seg = Math.max(seg, p.i);
      return d;
    });
    GEO.set(code, g);
    return g;
  }

  /* ── tracks: (time, distance) knots per bus, built lazily when in view ── */
  const CRUISE = 5.5;                 // m/s, ~20 km/h: how long a bus needs to reach its next stop
  function makeTrack(tr) {
    tr.ready = true;
    const [, code, lat, lon, , fix, fl, eta] = tr.v;
    const g = geo(code);
    if (!g) { tr.ready = !(ROUTE_STOPS && CODE_FEAT); return; }   // retry once data has loaded
    tr.g = g;
    if (!eta.length) return;
    const first = g.stopD[eta[0][0]];
    if (first == null) return;
    let segMax = 1;
    while (segMax < g.n - 1 && g.cum[segMax] < first) segMax++;
    const p = project(g, lon, lat, 0, segMax + 1);
    if (p.off > 150) return;          // off its route (depot, diversion): drawn at the GPS fix
    const d0 = Math.min(p.d, first), knots = [[fix, d0]];
    for (const [i, t] of eta) {
      const d = g.stopD[i], last = knots[knots.length - 1];
      if (d == null || t <= last[0] || d < last[1]) continue;
      knots.push([t, d]);
    }
    // leave the fix only when it must to make the first predicted stop
    if (knots.length > 1) {
      const need = (knots[1][1] - d0) / CRUISE;
      knots[0][2] = Math.max(fix, knots[1][0] - need);
    }
    tr.knots = knots;
    tr.upcoming = fl.includes('u');
  }
  /* Distance along the route at time t: dwell at each stop, smoothstep between
     stops, and never less than what is already on screen (tr.hold). */
  const DWELL = 14;
  function dOf(tr, t) {
    const k_ = tr.knots;
    let d = k_[0][1];
    if (t >= k_[k_.length - 1][0]) d = k_[k_.length - 1][1];
    else if (t > k_[0][0]) {
      for (let k = 1; k < k_.length; k++) {
        if (t <= k_[k][0]) {
          const [t0, d0] = k_[k - 1], [t1, d1] = k_[k];
          const dep = k > 1 ? t0 + Math.min(DWELL, 0.3 * (t1 - t0)) : (k_[0][2] || t0);
          const u = Math.max(0, Math.min(1, (t - dep) / ((t1 - dep) || 1)));
          d = d0 + (d1 - d0) * (k > 1 ? u * u * (3 - 2 * u) : u * (2 - u));
          break;
        }
      }
    }
    if (tr.hold != null) { if (d < tr.hold) d = tr.hold; else tr.hold = null; }
    return d;
  }
  /* Continuity. A new GPS fix moves where a bus "should" be; the drawn bus never
     jumps to it. On its route it closes the gap smoothly (exponential catch-up,
     so it briefly runs faster) and never moves backwards - if the new estimate is
     behind, it waits for the estimate to come level. Off its route it glides from
     where it was drawn to the new fix. */
  const CATCH_S = 1.6, SNAP_M = 2500, GLIDE_S = 4;
  function smoothD(tr, target, t) {
    if (tr.disp == null || !isFinite(tr.disp)) { tr.disp = target; tr.dispT = t; return target; }
    const dt = Math.max(0, Math.min(2, t - tr.dispT)), gap = target - tr.disp;
    tr.dispT = t;
    if (Math.abs(gap) > SNAP_M) tr.disp = target;
    else if (gap > 0) tr.disp += gap * (1 - Math.exp(-dt / CATCH_S));
    return tr.disp;
  }
  function glide(tr, t, out) {
    if (tr.home) { out[0] = tr.home[0]; out[1] = tr.home[1]; out[2] = tr.v[4] || 0; return out; }   // a ghost gone quiet: at its base
    out[0] = tr.v[3]; out[1] = tr.v[2]; out[2] = tr.v[4] || 0;
    if (!tr.from) return out;
    const u = Math.min(1, (t - tr.from[2]) / GLIDE_S);
    if (u >= 1) { tr.from = null; return out; }
    const e = u * u * (3 - 2 * u);
    out[0] = tr.from[0] + (out[0] - tr.from[0]) * e; out[1] = tr.from[1] + (out[1] - tr.from[1]) * e;
    return out;
  }
  const _p = [0, 0, 0];
  function posOf(tr, t, out = _p) {
    // Freeze stale GPS fixes strictly at their last received coordinates (never animate stale positions)
    if (tr.v[6] && tr.v[6].includes('s')) {
      out[0] = tr.v[3]; out[1] = tr.v[2]; out[2] = tr.v[4] || 0;
      tr.shown = [out[0], out[1]];
      tr.posType = 'STALE POSITION';
      return out;
    }
    if (!tr.ready) makeTrack(tr);
    if (!tr.knots) {
      glide(tr, t, out);
      tr.shown = [out[0], out[1]];
      tr.posType = 'GPS POSITION';
      return out;
    }
    tr.lastD = smoothD(tr, dOf(tr, t), t);
    at(tr.g, tr.lastD, out);
    tr.shown = [out[0], out[1]];
    tr.posType = (tr.v[6] && tr.v[6].includes('i')) || Math.abs(t - tr.v[5]) > 3 ? 'INTERPOLATED POSITION' : 'GPS POSITION';
    return out;
  }

  function parse(j) {
    // fmt 2 ships eta as [i, dt, i, dt ...]; expand to [[i, epoch], ...] once per row. delta.js hands back
    // the same rows while nothing changed, so a row already expanded is left alone (expanding it again wiped its ETAs)
    if (j.fmt === 2) for (const v of j.v) {
      const f = v[7], out = [];
      if (!Array.isArray(f) || Array.isArray(f[0])) continue;
      for (let k = 0; k + 1 < f.length; k += 2) out.push([f[k], v[5] + f[k + 1]]);
      v[7] = out;
    }
    return j;
  }
  function ingest(j) {
    const t = now(), prev = new Map(TRACK);
    TRACK.clear();
    for (const v of j.v) {
      const tr = { v, ready: false, g: null, knots: null, lastD: null, hold: null, moving: 0, home: homeOf(v) };
      const old = prev.get(v[0]);
      if (old && old.v[1] === v[1] && old.disp != null) {
        // same bus, same working, drawn before: carry on from where it is drawn
        tr.disp = old.disp; tr.dispT = old.dispT;
        tr.moving = old.moving;
      } else if (old && old.shown) {
        tr.moving = old.moving;
      }
      if (old) { tr.ox = old.ox || 0; tr.oy = old.oy || 0; }       // keep any easing-apart offset
      if (old && old.shown) {
        const dx = (old.shown[0] - v[3]) * K * Math.cos(v[2] * Math.PI / 180), dy = (old.shown[1] - v[2]) * K;
        if (Math.hypot(dx, dy) > 3 && Math.hypot(dx, dy) < 3000) tr.from = [old.shown[0], old.shown[1], t];
      }
      TRACK.set(v[0], tr);
    }
  }

  /* ── crowding (estimated) ──
     No crowd or ticket counts are published for MTC buses, and Chennai One's
     crowd field is empty. What is real and hourly: when the city travels —
     CMRL's ticket entries by hour (weekday and weekend averages over 44 days
     of the CMRL Commuter Archive, Sept–Oct 2026) — and how many buses each
     working runs in that hour (its timetable). Crowding is the ratio of the
     two: the hour's share of the day's riders over the hour's share of the
     route's buses. A route that runs few buses at 9 am rates crowded; one
     with a big peak fleet does not. An estimate, labelled as one. */
  const DEM_WD = [0.01, 0, 0, 0, 0.27, 0.93, 2.41, 3.92, 7.53, 11.08, 7.71, 4.39, 4.16, 4.67, 5.17, 4.44, 4.86, 6.73, 10.12, 9.44, 6.16, 3.69, 1.83, 0.47];
  const DEM_WE = [0.01, 0, 0, 0, 0.39, 1.35, 2.61, 3.56, 4.81, 6.18, 6.33, 5.54, 5.57, 5.62, 6.74, 6.49, 6.77, 7.33, 8.4, 7.94, 6.16, 4.67, 2.81, 0.71];
  const CROWD_NAMES = ['Seats free', 'Seats taken', 'Standing room only'];
  let timingsAsked = false;
  function ensureTimings() {
    if (TIMINGS !== undefined || timingsAsked) return;
    timingsAsked = true;
    dataJoin('timings.json').then(j => { if (TIMINGS === undefined) TIMINGS = j; crowdCache.clear(); }).catch(() => {});
  }
  function crowdRatio(code, h, weekend) {
    const tm = TIMINGS && TIMINGS[code]; if (!tm || !tm.hours) return null;
    const S = tm.hours, tot = S.reduce((a, b) => a + b, 0); if (!tot) return null;
    const sup = (S[h] * 0.5 + (S[(h + 23) % 24] + S[(h + 1) % 24]) * 0.25) / tot;
    const dem = (weekend ? DEM_WE : DEM_WD)[h] / 100;
    return Math.min(3, dem / Math.max(sup, 0.5 / tot));
  }
  const crowdCache = new Map();
  function crowdOf() {
    // Verified Pune passenger occupancy telemetry is unavailable; never display Chennai crowd estimates.
    return null;
  }
  const PEOPLE = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-2px"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>';
  const CROWD_COL = ['#2fa35a', '#e0a100', '#d6402b'];

  const ST_KEYS = {
    std: Array.from({ length: 16 }, (_, d) => `std:${d}:1`),
    ac:  Array.from({ length: 16 }, (_, d) => `ac:${d}:1`),
  };

  /* ── WebGL layer (WebGL2 instanced sprites + GPU route label atlas + pooled shadows) ── */
  const VS = `
    attribute vec2 a_pos; attribute vec2 a_off; attribute vec2 a_uv; attribute float a_rot; attribute vec4 a_col; attribute float a_gray;
    uniform mat4 u_matrix; uniform vec2 u_view; uniform float u_bearing; uniform float u_sprScale;
    varying vec2 v_uv; varying vec4 v_col; varying float v_gray;
    void main() {
      vec4 p = u_matrix * vec4(a_pos, 0.0, 1.0);
      float r = a_rot < -500.0 ? 0.0 : (radians(a_rot) - u_bearing);
      float cr = cos(r), sr = sin(r);
      float scl = a_rot < -1500.0 ? 1.0 : u_sprScale;
      vec2 a = a_off * scl;
      vec2 o = vec2(a.x * cr - a.y * sr, a.x * sr + a.y * cr);
      p.xy += vec2(o.x, -o.y) * 2.0 / u_view * p.w;
      gl_Position = p; v_uv = a_uv; v_col = a_col; v_gray = a_gray;
    }`;
  const FS = `
    precision mediump float; uniform sampler2D u_tex; varying vec2 v_uv; varying vec4 v_col; varying float v_gray;
    void main() {
      vec4 c = texture2D(u_tex, v_uv) * v_col;
      float l = dot(c.rgb, vec3(0.299, 0.587, 0.114));
      gl_FragColor = mix(c, vec4(vec3(l * 0.5 + 0.42 * c.a), c.a) * 0.5, v_gray);
    }`;
  const VS_INST = `
    attribute vec2 a_corner;
    attribute vec2 i_pos; attribute vec4 i_geom; attribute vec4 i_uv; attribute float i_rot; attribute vec4 i_col; attribute float i_gray;
    uniform mat4 u_matrix; uniform vec2 u_view; uniform float u_bearing; uniform float u_sprScale;
    varying vec2 v_uv; varying vec4 v_col; varying float v_gray;
    void main() {
      vec4 p = u_matrix * vec4(i_pos, 0.0, 1.0);
      float scl = i_rot < -1500.0 ? 1.0 : u_sprScale;
      vec2 lp = vec2(i_geom.x + a_corner.x * i_geom.z, i_geom.y + a_corner.y * i_geom.w) * scl;
      float r = i_rot < -500.0 ? 0.0 : (radians(i_rot) - u_bearing);
      float cr = cos(r), sr = sin(r);
      vec2 o = vec2(lp.x * cr - lp.y * sr, lp.x * sr + lp.y * cr);
      p.xy += vec2(o.x, -o.y) * 2.0 / u_view * p.w;
      gl_Position = p;
      v_uv = mix(i_uv.xy, i_uv.zw, a_corner + 0.5);
      v_col = i_col;
      v_gray = i_gray;
    }`;
  const STRIDE = 12;                       // triangle shadow vertices: pos2 off2 uv2 rot1 col4 gray1
  const STRIDE_INST = 16;                  // instanced sprites: pos2 geom4(dx,dy,w,h) uv4 rot1 col4 gray1
  let vbuf = new Float32Array(STRIDE * 3 * 2048), nverts = 0;
  let ibuf = new Float32Array(STRIDE_INST * 2048), ninst = 0;
  let lbuf = new Float32Array(STRIDE_INST * 512), nlinst = 0;
  let ref = [0.5, 0.5], UV = null, SEGS_TRI = [], bufScale = 1, lastUpdateZ = 10.8, anyMoving = false;
  let USE_INSTANCED = false;
  const _mat = new Float32Array(16);
  const hex = h => [parseInt(h.slice(1, 3), 16) / 255, parseInt(h.slice(3, 5), 16) / 255, parseInt(h.slice(5, 7), 16) / 255];
  const COLS = {};
  const mercX = lng => (lng + 180) / 360;
  const mercY = lat => (180 - (180 / Math.PI) * Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360))) / 360;

  function quadLbl(mx, my, w, h, uv, a, dy, dx, gray) {
    if ((nlinst + 1) * STRIDE_INST > lbuf.length) {
      const nb = new Float32Array(lbuf.length * 2); nb.set(lbuf); lbuf = nb;
    }
    const o = nlinst++ * STRIDE_INST;
    lbuf[o] = mx; lbuf[o + 1] = my;
    lbuf[o + 2] = dx; lbuf[o + 3] = dy; lbuf[o + 4] = w; lbuf[o + 5] = h;
    lbuf[o + 6] = uv[0]; lbuf[o + 7] = uv[1]; lbuf[o + 8] = uv[2]; lbuf[o + 9] = uv[3];
    lbuf[o + 10] = -2000; lbuf[o + 11] = a; lbuf[o + 12] = a; lbuf[o + 13] = a; lbuf[o + 14] = a; lbuf[o + 15] = gray;
  }

  function quad(mx, my, w, h, uv, rot, r, g, b, a, dy = 0, dx = 0, gray = 0) {
    if (USE_INSTANCED) {
      if ((ninst + 1) * STRIDE_INST > ibuf.length) {
        const nb = new Float32Array(ibuf.length * 2); nb.set(ibuf); ibuf = nb;
      }
      const o = ninst++ * STRIDE_INST;
      ibuf[o] = mx; ibuf[o + 1] = my;
      ibuf[o + 2] = dx; ibuf[o + 3] = dy; ibuf[o + 4] = w; ibuf[o + 5] = h;
      ibuf[o + 6] = uv[0]; ibuf[o + 7] = uv[1]; ibuf[o + 8] = uv[2]; ibuf[o + 9] = uv[3];
      ibuf[o + 10] = rot; ibuf[o + 11] = r * a; ibuf[o + 12] = g * a; ibuf[o + 13] = b * a; ibuf[o + 14] = a; ibuf[o + 15] = gray;
      return;
    }
    if ((nverts + 6) * STRIDE > vbuf.length) { const nb = new Float32Array(vbuf.length * 2); nb.set(vbuf); vbuf = nb; }
    const x0 = -w / 2 + dx, x1 = w / 2 + dx, y0 = -h / 2 + dy, y1 = h / 2 + dy;
    const cr = r * a, cg = g * a, cb = b * a, u0 = uv[0], v0 = uv[1], u1 = uv[2], v1 = uv[3];
    const write = (ox, oy, u, v) => {
      const o = nverts++ * STRIDE;
      vbuf[o] = mx; vbuf[o + 1] = my; vbuf[o + 2] = ox; vbuf[o + 3] = oy; vbuf[o + 4] = u; vbuf[o + 5] = v;
      vbuf[o + 6] = rot; vbuf[o + 7] = cr; vbuf[o + 8] = cg; vbuf[o + 9] = cb; vbuf[o + 10] = a; vbuf[o + 11] = gray;
    };
    write(x0, y0, u0, v0); write(x1, y0, u1, v0); write(x1, y1, u1, v1);
    write(x0, y0, u0, v0); write(x1, y1, u1, v1); write(x0, y1, u0, v1);
  }

  // any triangle, offsets in screen px from (mx, my) (y down), one flat colour: the cast shadows
  function triPts(mx, my, x0, y0, x1, y1, x2, y2, u, v, a) {
    if ((nverts + 3) * STRIDE > vbuf.length) { const nb = new Float32Array(vbuf.length * 2); nb.set(vbuf); vbuf = nb; }
    let o = nverts * STRIDE;
    vbuf[o] = mx; vbuf[o + 1] = my; vbuf[o + 2] = x0; vbuf[o + 3] = y0; vbuf[o + 4] = u; vbuf[o + 5] = v;
    vbuf[o + 6] = -1000; vbuf[o + 7] = 0; vbuf[o + 8] = 0; vbuf[o + 9] = 0; vbuf[o + 10] = a; vbuf[o + 11] = 0;
    o += STRIDE;
    vbuf[o] = mx; vbuf[o + 1] = my; vbuf[o + 2] = x1; vbuf[o + 3] = y1; vbuf[o + 4] = u; vbuf[o + 5] = v;
    vbuf[o + 6] = -1000; vbuf[o + 7] = 0; vbuf[o + 8] = 0; vbuf[o + 9] = 0; vbuf[o + 10] = a; vbuf[o + 11] = 0;
    o += STRIDE;
    vbuf[o] = mx; vbuf[o + 1] = my; vbuf[o + 2] = x2; vbuf[o + 3] = y2; vbuf[o + 4] = u; vbuf[o + 5] = v;
    vbuf[o + 6] = -1000; vbuf[o + 7] = 0; vbuf[o + 8] = 0; vbuf[o + 9] = 0; vbuf[o + 10] = a; vbuf[o + 11] = 0;
    nverts += 3;
  }

  /* Dynamic GPU route-label atlas: renders crisp bold labels with halo once per unique text+colour,
     uploading only dirty cells (160x28 px at 2x scale) so moving buses at street zoom create zero DOM churn. */
  const LBL_CW = 160, LBL_CH = 28, LBL_COLS = 6, LBL_ROWS = 36, LBL_MAX = LBL_COLS * LBL_ROWS;
  const LBL_W = LBL_CW * LBL_COLS, LBL_H = LBL_CH * LBL_ROWS;
  const labelAtlas = {
    tex: null, cellCv: null, cellCtx: null, map: new Map(), nextSlot: 0, dark: false,
    ensure(gl) {
      if (this.tex) return true;
      this.cellCv = document.createElement('canvas');
      this.cellCv.width = LBL_CW; this.cellCv.height = LBL_CH;
      this.cellCtx = this.cellCv.getContext('2d');
      this.tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, LBL_W, LBL_H, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      this.dark = document.body.classList.contains('bm-dark');
      return true;
    },
    getUV(gl, text, colHex, allowCreate = true) {
      const darkNow = document.body.classList.contains('bm-dark');
      if (darkNow !== this.dark) { this.dark = darkNow; this.map.clear(); this.nextSlot = 0; }
      const k = text + '|' + colHex;
      let uv = this.map.get(k);
      if (uv || !allowCreate) return uv || null;
      if (!gl) return null;
      this.ensure(gl);
      const slot = this.nextSlot % LBL_MAX;
      this.nextSlot++;
      if (this.map.size >= LBL_MAX) {
        const oldest = this.map.keys().next().value;
        if (oldest !== undefined) this.map.delete(oldest);
      }
      const colIdx = slot % LBL_COLS, rowIdx = (slot / LBL_COLS) | 0;
      const g = this.cellCtx;
      g.clearRect(0, 0, LBL_CW, LBL_CH);
      g.font = '700 21px "Noto Sans", system-ui, sans-serif';
      g.textAlign = 'center';
      g.textBaseline = 'middle';
      g.lineJoin = 'round';
      g.lineWidth = 5;
      g.strokeStyle = this.dark ? '#111111' : '#ffffff';
      g.strokeText(text, LBL_CW / 2, LBL_CH / 2 + 0.5, LBL_CW - 8);
      g.fillStyle = colHex;
      g.fillText(text, LBL_CW / 2, LBL_CH / 2 + 0.5, LBL_CW - 8);
      gl.bindTexture(gl.TEXTURE_2D, this.tex);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      gl.texSubImage2D(gl.TEXTURE_2D, 0, colIdx * LBL_CW, rowIdx * LBL_CH, gl.RGBA, gl.UNSIGNED_BYTE, this.cellCv);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
      const u0 = (colIdx * LBL_CW + 0.5) / LBL_W, v0 = (rowIdx * LBL_CH + 0.5) / LBL_H;
      const u1 = ((colIdx + 1) * LBL_CW - 0.5) / LBL_W, v1 = ((rowIdx + 1) * LBL_CH - 0.5) / LBL_H;
      uv = [u0, v0, u1, v1];
      this.map.set(k, uv);
      return uv;
    },
  };

  /* Where the sun is (azimuth clockwise from north, elevation, degrees) at a moment and place:
     the usual low-precision solar formulae, good to a fraction of a degree, plenty for a shadow. */
  const RAD = Math.PI / 180;
  function sunAt(ms, lat, lon) {
    const d = ms / 86400000 - 10957.5;                      // days from J2000.0
    const g = (357.529 + 0.98560028 * d) * RAD, q = 280.459 + 0.98564736 * d;
    const L = (q + 1.915 * Math.sin(g) + 0.020 * Math.sin(2 * g)) * RAD, e = (23.439 - 0.00000036 * d) * RAD;
    const ra = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L)), dec = Math.asin(Math.sin(e) * Math.sin(L));
    const gmst = ((18.697374558 + 24.06570982441908 * d) % 24 + 24) % 24;
    const H = (gmst * 15 + lon) * RAD - ra, f = lat * RAD;
    const el = Math.asin(Math.sin(f) * Math.sin(dec) + Math.cos(f) * Math.cos(dec) * Math.cos(H));
    const az = Math.atan2(Math.sin(H), Math.cos(H) * Math.sin(f) - Math.tan(dec) * Math.cos(f)) / RAD + 180;
    return [(az + 360) % 360, el / RAD];
  }
  // ?sun=09:30 puts the sun where it is at that time today (IST) without moving the buses: for checking shadows after dark
  const SUN_SHIFT = (() => {
    const m = /^(\d{1,2}):?(\d{2})?$/.exec(new URLSearchParams(location.search).get('sun') || '');
    if (!m) return 0;
    const d = new Date(Date.now() + 19800000), want = (+m[1] * 60 + +(m[2] || 0)) * 60000;
    return want - (d.getUTCHours() * 60 + d.getUTCMinutes()) * 60000;
  })();
  let SUN = null, SUN_T = 0;
  const sunNow = () => {
    const ms = Date.now() + SUN_SHIFT;
    if (!SUN || ms - SUN_T > 20000) { const c = map.getCenter(); SUN = sunAt(ms, c.lat, c.lng); SUN_T = ms; }
    return SUN;
  };

  /* Each bus's shadow on the road, cast from where the sun is right now: the box of the bus
     (its model's length, width and height) swept away from the sun by height / tan(elevation),
     drawn in the sprites' own view (50 degrees from overhead), so the shade falls on the side of
     the street it really does. Three nested copies give it a soft edge. A faint contact shadow
     stays under every bus, night or day. The sprites themselves are lit from overhead (no side
     is the sunny one) so this shadow is the only cue. */
  const COS_T = Math.cos(50 * RAD);
  const _hx = new Float64Array(16), _hy = new Float64Array(16);
  const _ord = new Int32Array(16), _lo = new Int32Array(16), _up = new Int32Array(16);
  const _hullIdx = new Int32Array(16);
  const _sCorners = [[1, 1], [1, -1], [-1, -1], [-1, 1]];
  function hullN(nPts) {
    for (let i = 0; i < nPts; i++) _ord[i] = i;
    // insertion sort (nPts <= 8) — zero closures or allocations
    for (let i = 1; i < nPts; i++) {
      const k = _ord[i], kx = _hx[k], ky = _hy[k];
      let j = i - 1;
      while (j >= 0 && (_hx[_ord[j]] > kx || (_hx[_ord[j]] === kx && _hy[_ord[j]] > ky))) {
        _ord[j + 1] = _ord[j]; j--;
      }
      _ord[j + 1] = k;
    }
    const cross = (o, a, b) => (_hx[a] - _hx[o]) * (_hy[b] - _hy[o]) - (_hy[a] - _hy[o]) * (_hx[b] - _hx[o]);
    let ln = 0, un = 0;
    for (let i = 0; i < nPts; i++) {
      const p = _ord[i];
      while (ln > 1 && cross(_lo[ln - 2], _lo[ln - 1], p) <= 0) ln--;
      _lo[ln++] = p;
    }
    for (let i = nPts - 1; i >= 0; i--) {
      const p = _ord[i];
      while (un > 1 && cross(_up[un - 2], _up[un - 1], p) <= 0) un--;
      _up[un++] = p;
    }
    let hn = 0;
    for (let i = 0; i < ln - 1; i++) _hullIdx[hn++] = _lo[i];
    for (let i = 0; i < un - 1; i++) _hullIdx[hn++] = _up[i];
    return hn;
  }
  const _SH_FULL = [[0.45, 0.11], [0.1, 0.11], [-0.3, 0.11], [0.25, 0.09]];
  const _SH_FAST = [[0.2, 0.24], [0.25, 0.09]];
  function shadow(mx, my, h, dims, pxm, bearing, sun, a, uv, fastMode) {
    const L = dims[0], W = dims[1] - 0.35, Ht = dims[2];
    const B = bearing * RAD, cb = Math.cos(B), sb = Math.sin(B);
    const hr = h * RAD, ax0 = Math.sin(hr), ax1 = Math.cos(hr), cx0 = Math.cos(hr), cx1 = -Math.sin(hr);
    const az = sun[0], el = sun[1];
    const lit = el > 2 ? Math.min(1, (el - 2) / 10) : 0;
    const len = lit ? Math.min(Ht / Math.tan(Math.max(el, 4) * RAD), Ht * 3.2) : 0;
    const sx = -Math.sin(az * RAD) * len, sy = -Math.cos(az * RAD) * len;
    const su = (uv[0] + uv[2]) * 0.5, sv = (uv[1] + uv[3]) * 0.5;
    const layers = lit ? (fastMode ? _SH_FAST : _SH_FULL) : null;
    const count = layers ? layers.length : 1;
    for (let k = 0; k < count; k++) {
      const cast = layers ? k < count - 1 : false;
      const grow = layers ? layers[k][0] : 0.25;
      const al = layers ? (cast ? layers[k][1] * lit : layers[k][1]) : 0.09;
      const hl = L * 0.5 + grow, hw = W * 0.5 + grow;
      let np = 0;
      for (let c = 0; c < 4; c++) {
        const u = _sCorners[c][0] * hl, w = _sCorners[c][1] * hw;
        const e = ax0 * u + cx0 * w, n = ax1 * u + cx1 * w;
        _hx[np] = (e * cb - n * sb) * pxm;
        _hy[np] = -(e * sb + n * cb) * COS_T * pxm;
        np++;
        if (cast) {
          const e2 = e + sx, n2 = n + sy;
          _hx[np] = (e2 * cb - n2 * sb) * pxm;
          _hy[np] = -(e2 * sb + n2 * cb) * COS_T * pxm;
          np++;
        }
      }
      const hn = hullN(np), p0 = _hullIdx[0];
      const x0 = _hx[p0], y0 = _hy[p0], aa = al * a;
      for (let i = 1; i + 1 < hn; i++) {
        const pi = _hullIdx[i], pj = _hullIdx[i + 1];
        triPts(mx, my, x0, y0, _hx[pi], _hy[pi], _hx[pj], _hy[pj], su, sv, aa);
      }
    }
  }
  let DIMS = {};
  const DIM0 = [12, 2.6, 3.2];

  /* Which side of the bus is in the shade for the rest of its trip: the sun's side of each stretch
     of road still ahead, weighted by how long the bus is on it (MTC's own times). In Chennai you
     sit on the left (door side) or the right. Nothing at night, nothing when the sun is overhead. */
  function shadeOf(tr) {
    if (!tr || !tr.knots || !tr.g || tr.knots.length < 2) return null;
    const t0 = now();
    if (tr._shade && t0 - tr._shade[0] < 60) return tr._shade[1];
    const K_ = tr.knots, p = [0, 0, 0];
    let left = 0, right = 0, total = 0;
    const d0 = tr.lastD != null ? tr.lastD : K_[0][1];
    for (let k = 1; k < K_.length; k++) {
      const [ta, da] = K_[k - 1], [tb, db] = K_[k];
      if (db <= d0 || tb <= ta) continue;
      const n = Math.max(1, Math.ceil((db - da) / 250));
      for (let i = 0; i < n; i++) {
        const u = (i + 0.5) / n, d = da + (db - da) * u;
        if (d < d0) continue;
        const dt = (tb - ta) / n, tm = ta + (tb - ta) * u;
        at(tr.g, d, p);
        const [az, el] = sunAt(tm * 1000 + SUN_SHIFT, p[1], p[0]);
        total += dt;
        if (el < 8 || el > 72) continue;
        // sun to the right of the nose: sin(az - heading) > 0. Weaker when it is higher
        const s = Math.sin((az - p[2]) * RAD) * Math.cos(el * RAD);
        if (s > 0.15) right += dt; else if (s < -0.15) left += dt;
      }
    }
    let out = null;
    if (total > 120 && left + right > total * 0.25) {
      const sunR = right >= left, share = Math.round(100 * Math.max(left, right) / (left + right));
      out = share < 60 ? { side: null, text: 'The sun comes in on both sides about equally for the rest of this trip' }
        : { side: sunR ? 'left' : 'right', share, text: `Sit on the <b>${sunR ? 'left' : 'right'}</b>${sunR ? ' (door side)' : ''} for shade: the sun is on the ${sunR ? 'right' : 'left'} for ${share}% of the rest of this trip` };
    }
    tr._shade = [t0, out];
    return out;
  }

  /* The buses as the MTC Fleet Archive's Blender models (/buses), rendered offline from the same
     camera as iso.js — 16 headings, 50 degrees from overhead, lit from the north-west, a soft
     shadow — into one sprite sheet (bus3d/, tools/bus3d/). It loads after the map is up, in place
     of the drawn buses, so a bus looks like the real one from every side at sprite cost: no 3D
     engine runs on the map. The glow, snowflake and z cells come over from the drawn atlas. */
  let UV3D = null;
  function load3D() { /* Using parametric BUSISO Pune liveries directly from iso.js canvas atlas. */ }
  const BUS3D_V = '1';
  const HI_Z = 99, HI_CW = 420, HI_CH = 330;
  const HI = {};
  const hiUV = d => [0, 0, 1, 1];
  function loadHi() {}

  const glLayer = {
    id: 'live-gl', type: 'custom', renderingMode: '2d',
    onAdd(m, gl) {
      const sh = (t, src) => { const s = gl.createShader(t); gl.shaderSource(s, src); gl.compileShader(s); return s; };
      const pr = gl.createProgram();
      gl.attachShader(pr, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS)); gl.linkProgram(pr);
      this.pr = pr; this.buf = gl.createBuffer();
      this.bufCap = vbuf.byteLength;
      gl.bindBuffer(gl.ARRAY_BUFFER, this.buf);
      gl.bufferData(gl.ARRAY_BUFFER, this.bufCap, gl.DYNAMIC_DRAW);
      this.loc = {};
      for (const a of ['a_pos', 'a_off', 'a_uv', 'a_rot', 'a_col', 'a_gray']) this.loc[a] = gl.getAttribLocation(pr, a);
      for (const u of ['u_matrix', 'u_view', 'u_bearing', 'u_sprScale', 'u_tex']) this.loc[u] = gl.getUniformLocation(pr, u);

      const isGL2 = typeof WebGL2RenderingContext !== 'undefined' && gl instanceof WebGL2RenderingContext;
      USE_INSTANCED = isGL2;
      if (isGL2) {
        this.vaoTri = gl.createVertexArray();
        gl.bindVertexArray(this.vaoTri);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.buf);
        const F = 4, l = this.loc;
        const attrT = (n, sz, off) => { if (l[n] >= 0) { gl.enableVertexAttribArray(l[n]); gl.vertexAttribPointer(l[n], sz, gl.FLOAT, false, STRIDE * F, off * F); } };
        attrT('a_pos', 2, 0); attrT('a_off', 2, 2); attrT('a_uv', 2, 4); attrT('a_rot', 1, 6); attrT('a_col', 4, 7); attrT('a_gray', 1, 11);

        const prI = gl.createProgram();
        gl.attachShader(prI, sh(gl.VERTEX_SHADER, VS_INST)); gl.attachShader(prI, sh(gl.FRAGMENT_SHADER, FS)); gl.linkProgram(prI);
        this.prInst = prI;
        this.locInst = {};
        for (const a of ['a_corner', 'i_pos', 'i_geom', 'i_uv', 'i_rot', 'i_col', 'i_gray']) this.locInst[a] = gl.getAttribLocation(prI, a);
        for (const u of ['u_matrix', 'u_view', 'u_bearing', 'u_sprScale', 'u_tex']) this.locInst[u] = gl.getUniformLocation(prI, u);

        this.quadBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, this.quadBuf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-0.5, -0.5, 0.5, -0.5, -0.5, 0.5, 0.5, 0.5]), gl.STATIC_DRAW);

        const initInstVAO = buf => {
          const vao = gl.createVertexArray();
          gl.bindVertexArray(vao);
          const li = this.locInst;
          gl.bindBuffer(gl.ARRAY_BUFFER, this.quadBuf);
          gl.enableVertexAttribArray(li.a_corner);
          gl.vertexAttribPointer(li.a_corner, 2, gl.FLOAT, false, 8, 0);
          gl.vertexAttribDivisor(li.a_corner, 0);
          gl.bindBuffer(gl.ARRAY_BUFFER, buf);
          const attrI = (n, sz, off) => {
            if (li[n] >= 0) {
              gl.enableVertexAttribArray(li[n]);
              gl.vertexAttribPointer(li[n], sz, gl.FLOAT, false, STRIDE_INST * F, off * F);
              gl.vertexAttribDivisor(li[n], 1);
            }
          };
          attrI('i_pos', 2, 0); attrI('i_geom', 4, 2); attrI('i_uv', 4, 6); attrI('i_rot', 1, 10); attrI('i_col', 4, 11); attrI('i_gray', 1, 15);
          gl.bindVertexArray(null);
          return vao;
        };

        this.instBuf = gl.createBuffer();
        this.instCap = ibuf.byteLength;
        gl.bindBuffer(gl.ARRAY_BUFFER, this.instBuf);
        gl.bufferData(gl.ARRAY_BUFFER, this.instCap, gl.DYNAMIC_DRAW);
        this.vaoInst = initInstVAO(this.instBuf);

        this.lblBuf = gl.createBuffer();
        this.lblCap = lbuf.byteLength;
        gl.bindBuffer(gl.ARRAY_BUFFER, this.lblBuf);
        gl.bufferData(gl.ARRAY_BUFFER, this.lblCap, gl.DYNAMIC_DRAW);
        this.vaoLabels = initInstVAO(this.lblBuf);
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, null);

      const at = BUSISO.atlas(MOBILE ? 1.0 : 1.25, MOBILE ? 2048 : 4096, { crowds: [1] }); UV = at.uv;
      this.gl = gl; this.iso = at;
      this.tex = gl.createTexture();
      this.upload(at.canvas);
      this.dirty = true;
      load3D(this);
    },
    texture(src) { const t = this.gl.createTexture(); this.upload(src, t); return t; },
    upload(src, tex = this.tex) {
      const gl = this.gl, mip = typeof WebGL2RenderingContext !== 'undefined' && gl instanceof WebGL2RenderingContext;
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, src);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
      if (mip) gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, mip ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    },
    render(gl, matrix) {
      if (!on || (!nverts && !ninst && !nlinst)) return;
      for (let i = 0; i < 16; i++) _mat[i] = matrix[i];
      const rx = ref[0], ry = ref[1];
      _mat[12] = matrix[0] * rx + matrix[4] * ry + matrix[12]; _mat[13] = matrix[1] * rx + matrix[5] * ry + matrix[13];
      _mat[14] = matrix[2] * rx + matrix[6] * ry + matrix[14]; _mat[15] = matrix[3] * rx + matrix[7] * ry + matrix[15];
      const cv = map.getCanvas();
      const vw = cv.clientWidth || 1, vh = cv.clientHeight || 1;
      const bearingRad = map.getBearing() * RAD;
      const sprScale = bufScale ? Math.max(0.45, Math.min(2.2, BUSMAP.busScale(map.getZoom()) / bufScale)) : 1.0;

      gl.activeTexture(gl.TEXTURE0);
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

      // Pass 1: Triangle pass (cast shadows at z >= 13, or all sprites on WebGL1 fallback)
      if (nverts > 0) {
        const l = this.loc;
        gl.useProgram(this.pr);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.buf);
        if (this.dirty) {
          const needBytes = nverts * STRIDE * 4;
          if (needBytes > this.bufCap) {
            this.bufCap = Math.max(needBytes, this.bufCap * 2);
            gl.bufferData(gl.ARRAY_BUFFER, this.bufCap, gl.DYNAMIC_DRAW);
          }
          gl.bufferSubData(gl.ARRAY_BUFFER, 0, vbuf.subarray(0, nverts * STRIDE));
        }
        if (this.vaoTri) gl.bindVertexArray(this.vaoTri);
        else {
          const F = 4, attr = (n, size, off) => { gl.enableVertexAttribArray(l[n]); gl.vertexAttribPointer(l[n], size, gl.FLOAT, false, STRIDE * F, off * F); };
          attr('a_pos', 2, 0); attr('a_off', 2, 2); attr('a_uv', 2, 4); attr('a_rot', 1, 6); attr('a_col', 4, 7); attr('a_gray', 1, 11);
        }
        gl.uniformMatrix4fv(l.u_matrix, false, _mat);
        gl.uniform2f(l.u_view, vw, vh);
        gl.uniform1f(l.u_bearing, bearingRad);
        gl.uniform1f(l.u_sprScale, sprScale);
        gl.uniform1i(l.u_tex, 0);
        for (const [tex, a, n] of SEGS_TRI) { gl.bindTexture(gl.TEXTURE_2D, tex || this.tex); gl.drawArrays(gl.TRIANGLES, a, n); }
        if (this.vaoTri) gl.bindVertexArray(null);
      }

      // Pass 2: WebGL2 hardware-instanced sprites + dedicated label VAO (zero per-frame pointer rebinds)
      if (USE_INSTANCED && (ninst > 0 || nlinst > 0)) {
        const li = this.locInst;
        gl.useProgram(this.prInst);
        gl.uniformMatrix4fv(li.u_matrix, false, _mat);
        gl.uniform2f(li.u_view, vw, vh);
        gl.uniform1f(li.u_bearing, bearingRad);
        gl.uniform1f(li.u_sprScale, sprScale);
        gl.uniform1i(li.u_tex, 0);
        if (ninst > 0) {
          if (this.dirty) {
            gl.bindBuffer(gl.ARRAY_BUFFER, this.instBuf);
            const needI = ninst * STRIDE_INST * 4;
            if (needI > this.instCap) {
              this.instCap = Math.max(needI, this.instCap * 2);
              gl.bufferData(gl.ARRAY_BUFFER, this.instCap, gl.DYNAMIC_DRAW);
            }
            gl.bufferSubData(gl.ARRAY_BUFFER, 0, ibuf.subarray(0, ninst * STRIDE_INST));
          }
          gl.bindTexture(gl.TEXTURE_2D, this.tex);
          gl.bindVertexArray(this.vaoInst);
          gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, ninst);
        }
        if (nlinst > 0 && labelAtlas.tex) {
          if (this.dirty) {
            gl.bindBuffer(gl.ARRAY_BUFFER, this.lblBuf);
            const needL = nlinst * STRIDE_INST * 4;
            if (needL > this.lblCap) {
              this.lblCap = Math.max(needL, this.lblCap * 2);
              gl.bufferData(gl.ARRAY_BUFFER, this.lblCap, gl.DYNAMIC_DRAW);
            }
            gl.bufferSubData(gl.ARRAY_BUFFER, 0, lbuf.subarray(0, nlinst * STRIDE_INST));
          }
          gl.bindTexture(gl.TEXTURE_2D, labelAtlas.tex);
          gl.bindVertexArray(this.vaoLabels);
          gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, nlinst);
        }
        gl.bindVertexArray(null);
      }

      this.dirty = false;
    },
  };
  // the picked bus: rings when zoomed out, light leaving its outline zoomed in (assets/busmap/selfx.js),
  // drawn just under the buses from this layer's own texture
  const FX = typeof SELFX !== 'undefined' ? SELFX.create(map, { id: 'live-gl-fx', tex: () => glLayer.tex }) : null;

  /* ── Smooth reload / navigation-back entrance animation (reuses live-gl sprites + real GTFS routes) ── */
  const INTRO_MS = 2700;
  let introActive = false, introPending = true, introStartPerf = 0, introZoomSnap = 10.8;
  let introRouteCount = 0, lastIntroReplayAt = 0, rafId = 0;
  const _tan = [0, 0, 0], _tp = [0, 0, 0];
  const angDiffDeg = (a, b) => Math.abs(((a - b + 540) % 360) - 180);

  function prepIntro(tr, z, tNow) {
    tr.introReady = true;
    tr.introMode = 'static';
    tr.introG = null;
    tr.introDStart = 0;
    tr.introDTarget = 0;
    tr.introDx = 0;
    tr.introDy = 0;
    const [, code, lat, lon, brg, , fl] = tr.v;
    if (!code || !fl || fl.includes('s') || fl.includes('u') || fl.includes('p') || fl.includes('n')) return;
    if (!Object.keys(ROUTE_IDX).length) { tr.introReady = false; return; }

    let g = routeLine(code), bestP = g ? project(g, lon, lat) : null;
    const hasBrg = brg != null && isFinite(brg);
    let tanOk = false;
    if (g && bestP && bestP.off <= 200) {
      at(g, bestP.d, _tan);
      tanOk = !hasBrg || angDiffDeg(brg, _tan[2]) <= 105;
    }

    // If working geometry ran opposite or slightly shifted, pick matching direction working on the same service
    if (!tanOk) {
      const sn = snOf(code), entry = ROUTE_IDX[sn];
      if (entry && entry.works) {
        let pickG = null, pickP = null, bestScore = Infinity;
        for (const w of entry.works) {
          const wc = w.properties && String(w.properties.code);
          const wg = routeLine(wc);
          if (!wg) continue;
          const wp = project(wg, lon, lat);
          if (wp.off > 200) continue;
          at(wg, wp.d, _tan);
          const diff = hasBrg ? angDiffDeg(brg, _tan[2]) : 0;
          if (diff <= 95 && wp.off + diff * 1.5 < bestScore) {
            bestScore = wp.off + diff * 1.5;
            pickG = wg; pickP = wp;
          }
        }
        if (pickG) { g = pickG; bestP = pickP; tanOk = true; }
      }
    }

    if (!g || !bestP || bestP.off > 200 || !tanOk) return;
    if (!tr.ready) makeTrack(tr);
    const hasKnots = Boolean(tr.knots && tr.g === g);
    const dTarget = hasKnots ? dOf(tr, tNow) : bestP.d;
    if (dTarget < 60) return;

    const desiredM = Math.max(120, Math.min(1800, 1650 * Math.pow(2, 10.8 - Math.min(Math.max(z, 9), 16))));
    const backM = Math.min(Math.max(40, dTarget - 5), desiredM);
    at(g, dTarget, _tp);
    tr.introMode = 'route';
    tr.introG = g;
    tr.introDTarget = dTarget;
    tr.introDStart = Math.max(0, dTarget - backM);
    tr.introDx = hasKnots ? 0 : (lon - _tp[0]);
    tr.introDy = hasKnots ? 0 : (lat - _tp[1]);
  }

  function finishIntro(tNow) {
    introActive = false;
    introPending = false;
    for (const tr of TRACK.values()) {
      if (tr.introMode === 'route' && tr.knots) {
        tr.disp = tr.introDTarget;
        tr.dispT = tNow;
      }
    }
  }

  function startIntroNow(reason) {
    if (!on || !FEED || feedDown()) return false;
    if (isCalm()) {
      introActive = false;
      introPending = false;
      update();
      return false;
    }
    if (!Object.keys(ROUTE_IDX).length) return false;
    const nowPerf = performance.now();
    introPending = false;
    introActive = true;
    introStartPerf = nowPerf;
    introZoomSnap = map.getZoom();
    introRouteCount = 0;
    lastU = 0;
    for (const tr of TRACK.values()) {
      tr.introReady = false;
      tr.disp = null;
      tr.from = null;
    }
    if (!running) {
      running = true;
      rafId = requestAnimationFrame(loop);
    }
    update();
    return true;
  }

  function startIntroIfReady() {
    if (!introPending || introActive || !on || !FEED || feedDown()) return;
    startIntroNow('boot');
  }

  function replayEntrance(force = false) {
    const nowMs = Date.now();
    if (!force && nowMs - lastIntroReplayAt < 500) return false;
    lastIntroReplayAt = nowMs;
    if (window.__PUNE_APP__ && window.__PUNE_APP__.replayRouteReveal) {
      window.__PUNE_APP__.replayRouteReveal();
    }
    if (isCalm() || !on) return false;
    if (!FEED || feedDown()) {
      introActive = false;
      return false;
    }
    introPending = true;
    return startIntroNow('replay');
  }

  /* ── per-update: positions of buses in view -> vertex / instance buffers ── */
  const lerp = (z, pts) => { if (z <= pts[0][0]) return pts[0][1]; for (let i = 1; i < pts.length; i++) if (z <= pts[i][0]) { const [z0, a] = pts[i - 1], [z1, b] = pts[i]; return a + (b - a) * (z - z0) / (z1 - z0); } return pts[pts.length - 1][1]; };
  let VIS = [];                            // [reg, lng, lat, halfSize] of what was drawn, for clicks and labels
  let isZooming = false, isMoving = false, postZoomT = 0;
  const settleUpdate = () => {
    if (map.isMoving() || map.isZooming()) return;
    isZooming = false; isMoving = false;
    if (running) {
      if (postZoomT) clearTimeout(postZoomT);
      postZoomT = setTimeout(() => { postZoomT = 0; if (!isZooming && !isMoving && running && !map.isMoving() && !map.isZooming()) update(); }, 150);
    }
  };
  map.on('zoomstart', () => { isZooming = true; isMoving = true; if (postZoomT) { clearTimeout(postZoomT); postZoomT = 0; } });
  map.on('movestart', () => { isMoving = true; if (postZoomT) { clearTimeout(postZoomT); postZoomT = 0; } });
  map.on('zoomend', settleUpdate);
  map.on('moveend', () => {
    if (!map.isZooming()) isZooming = false;
    if (!map.isMoving()) isMoving = false;
    settleUpdate();
  });
  const P3 = [0, 0, 0];
  const _glows = [], _buses = [], _marks = [], _snows = [], _zzs = [], _raw = [], _gpuLabels = [];
  function update() {
    if (!on || !FEED || !UV) return;
    if (feedDown()) { introActive = false; nverts = 0; ninst = 0; nlinst = 0; SEGS_TRI = []; VIS = []; anyMoving = false; if (FX) FX.set(null); map.triggerRepaint(); labels(); return; }
    const t = now(), z = map.getZoom(), b = map.getBounds();
    const calmNow = isCalm();
    const movingNow = isZooming || isMoving || (map.isMoving && map.isMoving()) || (map.isZooming && map.isZooming());
    if (introActive && calmNow) finishIntro(t);
    const introElapsed = introActive ? Math.max(0, performance.now() - introStartPerf) : 0;
    const introRawU = introActive ? Math.min(1, introElapsed / INTRO_MS) : 1;
    const introEasedU = 1 - Math.pow(1 - introRawU, 3);
    const introAlpha = introActive ? Math.min(1, Math.max(0.15, introElapsed / 260)) : 1;
    if (introActive) introRouteCount = 0;

    const padFrac = z >= 13 ? 0.08 : 0.14;
    const padX = (b.getEast() - b.getWest()) * padFrac + 0.004, padY = (b.getNorth() - b.getSouth()) * padFrac + 0.004;
    const W = b.getWest() - padX, E = b.getEast() + padX, S_ = b.getSouth() - padY, N = b.getNorth() + padY;
    const city = z < 11.5, bearing = map.getBearing();
    const s = BUSMAP.busScale(z);
    bufScale = s; lastUpdateZ = z;
    const [CW, CH] = BUSISO.CELL, [, AY] = BUSISO.ANCHOR;
    const bw = CW * s, bh = CH * s, lift = -(AY - CH / 2) * s;
    const glowR = 12 * 9 * s * 1.35;
    const snowZ = z >= 12.5, snowPx = lerp(z, [[12.5, 10], [15, 14], [18, 18]]);
    const pulseT = calmNow ? 0 : t * 2.4;
    const selTr = selReg && TRACK.get(selReg), selSn = selTr ? snOf(selTr.v[1]) : null;
    const MK0 = 12.6, MK1 = 13.6, mk = UV.disc ? Math.max(0, Math.min(1, (MK1 - z) / (MK1 - MK0))) : 0;
    const mR = lerp(z, [[9, 3.5], [11, 5], [12.6, 7], [13.6, 8]]);
    ref = [mercX((b.getWest() + b.getEast()) / 2), mercY((b.getNorth() + b.getSouth()) / 2)];
    _glows.length = 0; _buses.length = 0; _marks.length = 0; _snows.length = 0; _zzs.length = 0; _raw.length = 0; _gpuLabels.length = 0;
    let pick = null, movingVis = 0;
    VIS.length = 0;

    // Prevent main-thread freeze when crossing z=11.5 or applying full routes: build at most 3.0ms/frame
    const trackStartMs = performance.now();
    const maxTracksPerTick = (movingNow || MOBILE) ? 10 : 28;
    let tracksBuilt = 0;
    const wantLbl = USE_INSTANCED && z >= 14 && !calmNow;
    const lblCap = MOBILE ? 120 : 260;

    for (const [reg, tr] of TRACK) {
      const v = tr.v;
      const cx0 = tr.home ? tr.home[0] : v[3], cy0 = tr.home ? tr.home[1] : v[2];
      if (reg !== selReg && (cx0 < W - 0.03 || cx0 > E + 0.03 || cy0 < S_ - 0.03 || cy0 > N + 0.03)) continue;
      if (reg !== selReg && !passes(v[6])) continue;
      const fl = v[6] || '';
      const waiting = fl.includes('u');
      const ghost = fl.includes('n');
      const frozen = fl.includes('s');
      const depot = fl.includes('p');
      const prevD = tr.lastD;

      let animatedRoute = false;
      if (introActive && !calmNow) {
        if (!tr.introReady) prepIntro(tr, introZoomSnap, t);
        if (tr.introMode === 'route' && !frozen && !waiting && !ghost && !depot && tr.introG) {
          const dCur = tr.introDStart + (tr.introDTarget - tr.introDStart) * introEasedU;
          at(tr.introG, dCur, P3);
          P3[0] += (tr.introDx || 0) * introEasedU;
          P3[1] += (tr.introDy || 0) * introEasedU;
          tr.shown = [P3[0], P3[1]];
          tr.moving = t;
          tr.posType = 'GPS POSITION';
          animatedRoute = true;
          introRouteCount++;
        }
      }

      if (!animatedRoute) {
        if (tr.geoVer !== geoEpoch && !movingNow && tracksBuilt < maxTracksPerTick && performance.now() - trackStartMs < 3.0) {
          tr.ready = false; tr.geoVer = geoEpoch;
        }
        if ((city && !tr.ready) || (!tr.ready && (movingNow || tracksBuilt >= maxTracksPerTick || performance.now() - trackStartMs >= 3.0))) {
          glide(tr, t, P3); tr.shown = [P3[0], P3[1]];
          if (!frozen && !waiting) tr.moving = t;
        } else {
          if (!tr.ready) { makeTrack(tr); tr.geoVer = geoEpoch; tracksBuilt++; }
          posOf(tr, t, P3);
        }
      }

      const lng0 = P3[0], lat0 = P3[1], h = P3[2];
      if (reg !== selReg && (lng0 < W || lng0 > E || lat0 < S_ || lat0 > N)) continue;
      if (tr.lastD != null && prevD != null && tr.lastD - prevD > 0.05) tr.moving = t;
      const rx = mercX(lng0) - ref[0], ry = mercY(lat0) - ref[1];
      _raw.push([tr, rx, ry, h]);
      const mx = rx + (tr.ox || 0), my = ry + (tr.oy || 0);
      const lng = lng0 + (tr.ox || 0) * 360, lat = lat0 - (tr.oy || 0) * 360 * Math.cos(lat0 * Math.PI / 180);
      const st = stOf(fl), col = COLS[st] || (COLS[st] = hex(ST[st].col));
      const isMoving = !frozen && !waiting && !ghost && (animatedRoute || t - (tr.moving || 0) < 3), sel = reg === selReg;
      if (isMoving || tr.from) movingVis++;
      const gray = selReg ? (sel || snOf(v[1]) === selSn ? 0 : 1) : focusSn ? (snOf(v[1]) === focusSn ? 0 : 1) : 0;
      if (isMoving && !sel && !gray) {
        const ph = (reg.charCodeAt(1) * 7 + reg.charCodeAt(reg.length - 1) * 13) % 628 / 100;
        _glows.push([mx, my, glowR, col, (0.30 + 0.14 * Math.sin(pulseT + ph)) * (z < 12 ? 0.6 : 1) * introAlpha]);
      }
      const dir = Math.round((((h - bearing) % 360 + 360) % 360) / 22.5) % 16;
      const still = t - (tr.moving || 0) > 90;
      let sleep = waiting && still;
      if (!sleep && still) {
        if (tr._sleepAt && t - tr._sleepAt < 5) {
          sleep = tr._sleepVal;
        } else {
          const stList = stopsOf(v[1]);
          if (stList && stList.length > 1) {
            const cx = K * Math.cos(lat * Math.PI / 180), far = s_ => Math.hypot((s_[3] - lng) * cx, (s_[2] - lat) * K);
            sleep = Math.min(far(stList[0]), far(stList[stList.length - 1])) < 400;
          }
          tr._sleepAt = t; tr._sleepVal = sleep;
        }
      }
      tr.depot = depot;
      tr.parked = (sleep || tr.depot) && !ghost;
      const key = ST_KEYS[st][dir];
      const ba = (sel ? 1 : ghost ? (gray ? 0.6 : 0.42) : sleep ? 0.5 : 1) * introAlpha;
      if (mk > 0) _marks.push([mx, my, col, gray, ba * mk, h, sel ? 1 : 0, (frozen || sleep || tr.depot || ghost || waiting) ? 0 : 1]);
      if (mk < 1) _buses.push([mx, my, key, gray, ba * (1 - mk), dir * 22.5 + bearing, sel ? 1 : 0]);
      if (!movingNow && z >= 13 && mk < 0.5 && sleep && !ghost && !gray && _zzs.length < 40) _zzs.push([mx, my, (reg.charCodeAt(reg.length - 1) % 10) / 10]);
      if (snowZ && mk < 0.5) {
        const bs = [fl.includes('a') && UV.snow, fl.includes('l') && UV.acc].filter(Boolean);
        bs.forEach((u, i) => _snows.push([mx, my, -(AY * s + snowPx * 0.55), gray, u, (i - (bs.length - 1) / 2) * snowPx * 1.1]));
      }
      if ((wantLbl || (z >= 14 && _gpuLabels.length < lblCap)) && _gpuLabels.length < lblCap && USE_INSTANCED) {
        const rawLbl = busSn(tr) + (depot ? ' · in depot' : tr.parked ? (waiting ? ' · waiting' : ' · parked') : '');
        const txt = rawLbl.length > 22 ? rawLbl.slice(0, 21) + '…' : rawLbl;
        const cHex = gray || tr.parked ? '#8a8a8a' : ST[st].col;
        _gpuLabels.push([mx, my, txt, cHex, gray ? 0.75 : 1, gray]);
      }
      VIS.push([reg, lng, lat, Math.max(14, 12 * 9 * s * 0.45), gray]);
      if (sel) pick = { id: reg, lng, lat, col, rect: UV[key] || [0, 0, 0, 0], bw, bh, lift, mk, discR: mR * 1.35 + 1.75, z };
    }
    anyMoving = movingVis > 0;
    if (introActive && introRawU >= 1) {
      finishIntro(t);
    }
    if (!movingNow) separate(_raw, z, bw);
    if (FX) FX.set(pick);

    nverts = 0; ninst = 0; nlinst = 0; SEGS_TRI = [];
    const glCtx = glLayer.gl;
    // Shadows go to triangle pass (nverts / SEGS_TRI) — skipped while zoomed or pinned in high motion to avoid 8k vertex churn
    if (!movingNow && UV.px && z >= 13 && _buses.length) {
      SEGS_TRI.push([null, 0, 0]);
      const sun = sunNow(), pxm = 9 * s, fade = Math.min(1, z - 13);
      const fastShadow = MOBILE || _buses.length > 100;
      for (const [mx, my, key, g, a, h] of _buses) shadow(mx, my, h, DIMS[key.split(':')[0]] || DIM0, pxm, bearing, sun, fade * (g ? 0.4 : 1) * a * a, UV.px, fastShadow);
      SEGS_TRI[0][2] = nverts;
    }

    if (!USE_INSTANCED) {
      if (nverts > 0 || (_glows.length + _buses.length + _marks.length + _snows.length + _zzs.length)) SEGS_TRI.push([null, nverts, 0]);
      for (const [mx, my, r, c, a] of _glows) quad(mx, my, r, r, UV.glow, -1000, c[0], c[1], c[2], a);
      _buses.sort((p, q) => (q[3] - p[3]) || (p[6] - q[6]) || (p[1] - q[1]));
      for (const bq of _buses) {
        const [mx, my, key, g, a] = bq;
        quad(mx, my, bw, bh, UV[key], -1000, a, a, a, a, lift, 0, g);
      }
      if (_marks.length) {
        _marks.sort((p, q) => (q[3] - p[3]) || (p[6] - q[6]) || (p[1] - q[1]));
        for (const [mx, my, c, g, a, h, sl, run] of _marks) {
          const R = mR * (sl ? 1.35 : 1);
          quad(mx, my, 2 * R + 3.5, 2 * R + 3.5, UV.disc, -1000, 1, 1, 1, a, 0, 0, g);
          quad(mx, my, 2 * R, 2 * R, UV.disc, -1000, c[0], c[1], c[2], a, 0, 0, g);
          if (run) quad(mx, my, R * 1.5, R * 1.5, UV.arrow, h, c[0] * 0.8, c[1] * 0.8, c[2] * 0.8, a, -(R + R * 0.62), 0, g);
        }
      }
      for (const [mx, my, dy, g, u, dx] of _snows) quad(mx, my, snowPx, snowPx, u, -1000, 1, 1, 1, 1, dy, dx, g);
      if (UV.zzz) for (const [mx, my, ph0] of _zzs) for (let k = 0; k < 3; k++) {
        const ph = ((CALM ? 0.5 : t * 0.45) + k / 3 + ph0) % 1, sz = (10 + 10 * ph) * Math.max(1, s * 1.8);
        quad(mx, my, sz, sz, UV.zzz, -1000, 1, 1, 1, Math.sin(Math.PI * ph) * 0.95, -(AY * s + 4 + 26 * ph), 6 + 12 * ph);
      }
      if (SEGS_TRI.length) SEGS_TRI[SEGS_TRI.length - 1][2] = nverts - SEGS_TRI[SEGS_TRI.length - 1][1];
    } else {
      for (const [mx, my, r, c, a] of _glows) quad(mx, my, r, r, UV.glow, -1000, c[0], c[1], c[2], a);
      _buses.sort((p, q) => (q[3] - p[3]) || (p[6] - q[6]) || (p[1] - q[1]));
      for (const bq of _buses) {
        const [mx, my, key, g, a] = bq;
        quad(mx, my, bw, bh, UV[key], -1000, a, a, a, a, lift, 0, g);
      }
      if (_marks.length) {
        _marks.sort((p, q) => (q[3] - p[3]) || (p[6] - q[6]) || (p[1] - q[1]));
        for (const [mx, my, c, g, a, h, sl, run] of _marks) {
          const R = mR * (sl ? 1.35 : 1);
          quad(mx, my, 2 * R + 3.5, 2 * R + 3.5, UV.disc, -1000, 1, 1, 1, a, 0, 0, g);
          quad(mx, my, 2 * R, 2 * R, UV.disc, -1000, c[0], c[1], c[2], a, 0, 0, g);
          if (run) quad(mx, my, R * 1.5, R * 1.5, UV.arrow, h, c[0] * 0.8, c[1] * 0.8, c[2] * 0.8, a, -(R + R * 0.62), 0, g);
        }
      }
      for (const [mx, my, dy, g, u, dx] of _snows) quad(mx, my, snowPx, snowPx, u, -2000, 1, 1, 1, 1, dy, dx, g);
      if (UV.zzz) for (const [mx, my, ph0] of _zzs) for (let k = 0; k < 3; k++) {
        const ph = ((CALM ? 0.5 : t * 0.45) + k / 3 + ph0) % 1, sz = (10 + 10 * ph) * Math.max(1, s * 1.8);
        quad(mx, my, sz, sz, UV.zzz, -2000, 1, 1, 1, Math.sin(Math.PI * ph) * 0.95, -(AY * s + 4 + 26 * ph), 6 + 12 * ph);
      }
      if (_gpuLabels.length && glCtx) {
        labelAtlas.ensure(glCtx);
        // Never block active zoom/pan frames with canvas rasterization + gl.texSubImage2D; reuse cached labels only
        const allowCreate = !movingNow;
        for (const [mx, my, txt, cHex, alpha, gray] of _gpuLabels) {
          const luv = labelAtlas.getUV(glCtx, txt, cHex, allowCreate);
          if (luv) quadLbl(mx, my, LBL_CW * 0.5, LBL_CH * 0.5, luv, alpha, 19, 0, gray);
        }
      }
    }

    glLayer.dirty = true;
    map.triggerRepaint();
    if (!USE_INSTANCED) labels();
    if (follow && selReg) {
      const e = VIS.find(x => x[0] === selReg), c = map.getCenter();
      if (e && (Math.abs(c.lng - e[1]) > 1e-6 || Math.abs(c.lat - e[2]) > 1e-6)) { following = true; map.setCenter([e[1], e[2]]); following = false; }
      SPEAK.tick(TRACK.get(selReg), t);
    }
  }
  let following = false;
  map.on('dragstart', () => { if (follow) { follow = false; syncFollow(); } });

  /* Buses that would be drawn on top of each other - bunched, or several routes at one
     stop - line up along the road instead, like a queue at a stop. Buses closer
     than a bus length form a group (and stay in it until they are half a length
     further apart, so a group does not flicker); the group is laid out along its
     buses' common heading, in the order they stand on the road, and that order
     only changes when one bus has clearly passed another. No sideways push, so a
     sprite never drifts off the road into the buildings, and big groups close up
     rather than spreading down the street. Street zooms only, and only where the
     sprite is drawn: the position on the road is untouched. */
  let grpSeq = 0;
  function separate(raw, z, bw) {
    const EASE = 0.12;
    const ease = (tr, tx, ty) => {
      tr.ox = (tr.ox || 0) + (tx - (tr.ox || 0)) * EASE; tr.oy = (tr.oy || 0) + (ty - (tr.oy || 0)) * EASE;
      if (!tx && !ty && Math.abs(tr.ox) + Math.abs(tr.oy) < 1e-11) tr.ox = tr.oy = 0;
    };
    if (z < 14.5) { for (const [tr] of raw) { tr.grp = 0; if (tr.ox || tr.oy) ease(tr, 0, 0); } return; }
    const minD = bw * 0.8 / (512 * Math.pow(2, z)), far = minD * 1.5;
    const up = raw.map((_, i) => i), root = i => { while (up[i] !== i) i = up[i] = up[up[i]]; return i; };
    const cell = new Map();
    raw.forEach((r, i) => { const k = Math.floor(r[1] / far) + ',' + Math.floor(r[2] / far); (cell.get(k) || cell.set(k, []).get(k)).push(i); });
    for (let i = 0; i < raw.length; i++) {
      const x = raw[i][1], y = raw[i][2], cx = Math.floor(x / far), cy = Math.floor(y / far), gi = raw[i][0].grp;
      for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) for (const j of cell.get((cx + a) + ',' + (cy + b)) || []) {
        if (j <= i) continue;
        const d = Math.hypot(raw[j][1] - x, raw[j][2] - y);
        if (d < (gi && gi === raw[j][0].grp ? far : minD)) up[root(i)] = root(j);
      }
    }
    const groups = new Map();
    raw.forEach((r, i) => { const k = root(i); (groups.get(k) || groups.set(k, []).get(k)).push(r); });
    for (const g of groups.values()) {
      if (g.length === 1) { const tr = g[0][0]; tr.grp = 0; ease(tr, 0, 0); continue; }
      // the group's road: the mean of its buses' headings as an axis (either direction counts the same)
      let sx = 0, sy = 0, mx = 0, my = 0;
      for (const r of g) { const h = (r[3] || 0) * Math.PI / 90; sx += Math.cos(h); sy += Math.sin(h); mx += r[1]; my += r[2]; }
      const ang = Math.atan2(sy, sx) / 2, ux = Math.sin(ang), uy = -Math.cos(ang);
      mx /= g.length; my /= g.length;
      const id = g.reduce((m, r) => r[0].grp && (!m || r[0].grp < m) ? r[0].grp : m, 0) || ++grpSeq;
      for (const r of g) { r[4] = (r[1] - mx) * ux + (r[2] - my) * uy; if (r[0].grp !== id) r[0].rank = r[4] / minD; }
      // keep last frame's order; swap neighbours only once one is clearly past the other
      g.sort((p, q) => (p[0].rank - q[0].rank) || (p[4] - q[4]));
      for (let pass = 0; pass < 2; pass++) for (let k = 0; k + 1 < g.length; k++)
        if (g[k][4] > g[k + 1][4] + minD * 0.5) { const t_ = g[k]; g[k] = g[k + 1]; g[k + 1] = t_; }
      const step = minD * Math.min(1, 4 / (g.length - 1)), cap = minD * 2.5;
      g.forEach((r, k) => {
        const tr = r[0], off = Math.max(-cap, Math.min(cap, (k - (g.length - 1) / 2) * step - r[4]));
        tr.grp = id; tr.rank = k - (g.length - 1) / 2;
        ease(tr, off * ux, off * uy);
      });
    }
  }

  /* Route numbers under the buses, street zooms only. Plain HTML labels moved with
     the bus on every frame: a symbol layer refreshed from moving points re-places
     and fades each label in again at street zoom, so the numbers flickered. */
  const LBL = new Map();
  let lblBox = null;
  function labels() {
    if (USE_INSTANCED) return;
    if (!lblBox) {
      lblBox = document.createElement('div'); lblBox.className = 'lv-lbls';
      map.getCanvasContainer().appendChild(lblBox);
    }
    const show = on && running && map.getZoom() >= 14;
    const seen = new Set();
    if (show) for (const [reg, lng, lat, , gray] of VIS.slice(0, 400)) {
      const tr = TRACK.get(reg); if (!tr) continue;
      let el = LBL.get(reg);
      if (!el) { el = document.createElement('span'); LBL.set(reg, el); lblBox.appendChild(el); }
      const sn = busSn(tr) + (tr.depot ? ' · in depot' : tr.parked ? (tr.v[6].includes('u') ? ' · waiting' : ' · parked') : ''), c = gray || tr.parked ? '#8a8a8a' : lvCol(tr.v[6]);
      if (el._sn !== sn) { el.textContent = sn.length > 22 ? sn.slice(0, 21) + '…' : sn; el.title = sn; el._sn = sn; }
      if (el._c !== c) { el.style.color = c; el._c = c; el.classList.toggle('dim', !!gray); }
      el._ll = [lng, lat];
      seen.add(reg);
    }
    for (const [reg, el] of LBL) if (!seen.has(reg)) { el.remove(); LBL.delete(reg); }
    placeLabels();
  }
  function placeLabels() {
    if (USE_INSTANCED) return;
    for (const el of LBL.values()) {
      const q = map.project(el._ll);
      el.style.transform = `translate(${Math.round(q.x)}px, ${Math.round(q.y)}px) translate(-50%, 14px)`;
    }
  }
  map.on('move', () => { if (!USE_INSTANCED && LBL.size) placeLabels(); });

  /* Pace: how often bus positions are recomputed. The map itself redraws on
     every pan or zoom regardless; this is only the animation clock. */
  function interval() {
    const z = map.getZoom();
    if (isCalm()) return 3000;
    if (introActive) return MOBILE ? 20 : 16;
    if (SAVE) return 3000;
    if (isZooming || isMoving) return 180;
    if (z < 11) return 2000;
    if (!anyMoving && !selReg) return MOBILE ? 240 : 180;
    if (z < 13) return MOBILE ? 450 : 250;
    return MOBILE ? 65 : 33;
  }
  let lastU = 0;
  function loop(ts) {
    if (!running) return;
    rafId = requestAnimationFrame(loop);
    if (document.hidden || !FEED) return;
    const movingNow = isZooming || isMoving;
    if (movingNow && !introActive) {
      const z = map.getZoom();
      // Only refresh CPU buffers mid-zoom at the single disc<->3D transition (z=13.1); GPU u_sprScale handles smooth zooming everywhere else
      const crossedSwitch = (lastUpdateZ < 13.1 && z >= 13.1) || (lastUpdateZ >= 13.1 && z < 13.1);
      if (!isZooming || !crossedSwitch) return;
    }
    if (ts - lastU < interval()) return;
    lastU = ts;
    update();
  }

  function addLayers() {
    if (map.getLayer('live-gl')) return;
    const retry = () => { if (on && !map.getLayer('live-gl')) addLayers(); };
    if (!map.getStyle() && !map.getSource('routes')) {
      map.once('styledata', retry);
      return;
    }
    try {
      map.addLayer(glLayer);
      if (FX) FX.add('live-gl');
    } catch (e) {
      map.once('styledata', retry);
    }
  }
  // clicks: the nearest drawn bus within reach of the tap
  function busAt(p) {
    if (!on || !running) return null;
    let best = null, bd = Infinity;
    for (const [reg, lng, lat, half] of VIS) {
      const q = map.project([lng, lat]), d = Math.hypot(q.x - p.x, q.y - p.y);
      if (d < Math.max(14, half) && d < bd) { bd = d; best = reg; }
    }
    return best;
  }
  window.liveBusAt = p => !!busAt(p);
  map.on('click', e => { const r = busAt(e.point); if (r) openBus(r); });
  const HOVER_LAYERS = ['stops', 'stop-icons', 'stop-clusters', 'termini-pins', 'metro-stations', 'routes', 'route-labels'];
  let hoverT = 0;
  map.on('mousemove', e => {
    if (isZooming || (map.isMoving && map.isMoving())) return;
    if (performance.now() - hoverT < 90) return; hoverT = performance.now();
    if (busAt(e.point)) map.getCanvas().style.cursor = 'pointer';
    else if (map.getCanvas().style.cursor === 'pointer') {
      const activeLyrs = HOVER_LAYERS.filter(id => map.getLayer(id));
      if (!activeLyrs.length || !map.queryRenderedFeatures(e.point, { layers: activeLyrs }).length) {
        map.getCanvas().style.cursor = '';
      }
    }
  });
  // "c:<name>": a bus the collector could not place on one of our workings (a service
  // Chennai One does not carry, e.g. Chennai Ula) — shown under the operator's route name
  // the number shown for a bus: the collector's own when it differs from the working's
  // (a 570S bus placed on P570S's stops), else the working's
  const busSn = tr => tr.v[8] || snOf(tr.v[1]);
  /* A bus whose trip matched none of our workings comes as "c:<MTC's number>", and MTC's numbers carry
     variant tags ours don't: "113 CT2" is our 113CT, "A51CT 1" is A51CT, "M51R" is M51RCT. Resolve the
     way the route build matched them (chennai_one dataset/mtcits_supplement.py service_no), so the
     card still shows the route; the bus label keeps MTC's own number (busSn). */
  const svcNo = rno => { const t = String(rno).trim().split(/\s+/); let o = t[0];
    t.slice(1).forEach(x => { if (/^(CT|CUT)\d*$/i.test(x)) o += 'CT'; else if (!/^(R|RE|E|D|C)?\d*$/i.test(x)) o += x; });
    return o.toUpperCase().replace(/[^A-Z0-9]/g, ''); };
  const snOf = code => { const f = codeFeat(code); if (f) return f.properties.sn || f.properties.route_name;
    const raw = String(code).replace(/^c:/, ''); if (ROUTE_IDX[raw]) return raw;
    const s = svcNo(raw);
    return [s, s + 'CT', s.replace(/CT$/, '')].find(x => x && ROUTE_IDX[x]) || raw; };

  let DWELL_P = null;
  const dwellOf = sid => (DWELL_P || (DWELL_P = fetch('live/dwell.json?t=' + Math.floor(Date.now() / 3600000)).then(r => r.ok ? r.json() : null).catch(() => null)))
    .then(j => (j && j.stop && sid && j.stop[sid]) || null);

  /* ── watching: the route of the open bus, or the picked route, is polled fast on the
     server while anyone has it open. One ping a minute; the server caps how many routes. */
  const watchSn = () => {
    if (!on) return null;
    if (selReg) { const tr = TRACK.get(selReg); return tr ? snOf(tr.v[1]) : null; }
    return focusSn;
  };
  let watchedAt = 0, watchedSn = null;
  function watchPing(force) {
    const sn = watchSn();
    if (!sn || document.hidden) return;
    if (!force && sn === watchedSn && Date.now() - watchedAt < 60000) return;
    watchedSn = sn; watchedAt = Date.now();
    fetch('api/watch', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ sn }) }).catch(() => {});
  }
  const watchT = setInterval(watchPing, 15000);

  /* ── polling ── */
  let inspectStale = false;
  function poll() {
    if (document.hidden) return;
    const qs = `t=${Math.floor(Date.now() / 10000)}${inspectStale ? '&include_stale=1' : ''}`;
    fetch(`${URL_}?${qs}`, { cache: 'no-store' })
      .then(r => r.ok ? r.json() : Promise.reject(r.status))
      .then(j => {
        if (!j || !Array.isArray(j.v)) throw 0;
        const h = j.health || {};
        if (inspectStale && (j.status === 'online' || (h.fresh_vehicles || 0) > 0)) inspectStale = false;
        FEED = parse(j); feedErr = false;
        ingest(FEED);
        startIntroIfReady();
        update(); pill(false);
        if (cardStop) paintStopArrivals();
        if (cardBus) paintBus(cardBus, false);
        else if (focusSn) liveOnRoute();
      })
      .catch(() => { pill(true); });
  }
  function ensureStops() {
    if (ROUTE_STOPS !== undefined) return Promise.resolve();
    const loader = window.__loadRouteStops ? window.__loadRouteStops() : dataJoin('route_stops.json');
    return loader.then(j => { if (ROUTE_STOPS === undefined) ROUTE_STOPS = j; })
      .catch(() => {});
  }
  function start() {
    ensureTimings();
    addLayers();
    ensureStops().then(() => { for (const tr of TRACK.values()) tr.ready = false; GEO.clear(); });
    poll();
    clearInterval(pollT);
    // every 10 s while a bus or route is open (the collector polls those every 15 s), else POLL_MS
    let lastPoll = Date.now();
    pollT = setInterval(() => {
      if (watchSn() || Date.now() - lastPoll >= POLL_MS - 500) { lastPoll = Date.now(); poll(); }
    }, 10000);
    if (!running) { running = true; rafId = requestAnimationFrame(loop); }
    pill();
  }
  function stop() {
    clearInterval(pollT); pollT = null; running = false; introActive = false;
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    nverts = 0; ninst = 0; SEGS_TRI = []; SEGS_INST = []; VIS = []; if (FX) FX.set(null); map.triggerRepaint(); labels();
    pill();
    if (cardStop) paintStopArrivals();
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden && on) poll(); });

  /* ── filters (in the strip at the bottom): tap a bus type to hide or show it, or show
     only wheelchair-accessible buses. LIVE, at the top, stays a status. ── */
  // one chip per MTC service type (ST above)
  const GROUPS = Object.entries(ST).map(([k, t]) => [k, k === 'ac' ? 'snow' : 'bus', t.name]);
  const groupOf = stOf;
  const FILT = (() => { try { const j = JSON.parse(localStorage.getItem('pmpmlLiveFilter1') || '{}'); return { off: (j.off || []).filter(g => ST[g]), wc: false, ng: !!j.ng }; } catch (e) { return { off: [], wc: false, ng: false }; } })();
  const saveFilt = () => { try { localStorage.setItem('pmpmlLiveFilter1', JSON.stringify(FILT)); } catch (e) {} };
  const passes = fl => !FILT.off.includes(groupOf(fl)) && (!FILT.ng || !fl.includes('n'));
  const filtered = () => FILT.off.length > 0 || FILT.ng;

  /* ── status pill ── (mounted cleanly inside AppHeader's #pb-header-live slot) */
  const pillEl = document.createElement('div');
  pillEl.id = 'live-pill';
  ($('pb-header-live') || document.body).appendChild(pillEl);
  let feedErr = false, wasDown = false;
  const heard = F => F.heard != null ? F.heard : (F.heard = F.v.some(v => v[5] > F.t - 300 && v[5] < F.t + 600));
  const feedStatus = () => {
    if (!FEED && !feedErr) return 'wait';
    if (feedErr || !FEED) return 'offline';
    const st = String(FEED.status || (FEED.health && FEED.health.status) || '').toLowerCase();
    if (st === 'offline') return 'offline';
    if (st === 'stale') return 'stale';
    if (st === 'delayed') return 'delayed';
    if (st === 'partial') return 'partial';
    if (st === 'online' && FEED.v && FEED.v.length > 0) return 'online';
    if (!FEED.v || FEED.v.length === 0) return 'offline';
    if (now() - FEED.t > 1800) return 'stale';
    if (now() - FEED.t > 180 || !heard(FEED)) return 'delayed';
    return 'online';
  };
  const feedDown = () => {
    const s = feedStatus();
    return s === 'offline' || s === 'wait' || (s === 'stale' && !inspectStale);
  };
  const fmtUpd = raw => {
    if (!raw) return '';
    try {
      const d = typeof raw === 'number' ? new Date(raw * 1000) : new Date(raw);
      if (isNaN(d.getTime())) return '';
      const optsDay = { day: 'numeric', month: 'short', timeZone: 'Asia/Kolkata' };
      const optsTm = { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' };
      const today = new Date().toLocaleDateString('en-GB', optsDay);
      const day = d.toLocaleDateString('en-GB', optsDay);
      const tm = d.toLocaleTimeString('en-GB', optsTm);
      return day === today ? `${tm} IST` : `${day} ${tm} IST`;
    } catch (e) { return ''; }
  };
  pillEl.addEventListener('click', e => {
    if (e.target && e.target.id === 'lv-insp') {
      e.stopPropagation();
      inspectStale = !inspectStale;
      poll();
      return;
    }
    if (window.__PUNE_FEATURES__) window.__PUNE_FEATURES__.setTab('live');
  });
  function pill(err) {
    if (err !== undefined) feedErr = !!err;
    if (!on) {
      pillEl.classList.remove('show');
      window.dispatchEvent(new CustomEvent('pune-live-update', { detail: { status: 'paused', feed: FEED, on: false } }));
      return;
    }
    pillEl.classList.add('show');
    const st = feedStatus(), down = st === 'offline', isStale = st === 'stale';
    pillEl.classList.toggle('down', down);
    pillEl.classList.toggle('stale', isStale);
    pillEl.classList.toggle('delayed', st === 'delayed');
    pillEl.classList.toggle('partial', st === 'partial');
    pillEl.classList.toggle('online', st === 'online');
    pillEl.classList.toggle('wait', st === 'wait');
    if (down !== wasDown) { wasDown = down; if (down) toast('Live vehicle data currently unavailable.'); update(); }
    const shown = FEED ? FEED.v.filter(v => passes(v[6])).length : 0;
    const count = FEED ? (filtered() ? `${shown.toLocaleString('en-IN')} of ${FEED.v.length.toLocaleString('en-IN')}` : FEED.v.length.toLocaleString('en-IN')) + ' buses' : '';
    const h = (FEED && FEED.health) || {};
    const errTip = h.status_reason || h.error || '';
    if (errTip) pillEl.title = String(errTip);
    const lastFixLbl = fmtUpd(h.last_gps_update || h.last_vehicle_timestamp || (FEED && FEED.upstream_t > 0 ? FEED.upstream_t : null));
    const lastPollLbl = fmtUpd(h.last_successful_fetch);
    const compact = window.innerWidth <= 960;
    const fixShort = lastFixLbl ? lastFixLbl.replace(' IST', '') : '';
    let bodyHtml = `<span>connecting…</span>`;
    if (down) {
      bodyHtml = compact
        ? `<span><b>OFFLINE</b> · No GPS</span>`
        : `<span><b>OFFLINE</b> · Live GPS unavailable</span>`;
    } else if (isStale) {
      const staleN = h.stale_vehicles != null ? Number(h.stale_vehicles) : 0;
      const lbl = inspectStale
        ? `<b>STALE</b><span>${shown.toLocaleString('en-IN')} frozen</span>`
        : `<b>STALE</b><span>0 live · ${staleN.toLocaleString('en-IN')} stale</span>`;
      const btn = `<button type="button" id="lv-insp" class="lv-insp${inspectStale ? ' on' : ''}">${inspectStale ? 'Hide' : 'Inspect'}</button>`;
      bodyHtml = `${lbl}${btn}`;
    } else if (st === 'delayed') {
      bodyHtml = compact
        ? `<b>DELAYED</b><span>${shown} · ${ago(now() - FEED.t)}</span>`
        : `<b>DELAYED</b><span>${shown} buses · ${ago(now() - FEED.t)}</span>`;
    } else if (st === 'partial') {
      const freshN = h.fresh_vehicles != null ? h.fresh_vehicles : shown;
      bodyHtml = compact
        ? `<b>PARTIAL</b><span>${freshN} live</span>`
        : `<b>PARTIAL</b><span>${freshN} fresh${fixShort ? ` · ${fixShort}` : ''}</span>`;
    } else if (FEED && st === 'online') {
      bodyHtml = compact
        ? `<b>ONLINE</b><span>${shown.toLocaleString('en-IN')} live</span>`
        : `<b>ONLINE</b><span>${count}${fixShort ? ` · ${fixShort}` : ''}</span>`;
    }
    pillEl.innerHTML = `<span class="lv-live"><span class="dot"></span>${bodyHtml}</span>`;
    strip();
    window.dispatchEvent(new CustomEvent('pune-live-update', { detail: { status: st, feed: FEED, on: true, shown } }));
  }
  const stripEl = document.createElement('div');
  stripEl.id = 'lv-strip';
  document.body.appendChild(stripEl);
  let MORE = false;
  function strip() {
    if (!on) { stripEl.classList.remove('show'); return; }
    stripEl.classList.add('show');
    const st = feedStatus(), h = (FEED && FEED.health) || {};
    const n = {}; if (FEED) for (const v of FEED.v) { const g = groupOf(v[6]); n[g] = (n[g] || 0) + 1; }
    const groups = GROUPS.slice().sort((x, y) => (n[y[0]] || 0) - (n[x[0]] || 0));
    const chip = ([g, icon, name]) => `<button class="lv-f${FILT.off.includes(g) ? ' off' : ''}" data-g="${g}" aria-pressed="${!FILT.off.includes(g)}" title="${FILT.off.includes(g) ? 'Show' : 'Hide'} ${name}"><i style="background:${ST[g].col}">${ic(icon, 10)}</i><span>${name}</span>${FEED ? `<b class="lv-n">${(n[g] || 0).toLocaleString('en-IN')}</b>` : ''}</button>`;
    const nN = FEED ? FEED.v.reduce((k, v) => k + (v[6].includes('n') ? 1 : 0), 0) : 0;
    const ngB = `<button class="lv-f ng${FILT.ng ? ' on' : ''}" data-ng aria-pressed="${FILT.ng}" title="Toggle unassigned vehicles"><i style="background:#9a9aa0">${ic('bus', 10)}</i><span>${FILT.ng ? 'No trip: hidden' : 'Hide no-trip'}</span>${FEED ? `<b class="lv-n">${nN.toLocaleString('en-IN')}</b>` : ''}</button>`;
    const staleH = (st === 'stale' && !inspectStale && (h.stale_vehicles || 0) > 0)
      ? `<span class="lv-f" style="cursor:default;color:var(--muted)" title="Stale GPS observations withheld from live view"><i style="background:#94a3b8">${ic('clock', 10)}</i><span>Stale withheld</span><b class="lv-n">${Number(h.stale_vehicles).toLocaleString('en-IN')}</b></span>`
      : '';
    const extra = staleH ? [staleH, ngB] : [ngB];
    const MAIN = 3, all = groups.length + extra.length <= MAIN + 1;
    const active = FILT.off.length + (FILT.ng ? 1 : 0);
    const html = all ? `<div class="key">${groups.map(chip).join('')}${extra.join('')}</div>`
      : `<div class="key">${groups.slice(0, MAIN).map(chip).join('')}`
        + `<button class="lv-f lv-more${MORE ? ' on' : ''}" data-more aria-expanded="${MORE}" title="Every kind of bus, accessible buses"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M3 6h18M6 12h12M10 18h4"/></svg><em>Filters</em>${active ? `<b class="lv-dotn">${active}</b>` : ''}<span class="chev">${MORE ? '▾' : '▴'}</span></button></div>`
        + (MORE ? `<div class="lv-drop" role="menu"><div class="lv-dh">Kinds of bus</div>${groups.map(chip).join('')}${extra.length ? `<div class="lv-dh">Show</div>${extra.join('')}` : ''}</div>` : '');
    if (html === stripEl._html) return;
    const had = !!stripEl.querySelector('.lv-drop');
    stripEl._html = html;
    const t = document.createElement('div'); t.id = 'lv-strip'; t.className = stripEl.className; t.innerHTML = html;
    morph(stripEl, t);
    const d = stripEl.querySelector('.lv-drop'); if (d && !had) d.classList.add('anim');
  }
  const morph = (a, b) => {    // make node a look like node b, touching only what differs
    if (a.nodeName !== b.nodeName) { a.replaceWith(b); return; }
    if (a.nodeType === 3) { if (a.data !== b.data) a.data = b.data; return; }
    if (a.nodeType !== 1) return;
    for (const n of [...a.attributes]) if (!b.hasAttribute(n.name)) a.removeAttribute(n.name);
    for (const n of [...b.attributes]) if (a.getAttribute(n.name) !== n.value) a.setAttribute(n.name, n.value);
    const ka = [...a.childNodes], kb = [...b.childNodes];
    kb.forEach((n, i) => i < ka.length ? morph(ka[i], n) : a.appendChild(n));
    ka.slice(kb.length).forEach(n => n.remove());
  };

  // a click anywhere else closes the menu (a button redrawn by its own click is no longer in the page: not "elsewhere")
  document.addEventListener('click', e => { if (MORE && e.target.isConnected && !stripEl.contains(e.target)) { MORE = false; strip(); } });
  stripEl.addEventListener('click', e => {
    const b = e.target.closest('.lv-f'); if (!b) return;
    e.stopPropagation();
    if (b.dataset.more != null) { MORE = !MORE; strip(); return; }
    if (b.dataset.g) {
      const g = b.dataset.g, i = FILT.off.indexOf(g);
      if (i >= 0) FILT.off.splice(i, 1); else FILT.off.push(g);
      if (FILT.off.length === GROUPS.length) FILT.off = FILT.off.filter(x => x !== g);   // never hide everything
    } else if (b.dataset.wc != null) FILT.wc = !FILT.wc;
    else if (b.dataset.ng != null) FILT.ng = !FILT.ng;
    saveFilt(); pill(); update();
    if (cardStop) paintStopArrivals();
  });
  const pillT = setInterval(() => on && pill(), 15000);
  window.addEventListener('resize', () => on && pill());

  /* ── cards ── */
  const hhmm = t => new Date(t * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata' });
  const inMin = t => { const m = Math.round((t - now()) / 60); return m <= 0 ? 'due' : `${m} min`; };
  /* Lucide icons (ISC licence), the set the rest of the map uses */
  const ICON = {
    access: '<circle cx="16" cy="4" r="1"/><path d="m18 19 1-7-6 1"/><path d="m5 8 3-3 5.5 3-2.36 3.5"/><path d="M4.24 14.5a5 5 0 0 0 6.88 6"/><path d="M13.76 17.5a5 5 0 0 0-6.88-6"/>',
    flag: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><line x1="4" x2="4" y1="22" y2="15"/>',
    seat: '<path d="M19 9V6a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v3"/><path d="M3 16a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5a2 2 0 0 0-4 0v1.5a.5.5 0 0 1-.5.5h-9a.5.5 0 0 1-.5-.5V11a2 2 0 0 0-4 0z"/><path d="M5 18v2"/><path d="M19 18v2"/>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    full: '<circle cx="12" cy="12" r="10"/><path d="m4.9 4.9 14.2 14.2"/>',
    clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    late: '<path d="M5 22h14"/><path d="M5 2h14"/><path d="M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22"/><path d="M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2"/>',
    early: '<polygon points="13 19 22 12 13 5 13 19"/><polygon points="2 19 11 12 2 5 2 19"/>',
    noshow: '<path d="M9.88 9.88a3 3 0 1 0 4.24 4.24"/><path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c7 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68"/><path d="M6.61 6.61A13.526 13.526 0 0 0 2 12s3 7 10 7a9.74 9.74 0 0 0 5.39-1.61"/><line x1="2" x2="22" y1="2" y2="22"/>',
    skip: '<path d="m15 9-6 6"/><path d="M2.586 16.726A2 2 0 0 1 2 15.312V8.688a2 2 0 0 1 .586-1.414l4.688-4.688A2 2 0 0 1 8.688 2h6.624a2 2 0 0 1 1.414.586l4.688 4.688A2 2 0 0 1 22 8.688v6.624a2 2 0 0 1-.586 1.414l-4.688 4.688a2 2 0 0 1-1.414.586H8.688a2 2 0 0 1-1.414-.586z"/><path d="m9 9 6 6"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    back: '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
    pin: '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/>',
    snow: '<line x1="2" x2="22" y1="12" y2="12"/><line x1="12" x2="12" y1="2" y2="22"/><path d="m20 16-4-4 4-4"/><path d="m4 8 4 4-4 4"/><path d="m16 4-4 4-4-4"/><path d="m8 20 4-4 4 4"/>',
    bolt: '<path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"/>',
    share: '<path d="M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8"/><polyline points="16 6 12 2 8 6"/><line x1="12" x2="12" y1="2" y2="15"/>',
    bus: '<path d="M8 6v6M15 6v6M2 12h19.6M18 18h3s.5-1.7.8-2.8c.1-.4.2-.8.2-1.2 0-.4-.1-.8-.2-1.2l-1.4-5C20.1 6.8 19.1 6 18 6H4a2 2 0 0 0-2 2v10h3"/><circle cx="7" cy="18" r="2"/><path d="M9 18h5"/><circle cx="16" cy="18" r="2"/>',
  };
  const ic = (k, sz = 16) => `<svg viewBox="0 0 24 24" width="${sz}" height="${sz}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[k]}</svg>`;
  /* Bus features as icon badges, not words: a bolt for electric, a snowflake
     for AC, the metro app's step-free icon for low floor (every low-floor bus,
     AC or not, has a ramp). A diesel non-AC bus has no badge at all. */
  const badge = (k, bg, title, cls = '') => `<span class="lv-ico${cls}" style="background:${bg}" title="${title}" aria-label="${title}">${ic(k, 12)}</span>`;
  const chips = fl => {
    const f = String(fl || '');
    return (f.includes('a') ? badge('snow', '#e4f3ff', 'AC reported by tracker', ' ac') : '')
      + (f.includes('p') ? `<span class="lv-chip" style="background:#8a8a8e">In depot · not in service</span>`
        : f.includes('u') ? `<span class="lv-chip" style="background:#8a8a8e">Waiting for next trip</span>` : '');
  };
  const ago = s => s < 90 ? `${Math.max(0, Math.round(s))} s` : `${Math.round(s / 60)} min`;

  /* ── shareable state: the address bar always holds a link to what is open,
     and the Share button hands out the short link whose card WhatsApp, X and
     Facebook can show (/r /s /b, served by share_api.py) ── */
  // short share links on whichever domain the map is served from (maps.reclaim.city, or the old maps.reclaimchennai.city)
  const ORIGIN = location.origin;
  let SHARE = null;
  function setShare(q, short, title) {
    SHARE = { url: ORIGIN + short, title };                          // /r /s /b: share pages with cards
    try { history.replaceState(null, '', q ? '?' + q : location.pathname); } catch (e) {}
    shareBtn.classList.toggle('on', !!q);
  }
  const shareBtn = document.createElement('button');
  shareBtn.className = 'cclose lv-share'; shareBtn.setAttribute('aria-label', 'Share'); shareBtn.title = 'Share';
  shareBtn.innerHTML = ic('share', 15);
  $('card-close').after(shareBtn);
  const toast = msg => {
    let t = $('lv-toast');
    if (!t) { t = document.createElement('div'); t.id = 'lv-toast'; document.body.appendChild(t); }
    t.textContent = msg; t.classList.add('show'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 2200);
  };
  shareBtn.addEventListener('click', async e => {
    e.stopPropagation();
    if (!SHARE) return;
    if (navigator.share) { try { await navigator.share({ title: SHARE.title, text: SHARE.title, url: SHARE.url }); return; } catch (err) { if (err && err.name === 'AbortError') return; } }
    try { await navigator.clipboard.writeText(SHARE.url); toast('Link copied'); } catch (err) { toast(SHARE.url); }
  });

  /* One card for a bus: its own header (route, destination, registration, GPS
     age, badges, report, crowding) on top of the route card of the working it
     is running — workings, timings and the stop diagram — with the bus's
     progress drawn on that diagram. The map stays where the rider was looking. */
  function openBus(reg) {
    const tr = TRACK.get(reg); if (!tr) return;
    const code = tr.v[1], sn = snOf(code);
    if (selStopMarker) { selStopMarker.remove(); selStopMarker = null; }
    const cam = { center: map.getCenter(), zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch() };
    if (ROUTE_IDX[sn]) { baseSelect(sn, code); map.stop(); map.jumpTo(cam); } else showCard();
    selReg = reg; cardBus = reg; cardStop = null;
    paintBus(reg, true); showBusRoute(code); update(); watchPing();
    showPicked(tr);
    setShare(`pune-bus=${encodeURIComponent(reg)}`, `/pune-bus/${encodeURIComponent(reg)}`, `Bus ${reg} on route ${busSn(tr)} — live on the Pune PMPML map`);
  }
  /* Opened from a list, a search or a link, a bus could be anywhere, or a speck at city zoom
     (rider, 17 Nov: "I have to search where the bus is"). If it is not well inside what is
     visible past the cards, the map moves to it; zoomed far out, in to where the bus reads. */
  // where the middle of what is visible past the cards is, as a one-off offset: padding on easeTo / flyTo
  // stays on the map afterwards (MapLibre) and would shift every later move and the Follow centring
  const padOff = () => { const p = BUSMAP.fitPad(); return [(p.left - p.right) / 2, (p.top - p.bottom) / 2]; };
  function showPicked(tr) {
    const p = posOf(tr, now(), [0, 0, 0]), pad = BUSMAP.fitPad(), c = map.getCanvas();
    const pt = map.project([p[0], p[1]]), w = c.clientWidth, h = c.clientHeight;
    const inside = pt.x > pad.left + 24 && pt.x < w - pad.right - 24 && pt.y > pad.top + 24 && pt.y < h - pad.bottom - 24;
    if (inside && map.getZoom() >= 11) return;
    map.easeTo({ center: [p[0], p[1]], zoom: Math.max(map.getZoom(), 12.5), offset: padOff(), duration: 800, essential: true });
  }
  // trace the bus's own working on the map, the way tapping a route does
  function showBusRoute(code) {
    let f = codeFeat(code);
    const hasCoords = f && f.geometry && (f.geometry.type === 'MultiLineString' ? f.geometry.coordinates.length : (f.geometry.coordinates || []).length);
    if (!hasCoords && window.__PUNE_APP__ && window.__PUNE_APP__.ensureFullRoutes) {
      window.__PUNE_APP__.ensureFullRoutes().then(() => {
        CODE_FEAT = null;
        if (cardBus && TRACK.has(cardBus) && TRACK.get(cardBus).v[1] === code) showBusRoute(code);
      });
    }
    if (!hasCoords || !map.getSource('sel')) return;
    const sn = snOf(code);
    selMarkers.forEach(m => m.remove()); selMarkers = [];
    map.getSource('sel').setData({ type: 'FeatureCollection', features: [{ type: 'Feature', geometry: f.geometry, properties: { ...f.properties, color: f.properties.color || hashColor(sn) } }] });
    map.setPaintProperty('routes', 'line-opacity', 0.18);
    map.setPaintProperty('sel-line', 'line-width', 5);
    map.setPaintProperty('sel-glow', 'line-width', 14); map.setPaintProperty('sel-glow', 'line-blur', 8);
    map.setLayoutProperty('sel-arrows', 'visibility', 'visible');
  }
  function paintBus(reg, first) {
    const tr = TRACK.get(reg);
    if (!tr) { const bb = $('lv-busbar'); if (bb) bb.innerHTML = '<div class="lv-note">This bus is no longer reporting.</div>'; return; }
    const [, code, , , , fix, fl] = tr.v, sn = code ? busSn(tr) : 'Unmatched Trip', st = code ? (stopsOf(code) || []) : [];
    const repSn = tr.v[8] ? String(tr.v[8]).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])) : '';
    const f = code ? codeFeat(code) : null, dest = f ? f.properties.destinatio : (st.length ? st[st.length - 1][1] : '');
    const posLbl = tr.posType || (fl.includes('s') ? 'STALE POSITION' : (fl.includes('i') ? 'INTERPOLATED POSITION' : 'GPS POSITION'));
    const unmTitle = repSn ? `Reported route ${repSn} (GTFS match missing)` : 'Route unavailable (GTFS match missing)';
    $('card-title').innerHTML = `${code ? tagHTML(sn, f && f.properties.category) : '<span class="service-tag" style="background:#64748b">UNMATCHED</span>'}<span class="ttl"><span>${!code ? unmTitle : fl.includes('n') ? 'Not on a trip' : '→ ' + (dest || '')}</span></span>`;
    $('card-sub').innerHTML = `<span class="lv-busline">${chips(fl)}Bus <b>${reg}</b> &middot; GPS ${ago(now() - fix)} ago &middot; <span class="pb-eta-tag">${posLbl}</span></span><span class="lv-mnext" id="lv-mnext"></span>`;
    let bar = $('lv-busbar');
    if (!bar || first) {
      if (bar) bar.remove();
      bar = document.createElement('div'); bar.id = 'lv-busbar';
      $('card-body').prepend(bar);
    }
    const hNow = new Date(Date.now() + 19800000).getUTCHours(), cr = crowdOf(code, hNow);
    let crowdHTML = '';
    if (cr) {
      const bars = Array.from({ length: 24 }, (_, h) => crowdRatio(code, h, cr.we));
      const mx = Math.max(1.6, ...bars.filter(x => x != null));
      crowdHTML = `<div class="seclbl">Crowding now · estimated</div>`
        + `<div class="lv-crowd"><span style="color:${CROWD_COL[cr.level]}">${PEOPLE} <b>${CROWD_NAMES[cr.level]}</b></span>`
        + `<span>${Math.round(cr.p * 100)}% chance you'll stand</span></div>`
        + `<div class="lv-bars" title="Estimated crowding by hour on this working">${bars.map((x, h) => `<i style="height:${x == null ? 2 : Math.max(2, 100 * x / mx)}%;background:${x == null ? '#e7e2d6' : CROWD_COL[x < 0.75 ? 0 : x < 1.3 ? 1 : 2]};${h === hNow ? 'outline:1.5px solid #1c1c1e;outline-offset:1px' : ''}"></i>`).join('')}</div>`
        + `<div class="lv-axis"><span>00</span><span>06</span><span>12</span><span>18</span><span>23</span></div>`;
    }
    const lv = lvOf(fl), lvl = cr ? cr.level : 1, stype = stOf(fl);
    // the stop it is heading for, with MTC's own time for it
    const t = now(), nx = tr.v[7].find(([, et]) => et > t - 20), ns = nx && st[nx[0]];
    const wait = fl.includes('u');
    // the bus itself, in 3D: the hero is built once per bus and kept while the rest of the card refreshes
    if (!bar._hero || bar._k !== reg + stype) {
      bar._k = reg + stype;
      bar.innerHTML = `<div class="lv-hero" id="lv-hero"></div><div id="lv-busfacts"></div><div id="lv-alsoroute"></div>`;
      bar._hero = true;
      hero3D($('lv-hero'), stype, BUSISO.portrait(lv, lvl), ST[stype].name);
    }
    // its route number and destination on the model's own boards (front, rear, side LED: what it has)
    const hero = $('lv-hero');
    if (hero && hero._board !== sn + '|' + dest) { hero._board = sn + '|' + dest; hero._sign = { sn: String(sn), dest: fl.includes('n') ? '' : dest || '' }; signBoards(hero); }
    const shade = shadeOf(tr);
    // flag o: MTC's trip progress put the next stop far from the bus's GPS (stuck at the first stop, or another trip's), so the collector dropped its stops and times
    // a bus waiting away from where its next trip starts (L0016 at the airport, listed from Tambaram West, 18 Nov):
    // say where it stands now, so the card never claims it is somewhere it visibly is not
    let at = '';
    if (wait && ns) {
      const cx = K * Math.cos(tr.v[2] * Math.PI / 180), dm = s_ => Math.hypot((s_[3] - tr.v[3]) * cx, (s_[2] - tr.v[2]) * K);
      const away = dm(ns);
      if (away > 600) {
        const near = st.reduce((b, s_) => dm(s_) < dm(b) ? s_ : b, st[0]);
        at = `<dt>Now at</dt><dd>${dm(near) < 400 ? `${near[1]}, ` : ''}${away < 1000 ? Math.round(away / 10) * 10 + ' m' : (away / 1000).toFixed(1) + ' km'} from ${ns[1]}</dd>`;
      }
    }
    const curPos = `${Number(tr.v[2]).toFixed(4)}, ${Number(tr.v[3]).toFixed(4)}`;
    $('lv-busfacts').innerHTML = `<dl class="bm-facts">`
      + `<dt>Category</dt><dd>${ST[stype].name}</dd>`
      + `<dt>GPS Status</dt><dd>${posLbl} &middot; ${ago(now() - fix)} ago</dd>`
      + `<dt>Position</dt><dd>${curPos}</dd>`
      + (ns ? `<dt>${wait ? 'Starts from' : 'Next stop'}</dt><dd>${ns[1]} · ${inMin(nx[1])} · ${hhmm(nx[1])} <span class="pb-eta-tag">${FEED && FEED.eta_stage ? 'LIVE / NOWCAST' : 'LIVE GPS'}</span></dd>${at}`
        : fl.includes('p') ? `<dt>Next stop</dt><dd>At depot/terminus (not currently on active trip)</dd>`
        : fl.includes('o') ? `<dt>Next stop</dt><dd>Route stop progression unverified from current fix</dd>` : '')
      + `</dl>`
      + (shade && !fl.includes('n') && !wait ? `<div class="lv-shade${shade.side ? '' : ' even'}">${ic('sun', 15)}<span>${shade.text}</span></div>` : '')
      + `<button class="timings-btn${follow ? ' on' : ''}" id="followbtn">${follow ? 'Following this bus' : 'Follow this bus'}</button>`
      + `<div class="lv-stophead" style="margin-top:10px"><span></span><button class="lv-report" id="lv-report" style="margin:0">${ic('flag', 14)}Report</button></div><div id="lv-said"></div>${crowdHTML}`;
    $('lv-report').addEventListener('click', e => { e.stopPropagation(); report({ reg, route: code, sn, fl, stop: '', stop_name: '', lat: tr.v[2], lon: tr.v[3] }); });
    $('followbtn').addEventListener('click', e => {
      e.stopPropagation(); follow = !follow; syncFollow();
      if (follow) { const p = posOf(tr, now(), [0, 0, 0]); map.easeTo({ center: [p[0], p[1]], zoom: Math.max(map.getZoom(), 14) }); if (SPEAK.has(tr)) SPEAK.start(tr); }
    });
    said({ reg });
    railProgress(false);
    alsoOnRoute();
    miniNext(true);
    if (first && $('card-body')) $('card-body').scrollTop = 0;
  }

  /* The bus in the card, in 3D: the archive's model of its type (bus3d/models/, Draco + WebP,
     200-340 KB), turned by finger or mouse. model-viewer loads only when the first bus card
     opens; until it and the model arrive (or on Save-Data) the drawn portrait stands in. */
  function hero3D(el, stype, poster, name) {
    // Render crisp parametric 3D isometric canvas portrait; do not request Chennai GLB assets.
    el.innerHTML = `<img alt="${name} PMPML bus" src="${poster}">`;
  }
  async function signBoards() {}
  const SPEAK = { has: () => false, start() {}, stop() {}, tick() {} };

  function syncFollow() {
    if (!follow) SPEAK.stop(); const f = $('followbtn'); if (f) { f.classList.toggle('on', follow); f.textContent = follow ? 'Following this bus' : 'Follow this bus'; } }

  /* The buses running the open route right now, as on the APSRTC/TGSRTC route cards:
     each with the way it is heading (MTC runs both directions under one number),
     or waiting for its next trip. Tap one to open it. */
  function liveOnRoute(also) {
    const box = $(also ? 'lv-alsoroute' : 'lv-onroute');
    const sn0 = also ? (TRACK.get(cardBus) ? snOf(TRACK.get(cardBus).v[1]) : null) : focusSn;
    if (!box || !sn0 || (!also && cardBus)) return;
    if (!on || !FEED) { box.innerHTML = ''; return; }
    const t = now(), cut = s => s && s.length > 20 ? s.slice(0, 19) + '…' : s || '';
    const bs = [...TRACK.entries()].filter(([reg, tr]) => snOf(tr.v[1]) === sn0 && passes(tr.v[6]) && !(also && reg === cardBus))
      .sort((a, b) => (a[1].v[6].includes('u') - b[1].v[6].includes('u')) || b[1].v[5] - a[1].v[5]);
    if (also && !bs.length) { box.innerHTML = ''; box._html = ''; return; }
    const html = `<div class="seclbl">${also ? 'Also on this route' : 'Live on this route'} <b>${bs.length}</b></div>` + (bs.length
      ? `<div class="lv-onr">${bs.slice(0, 40).map(([reg, tr]) => {
          const fl = tr.v[6], L_ = { name: ST[stOf(fl)].name, key: ST[stOf(fl)].col }, f = codeFeat(tr.v[1]), st = stopsOf(tr.v[1]) || [];
          const dest = f ? f.properties.destinatio : st.length ? st[st.length - 1][1] : '';
          return `<button class="lv-onb" data-bus="${reg}" title="${L_.name || ''}${dest ? ' · to ' + dest : ''}"><i style="background:${L_.key || '#888'}">${ic('bus', 11)}</i>`
            + `<span><b>${reg}</b><small>${fl.includes('n') ? 'no trip assigned' : fl.includes('p') ? 'in depot' : fl.includes('u') ? 'waiting for next trip' : '→ ' + cut(dest)} · ${ago(t - tr.v[5])}</small></span></button>`; }).join('')}</div>`
      : `<div class="lv-note">No bus is on this route right now.</div>`);
    if (box._html === html) return;
    box._html = html; box.innerHTML = html;
    box.querySelectorAll('[data-bus]').forEach(el => el.addEventListener('click', e => {
      e.stopPropagation();
      const tr = TRACK.get(el.dataset.bus); if (!tr) return;
      openBus(el.dataset.bus);
      const p = posOf(tr, now(), [0, 0, 0]); map.flyTo({ center: [p[0], p[1]], zoom: Math.max(map.getZoom(), 14), offset: padOff(), duration: 700 });
    }));
  }

  const alsoOnRoute = () => liveOnRoute(true);

  /* The folded card (tap its header): the stop the bus is heading for stays on its last line,
     blinking slowly as the bus closes in (within 1 km or 4 min), fast when it is nearly there
     (250 m or a minute), and steady once it stands at the stop. A long name scrolls. */
  let miniT = null;
  function miniNext(first) {
    const card = $('card'), el = $('lv-mnext');
    const tr = cardBus && TRACK.get(cardBus);
    if (!card || !el || !tr) { if (card) card.classList.remove('lv-hasnext'); return; }
    const t = now(), fl = tr.v[6], code = tr.v[1], st = stopsOf(code) || [];
    const nx = (tr.v[7] || []).find(([, et]) => et > t - 20), ns = nx && st[nx[0]];
    let txt = '', cls = '';
    if (ns && !fl.includes('p') && !fl.includes('n')) {
      const p = posOf(tr, t, [0, 0, 0]), cx = K * Math.cos(p[1] * Math.PI / 180);
      const dist = s_ => Math.hypot((s_[3] - p[0]) * cx, (s_[2] - p[1]) * K);
      const prev = nx[0] > 0 && st[nx[0] - 1], d = dist(ns), sec = nx[1] - t;
      if (fl.includes('u')) { txt = `Starts from <b>${ns[1]}</b> · ${hhmm(nx[1])}`; cls = 'wait'; }
      else if (d < 45) { txt = `At <b>${ns[1]}</b>`; cls = 'at'; }
      else if (prev && dist(prev) < 45 && sec > 60) { txt = `At <b>${prev[1]}</b>`; cls = 'at'; }
      else {
        cls = d < 250 || sec < 60 ? 'near' : d < 1000 || sec < 240 ? 'appr' : '';
        txt = `Next <b>${ns[1]}</b> · ${cls === 'near' ? 'arriving' : inMin(nx[1])}`;
      }
    }
    card.classList.toggle('lv-hasnext', !!txt);
    el.className = 'lv-mnext' + (cls ? ' ' + cls : '');
    if (el._t !== txt) {
      el._t = txt;
      el.innerHTML = txt ? `<i></i><span class="lv-mtrack"><span class="lv-mtxt">${txt}</span></span>` : '';
      const tk = el.querySelector('.lv-mtrack'), tx = el.querySelector('.lv-mtxt');
      // a long name scrolls: measured once it is laid out (the folded card may still be animating)
      if (tk) requestAnimationFrame(() => { const over = tx.scrollWidth - tk.clientWidth; tx.classList.toggle('scroll', over > 4); tx.style.setProperty('--dx', -over - 8 + 'px'); tx.style.setProperty('--dur', Math.max(5, over / 22 + 3) + 's'); });
    }
    if (first) { clearInterval(miniT); miniT = setInterval(() => { if (!cardBus) { clearInterval(miniT); miniT = null; } miniNext(); }, 1000); }
  }

  /* The bus's progress on the stop diagram: stops behind it filled, the stop it
     is heading for blinking, the rest hollow with their predicted times. Runs on
     every poll and every few seconds, so the blink moves on as the bus does. */
  function railProgress(scroll, tries = 0) {
    if (!cardBus) return;
    const tr = TRACK.get(cardBus), rail = $('stops-wrap') && $('stops-wrap').querySelector('.rail');
    if (!tr || !rail) { if (tries < 20) setTimeout(() => railProgress(scroll, tries + 1), 250); return; }
    const t = now(), eta = new Map(tr.v[7].map(([i, et]) => [i, et]));
    const upcoming = tr.v[7].filter(([, et]) => et > t - 20).map(([i]) => i);
    const next = upcoming.length ? Math.min(...upcoming) : Infinity;
    rail.classList.add('lv-live');
    rail.querySelectorAll('[data-i]').forEach(el => {
      const i = +el.dataset.i;
      el.classList.toggle('passed', i < next);
      el.classList.toggle('next', i === next);
      if (el.tagName === 'LI' || el.classList.contains('capname')) {
        let e = el.querySelector('.lv-eta');
        const et = eta.get(i);
        if (et != null && i >= next) {
          if (!e) { e = document.createElement('span'); e.className = 'lv-eta'; (el.querySelector('.lbl.out') || el).appendChild(e); }
          e.textContent = `${inMin(et)} · ${hhmm(et)}`;
        } else if (e) e.remove();
      }
    });
    if (!rail._lvWired) {
      rail._lvWired = true;
      rail.addEventListener('click', ev => {
        const el = ev.target.closest('[data-i]'); if (!el || !cardBus) return;
        const t2 = TRACK.get(cardBus), s2 = t2 && stopsOf(t2.v[1]);
        if (s2 && s2[+el.dataset.i]) goToStop(s2[+el.dataset.i], cardBus);
      });
    }
    if (scroll) { const n = rail.querySelector('li.next'); if (n) setTimeout(() => n.scrollIntoView({ block: 'center', behavior: 'smooth' }), 120); }
  }
  const railT = setInterval(() => { if (cardBus && !document.hidden) railProgress(false); }, 5000);

  // which route-stop entries sit at this physical stop (stops are merged by location on the map)
  let STOP_GRID = null;
  // ids: a per-side pin's stop ids - only that side's stops (its position may be MTC's, up to 80 m from ours)
  function stopKeys(lon, lat, ids) {
    if (!ROUTE_STOPS) return [];
    if (!STOP_GRID) {
      STOP_GRID = new Map();
      for (const [code, r] of Object.entries(ROUTE_STOPS)) {
        const s = r.d && r.d[0] ? r.d[0].s : [];
        s.forEach((x, i) => {
          const k = `${Math.round(x[2] * 500)},${Math.round(x[3] * 500)}`;
          if (!STOP_GRID.has(k)) STOP_GRID.set(k, []);
          STOP_GRID.get(k).push([code, i, x[2], x[3], x[0]]);
        });
      }
    }
    const out = [], gy = Math.round(lat * 500), gx = Math.round(lon * 500);
    for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++)
      for (const e of STOP_GRID.get(`${gy + dy},${gx + dx}`) || [])
        if ((!ids || ids.has(e[4])) && Math.hypot((e[3] - lon) * K * Math.cos(lat * Math.PI / 180), (e[2] - lat) * K) < (ids ? 150 : 70)) out.push(e);
    return out;
  }
  function paintStopArrivals() {
    const box = $('lv-arrivals'); if (!box || !cardStop) return;
    if (!on) {
      box.innerHTML = `<div class="seclbl">Live arrivals</div><div class="lv-note">Live buses are switched off.</div><button class="lv-btn" id="lv-on">Show live buses</button>`;
      $('lv-on').addEventListener('click', () => setOn(true));
      return;
    }
    if (!FEED || ROUTE_STOPS === undefined) { box.innerHTML = `<div class="seclbl">Live arrivals</div><div class="lv-note">Loading live buses…</div>`; ensureStops().then(paintStopArrivals); return; }
    const keys = stopKeys(cardStop[0], cardStop[1], cardIds);
    const want = new Map(); keys.forEach(([code, i]) => { if (!want.has(code)) want.set(code, new Set()); want.get(code).add(i); });
    const t = now(), arr = [];
    for (const [reg, tr] of TRACK) {
      const s = want.get(tr.v[1]); if (!s) continue;
      for (const [i, et] of tr.v[7]) if (s.has(i) && et > t - 30 && et < t + 5400) { arr.push({ reg, code: tr.v[1], et, fl: tr.v[6], sn: busSn(tr) }); break; }
    }
    arr.sort((a, b) => a.et - b.et);
    const hidden = arr.filter(a => !passes(a.fl)).length;
    arr.splice(0, arr.length, ...arr.filter(a => passes(a.fl)));
    const rows = arr.slice(0, 12).map(a => {
      const f = codeFeat(a.code), dest = f ? f.properties.destinatio : '';
      return `<div class="lv-row" data-reg="${a.reg}" style="cursor:pointer">${tagHTML(a.sn || snOf(a.code), f && f.properties.category)}`
        + `<span class="meta">→ <b>${dest || ''}</b><br>${chips(a.fl)}${a.reg}${(c => c ? ` <span title="${CROWD_NAMES[c.level]} (estimated)" style="color:${CROWD_COL[c.level]}">${PEOPLE}</span>` : '')(crowdOf(a.code, new Date(a.et * 1000 + 19800000).getUTCHours()))}</span>`
        + `<span class="when">${inMin(a.et)}<small>${hhmm(a.et)}</small></span></div>`;
    }).join('');
    box.innerHTML = `<div class="seclbl">Live arrivals · next 90 min</div>`
      + (rows || `<div class="lv-note">No tracked bus is due here in the next 90 minutes. Not every bus reports its position.</div>`)
      + (hidden ? `<div class="lv-note">${hidden} more bus${hidden === 1 ? '' : 'es'} hidden by the filters at the bottom.</div>` : '')
      + (rows ? `<div class="lv-note">Predicted arrival times via live GPS + physics nowcast. Tap a bus to follow it.</div>` : '');
    box.querySelectorAll('[data-reg]').forEach(el => el.addEventListener('click', () => {
      const tr = TRACK.get(el.dataset.reg); if (!tr) return;
      openBus(el.dataset.reg);
      const p = posOf(tr, now(), [0, 0, 0]); map.flyTo({ center: [p[0], p[1]], zoom: Math.max(map.getZoom(), 14), offset: padOff(), duration: 700 });
    }));
  }

  // add a live section to every stop card
  const baseOpenStop = openStop;
  openStop = function (f, opts = {}) {
    baseOpenStop(f);
    cardBus = null; selReg = null; focusSn = null;
    cardStop = f.geometry.coordinates;
    cardIds = f.properties && f.properties.ids ? new Set(String(f.properties.ids).split(',')) : null;
    if (opts.fly) map.flyTo({ center: cardStop, zoom: Math.max(map.getZoom(), 16), duration: 1100, essential: true });
    const head = document.createElement('div');
    head.className = 'lv-stophead';
    head.innerHTML = (opts.fromBus ? `<button class="lv-backbtn" id="lv-back">${ic('back', 14)}Bus ${opts.fromBus}</button>` : '<span></span>')
      + `<button class="lv-report" id="lv-report-stop" style="margin:0">${ic('flag', 14)}Report</button>`;
    const box = document.createElement('div'); box.id = 'lv-arrivals'; box.style.marginBottom = '12px';
    const saidBox = document.createElement('div'); saidBox.id = 'lv-said';
    $('card-body').prepend(head, saidBox, box);
    if (opts.fromBus) $('lv-back').addEventListener('click', () => swapCard(() => {
      const tr = TRACK.get(opts.fromBus); if (!tr) return;
      openBus(opts.fromBus);
      const p = posOf(tr, now(), [0, 0, 0]); map.flyTo({ center: [p[0], p[1]], zoom: Math.max(map.getZoom(), 15), offset: padOff(), duration: 900 });
    }));
    const keys = stopKeys(cardStop[0], cardStop[1], cardIds);
    const stopCode = keys.length ? stopsOf(keys[0][0])[keys[0][1]][0] : '';
    const stopName = f.properties['Stop Name'] || '';
    $('lv-report-stop').addEventListener('click', () => report({ stop: stopCode, stop_name: stopName, lat: cardStop[1], lon: cardStop[0], atStop: true }));
    // how long buses stand here, measured from their GPS (travel_model.py -> live/dwell.json)
    const sid = f.properties.stop_id || stopCode;
    dwellOf(sid).then(d => {
      if (!d || !document.body.contains(head)) return;
      const n = document.createElement('div'); n.className = 'lv-note'; n.style.margin = '0 0 8px';
      n.textContent = `Buses stand here about ${d < 90 ? d + ' s' : Math.round(d / 60) + ' min'} when they stop · measured from their GPS`;
      head.after(n);
    });
    if (stopCode) said({ stop: stopCode });
    paintStopArrivals();
    const key = `${cardStop[1].toFixed(5)},${cardStop[0].toFixed(5)}`;
    setShare(`stop=${key}`, `/s/${key}`, `${stopName} — live bus arrivals on the Pune PMPML map`);
  };

  /* bus card -> stop card: fly to the stop and slide the card across */
  function swapCard(fn) {
    const c = $('card');
    c.classList.add('lv-out');
    setTimeout(() => { fn(); c.classList.remove('lv-out'); c.classList.add('lv-in'); setTimeout(() => c.classList.remove('lv-in'), 260); }, 170);
  }
  function goToStop(s, fromBus) {
    if (!s) return;
    const [code, name, lat, lon] = s;
    // the map's stop pins are merged by place; take the one at this stop
    let best = null, bd = 120;
    for (const f of (STOPS && STOPS.features) || []) {
      const c = f.geometry.coordinates, d = Math.hypot((c[0] - lon) * K * Math.cos(lat * Math.PI / 180), (c[1] - lat) * K);
      if (d < bd) { bd = d; best = f; }
    }
    const f = best || { type: 'Feature', geometry: { type: 'Point', coordinates: [lon, lat] }, properties: { 'Stop Name': name, 'route name': '[]' } };
    swapCard(() => openStop(f, { fly: true, fromBus }));
  }

  /* ── rider reports: tap, tap, done ── */
  const SAY = {
    seats: { label: 'How full is it?', opts: {
      free: ['seat', 'Seats free', { many: 'Lots of seats', some: 'A few seats', few: 'One or two' }],
      standing: ['users', 'Standing', { some: 'A few standing', crowded: 'Crowded aisle', packed: 'Packed' }],
      full: ['full', 'Full', { boarded: 'I got on', squeezed: 'Squeezed in', left_behind: "Couldn't get on" }] } },
    timing: { label: 'Is it on time?', opts: {
      on_time: ['clock', 'On time', null],
      late: ['late', 'Late', { lt5: 'Under 5 min', '5_15': '5–15 min', '15_30': '15–30 min', gt30: '30+ min' }],
      early: ['early', 'Early', { lt5: 'Under 5 min', '5_15': '5–15 min', gt15: '15+ min' }],
      no_show: ['noshow', "Didn't come", { 15: 'Waited 15 min', 30: 'Waited 30 min', 60: 'An hour or more' }],
      skipped: ['skip', "Didn't stop", { did_not_stop: 'Drove past', full: 'Too full to stop' }] } },
    access: { label: 'Ramp and access', opts: {
      ramp_ok: ['access', 'Ramp worked', null], ramp_broken: ['access', "Ramp didn't work", null], not_low_floor: ['access', 'Not low floor', null] } },
  };
  const sheet = document.createElement('div');
  sheet.id = 'lv-sheet';
  document.body.appendChild(sheet);
  sheet.addEventListener('click', e => { if (e.target === sheet) sheet.classList.remove('open'); });
  function report(ctx) {
    const pickBus = () => {
      // at a stop: which bus? (the next arrivals here, or none listed)
      const keys = stopKeys(ctx.lon, ctx.lat), want = new Set(keys.map(k => k[0])), t = now(), arr = [];
      for (const [reg, tr] of TRACK) if (want.has(tr.v[1])) {
        const e = tr.v[7].find(([i, et]) => keys.some(k => k[0] === tr.v[1] && k[1] === i) && et > t - 600 && et < t + 2400);
        if (e) arr.push([e[1], reg, tr]);
      }
      arr.sort((a, b) => a[0] - b[0]);
      return arr.slice(0, 6);
    };
    const tile = (k, icon, label, cls = '') => `<button class="lv-tile ${cls}" data-k="${k}">${ic(icon, 26)}<span>${label}</span></button>`;
    const frame = (title, body, back) => {
      sheet.innerHTML = `<div class="lv-sheetbox" role="dialog" aria-label="Report">`
        + `<div class="lv-sheethead">${back ? `<button class="lv-x" data-back>${ic('back', 18)}</button>` : '<span></span>'}<b>${title}</b><button class="lv-x" data-close>✕</button></div>`
        + `<div class="lv-sub">${ctx.sn ? `${tagHTML(ctx.sn)} ` : ''}${ctx.reg ? `Bus <b>${ctx.reg}</b>` : ''}${ctx.stop_name ? ` · ${ctx.stop_name}` : ''}</div>${body}</div>`;
      sheet.querySelector('[data-close]').onclick = () => sheet.classList.remove('open');
      if (back) sheet.querySelector('[data-back]').onclick = back;
      sheet.classList.add('open');
    };
    const send = (kind, value, detail) => {
      frame('Sending…', '<div class="lv-note">One moment.</div>');
      fetch('api/report', { method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ kind, value, detail, reg: ctx.reg || '', route: ctx.route || '', sn: ctx.sn || '', stop: ctx.stop || '', stop_name: ctx.stop_name || '', lat: ctx.lat, lon: ctx.lon }) })
        .then(r => r.ok ? r.json() : Promise.reject(r.status))
        .then(() => {
          frame('Thank you', `<div class="lv-thanks">${ic('check', 34)}<div>Saved. Other riders see it for the next 90 minutes, and it helps check the crowding estimate.</div></div>`
            + `<div class="lv-tiles two"><button class="lv-tile" data-again>${ic('flag', 22)}<span>Report something else</span></button><button class="lv-tile" data-done>${ic('check', 22)}<span>Done</span></button></div>`);
          sheet.querySelector('[data-again]').onclick = step1;
          sheet.querySelector('[data-done]').onclick = () => sheet.classList.remove('open');
          said(ctx.reg ? { reg: ctx.reg } : { stop: ctx.stop }, true);
        })
        .catch(e => frame("Couldn't send", `<div class="lv-note">${e === 429 ? 'That is a lot of reports from this phone — thank you, please try later.' : 'No connection to the server. Please try again.'}</div>`, step1));
    };
    const step2 = (kind, value) => {
      const [icon, label, more] = SAY[kind].opts[value];
      if (!more) return send(kind, value, '');
      frame(label, `<div class="lv-tiles">${Object.entries(more).map(([d, l]) => tile(d, icon, l)).join('')}</div>`, step1);
      sheet.querySelectorAll('.lv-tile').forEach(b => b.onclick = () => send(kind, value, b.dataset.k));
    };
    const step1 = () => {
      const groups = Object.entries(SAY).filter(([k]) => k !== 'access' || ctx.fl == null || ctx.fl.includes('l'))
        .map(([k, g]) => `<div class="lv-glabel">${g.label}</div><div class="lv-tiles">${Object.entries(g.opts)
          .filter(([v]) => ctx.atStop || v !== 'no_show').map(([v, [icon, label]]) => tile(`${k}:${v}`, icon, label)).join('')}</div>`).join('');
      frame('Report', groups, ctx.atStop ? () => { Object.assign(ctx, { reg: '', route: '', sn: '', fl: undefined }); pick(); } : null);
      sheet.querySelectorAll('.lv-tile').forEach(b => b.onclick = () => { const [k, v] = b.dataset.k.split(':'); step2(k, v); });
    };
    const pick = () => {
      const buses = pickBus();
      frame('Which bus?', `<div class="lv-tiles">${buses.map(([et, reg, tr]) => `<button class="lv-tile" data-reg="${reg}">${tagHTML(busSn(tr))}<span>${reg} · ${inMin(et)}</span></button>`).join('')}`
        + `<button class="lv-tile" data-reg="">${ic('noshow', 26)}<span>A bus that isn't listed</span></button></div>`);
      sheet.querySelectorAll('[data-reg]').forEach(b => b.onclick = () => {
        const tr = TRACK.get(b.dataset.reg);
        if (tr) Object.assign(ctx, { reg: b.dataset.reg, route: tr.v[1], sn: busSn(tr), fl: tr.v[6] });
        step1();
      });
    };
    ctx.atStop && !ctx.reg ? pick() : step1();
  }
  // what riders said recently, on the bus or stop card
  const NAMES = {};
  for (const [k, g] of Object.entries(SAY)) for (const [v, [, l, more]] of Object.entries(g.opts)) { NAMES[k + ':' + v] = l; for (const [d, dl] of Object.entries(more || {})) NAMES[`${k}:${v}:${d}`] = dl; }
  function said(q, fresh) {
    if (!REPORTS) return;
    const box = $('lv-said'); if (!box) return;
    const qs = q.reg ? `reg=${encodeURIComponent(q.reg)}` : `stop=${encodeURIComponent(q.stop)}`;
    fetch(`api/recent?${qs}&t=${fresh ? Date.now() : Math.floor(Date.now() / 60000)}`).then(r => r.ok ? r.json() : null).then(j => {
      if (!j || !j.reports || !j.reports.length || !$('lv-said')) return;
      const last = j.reports.slice(-3).reverse();
      $('lv-said').innerHTML = `<div class="seclbl">Riders said</div>` + last.map(([k, v, d, m, sn]) =>
        `<div class="lv-said">${ic(SAY[k].opts[v][0], 14)}<b>${NAMES[k + ':' + v]}</b>${d ? ` · ${NAMES[`${k}:${v}:${d}`]}` : ''}${sn && !q.reg ? ` · ${sn}` : ''}<span>${m < 1 ? 'just now' : m + ' min ago'}</span></div>`).join('');
    }).catch(() => {});
  }
  $('card-close').addEventListener('click', () => { cardStop = cardBus = selReg = focusSn = null; follow = false; update(); setShare('', '', ''); });
  const baseClear = clearSelection;
  clearSelection = function (...a) { cardStop = cardBus = selReg = focusSn = null; follow = false; update(); return baseClear.apply(this, a); };
  const baseSelect = selectRoute;
  selectRoute = function (...a) {
    cardStop = cardBus = selReg = null; follow = false;
    focusSn = a[0] || null;
    setTimeout(watchPing, 0);
    const out = baseSelect.apply(this, a);
    if ($('card-body') && !a[1]) $('card-body').scrollTop = 0;   // a new route opens at its top, not where the last card was scrolled
    if ($('card-body') && !$('lv-onroute')) { $('card-body').insertAdjacentHTML('afterbegin', '<div id="lv-onroute"></div>'); liveOnRoute(); }
    const sn = a[0], e = ROUTE_IDX[sn], w = a[1] || (e && e.code) || '';
    if (sn) setShare(`route=${encodeURIComponent(sn)}${w ? `&w=${w}` : ''}`, `/r/${encodeURIComponent(sn)}${w ? `?w=${w}` : ''}`, `Route ${sn}${e && e.source ? ` · ${e.source} → ${e.dest}` : ''} — Pune PMPML map`);
    return out;
  };

  /* ── search: live buses by fleet number, above the routes and stops ── */
  $('q').addEventListener('input', () => {
    // a fleet number or a route number, typed any way ("k 5660", "570s" finds P570S buses)
    const key = s => String(s || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
    const v = key($('q').value);
    if (!on || v.length < 2 || !TRACK.size) return;
    // the route number typed exactly comes first, then the fleet number typed exactly;
    // a fleet number that merely contains the digits ("534" in DL1PD4534) comes last
    const score = (reg, tr) => {
      const r = key(reg), sn = key(busSn(tr)), wsn = key(snOf(tr.v[1])), bare = x => x.replace(/^[A-Z]+(?=\d)/, '');
      if (sn === v || bare(sn) === v || wsn === v) return 0;
      if (r === v || r.endsWith(v) && v.length >= 4) return 1;
      if (sn.startsWith(v) || bare(sn).startsWith(v) || wsn.startsWith(v)) return 2;
      return r.includes(v) ? 3 : -1;
    };
    const hits = [...TRACK.entries()].map(([r, tr]) => [score(r, tr), r]).filter(([s]) => s >= 0)
      .sort((a, b) => a[0] - b[0] || a[1].localeCompare(b[1])).map(([, r]) => r).slice(0, 12);
    if (!hits.length) return;
    const box = $('results'), none = box.querySelector('.hint');
    if (none) none.remove();
    // below the routes (what most people search for), above the stops
    const stopsGrp = [...box.querySelectorAll('.grp')].find(g => /Stops/.test(g.textContent));
    const html = '<div class="grp">Live buses</div>' + hits.map(r => {
      const tr = TRACK.get(r), f = codeFeat(tr.v[1]);
      return `<div class="it" data-bus="${r}">${tagHTML(busSn(tr), f && f.properties.category)}<span>Bus <b>${r}</b><div class="sub">${chips(tr.v[6])}${f ? '→ ' + (f.properties.destinatio || '') : ''}</div></span></div>`;
    }).join('');
    if (stopsGrp) stopsGrp.insertAdjacentHTML('beforebegin', html); else box.insertAdjacentHTML('beforeend', html);
    box.querySelectorAll('[data-bus]').forEach(el => el.addEventListener('click', () => {
      const tr = TRACK.get(el.dataset.bus); if (!tr) return;
      openBus(el.dataset.bus);
      const p = posOf(tr, now(), [0, 0, 0]); map.flyTo({ center: [p[0], p[1]], zoom: Math.max(map.getZoom(), 15), offset: padOff(), duration: 900 });
    }));
  });

  /* ── deep links: ?route= / ?stop= / ?pune-bus= / ?bus= open what was shared ── */
  (() => {
    const q = new URLSearchParams(location.search);
    const route = q.get('route'), w = q.get('w'), stop = q.get('stop'), bus = q.get('pune-bus') || q.get('bus');
    if (!route && !stop && !bus) return;
    const until = (ok, then, ms = 40000) => { const t0 = Date.now(); const tick = () => { if (ok()) then(); else if (Date.now() - t0 < ms) setTimeout(tick, 250); else if (bus) toast('That bus is not reporting its position right now'); }; tick(); };
    if (route) until(() => ROUTE_IDX[route] && dataReady, () => selectRoute(route, w || undefined));
    else if (stop) until(() => STOPS && dataReady, () => {
      const [lat, lon] = stop.split(',').map(Number);
      let best = null, bd = 170;
      for (const f of STOPS.features) { const c = f.geometry.coordinates, d = Math.hypot((c[0] - lon) * K * Math.cos(lat * Math.PI / 180), (c[1] - lat) * K); if (d < bd) { bd = d; best = f; } }
      if (best) openStop(best, { fly: true });
    });
    else if (bus) {
      if (!on) setOn(true);
      // wait for the map data and the live feed; give the feed 30 s to bring this bus in
      until(() => FEED && dataReady && Object.keys(ROUTE_IDX).length && (TRACK.has(bus) || Date.now() - fetchT0 > 30000), () => {
        if (!TRACK.has(bus)) { toast('That bus is not reporting its position right now'); return; }
        openBus(bus);
        const p = posOf(TRACK.get(bus), now(), [0, 0, 0]); map.flyTo({ center: [p[0], p[1]], zoom: 15, offset: padOff(), duration: 1200 });
      }, 60000);
    }
  })();

  /* ── toggle in the layer menu ── */
  const btn = document.createElement('button');
  btn.className = 'lyr' + (on ? ' on' : '');
  btn.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4.9 16.1a10 10 0 0 1 0-14.2"/><path d="M7.8 13.2a6 6 0 0 1 0-8.4"/><circle cx="12" cy="9" r="2"/><path d="M16.2 4.8a6 6 0 0 1 0 8.4"/><path d="M19.1 1.9a10 10 0 0 1 0 14.2"/><path d="M9.5 22 12 13l2.5 9"/></svg><span>Live buses</span>`;
  ($('pb-layer-overlays') || $('layer-menu')).prepend(btn);
  function setOn(v) {
    on = v; btn.classList.toggle('on', on);
    try { localStorage.setItem('pmpmlLive', on ? '1' : '0'); } catch (e) {}
    if (on) start(); else stop();
    if (cardStop) paintStopArrivals();
  }
  btn.addEventListener('click', e => { e.stopPropagation(); setOn(!on); });
  window.__PUNE_LIVE__ = {
    TRACK,
    openBus,
    getSelectedBus: () => cardBus,
    focusBus: reg => {
      const tr = TRACK.get(reg);
      if (!tr) return;
      openBus(reg);
      const p = posOf(tr, now(), [0, 0, 0]);
      map.flyTo({ center: [p[0], p[1]], zoom: Math.max(map.getZoom(), 15), offset: padOff(), duration: 800 });
    },
    now,
    getStatus: feedStatus,
    getFeed: () => FEED,
    getFilters: () => ({ off: [...FILT.off], ng: FILT.ng, on, inspectStale }),
    toggleGroup: g => {
      const i = FILT.off.indexOf(g);
      if (i >= 0) FILT.off.splice(i, 1); else FILT.off.push(g);
      if (FILT.off.length === GROUPS.length) FILT.off = FILT.off.filter(x => x !== g);
      saveFilt(); pill(); update();
    },
    toggleNoTrip: () => { FILT.ng = !FILT.ng; saveFilt(); pill(); update(); },
    toggleInspectStale: () => { inspectStale = !inspectStale; poll(); },
    setOn,
    isOn: () => on,
    passes,
    snOf,
    busSn,
    codeFeat,
    stopsOf,
    ago,
    replayEntrance,
    getAnimationState: () => ({
      introActive,
      introPending,
      introMs: INTRO_MS,
      calm: isCalm(),
      routeAnimatedCount: introRouteCount,
      status: feedStatus(),
      progress: introActive ? Math.min(1, Math.max(0, (performance.now() - introStartPerf) / INTRO_MS)) : (introPending ? 0 : 1),
    }),
  };

  if (REDUCED_MQ && REDUCED_MQ.addEventListener) {
    REDUCED_MQ.addEventListener('change', e => {
      CALM = e.matches;
      if (CALM && introActive) finishIntro(now());
      update();
    });
  }
  window.addEventListener('pageshow', ev => { if (ev.persisted) replayEntrance(true); });
  window.addEventListener('pune-map-navigate', () => replayEntrance());
  window.addEventListener('pagehide', () => {
    clearInterval(pollT); pollT = null;
    clearInterval(watchT);
    clearInterval(miniT);
    clearInterval(pillT);
    clearInterval(railT);
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    running = false;
    introActive = false;
  }, { once: true });

  window.addEventListener('pune-map-style-ready', () => {
    if (!on) return;
    addLayers();
    if (cardBus && TRACK.has(cardBus)) {
      showBusRoute(TRACK.get(cardBus).v[1]);
    } else if (focusSn && ROUTE_IDX[focusSn] && map.getSource('sel')) {
      map.getSource('sel').setData({ type: 'FeatureCollection', features: ROUTE_IDX[focusSn].feats });
      if (map.getLayer('routes')) map.setPaintProperty('routes', 'line-opacity', 0.16);
    }
    update();
    map.triggerRepaint();
  });

  let booted = false;
  const boot = () => {
    if (booted) return;
    booted = true;
    if (on) start(); else pill();
  };
  if (map.getSource('routes') || map.isStyleLoaded()) boot();
  else {
    window.addEventListener('pune-map-style-ready', boot, { once: true });
    map.once('idle', boot);
    setTimeout(boot, 1800);
  }
})();
