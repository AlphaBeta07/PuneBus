/* Traffic & Observed Bus Segment Speeds for PuneBus.
   Distinguishes:
   1. External road-traffic flow provider (e.g. TomTom/HERE if configured in backend .env; otherwise honestly Unavailable).
   2. Verified PMPML fleet observed speeds (live/speeds.json + data/seg_geo.json):
      - "Last 60 min (GPS)": segments with fresh recent PMPML bus observations
      - "Typical (Historical)": 7-day hourly median speeds for hour 00..23
   Preserves state cleanly across MapLibre setStyle() transitions. */
'use strict';
(() => {
  const RAMP = [[8, '#DC2626'], [12, '#EA580C'], [16, '#F59E0B'], [22, '#84CC16'], [Infinity, '#16A34A']];
  let on = (() => {
    try {
      return localStorage.getItem('pmpmlTraffic') === '1' || localStorage.getItem('pmpmlMapStyle') === 'traffic';
    } catch (e) { return false; }
  })();
  let GEO = null, SPD = null, TRF_META = null, mode = 'now', hour = new Date().getHours(), refreshT = null, popup = null;
  let eventsBound = false;

  const css = document.createElement('style');
  css.textContent = `
    #traffic-card { position: fixed; z-index: 608; right: calc(62px + var(--pb-safe-right, env(safe-area-inset-right, 0px))); bottom: calc(18px + var(--pb-safe-bottom, env(safe-area-inset-bottom, 0px)));
      width: 274px; display: none; padding: 12px 13px 11px; border-radius: 16px; background: var(--pb-glass, rgba(255,255,255,.95));
      border: 1px solid var(--pb-border, rgba(15,23,42,.1)); box-shadow: var(--pb-shadow-md, 0 8px 28px rgba(0,0,0,.16));
      font-size: 12px; color: var(--pb-text, var(--ink)); backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px); }
    #traffic-card.show { display: block; }
    @media (min-width: 700px) {
      #traffic-card { bottom: calc(44px + var(--pb-safe-bottom, env(safe-area-inset-bottom, 0px))); }
      body.pb-has-bnav #traffic-card { bottom: calc(var(--pb-bottom-clear, 102px) + 6px); }
      body.card-open #traffic-card { right: calc(470px + var(--pb-safe-right, env(safe-area-inset-right, 0px))); width: min(274px, calc(100vw - 484px - var(--pb-safe-left, 0px) - var(--pb-safe-right, 0px))); }
    }
    #traffic-card h3 { margin: 0 0 3px; font-size: 13px; font-weight: 800; display: flex; align-items: center; gap: 6px; }
    #traffic-card h3 svg { width: 15px; height: 15px; color: var(--pb-primary, var(--red)); }
    #traffic-card .tr-ext { display: inline-flex; align-items: center; gap: 5px; font-size: 10.5px; font-weight: 700; padding: 3px 8px; border-radius: 999px; margin: 4px 0 6px; }
    #traffic-card .tr-ext.off { background: var(--pb-warn-soft, #fef3c7); color: #92400e; }
    #traffic-card .tr-ext.on { background: var(--pb-success-soft, #dcfce7); color: #166534; }
    body.bm-dark #traffic-card .tr-ext.off { color: #FCD34D; }
    body.bm-dark #traffic-card .tr-ext.on { color: #86EFAC; }
    #traffic-card .sub { color: var(--pb-text-2, var(--muted)); font-size: 11px; line-height: 1.4; }
    #traffic-card .seg { display: grid; grid-template-columns: 1fr 1fr; background: var(--pb-surface-2, #f1f5f9); border-radius: 10px; padding: 3px; margin: 8px 0; }
    #traffic-card .seg button { border: 0; background: none; border-radius: 8px; padding: 5px 4px; font-size: 11.5px; font-weight: 700; color: var(--pb-text-2, var(--muted)); cursor: pointer; }
    #traffic-card .seg button.on { background: var(--pb-surface, #fff); color: var(--pb-text, var(--ink)); box-shadow: var(--pb-shadow-xs, 0 1px 3px rgba(0,0,0,.12)); }
    #traffic-card .hr { display: none; align-items: center; gap: 8px; margin-bottom: 8px; font-variant-numeric: tabular-nums; }
    #traffic-card .hr.show { display: flex; }
    #traffic-card .hr input { flex: 1; accent-color: var(--pb-primary, var(--red)); }
    #traffic-card .ramp { display: flex; height: 7px; border-radius: 4px; overflow: hidden; }
    #traffic-card .ramp i { flex: 1; }
    #traffic-card .rl { display: flex; justify-content: space-between; color: var(--pb-text-2, var(--muted)); font-size: 10.5px; margin-top: 3px; font-variant-numeric: tabular-nums; }
    #traffic-card .city { margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--pb-border, var(--line)); display: flex; justify-content: space-between; }
    #traffic-card .city b { font-variant-numeric: tabular-nums; }
    @media (max-width: 699px) {
      #traffic-card { left: calc(10px + var(--pb-safe-left, env(safe-area-inset-left, 0px))); right: calc(10px + var(--pb-safe-right, env(safe-area-inset-right, 0px))); width: auto;
        bottom: calc(var(--pb-bottom-clear, 76px) + var(--pb-ctrl-stack-h, 106px));
        max-height: calc(var(--vvh, 100vh) - var(--pb-mapbtns-bottom, 160px) - var(--pb-bottom-clear, 76px) - var(--pb-ctrl-stack-h, 106px) - 12px);
        overflow-y: auto; padding: 9px 11px; font-size: 11.5px; }
      body.search-open #traffic-card, body.card-open #traffic-card { display: none; }
    }
    .tr-pop .maplibregl-popup-content { border-radius: 12px; padding: 9px 12px; font-size: 12.5px; box-shadow: 0 6px 20px rgba(0,0,0,.18); }
    body.bm-dark .tr-pop .maplibregl-popup-content { background: #1d2025; color: var(--pb-text); }
    body.bm-dark .tr-pop .maplibregl-popup-tip { border-top-color: #1d2025; border-bottom-color: #1d2025; }
    .tr-pop b { font-size: 14.5px; font-variant-numeric: tabular-nums; }
  `;
  document.head.appendChild(css);

  const GAUGE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/></svg>';
  const card = document.createElement('div');
  card.id = 'traffic-card';
  card.setAttribute('role', 'region');
  card.setAttribute('aria-label', 'Verified traffic conditions and bus speeds');
  document.body.appendChild(card);
  const hh = h => `${String(h).padStart(2, '0')}:00`;

  function paintCard() {
    if (!on) { card.classList.remove('show'); return; }
    card.classList.add('show');
    const segs = SPD ? Object.values(SPD.s || {}) : [];
    const nNow = segs.filter(r => r[0] >= 0).length;
    const nH = segs.filter(r => r[2 + hour] >= 0).length;
    const ageMin = SPD && SPD.t ? Math.max(0, Math.round((Date.now() / 1000 - SPD.t) / 60)) : null;
    const cityNow = SPD && SPD.city ? SPD.city.now : null;
    const cityH = SPD && SPD.city && SPD.city.h ? SPD.city.h[hour] : null;

    const extOk = !!(TRF_META && TRF_META.external_live_provider_configured);
    const extBadge = extOk
      ? `<div class="tr-ext on">Live Road Traffic: ${TRF_META.external_provider_name || 'Active'}</div>`
      : `<div class="tr-ext off">Live car traffic: Unavailable (no external key configured)</div>`;

    const freshLabel = ageMin == null ? 'loading verified GPS speeds…'
      : ageMin <= 60 ? `Observed PMPML GPS · updated ${ageMin <= 1 ? 'just now' : ageMin + ' min ago'}`
      : `Snapshot from ${ageMin} min ago · fallback to historical`;

    card.innerHTML =
      `<h3>${GAUGE}Traffic &amp; Corridor Speeds</h3>` +
      extBadge +
      `<div class="sub">${mode === 'now' ? freshLabel : `Historical median (${SPD ? SPD.days : 7}-day archive) at ${hh(hour)}`}</div>` +
      `<div class="seg"><button type="button" data-m="now" class="${mode === 'now' ? 'on' : ''}">Live GPS (60m)</button><button type="button" data-m="typ" class="${mode === 'typ' ? 'on' : ''}">Historical</button></div>` +
      `<div class="hr ${mode === 'typ' ? 'show' : ''}"><input type="range" min="0" max="23" value="${hour}" aria-label="Historical hour of day"><b>${hh(hour)}</b></div>` +
      `<div class="ramp">${RAMP.map(([, c]) => `<i style="background:${c}"></i>`).join('')}</div>` +
      `<div class="rl"><span>Heavy &lt;8</span><span>12</span><span>16</span><span>22+</span><span>km/h</span></div>` +
      `<div class="city"><span>${mode === 'now' ? 'PMPML fleet median' : `Typical at ${hh(hour)}`}</span>` +
      `<b>${(mode === 'now' ? cityNow : cityH) != null ? (mode === 'now' ? cityNow : cityH) + ' km/h' : 'Unavailable'}</b></div>` +
      `<div class="sub" style="margin-top:4px">${(mode === 'now' ? nNow : nH).toLocaleString('en-IN')} verified road segments${SPD && SPD.source ? ` · ${SPD.source}` : ''}</div>`;

    card.querySelectorAll('[data-m]').forEach(b => b.addEventListener('click', () => { mode = b.dataset.m; draw(); }));
    const r = card.querySelector('input');
    if (r) r.addEventListener('input', () => { hour = +r.value; draw(); });
  }

  function colourExpr() {
    const e = ['step', ['get', 'v']];
    e.push(RAMP[0][1]);
    for (let i = 1; i < RAMP.length; i++) e.push(RAMP[i - 1][0], RAMP[i][1]);
    return e;
  }

  function addLayers() {
    if (!map || !map.getStyle()) return;
    if (!map.getSource('traffic')) {
      map.addSource('traffic', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, maxzoom: 14, tolerance: 2.0, buffer: 16 });
    }
    const before = map.getLayer('live-gl-fx') ? 'live-gl-fx'
      : (map.getLayer('live-gl') ? 'live-gl'
      : (map.getLayer('stops') ? 'stops' : undefined));
    if (!map.getLayer('traffic-case')) {
      map.addLayer({
        id: 'traffic-case', type: 'line', source: 'traffic',
        layout: { 'line-cap': 'butt', 'line-join': 'miter' },
        paint: { 'line-color': '#ffffff', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, 3.2, 14, 7.2, 17, 12], 'line-opacity': 0.9 },
      }, before);
    }
    if (!map.getLayer('traffic')) {
      map.addLayer({
        id: 'traffic', type: 'line', source: 'traffic',
        layout: { 'line-cap': 'butt', 'line-join': 'miter' },
        paint: { 'line-color': colourExpr(), 'line-width': ['interpolate', ['linear'], ['zoom'], 10, 2.0, 14, 4.6, 17, 8] },
      }, before);
    }
    if (!eventsBound) {
      eventsBound = true;
      map.on('click', 'traffic', e => {
        if (window.liveBusAt && window.liveBusAt(e.point)) return;
        const p = e.features && e.features[0] && e.features[0].properties;
        const row = p && SPD && SPD.s[p.k];
        if (!row) return;
        const typ = row[2 + new Date().getHours()];
        const html = mode === 'now'
          ? `<b>${row[0]} km/h</b> · Live PMPML GPS, ${row[1]} obs`
            + (typ >= 0 ? `<br><span style="color:var(--muted)">Historical median: ${typ} km/h</span>` : '')
          : `<b>${row[2 + hour]} km/h</b> · Historical median at ${hh(hour)}<br><span style="color:var(--muted)">Based on ${SPD.days || 7}-day PMPML archive</span>`;
        if (popup) popup.remove();
        popup = new maplibregl.Popup({ className: 'tr-pop', closeButton: false, maxWidth: '240px' }).setLngLat(e.lngLat).setHTML(html).addTo(map);
      });
      map.on('mouseenter', 'traffic', () => { map.getCanvas().style.cursor = 'pointer'; });
      map.on('mouseleave', 'traffic', () => { map.getCanvas().style.cursor = ''; });
    }
  }

  window.trafficAt = p => {
    if (!on || (map.isMoving && map.isMoving()) || !map.getLayer('traffic')) return false;
    return map.queryRenderedFeatures([[p.x - 4, p.y - 4], [p.x + 4, p.y + 4]], { layers: ['traffic'] }).length > 0;
  };

  let pendingDraw = false;
  function draw() {
    paintCard();
    if (!on || !GEO || !SPD || !map.getSource('traffic')) return;
    if ((map.isZooming && map.isZooming()) || (map.isMoving && map.isMoving())) {
      if (!pendingDraw) {
        pendingDraw = true;
        map.once('moveend', () => { pendingDraw = false; draw(); });
      }
      return;
    }
    const feats = [];
    for (const f of GEO.features) {
      const r = SPD.s[f.properties.k]; if (!r) continue;
      const v = mode === 'now' ? r[0] : r[2 + hour];
      if (v == null || v < 0) continue;
      feats.push({ type: 'Feature', geometry: f.geometry, properties: { k: f.properties.k, v } });
    }
    map.getSource('traffic').setData({ type: 'FeatureCollection', features: feats });
  }

  function loadSpeeds() {
    const p1 = fetch(`live/speeds.json?t=${Math.floor(Date.now() / 60000)}`).then(r => r.ok ? r.json() : null).catch(() => null);
    const p2 = fetch('api/map/traffic-status').then(r => r.ok ? r.json() : null).catch(() => null);
    return Promise.all([p1, p2]).then(([sp, meta]) => {
      if (sp && sp.s) SPD = sp;
      if (meta) TRF_META = meta;
      draw();
    });
  }

  function start() {
    addLayers();
    ['traffic', 'traffic-case'].forEach(id => map.getLayer(id) && map.setLayoutProperty(id, 'visibility', 'visible'));
    if (map.getLayer('routes')) map.setPaintProperty('routes', 'line-opacity', 0.20);
    paintCard();
    const g = GEO ? Promise.resolve() : fetch(`data/opt/seg_geo_map.json?v=${DATA_V}`)
      .then(r => (r.ok ? r.json() : fetch(`data/seg_geo.json?v=${DATA_V}`).then(x => x.json())))
      .then(j => { GEO = j; });
    Promise.all([g, loadSpeeds()]).then(draw);
    clearInterval(refreshT);
    refreshT = setInterval(loadSpeeds, 5 * 60000);
  }

  function stop() {
    clearInterval(refreshT);
    ['traffic', 'traffic-case'].forEach(id => map.getLayer(id) && map.setLayoutProperty(id, 'visibility', 'none'));
    if (map.getLayer('routes')) {
      const hasJourney = window.__PUNE_FEATURES__ && window.__PUNE_FEATURES__.hasActiveJourney && window.__PUNE_FEATURES__.hasActiveJourney();
      const hasSel = window.__PUNE_APP__ && window.__PUNE_APP__.hasActiveSelection && window.__PUNE_APP__.hasActiveSelection();
      if (hasJourney) {
        map.setPaintProperty('routes', 'line-opacity', 0.06);
      } else if (hasSel) {
        map.setPaintProperty('routes', 'line-opacity', 0.14);
      } else if (window.__PUNE_APP__ && window.__PUNE_APP__.defaultRoutesOpacity) {
        map.setPaintProperty('routes', 'line-opacity', window.__PUNE_APP__.defaultRoutesOpacity());
      } else {
        const isTransit = window.__PUNE_APP__ && window.__PUNE_APP__.getMapStyle && window.__PUNE_APP__.getMapStyle() === 'transit';
        map.setPaintProperty('routes', 'line-opacity', isTransit
          ? ['interpolate', ['linear'], ['zoom'], 10, 0.56, 13, 0.78, 16, 0.90]
          : ['interpolate', ['linear'], ['zoom'], 10, 0.34, 13, 0.54, 16, 0.72]);
      }
    }
    if (popup) { popup.remove(); popup = null; }
    paintCard();
  }

  const btn = document.createElement('button');
  btn.className = 'lyr' + (on ? ' on' : '');
  btn.dataset.overlayTraffic = '1';
  btn.innerHTML = `${GAUGE}<span>Traffic (observed)</span>`;
  const mount = $('pb-layer-overlays') || $('layer-menu');
  if (mount) mount.insertBefore(btn, mount.children[1] || null);

  function setOn(v) {
    on = !!v;
    btn.classList.toggle('on', on);
    try { localStorage.setItem('pmpmlTraffic', on ? '1' : '0'); } catch (err) {}
    on ? start() : stop();
  }

  btn.addEventListener('click', e => {
    e.stopPropagation();
    setOn(!on);
  });

  window.__PUNE_TRAFFIC__ = {
    setOn,
    isOn: () => on,
    getStatus: () => TRF_META,
    getSpeeds: () => SPD,
    setMode: m => { mode = m; draw(); },
    setHour: h => { hour = Math.max(0, Math.min(23, Number(h) || 0)); draw(); },
  };

  window.addEventListener('pune-map-style-ready', () => {
    if (on) start();
  });

  const boot = () => { if (on) start(); };
  if (map.loaded() && map.getSource('routes')) boot(); else map.once('idle', boot);
})();
