/* PuneBus PMPML Explorer — adapted directly from reclaimchennai/mtc-bus-map. */
'use strict';

const DATA = 'data';
const DATA_V = '20261129b';
const dataJoin = name => fetch(`data/${name}?v=${DATA_V}`).then(r => r.ok ? r.json() : {}).catch(() => ({}));
const $ = id => document.getElementById(id);
const esc = t => String(t ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
window.__loadRouteStops = window.__loadRouteStops || (() => {
  let p = null;
  return () => (p || (p = dataJoin('route_stops.json')));
})();
const parseRoutes = v => (Array.isArray(v) ? v
  : (() => { try { const j = JSON.parse(v); if (Array.isArray(j)) return j; } catch (e) {} return String(v || '').replace(/[[\]"']/g, '').split(',').map(s => s.trim()).filter(Boolean); })()
  ).map(String).map(s => s.trim()).filter(Boolean);

const { fitPad, hashColor, pinEl } = BUSMAP;
const catClass = c => c === 'Metro feeder' ? 'feeder' : c === 'Night' ? 'night' : c === 'Airport' ? 'airport' : '';


/* ── map ── */
const map = new maplibregl.Map({
  container: 'map',
  style: 'https://tiles.openfreemap.org/styles/positron',
  center: [73.84, 18.56], zoom: 10.8, maxZoom: 18, attributionControl: false,
  fadeDuration: 0,
  cancelPendingTileRequestsWhileZooming: true,
  refreshExpiredTiles: false,
  pixelRatio: BUSMAP.pixelRatio(),
});
window.map = map;
map.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: 'Routes/stops: PMPML · Schedules: India GTFS · Fares: pmpml.org' }), 'bottom-right');
BUSMAP.quietAttribution(map);
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right');

// Track active zoom/drag transitions so CSS compositor blurs and heavy secondary work suspend until motion settles
let _busyT = 0;
const _markBusy = () => {
  if (_busyT) { clearTimeout(_busyT); _busyT = 0; }
  document.body.classList.add('pb-map-busy');
};
const _clearBusy = () => {
  if (map.isMoving() || map.isZooming()) return;
  if (_busyT) clearTimeout(_busyT);
  _busyT = setTimeout(() => {
    _busyT = 0;
    if (!map.isMoving() && !map.isZooming()) document.body.classList.remove('pb-map-busy');
  }, 200);
};
map.on('movestart', _markBusy);
map.on('zoomstart', _markBusy);
map.on('moveend', _clearBusy);
map.on('zoomend', _clearBusy);

let ROUTE_IDX = {}, STOPS = null, STOPS_MAP_FC = null, terminiMarkers = [], selMarkers = [], selStopMarker = null;
let TERMINI_FC = null;
function renderTermini() {
  if (TERMINI_FC && map.getSource('termini')) {
    map.getSource('termini').setData(enabled.termini ? TERMINI_FC : { type: 'FeatureCollection', features: [] });
  }
}
function hideTermini() {
  terminiMarkers.forEach(o => o.m.remove()); terminiMarkers = [];
  if (map.getSource('termini')) map.getSource('termini').setData({ type: 'FeatureCollection', features: [] });
}
let selectedRoute = null, dataReady = false;
const enabled = { routes: true, labels: true, stops: true, metro: true, termini: true };

function stopsOnRoute(name) { return STOPS ? STOPS.features.filter(f => parseRoutes(f.properties['route name']).includes(name)) : []; }
function orderedStops(name) {
  const e = ROUTE_IDX[name]; if (!e) return [];
  const stops = stopsOnRoute(name), C = e.coords;
  stops.forEach(s => { const sc = s.geometry.coordinates; let bi = 0, bd = Infinity;
    for (let i = 0; i < C.length; i++) { const dx = C[i][0] - sc[0], dy = C[i][1] - sc[1], d = dx * dx + dy * dy; if (d < bd) { bd = d; bi = i; } }
    s.__ord = bi; });
  const sorted = stops.slice().sort((a, b) => a.__ord - b.__ord);
  // the stop data has many duplicate-named poles at one location → collapse to one per name, keep route order
  const seen = new Set(), out = [];
  for (const s of sorted) { const n = s.properties['Stop Name'] || 'stop'; if (seen.has(n)) continue; seen.add(n); out.push(s); }
  return out;
}

let METRO_FC = null, METRO_STATIONS_FC = null, STOP_SIDES_FC = null, STOP_SIDES_MAP_FC = null, ROUTES_MAP_FC = null;
let STOP_SIDES_GRID = null, _sidesSyncT = 0, _sidesShownCount = 0, _lastSidesKey = '';
function buildStopSidesGrid(feats) {
  const g = new Map();
  const STEP = 0.02;
  for (let i = 0; i < feats.length; i++) {
    const c = feats[i].geometry && feats[i].geometry.coordinates;
    if (!c) continue;
    const gx = Math.floor(c[0] / STEP), gy = Math.floor(c[1] / STEP);
    const k = gx + ',' + gy;
    let bucket = g.get(k);
    if (!bucket) { bucket = []; g.set(k, bucket); }
    bucket.push(feats[i]);
  }
  return g;
}
function updateVisibleStopSides(force = false) {
  const src = map.getSource('stop-sides');
  if (!src || !STOP_SIDES_GRID) return;
  const z = map.getZoom();
  if (z < 14.6 || !enabled.stops) {
    if (_sidesShownCount > 0) {
      src.setData({ type: 'FeatureCollection', features: [] });
      _sidesShownCount = 0;
      _lastSidesKey = '';
    }
    return;
  }
  const b = map.getBounds();
  const pad = 0.006;
  const w = b.getWest() - pad, e = b.getEast() + pad, s = b.getSouth() - pad, n = b.getNorth() + pad;
  const STEP = 0.02;
  const gx0 = Math.floor(w / STEP), gx1 = Math.floor(e / STEP);
  const gy0 = Math.floor(s / STEP), gy1 = Math.floor(n / STEP);
  const key = `${gx0}:${gx1}:${gy0}:${gy1}`;
  if (!force && key === _lastSidesKey && _sidesShownCount > 0) return;
  _lastSidesKey = key;
  const visible = [];
  for (let gx = gx0; gx <= gx1; gx++) {
    for (let gy = gy0; gy <= gy1; gy++) {
      const bucket = STOP_SIDES_GRID.get(gx + ',' + gy);
      if (!bucket) continue;
      for (let i = 0; i < bucket.length; i++) {
        const c = bucket[i].geometry.coordinates;
        if (c[0] >= w && c[0] <= e && c[1] >= s && c[1] <= n) visible.push(bucket[i]);
      }
    }
  }
  _sidesShownCount = visible.length;
  src.setData({ type: 'FeatureCollection', features: visible });
}
let dataBooted = false, interactionsBound = false, pendingCam = null;
let activeSel = { kind: null, feats: [], many: false };
let currentMapStyle = (() => {
  try {
    const s = localStorage.getItem('pmpmlMapStyle') || 'default';
    return /^(default|satellite|transit|traffic)$/.test(s) ? s : 'default';
  } catch (e) { return 'default'; }
})();
let MAP_CONFIG = null;
let POSITRON_CACHE = null;

function getMapConfig() {
  if (MAP_CONFIG) return Promise.resolve(MAP_CONFIG);
  return fetch('api/map/config').then(r => r.ok ? r.json() : null).catch(() => null).then(cfg => {
    MAP_CONFIG = cfg || {
      satellite: {
        provider: 'esri_world_imagery',
        tile_url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        labels_tile_url: 'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
        attribution: 'Imagery © Esri, Maxar, Earthstar Geographics',
        maxzoom: 19,
      },
      traffic: { external_live_provider_configured: false },
    };
    return MAP_CONFIG;
  });
}

function getPositronStyle() {
  if (POSITRON_CACHE) return Promise.resolve(JSON.parse(JSON.stringify(POSITRON_CACHE)));
  return fetch('https://tiles.openfreemap.org/styles/positron').then(r => r.json()).then(st => {
    POSITRON_CACHE = st;
    return JSON.parse(JSON.stringify(st));
  });
}

let routeRevealRaf = 0;
function scaledRoutesOpacity(factor) {
  const base = defaultRoutesOpacity();
  if (typeof base === 'number') return +(base * factor).toFixed(3);
  if (Array.isArray(base) && base[0] === 'interpolate') {
    const out = base.slice();
    for (let i = 4; i < out.length; i += 2) {
      out[i] = +(Number(out[i]) * factor).toFixed(3);
    }
    return out;
  }
  return base;
}

function hasActiveJourneyOverlay() {
  return Boolean(window.__PUNE_FEATURES__ && window.__PUNE_FEATURES__.hasActiveJourney && window.__PUNE_FEATURES__.hasActiveJourney());
}

function animateRouteReveal(durationMs = 520) {
  if (routeRevealRaf) { cancelAnimationFrame(routeRevealRaf); routeRevealRaf = 0; }
  if (!map || !map.getLayer('routes') || selectedRoute || (activeSel && activeSel.kind) || hasActiveJourneyOverlay()) return;
  const calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (calm || !enabled.routes) {
    try { map.setPaintProperty('routes', 'line-opacity', defaultRoutesOpacity()); } catch (e) {}
    return;
  }
  const t0 = performance.now();
  const step = ts => {
    routeRevealRaf = 0;
    if (!map.getLayer('routes') || selectedRoute || (activeSel && activeSel.kind) || hasActiveJourneyOverlay()) return;
    const u = Math.min(1, Math.max(0, (ts - t0) / durationMs));
    const eased = 1 - Math.pow(1 - u, 3);
    try {
      map.setPaintProperty('routes', 'line-opacity', u < 1 ? scaledRoutesOpacity(0.12 + 0.88 * eased) : defaultRoutesOpacity());
    } catch (e) {}
    if (u < 1) routeRevealRaf = requestAnimationFrame(step);
  };
  routeRevealRaf = requestAnimationFrame(step);
}
window.addEventListener('pagehide', () => {
  if (routeRevealRaf) { cancelAnimationFrame(routeRevealRaf); routeRevealRaf = 0; }
}, { once: true });

function defaultRoutesOpacity() {
  if (currentMapStyle === 'traffic' || (window.__PUNE_TRAFFIC__ && window.__PUNE_TRAFFIC__.isOn && window.__PUNE_TRAFFIC__.isOn())) return 0.20;
  if (currentMapStyle === 'transit') return ['interpolate', ['linear'], ['zoom'], 10, 0.56, 13, 0.78, 16, 0.90];
  if (currentMapStyle === 'satellite') return ['interpolate', ['linear'], ['zoom'], 10, 0.52, 13, 0.78, 16, 0.90];
  return ['interpolate', ['linear'], ['zoom'], 10, 0.34, 13, 0.54, 16, 0.72];
}

function styleBaseLayersForMode(mode) {
  try {
    if (mode === 'satellite') return;
    if (document.body.classList.contains('bm-dark')) return;
    const layers = (map.getStyle() && map.getStyle().layers) || [];
    if (mode === 'transit') {
      layers.forEach(l => {
        if (l.type === 'background') map.setPaintProperty(l.id, 'background-color', '#f3f6fa');
        else if (l.type === 'fill' && /water|ocean|sea/i.test(l.id)) map.setPaintProperty(l.id, 'fill-color', '#cde7f7');
        else if (l.type === 'fill' && /(wood|forest|park|grass|landcover|landuse_|cemetery|pitch)/i.test(l.id)) {
          try { map.setPaintProperty(l.id, 'fill-color', '#e5f0e3'); } catch (e) {}
        } else if (l.type === 'line' && /road|street|highway|motorway|trunk|primary/i.test(l.id)) {
          try { map.setPaintProperty(l.id, 'line-opacity', 0.45); } catch (e) {}
        }
      });
    } else if (mode === 'traffic') {
      layers.forEach(l => {
        if (l.type === 'background') map.setPaintProperty(l.id, 'background-color', '#f1f5f9');
        else if (l.type === 'fill' && /water|ocean|sea/i.test(l.id)) map.setPaintProperty(l.id, 'fill-color', '#d6e6f2');
        else if (l.type === 'line' && /road|street|highway|motorway|trunk|primary/i.test(l.id)) {
          try { map.setPaintProperty(l.id, 'line-opacity', 0.55); } catch (e) {}
        }
      });
    } else {
      BUSMAP.warm(map);
    }
  } catch (e) {}
}

let styleSeq = 0;
async function setMapStyle(mode) {
  if (!/^(default|satellite|transit|traffic)$/.test(mode)) mode = 'default';
  const prev = currentMapStyle;
  currentMapStyle = mode;
  try { localStorage.setItem('pmpmlMapStyle', mode); } catch (e) {}
  document.body.dataset.mapStyle = mode;
  window.dispatchEvent(new CustomEvent('pune-map-style-selected', { detail: { style: mode, previous: prev } }));

  const seq = ++styleSeq;
  const cam = {
    center: map.getCenter(),
    zoom: map.getZoom(),
    bearing: map.getBearing(),
    pitch: map.getPitch(),
  };

  let spec = null;
  if (mode === 'satellite') {
    const cfg = await getMapConfig();
    if (seq !== styleSeq) return;
    const sat = (cfg && cfg.satellite) || {};
    spec = {
      version: 8,
      name: 'PuneBus Satellite',
      glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf',
      sources: {
        'esri-sat': {
          type: 'raster',
          tiles: [sat.tile_url || 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],
          tileSize: 256,
          maxzoom: sat.maxzoom || 19,
          attribution: sat.attribution || 'Imagery © Esri',
        },
        'esri-labels': {
          type: 'raster',
          tiles: [sat.labels_tile_url || 'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}'],
          tileSize: 256,
          maxzoom: 19,
        },
      },
      layers: [
        { id: 'sat-bg', type: 'background', paint: { 'background-color': '#101820' } },
        { id: 'sat-imagery', type: 'raster', source: 'esri-sat' },
        { id: 'sat-labels', type: 'raster', source: 'esri-labels', paint: { 'raster-opacity': 0.92 } },
      ],
    };
  } else {
    spec = await getPositronStyle().catch(() => 'https://tiles.openfreemap.org/styles/positron');
    if (seq !== styleSeq) return;
  }

  pendingCam = cam;
  map.setStyle(spec, { diff: false });
}

map.on('style.load', () => {
  if (pendingCam) {
    try { map.jumpTo(pendingCam); } catch (e) {}
    pendingCam = null;
  }
  styleBaseLayersForMode(currentMapStyle);
  const isSat = currentMapStyle === 'satellite';
  const isTransit = currentMapStyle === 'transit';
  const haloCol = isSat ? '#0f172a' : '#ffffff';

  if (!map.getSource('routes')) map.addSource('routes', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, maxzoom: 13, tolerance: 3.0, buffer: 8 });
  if (!map.getSource('metro')) map.addSource('metro', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, maxzoom: 15, tolerance: 0.5, buffer: 24 });
  if (!map.getSource('metro-stations')) map.addSource('metro-stations', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, maxzoom: 15 });
  if (!map.getSource('stops')) map.addSource('stops', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, maxzoom: 15, tolerance: 0.5, buffer: 32, cluster: true, clusterMaxZoom: 13, clusterRadius: 42 });
  if (!map.getSource('stop-sides')) map.addSource('stop-sides', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, maxzoom: 16, tolerance: 0.4, buffer: 16 });
  if (!map.getSource('termini')) map.addSource('termini', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, maxzoom: 14, tolerance: 0.5, buffer: 16 });
  if (!map.getSource('sel')) map.addSource('sel', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, maxzoom: 17, tolerance: 0.25 });

  if (!map.getLayer('metro-casing')) {
    map.addLayer({ id: 'metro-casing', type: 'line', source: 'metro',
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': isSat ? '#0f172a' : '#ffffff', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, isTransit ? 4.2 : 3.2, 14, isTransit ? 6.4 : 5.2], 'line-opacity': 0.88 } });
  }
  if (!map.getLayer('metro')) {
    map.addLayer({ id: 'metro', type: 'line', source: 'metro',
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': ['coalesce', ['get', 'hex'], ['get', 'color'], '#7C3AED'],
        'line-width': ['interpolate', ['linear'], ['zoom'], 10, isTransit ? 2.6 : 2.0, 14, isTransit ? 4.4 : 3.6], 'line-opacity': 0.95 } });
  }
  if (!map.getLayer('metro-stations')) {
    map.addLayer({ id: 'metro-stations', type: 'circle', source: 'metro-stations',
      paint: {
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, isTransit ? 4.2 : 3.5, 13, isTransit ? 6.2 : 5.5, 16, 7.8],
        'circle-color': ['coalesce', ['get', 'color'], '#0284C7'],
        'circle-stroke-color': '#ffffff',
        'circle-stroke-width': ['case', ['get', 'is_interchange'], 2.6, 1.8],
      } });
  }
  if (!map.getLayer('metro-labels')) {
    map.addLayer({ id: 'metro-labels', type: 'symbol', source: 'metro-stations', minzoom: isTransit ? 11.4 : 12.2,
      layout: {
        'text-field': ['concat', 'M · ', ['get', 'name']],
        'text-size': 11,
        'text-font': ['Noto Sans Bold'],
        'text-offset': [0, 1.15],
        'text-anchor': 'top',
        'text-optional': true,
      },
      paint: { 'text-color': isSat ? '#f8fafc' : ['coalesce', ['get', 'color'], '#0284C7'], 'text-halo-color': haloCol, 'text-halo-width': 1.8 } });
  }
  if (!map.getLayer('routes')) {
    map.addLayer({ id: 'routes', type: 'line', source: 'routes',
      filter: ['==', ['get', 'main'], 1],
      layout: { 'line-cap': 'butt', 'line-join': 'miter' },
      paint: { 'line-color': ['get', 'color'],
        'line-width': ['interpolate', ['linear'], ['zoom'], 10, isTransit ? 1.3 : 0.9, 13, isTransit ? 2.2 : 1.8, 15, isTransit ? 2.9 : 2.5, 17, 3.4],
        'line-opacity': defaultRoutesOpacity() } });
  }
  if (!map.getLayer('sel-glow')) {
    map.addLayer({ id: 'sel-glow', type: 'line', source: 'sel', layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': ['get', 'color'], 'line-width': 13, 'line-blur': 7, 'line-opacity': 0.5 } });
  }
  if (!map.getLayer('sel-line')) {
    map.addLayer({ id: 'sel-line', type: 'line', source: 'sel', layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': ['get', 'color'], 'line-width': 4.5, 'line-opacity': 0.98 } });
  }
  if (!map.getLayer('route-labels')) {
    map.addLayer({ id: 'route-labels', type: 'symbol', source: 'routes', minzoom: isTransit ? 13.5 : 14.2,
      filter: ['==', ['get', 'main'], 1],
      layout: { 'symbol-placement': 'line', 'text-field': ['case', ['>', ['length', ['get', 'sn']], 14], ['concat', ['slice', ['get', 'sn'], 0, 13], '…'], ['get', 'sn']], 'text-size': 11,
        'text-font': ['Noto Sans Bold'], 'symbol-spacing': 520, 'symbol-avoid-edges': true, 'text-allow-overlap': false, 'text-optional': true, 'text-padding': 14 },
      paint: { 'text-color': isSat ? '#f8fafc' : ['get', 'color'], 'text-halo-color': haloCol, 'text-halo-width': 1.8 } });
  }
  if (!map.getLayer('stop-clusters')) {
    map.addLayer({ id: 'stop-clusters', type: 'circle', source: 'stops', minzoom: isTransit ? 11.4 : 12, maxzoom: 13.8,
      filter: ['has', 'point_count'],
      paint: { 'circle-radius': ['step', ['get', 'point_count'], 9, 10, 12, 30, 15],
        'circle-color': 'rgba(233, 30, 77, 0.86)', 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.8 } });
  }
  if (!map.getLayer('stop-cluster-count')) {
    map.addLayer({ id: 'stop-cluster-count', type: 'symbol', source: 'stops', minzoom: isTransit ? 11.4 : 12, maxzoom: 13.8,
      filter: ['has', 'point_count'],
      layout: { 'text-field': ['get', 'point_count_abbreviated'], 'text-size': 10.5, 'text-font': ['Noto Sans Bold'], 'text-allow-overlap': true, 'text-ignore-placement': true },
      paint: { 'text-color': '#ffffff' } });
  }
  if (!map.getLayer('stops')) {
    map.addLayer({ id: 'stops', type: 'circle', source: 'stops', minzoom: isTransit ? 12.2 : 13.0, maxzoom: 15.5,
      filter: ['!', ['has', 'point_count']],
      paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 12.5, isTransit ? 2.4 : 1.9, 14, 3.2, 16, 5],
        'circle-color': '#E91E4D', 'circle-stroke-color': '#fff', 'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 12.5, 0.6, 15, 1.3] } });
  }
  if (!map.hasImage('terminus-pin')) {
    const W = 44, H = 54, cv = document.createElement('canvas');
    cv.width = W; cv.height = H;
    const g = cv.getContext('2d');
    g.scale(W / 26, H / 32);
    const p1 = new Path2D('M2.85 20.79a12.76 12.76 0 1 1 19.8 0l-.03.03c-.24.29-.49.57-.75.84l-9.12 10.19-9.12-10.2c-.26-.26-.51-.54-.75-.83l-.03-.03z');
    g.fillStyle = '#fff'; g.fill(p1);
    const p2 = new Path2D('M5.39 19.14a9.75 9.75 0 1 1 14.72 0l-7.36 8.9-7.36-8.9z');
    g.fillStyle = '#00454d'; g.fill(p2);
    const p3 = new Path2D('M17.5 8.52c-.15-.66-.6-.92-1.29-1.19-.66-.26-2.27-.57-3.46-.58-1.19 0-2.8.32-3.47.58-.68.26-1.13.53-1.27 1.19l-.51 3.67v5.05h.88v.79c0 .96 1.51.96 1.51 0v-.8h5.72v.8c0 .96 1.51.96 1.51 0v-.8H18v-5.05l-.51-3.66zm-6.91-.33h4.32c.43 0 .43.6 0 .6H10.6a.3.3 0 0 1 0-.59zm-1.46 7.47c-.4 0-.72-.3-.72-.69 0-.37.32-.67.71-.67.4 0 .73.3.73.67 0 .38-.33.68-.73.68h.01zm3.57-2.69H9.12c-.38 0-.46-.25-.42-.5l.4-2.66c.05-.33.17-.54.62-.54h6.04c.46 0 .57.21.63.54l.4 2.66c.04.25-.04.5-.41.5H12.7zm3.67 2.68c-.4 0-.73-.3-.73-.68 0-.37.33-.67.73-.67.4 0 .72.3.74.67 0 .38-.33.68-.73.68h-.01z');
    g.fillStyle = '#fff'; g.fill(p3);
    map.addImage('terminus-pin', g.getImageData(0, 0, W, H), { pixelRatio: 2 });
  }
  if (!map.getLayer('termini-pins')) {
    map.addLayer({ id: 'termini-pins', type: 'symbol', source: 'termini', minzoom: 11.5,
      layout: { 'icon-image': 'terminus-pin', 'icon-size': ['interpolate', ['linear'], ['zoom'], 11.5, 0.78, 15, 0.92],
        'icon-anchor': 'bottom', 'icon-allow-overlap': true, 'icon-ignore-placement': true } });
  }
  if (!map.hasImage('stop-sq')) {
    const S = 44, cv = document.createElement('canvas'); cv.width = cv.height = S;
    const g = cv.getContext('2d'), rr = (x, y, w, h, r) => { g.beginPath(); g.roundRect(x, y, w, h, r); };
    rr(2, 2, S - 4, S - 4, 9); g.fillStyle = '#E91E4D'; g.fill(); g.lineWidth = 3; g.strokeStyle = '#fff'; g.stroke();
    rr(12, 9, 20, 22, 4); g.fillStyle = '#fff'; g.fill();
    rr(14.5, 12, 15, 9, 1.5); g.fillStyle = '#E91E4D'; g.fill();
    g.fillStyle = '#E91E4D'; g.beginPath(); g.arc(16.5, 26, 1.6, 0, 7); g.arc(27.5, 26, 1.6, 0, 7); g.fill();
    g.fillStyle = '#fff'; rr(13.5, 31, 4, 4, 1); g.fill(); rr(26.5, 31, 4, 4, 1); g.fill();
    map.addImage('stop-sq', g.getImageData(0, 0, S, S), { pixelRatio: 2 });
  }
  if (!map.getLayer('stop-icons')) {
    map.addLayer({ id: 'stop-icons', type: 'symbol', source: 'stop-sides', minzoom: 15.5,
      layout: { 'icon-image': 'stop-sq', 'icon-size': ['interpolate', ['linear'], ['zoom'], 15.5, 0.8, 17, 1, 19, 1.25],
        'icon-allow-overlap': true, 'icon-ignore-placement': true } });
  }
  if (!map.getLayer('stop-labels')) {
    map.addLayer({ id: 'stop-labels', type: 'symbol', source: 'stop-sides', minzoom: 15.5,
      layout: { 'text-field': ['get', 'Stop Name'], 'text-size': 11, 'text-font': ['Noto Sans Regular'],
        'text-offset': [0, 1.5], 'text-anchor': 'top', 'text-optional': true },
      paint: { 'text-color': isSat ? '#f8fafc' : '#334155', 'text-halo-color': haloCol, 'text-halo-width': 1.5 } });
  }
  if (!map.hasImage('route-arrow')) {
    const S = 34, cv = document.createElement('canvas');
    cv.width = cv.height = S;
    const g = cv.getContext('2d');
    g.beginPath();
    g.moveTo(S * 0.78, S * 0.5);
    g.lineTo(S * 0.26, S * 0.20);
    g.lineTo(S * 0.26, S * 0.80);
    g.closePath();
    g.fillStyle = '#fff';
    g.strokeStyle = 'rgba(0,0,0,.35)';
    g.lineWidth = 2.5; g.lineJoin = 'round';
    g.stroke(); g.fill();
    map.addImage('route-arrow', g.getImageData(0, 0, S, S), { pixelRatio: 2 });
  }
  if (!map.getLayer('sel-arrows')) {
    map.addLayer({ id: 'sel-arrows', type: 'symbol', source: 'sel', minzoom: 9,
      layout: { 'symbol-placement': 'line',
        'symbol-spacing': ['interpolate', ['linear'], ['zoom'], 9, 60, 15, 120],
        'icon-image': 'route-arrow',
        'icon-size': ['interpolate', ['linear'], ['zoom'], 9, 0.55, 15, 0.85],
        'icon-rotation-alignment': 'map', 'icon-pitch-alignment': 'map',
        'icon-keep-upright': false, 'icon-allow-overlap': true, 'icon-ignore-placement': true },
      paint: { 'icon-opacity': 0.98 } });
  }

  // Re-populate GeoJSON sources immediately from cached memory when switching styles
  if (ROUTES_MAP_FC && map.getSource('routes')) map.getSource('routes').setData(ROUTES_MAP_FC);
  if (METRO_FC && map.getSource('metro')) map.getSource('metro').setData(METRO_FC);
  if (METRO_STATIONS_FC && map.getSource('metro-stations')) map.getSource('metro-stations').setData(METRO_STATIONS_FC);
  if (STOPS_MAP_FC && map.getSource('stops')) map.getSource('stops').setData(STOPS_MAP_FC);
  if (STOP_SIDES_GRID && map.getSource('stop-sides')) updateVisibleStopSides(true);
  if (TERMINI_FC && map.getSource('termini')) map.getSource('termini').setData(TERMINI_FC);

  // Restore active selection (route / stop / terminus fan)
  if (selectedRoute && ROUTE_IDX[selectedRoute] && map.getSource('sel')) {
    map.getSource('sel').setData({ type: 'FeatureCollection', features: ROUTE_IDX[selectedRoute].feats });
    map.setPaintProperty('routes', 'line-opacity', 0.18);
    map.setPaintProperty('sel-line', 'line-width', 5);
    map.setPaintProperty('sel-glow', 'line-width', 15);
    map.setPaintProperty('sel-glow', 'line-blur', 9);
    map.setLayoutProperty('sel-arrows', 'visibility', 'visible');
  } else if (activeSel.feats && activeSel.feats.length && map.getSource('sel')) {
    map.getSource('sel').setData({ type: 'FeatureCollection', features: activeSel.feats });
    map.setPaintProperty('routes', 'line-opacity', 0.12);
    map.setPaintProperty('sel-line', 'line-width', activeSel.many ? 2.6 : 5);
    map.setPaintProperty('sel-glow', 'line-width', activeSel.many ? 7 : 15);
    map.setPaintProperty('sel-glow', 'line-blur', activeSel.many ? 4 : 9);
    map.setLayoutProperty('sel-arrows', 'visibility', activeSel.many ? 'none' : 'visible');
  }

  // Re-apply user layer visibility toggles
  const LAYER_IDS_LOCAL = { routes: ['routes'], labels: ['route-labels'], stops: ['stop-clusters', 'stop-cluster-count', 'stops', 'stop-icons', 'stop-labels'], metro: ['metro-casing', 'metro', 'metro-stations', 'metro-labels'], termini: ['termini-pins'] };
  Object.entries(enabled).forEach(([key, onVal]) => {
    (LAYER_IDS_LOCAL[key] || []).forEach(id => map.getLayer(id) && map.setLayoutProperty(id, 'visibility', onVal ? 'visible' : 'none'));
  });

  if (!interactionsBound) {
    interactionsBound = true;
    const ptr = id => { map.on('mouseenter', id, () => { if (!map.isMoving()) map.getCanvas().style.cursor = 'pointer'; }); map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; }); };
    const underBus = e => (window.liveBusAt && window.liveBusAt(e.point)) || (window.trafficAt && window.trafficAt(e.point));
    const REACH = matchMedia('(pointer: coarse)').matches ? 18 : 10;
    const resolveStop = f => {
      const p = f && f.properties;
      if (p && p._si != null && STOP_SIDES_FC && STOP_SIDES_FC.features[p._si]) return STOP_SIDES_FC.features[p._si];
      if (p && p._i != null && STOPS && STOPS.features[p._i]) return STOPS.features[p._i];
      return f;
    };
    const stopNear = p => {
      const ids = ['stops', 'stop-icons'].filter(id => map.getLayer(id));
      if (!ids.length) return null;
      const fs = map.queryRenderedFeatures([[p.x - REACH, p.y - REACH], [p.x + REACH, p.y + REACH]], { layers: ids });
      let best = null, bd = Infinity;
      for (const f of fs) {
        const q = map.project(f.geometry.coordinates), d = Math.hypot(q.x - p.x, q.y - p.y);
        if (d < bd) { bd = d; best = f; }
      }
      return best ? resolveStop(best) : null;
    };
    map.on('click', 'stop-clusters', e => {
      const fs = map.queryRenderedFeatures(e.point, { layers: ['stop-clusters'] });
      if (!fs.length) return;
      const cid = fs[0].properties.cluster_id, src = map.getSource('stops');
      if (src && src.getClusterExpansionZoom) {
        src.getClusterExpansionZoom(cid).then(z => {
          map.easeTo({ center: fs[0].geometry.coordinates, zoom: Math.max(z, 13.2), duration: 450 });
        }).catch(() => {});
      }
    });
    map.on('click', 'termini-pins', e => {
      if (underBus(e)) return;
      const f = e.features && e.features[0];
      if (f) openTerminus(f);
    });
    map.on('click', e => { if (underBus(e)) return; const f = stopNear(e.point); if (f) openStop(f); });
    ptr('stops'); ptr('stop-icons'); ptr('stop-clusters'); ptr('termini-pins');
    map.on('click', e => {
      if (underBus(e) || stopNear(e.point)) return;
      if (map.getLayer('termini-pins') && map.queryRenderedFeatures(e.point, { layers: ['termini-pins'] }).length) return;
      if (map.getLayer('stop-clusters') && map.queryRenderedFeatures(e.point, { layers: ['stop-clusters'] }).length) return;
      const ms = map.getLayer('metro-stations')
        ? map.queryRenderedFeatures([[e.point.x - 10, e.point.y - 10], [e.point.x + 10, e.point.y + 10]], { layers: ['metro-stations'] })[0]
        : null;
      if (ms) { openMetroStation(ms); return; }
      const lab = map.getLayer('route-labels')
        ? map.queryRenderedFeatures([[e.point.x - 4, e.point.y - 4], [e.point.x + 4, e.point.y + 4]], { layers: ['route-labels'] })[0]
        : null;
      if (lab) { const p = lab.properties; selectRoute(p.sn || p.route_name, p.code); return; }
      const hit = map.getLayer('routes')
        ? map.queryRenderedFeatures([[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]], { layers: ['routes'] })
        : [];
      const seen = [];
      for (const f of hit) {
        const sn = f.properties.sn || f.properties.route_name;
        if (sn && ROUTE_IDX[sn] && !seen.includes(sn)) seen.push(sn);
      }
      if (seen.length === 1) selectRoute(seen[0], hit[0].properties.code);
      else if (seen.length > 1) openRoad([e.lngLat.lng, e.lngLat.lat], seen);
    });
    ptr('metro-stations'); ptr('routes'); ptr('route-labels');
    let sidesAsked = false;
    const scheduleSides = () => {
      if (_sidesSyncT) clearTimeout(_sidesSyncT);
      _sidesSyncT = setTimeout(() => {
        _sidesSyncT = 0;
        if (map.isMoving() || map.isZooming()) return;
        if (STOP_SIDES_GRID) {
          updateVisibleStopSides();
          return;
        }
        if (sidesAsked || map.getZoom() < 14.8) return;
        sidesAsked = true;
        fetch(`data/opt/bus_stop_sides_map.geojson?v=${DATA_V}s1`)
          .then(r => (r.ok ? r.json() : fetch(`data/bus_stop_sides.geojson?v=${DATA_V}s1`).then(x => x.ok ? x.json() : null)))
          .then(fc => {
            if (!fc || !Array.isArray(fc.features)) return;
            STOP_SIDES_FC = fc;
            const slim = fc.features.map((f, i) => ({
              type: 'Feature',
              geometry: f.geometry,
              properties: { _si: i, 'Stop Name': (f.properties && f.properties['Stop Name']) || '' },
            }));
            STOP_SIDES_MAP_FC = { type: 'FeatureCollection', features: slim };
            STOP_SIDES_GRID = buildStopSidesGrid(slim);
            if (!map.isMoving() && !map.isZooming()) updateVisibleStopSides(true);
            else map.once('moveend', () => updateVisibleStopSides(true));
          }).catch(() => { sidesAsked = false; });
      }, 360);
    };
    map.on('moveend', scheduleSides); map.once('idle', scheduleSides);
  }

  if (!dataBooted) {
    dataBooted = true;
    loadData();
    if (currentMapStyle !== 'default') {
      setTimeout(() => setMapStyle(currentMapStyle), 60);
    }
  }

  window.dispatchEvent(new CustomEvent('pune-map-style-ready', { detail: { style: currentMapStyle } }));
});

/* Routes in two steps. At start, data/routes_lite.geojson: every working, but only each route number's main
   working with its road, simplified at 4 m (assets/busmap/server/routes_lite.py; a fifth to a half of the full
   file). Then data/mtc_routes.geojson, every working's road, patched in place: once the map has settled, or at
   street zoom, or when a picked route needs another working. A basic phone (2 GB or less, data saver) waits for
   one of the last two. Without a lite file, the full one loads at start as before. */
const LOWEND = (navigator.deviceMemory || 4) <= 2 || !!(navigator.connection || {}).saveData;
let ROUTES_SHOWN = null, ROUTES_FULL = null, routesFullDone = false;
function routesLite() {
  return Promise.all([
    fetch(`data/opt/routes_map.geojson?v=${DATA_V}`).then(r => (r.ok ? r.json() : null)).catch(() => null),
    fetch(`data/opt/routes_meta.json?v=${DATA_V}`).then(r => (r.ok ? r.json() : null)).catch(() => null),
  ]).then(([mapFc, metaRows]) => {
    if (mapFc && Array.isArray(mapFc.features) && mapFc.features.length && Array.isArray(metaRows) && metaRows.length) {
      const byCode = new Map(mapFc.features.map(f => [String(f.properties && f.properties.code), f]));
      const merged = metaRows.map(m => {
        const mf = byCode.get(String(m.code));
        return {
          type: 'Feature',
          properties: m,
          geometry: mf ? mf.geometry : { type: 'LineString', coordinates: [] },
        };
      });
      ROUTES_MAP_FC = mapFc;
      return { type: 'FeatureCollection', features: merged };
    }
    return dataJoin('routes_lite.geojson').then(fc => {
      if (!(fc && fc.features && fc.features.length)) { routesFullDone = true; return dataJoin('pmpml_routes.geojson'); }
      return fc;
    });
  });
}
function routesFull() {
  if (routesFullDone) return Promise.resolve();
  return ROUTES_FULL || (ROUTES_FULL = fetch(`data/opt/routes_all_map.geojson?v=${DATA_V}`)
    .then(r => (r.ok ? r.json() : dataJoin('pmpml_routes.geojson')))
    .catch(() => dataJoin('pmpml_routes.geojson'))
    .then(full => {
      if (!full || !full.features || !ROUTES_SHOWN) return;
      const key = p => (p.route_name || '') + '|' + (p.code || '');
      const shown = new Map(ROUTES_SHOWN.features.map(f => [key(f.properties), f]));
      for (const f of full.features) {
        const s = shown.get(key(f.properties));
        if (s) s.geometry = f.geometry;
        else ROUTES_SHOWN.features.push(f);
      }
      routesFullDone = true;
      Object.values(ROUTE_IDX).forEach(e => e.feats && e.feats[0] && useWorking(e, e.feats[0]));
      // Keep MapLibre 'routes' source on slim main==1 geometries; update 'sel' if user selected a route.
      if (selectedRoute && ROUTE_IDX[selectedRoute] && map.getSource('sel')) {
        map.getSource('sel').setData({ type: 'FeatureCollection', features: ROUTE_IDX[selectedRoute].feats });
      }
      document.dispatchEvent(new Event('routes-full'));
    }));
}

/* ── load + index data ── */
function loadData() {
  routesLite().then(fc => {
    ROUTES_SHOWN = fc;
    const mainFeats = [];
    fc.features.forEach(f => {
      const p = f.properties, sn = p.sn || p.route_name; if (!sn) return;
      p.color = hashColor(sn);
      const e = ROUTE_IDX[sn] || (ROUTE_IDX[sn] = { name: sn, sn, category: p.category, color: p.color, coords: [], feats: [], works: [] });
      e.works.push(f);
      const g = f.geometry; const cs = g && g.coordinates ? (g.type === 'MultiLineString' ? g.coordinates.flat() : g.coordinates) : [];
      if (cs.length) e.coords.push(...cs);
      if (p.main === 1 && cs.length) {
        mainFeats.push({
          type: 'Feature',
          geometry: g,
          properties: { sn: p.sn || sn, route_name: p.route_name, code: p.code, color: p.color, main: 1 },
        });
      }
    });
    Object.values(ROUTE_IDX).forEach(e => {
      e.works.sort((a, b) => (b.properties.nstops || 0) - (a.properties.nstops || 0)
                          || (b.properties.trips || 0) - (a.properties.trips || 0));
      e.trips = e.works.reduce((n, w) => n + (w.properties.trips || 0), 0);
      useWorking(e, e.works[0]);
      e.works[0].properties.main = 1;
    });
    if (ROUTES_MAP_FC && ROUTES_MAP_FC.features) {
      ROUTES_MAP_FC.features.forEach(f => {
        const p = f.properties;
        p.color = hashColor(p.sn || p.route_name);
      });
    } else {
      ROUTES_MAP_FC = { type: 'FeatureCollection', features: mainFeats };
    }
    map.getSource('routes').setData(ROUTES_MAP_FC);
    animateRouteReveal();
    document.dispatchEvent(new Event('routes-ready'));
  });
  fetch(`${DATA}/metro_lines.geojson?v=${DATA_V}`).then(r => r.json()).then(fc => { METRO_FC = fc; if (map.getSource('metro')) map.getSource('metro').setData(fc); });
  fetch(`${DATA}/metro_stations.geojson?v=${DATA_V}`).then(r => r.json()).then(fc => { METRO_STATIONS_FC = fc; if (map.getSource('metro-stations')) map.getSource('metro-stations').setData(fc); }).catch(() => {});
  dataJoin('bus_termini.geojson').then(fc => {
    TERMINI_FC = fc;
    renderTermini();
  });
  fetch(`data/opt/bus_stops_map.geojson?v=${DATA_V}`)
    .then(r => (r.ok ? r.json() : dataJoin('bus_stops.geojson')))
    .then(fc => {
      STOPS = fc;
      STOPS_MAP_FC = {
        type: 'FeatureCollection',
        features: (fc.features || []).map((f, i) => ({
          type: 'Feature',
          geometry: f.geometry,
          properties: { _i: i, 'Stop Name': (f.properties && f.properties['Stop Name']) || '' },
        })),
      };
      map.getSource('stops').setData(STOPS_MAP_FC);
      dataReady = true;
      const ld = $('loading');
      if (ld) {
        ld.classList.add('done');
        setTimeout(() => { if (ld.classList.contains('done')) ld.style.display = 'none'; }, 380);
      }
    });
}

/* Point a service at one of its workings: the drawn feature, the coordinates
   that the stop ordering / terminus pins / fitBounds all read, and the labels.
   Keeping these in lockstep matters — coords used to be the union of every
   working, so the pins and the stop list described a different line than the
   one on screen. */
function useWorking(e, w) {
  const p = w.properties, g = w.geometry;
  e.feats = [w];
  e.coords = g.type === 'MultiLineString' ? g.coordinates.flat() : g.coordinates;
  e.code = p.code; e.source = p.source; e.dest = p.destinatio; e.nstops = p.nstops;
  return e;
}

/* ── cards ── */
function showCard() { $('card').classList.add('open'); document.body.classList.add('card-open'); if (window.innerWidth < 1160) setSearch(false); window.dispatchEvent(new Event('pune-layout-change')); setTimeout(() => { try { map.resize(); window.dispatchEvent(new Event('pune-layout-change')); } catch (e) {} }, 220); }
function closeCard() { $('card').classList.remove('open'); document.body.classList.remove('card-open'); clearSelection(); if (selStopMarker) { selStopMarker.remove(); selStopMarker = null; } window.dispatchEvent(new Event('pune-layout-change')); setTimeout(() => { try { map.resize(); window.dispatchEvent(new Event('pune-layout-change')); } catch (e) {} }, 220); }
$('card-close').addEventListener('click', closeCard);
function tagHTML(name, cat) {
  const m = /^(.*?)\s*\((\d+)\)$/.exec(String(name || ''));
  const label = m ? `${m[1]}<span class="vsuffix">(${m[2]})</span>` : name;
  return `<span class="service-tag ${catClass(cat)}" title="${String(name || '').replace(/"/g, '&quot;')}">${label}</span>`;
}

function clearSelection() {
  selectedRoute = null;
  activeSel = { kind: null, feats: [], many: false };
  if (map.getSource('sel')) map.getSource('sel').setData({ type: 'FeatureCollection', features: [] });
  selMarkers.forEach(m => m.remove()); selMarkers = [];
  if (selStopMarker) { selStopMarker.remove(); selStopMarker = null; }
  if (map.getLayer('routes') && !hasActiveJourneyOverlay()) {
    map.setPaintProperty('routes', 'line-opacity', defaultRoutesOpacity());
  }
}

function selectRoute(name, workCode) {
  const e = ROUTE_IDX[name]; if (!e) return;
  if (window.__PUNE_FEATURES__ && window.__PUNE_FEATURES__.clearJourneyLayers) {
    window.__PUNE_FEATURES__.clearJourneyLayers({ keepRoutesDimmed: true });
  }
  if (selStopMarker) { selStopMarker.remove(); selStopMarker = null; }
  selectedRoute = name;
  const pick = workCode && e.works.find(x => x.properties.code === workCode);
  // another working's road comes with the full file: the main working now, this one when it lands
  const bare = pick && !routesFullDone && !((pick.geometry || {}).coordinates || []).length;
  if (bare) routesFull().then(() => { if (selectedRoute === name && !$('lv-busbar')) selectRoute(name, workCode); });
  useWorking(e, (!bare && pick) || e.works[0]);
  // highlight: dim others, draw this route bold via 'sel' source
  map.getSource('sel').setData({ type: 'FeatureCollection', features: e.feats });
  map.setPaintProperty('routes', 'line-opacity', 0.18);
  map.setPaintProperty('sel-line', 'line-width', 5);
  map.setPaintProperty('sel-glow', 'line-width', 15); map.setPaintProperty('sel-glow', 'line-blur', 9);
  map.setLayoutProperty('sel-arrows', 'visibility', 'visible');
  selMarkers.forEach(m => m.remove()); selMarkers = [];

  const stops = orderedStops(name);
  if (stops.length) {
    const a = stops[0].geometry.coordinates, b = stops[stops.length - 1].geometry.coordinates;
    selMarkers.push(new maplibregl.Marker({ element: pinEl('#16a34a', 0.95), anchor: 'bottom' }).setLngLat(a).addTo(map));
    selMarkers.push(new maplibregl.Marker({ element: pinEl('#f01b48', 0.95), anchor: 'bottom' }).setLngLat(b).addTo(map));
  }

  $('card-title').innerHTML = `${tagHTML(name, e.category)}<span class="ttl">`
    + `<span>${esc(e.source || '?')}</span>`
    + `<span><i class="ar">\u2192</i>${esc(e.dest || '?')}</span></span>`;
  const nw = (e.works || []).length;
  // count the working actually drawn, not the union of all of them — the union
  // said "110 stops" for a line showing 48, which is the sort of mismatch that
  // makes the whole card untrustworthy.
  const shown = e.nstops || stops.length;
  $('card-sub').innerHTML = `${esc(e.category || 'PMPML Route')} &middot; ${shown} stops`
    + (nw > 1 ? ` &middot; ${nw} directions` : '') + (e.trips ? ` &middot; ${e.trips} trips/day` : '');
  $('card-body').innerHTML =
    `<div id="pb-route-fare"></div>` +
    `<button class="timings-btn" id="timings-btn">Show route timings</button><div id="timings-box"></div>` +
    `<div id="stops-wrap"></div>`;
  $('timings-btn').addEventListener('click', () => toggleTimings(e.code));
  renderWorkings(name, e);
  renderStops(name, e);
  paintTimings(e.code);
  window.dispatchEvent(new CustomEvent('pune-route-selected', { detail: { name, e, stops } }));
  showCard();
  try {
    const b = new maplibregl.LngLatBounds();
    e.coords.forEach(c => b.extend(c));
    map.fitBounds(b, { padding: fitPad(), maxZoom: 14.5, duration: 800 });
  } catch (err) {}
}
window.selectRoute = selectRoute;

/* The page chrome every bus map shares (../assets/busmap/busmap.js): search rolls
   out from its button and away again, a card's header folds it, the layers menu,
   the 3D tilt, "my location" and the lift above the on-screen keyboard. */
const { setSearch } = BUSMAP.chrome(map);
BUSMAP.dark(map);                 // "Dark map" in the layers menu

/* The workings that make up one service. A rider cares that 18A runs Royapuram
   to Kilambakkam; the 1-trip-a-day Cement Road short-turn still belongs to 18A,
   so list them rather than promoting each to its own route. */
function renderWorkings(name, e) {
  const works = e.works || [];
  if (works.length < 2) return;
  const cur = e.code;
  const rows = works.map(w => {
    const p = w.properties;
    return `<div class="it wk${p.code === cur ? ' on' : ''}" data-w="${esc(p.code)}">`
      + `<span><i class="wkac" data-for="${esc(p.code)}"></i>${esc(p.source)} <span style="color:var(--muted)">→</span> ${esc(p.destinatio)}</span>`
      + `<span class="wkmeta">${p.nstops} stops${p.trips ? ` · ${p.trips}/day` : ''}</span></div>`;
  }).join('');
  $('card-body').insertAdjacentHTML('afterbegin',
    `<div class="seclbl">${works.length} workings on this service</div><div class="wklist">${rows}</div>`);
  $('card-body').querySelectorAll('[data-w]').forEach(el =>
    el.addEventListener('click', () => selectRoute(name, el.dataset.w)));
  markAC();
}

/* A snowflake beside the workings that run AC trips, so the AC service is
   findable without opening each one's timings in turn — on 21G it is the two
   17-stop workings, not the 50-stop mainline ones. */
function markAC() {
  const paint = () => document.querySelectorAll('.wkac[data-for]').forEach(el => {
    const t = TIMINGS && TIMINGS[el.dataset.for];
    const n = t && t.tiers && t.tiers.AC;
    if (!n) return;
    el.innerHTML = tierIcon('AC');
    el.title = `${n} AC trip${n === 1 ? '' : 's'} a day`;
    el.classList.add('on');
  });
  if (TIMINGS !== undefined) return paint();
  // prefetch: the card is open, the user is one tap away from wanting this
  dataJoin('timings.json')
    .then(j => { TIMINGS = j; paint(); }).catch(() => { TIMINGS = {}; });
}

/* route stop diagram — GTFS ordered stops (both directions, with codes); falls back to geometry order */
let ROUTE_STOPS;
function renderStops(name, e) {
  const wrap = $('stops-wrap'); if (!wrap) return;
  const wire = () => wrap.querySelectorAll('.rail li, .stopline li, .rail .capname[data-x]').forEach(li => li.addEventListener('click', () => {
    if (li.dataset.x) map.flyTo({ center: [+li.dataset.x, +li.dataset.y], zoom: 16, duration: 600 });
  }));
  const draw = () => {
    const rs = ROUTE_STOPS && (ROUTE_STOPS[e.code] || ROUTE_STOPS[name]);
    if (!(rs && rs.d && rs.d.length)) {
      wrap.innerHTML = '<div class="tmsg" style="padding:12px 2px">A stop-by-stop list isn’t published for this route. The line is traced on the map — tap any stop on it to see its services.</div>';
      return;
    }
    const dir = rs.d[0];
    // the return working: its ends are this working's ends swapped. CUMTA writes
    // the same terminus in different cases ("TAMBARAM WEST BUS STAND" / "Tambaram
    // West Bus Stand"), so compare names loosely, then by place (within 300 m)
    const nk = x => (x || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
    const near = (a, b) => a && b && Math.hypot((a[3] - b[3]) * 108000, (a[2] - b[2]) * 111000) < 300;
    const cands = (e.works || []).filter(w => w.properties.code !== e.code)
      .map(w => ROUTE_STOPS[w.properties.code]).filter(o => o && o.d && o.d[0] && o.d[0].s && o.d[0].s.length > 1);
    const back = cands.find(o => nk(o.d[0].e) === nk(dir.o) && nk(o.d[0].o) === nk(dir.e))
      || cands.find(o => near(o.d[0].s[o.d[0].s.length - 1], dir.s[0]) && near(o.d[0].s[0], dir.s[dir.s.length - 1]));
    // the return leg runs the other way; reversing it puts each stop beside the
    // outbound stop it actually pairs with
    const rev = back ? back.d[0].s.slice().reverse() : null;
    // the diagram itself is shared by every bus map (busmap.js): two rails joined by
    // U-turns at the termini, or one straight line for a one-way service
    wrap.innerHTML = BUSMAP.railHTML(dir.s, rev, rev ? {} : { note: 'One-way service — PMPML GTFS publishes no return working for it.' });
    wire();
  };
  if (ROUTE_STOPS !== undefined) return draw();
  wrap.innerHTML = '<div class="tmsg" style="padding:10px 2px">Loading stops…</div>';
  dataJoin('route_stops.json').then(j => { ROUTE_STOPS = j; draw(); }).catch(() => { ROUTE_STOPS = {}; draw(); });
}

/* timings — loads from data/timings.json (route_name keyed) if present */
let TIMINGS = undefined;
/* Board type per working.

   `serviceTierType` is the only vehicle classification the feed carries, and it
   is stated on every trip, so a working that runs 10 AC trips and 2 EXECUTIVE
   ones says so exactly. It describes the BOARD — what MTC sells — not the
   vehicle's propulsion: nothing in the source distinguishes an electric bus
   from a diesel one.

   Icons are Lucide (ISC), inlined rather than loaded, and drawn in the same
   2px round-cap stroke as the map buttons. */
const TIER = {
  AC:        { label: 'AC', ac: true, cls: 'ac',
    d: ['m10 20-1.25-2.5L6 18','M10 4 8.75 6.5 6 6','m14 20 1.25-2.5L18 18','m14 4 1.25 2.5L18 6',
        'm17 21-3-6h-4','m17 3-3 6 1.5 3','M2 12h6.5L10 9','m20 10-1.5 2 1.5 2','M22 12h-6.5L14 15',
        'm4 10 1.5 2L4 14','m7 21 3-6-1.5-3','m7 3 3 6h4'] },
  NON_AC:    { label: 'Non-AC', cls: 'plain',
    d: ['M10.827 16.379a6.082 6.082 0 0 1-8.618-7.002l5.412 1.45a6.082 6.082 0 0 1 7.002-8.618l-1.45 5.412a6.082 6.082 0 0 1 8.618 7.002l-5.412-1.45a6.082 6.082 0 0 1-7.002 8.618l1.45-5.412Z',
        'M12 12v.01'] },
  EXECUTIVE: { label: 'Deluxe', cls: 'plain',
    d: ['M19 9V6a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v3',
        'M3 16a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5a2 2 0 0 0-4 0v1.5a.5.5 0 0 1-.5.5h-9a.5.5 0 0 1-.5-.5V11a2 2 0 0 0-4 0z',
        'M5 18v2','M19 18v2'] },
  EXPRESS:   { label: 'Express', cls: 'plain', d: ['m6 17 5-5-5-5','m13 17 5-5-5-5'] },
  SPECIAL:   { label: 'Special', cls: 'plain',
    d: ['M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z'] },
  ORDINARY:  { label: 'Ordinary', cls: 'plain',
    d: ['M8 6v6','M15 6v6','M2 12h19.6',
        'M18 18h3s.5-1.7.8-2.8c.1-.4.2-.8.2-1.2 0-.4-.1-.8-.2-1.2l-1.4-5C20.1 6.8 19.1 6 18 6H4a2 2 0 0 0-2 2v10h3'] },
};

function tierIcon(key) {
  const t = TIER[key] || TIER.ORDINARY;
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">`
    + t.d.map(d => `<path d="${d}"/>`).join('') + '</svg>';
}

/* Chips, most-run first. The count is trips per day on this working, so a
   reader can tell "mostly AC" from "one AC trip". */
function tierChips(tiers) {
  const rows = Object.entries(tiers || {}).sort((a, b) => b[1] - a[1]);
  if (!rows.length) return '';
  return `<div class="tiers">` + rows.map(([k, n]) => {
    const t = TIER[k] || { label: k.toLowerCase(), cls: 'plain' };
    return `<span class="tier ${t.cls}" title="${n} trip${n === 1 ? '' : 's'} a day on the ${t.label} board">`
      + tierIcon(k) + `${t.label}<b>${n}</b></span>`;
  }).join('') + '</div>';
}

/* When a working runs tells you what it is for (a depot run, a peak-only service), and
   the 24-hour day/night dial of its departures, gold while the sun is up in Chennai:
   both shared by every bus map (../assets/busmap/busmap.js). */
const dayShape = BUSMAP.dayShape;
const SUN_AT = [18.5204, 73.8567];
const hoursClock = h => BUSMAP.hoursClock(h, { lat: SUN_AT[0], lon: SUN_AT[1], place: 'Pune' });

let TIMINGS_OPEN = (() => {
  try { return localStorage.getItem('pmpmlTimingsOpen') === '1'; } catch (e) { return false; }
})();

function timingsHTML(code) {
  const t = TIMINGS && TIMINGS[code];
  if (!t) {
    const stale = TIMINGS && Object.keys(TIMINGS).length && !Object.values(TIMINGS)[0].hours;
    return stale
      ? '<div class="tmsg">Timetable data is out of date in this browser — reload the page to refresh it.</div>'
      : '<div class="tmsg">No timetable is published for this working.</div>';
  }
  const shape = t.hours ? dayShape(t.hours) : '';
  return `<div class="trow"><span>First bus</span><b>${t.first || '—'}</b></div>` +
    `<div class="trow"><span>Last bus</span><b>${t.last || '—'}</b></div>` +
    `<div class="trow"><span>Frequency</span><b>${t.freq || '—'}</b></div>` +
    `<div class="trow"><span>Trips / day</span><b>${t.trips != null ? t.trips : '—'}</b></div>` +
    (t.hours ? `<div class="hwrap"><div class="hlbl">Departures by hour${shape ? ` · <b>${shape}</b>` : ''}</div>${hoursClock(t.hours)}</div>` : '') +
    `<div class="tmsg">Selected direction only &middot; <span class="pb-eta-tag">SCHEDULED</span> Published PMPML GTFS timetable (India GTFS).</div>`;
}

/* Draw the box to match the remembered state. Called on every card build, so a
   card opened while the preference is "open" arrives with the timetable already
   showing rather than needing a second tap. */
function paintTimings(code) {
  const box = $('timings-box'), btn = $('timings-btn');
  if (!box || !btn) return;
  btn.textContent = TIMINGS_OPEN ? 'Hide route timings' : 'Show route timings';
  if (!TIMINGS_OPEN) { box.innerHTML = ''; return; }
  if (TIMINGS === undefined) {
    box.innerHTML = '<div class="tmsg">Loading…</div>';
    dataJoin('timings.json')
      .then(j => { TIMINGS = j; if (TIMINGS_OPEN) box.innerHTML = timingsHTML(code); markAC(); })
      .catch(() => { TIMINGS = {}; box.innerHTML = timingsHTML(code); });
    return;
  }
  box.innerHTML = timingsHTML(code);
}

function toggleTimings(code) {
  TIMINGS_OPEN = !TIMINGS_OPEN;
  try { localStorage.setItem('pmpmlTimingsOpen', TIMINGS_OPEN ? '1' : '0'); } catch (e) {}
  paintTimings(code);
}

function openStop(f) {
  if (window.__PUNE_FEATURES__ && window.__PUNE_FEATURES__.clearJourneyLayers) {
    window.__PUNE_FEATURES__.clearJourneyLayers({ keepRoutesDimmed: true });
  }
  if (selStopMarker) selStopMarker.remove();
  const c = f.geometry.coordinates;
  selStopMarker = new maplibregl.Marker({ element: pinEl('#f01b48', 1), anchor: 'bottom' }).setLngLat(c).addTo(map);
  const rs = [...new Set(parseRoutes(f.properties['route name']))];
  $('card-title').innerHTML = `<span class="ttl"><span>${esc(f.properties['Stop Name'] || 'Stop')}</span></span>`;
  // several feed records for one physical stop are merged into this pin; show the
  // other names it goes by so a rider searching either spelling still recognises it
  const alt = f.properties.alt;
  $('card-sub').innerHTML = `Bus stop &middot; ${rs.length} route${rs.length === 1 ? '' : 's'}`
    + (alt ? `<div style="margin-top:3px">also known as <b>${esc(alt)}</b></div>` : '');
  $('card-body').innerHTML = `<div class="seclbl">Routes passing here</div>` +
    (rs.length ? `<div class="pillwrap">${rs.map(r => tagHTML(r, ROUTE_IDX[r] && ROUTE_IDX[r].category)).join('')}</div>` : '<span style="color:var(--muted)">No route info</span>');
  $('card-body').querySelectorAll('.service-tag').forEach((t, i) => t.addEventListener('click', () => selectRoute(rs[i])));
  window.dispatchEvent(new CustomEvent('pune-stop-selected', { detail: { feature: f, routes: rs, coords: c } }));
  showCard();
  // highlight every route that passes through this stop, then zoom out to reveal them (busrouter behaviour)
  selMarkers.forEach(m => m.remove()); selMarkers = [];
  selectedRoute = null;
  const feats = [], b = new maplibregl.LngLatBounds(); b.extend(c);
  rs.forEach(rn => { const e = ROUTE_IDX[rn]; if (e) { feats.push(...e.feats); e.coords.forEach(p => b.extend(p)); } });
  const many = rs.length > 4;
  activeSel = { kind: 'stop', feats, many };
  map.getSource('sel').setData({ type: 'FeatureCollection', features: feats });
  map.setPaintProperty('routes', 'line-opacity', feats.length ? 0.1 : 0.7);
  map.setPaintProperty('sel-line', 'line-width', many ? 2.6 : 5);
  map.setPaintProperty('sel-glow', 'line-width', many ? 7 : 15); map.setPaintProperty('sel-glow', 'line-blur', many ? 4 : 9);
  // chevrons only make sense on a single traced line; on a fan of routes from
  // one terminus they overlap into noise
  map.setLayoutProperty('sel-arrows', 'visibility', many ? 'none' : 'visible');
  const pad = fitPad();
  if (feats.length) { try { map.fitBounds(b, { padding: pad, maxZoom: 13, duration: 850 }); } catch (e) { map.flyTo({ center: c, zoom: 12.5, duration: 700 }); } }
  else map.flyTo({ center: c, zoom: Math.max(map.getZoom(), 14), duration: 600 });
}

function openRoad(c, names) {
  if (window.__PUNE_FEATURES__ && window.__PUNE_FEATURES__.clearJourneyLayers) {
    window.__PUNE_FEATURES__.clearJourneyLayers({ keepRoutesDimmed: true });
  }
  if (selStopMarker) { selStopMarker.remove(); selStopMarker = null; }
  const rs = names.map(n => ROUTE_IDX[n]).filter(Boolean)
    .sort((a, b) => String(a.name).localeCompare(String(b.name), undefined, { numeric: true }));
  $('card-title').innerHTML = `<span class="ttl"><span>Routes on this road</span></span>`;
  $('card-sub').innerHTML = `${rs.length} routes run here &middot; pick one to trace`;
  $('card-body').innerHTML = `<div class="seclbl">Shared corridor routes</div><div class="bm-road">`
    + rs.map((e, i) => `<div class="it" data-ri="${i}">${tagHTML(e.name, e.category)}<span>${esc(e.source)} → ${esc(e.dest)}</span></div>`).join('') + `</div>`;
  $('card-body').querySelectorAll('.bm-road .it').forEach(el => el.addEventListener('click', ev => { ev.stopPropagation(); selectRoute(rs[+el.dataset.ri].name); }));
  $('card-body').scrollTop = 0;
  showCard();
  selMarkers.forEach(m => m.remove()); selMarkers = [];
  selectedRoute = null;
  const feats = []; rs.forEach(e => feats.push(...e.feats));
  activeSel = { kind: 'road', feats, many: true };
  map.getSource('sel').setData({ type: 'FeatureCollection', features: feats });
  map.setPaintProperty('routes', 'line-opacity', 0.12);
  map.setPaintProperty('sel-line', 'line-width', 2.6);
  map.setPaintProperty('sel-glow', 'line-width', 7); map.setPaintProperty('sel-glow', 'line-blur', 4);
  map.setLayoutProperty('sel-arrows', 'visibility', 'none');
}

function openTerminus(f) {
  if (window.__PUNE_FEATURES__ && window.__PUNE_FEATURES__.clearJourneyLayers) {
    window.__PUNE_FEATURES__.clearJourneyLayers({ keepRoutesDimmed: true });
  }
  const c = f.geometry.coordinates, nm = f.properties['Name of th'] || 'Terminus';
  $('card-title').innerHTML = `<span class="ttl"><span>${nm}</span></span>`;
  $('card-sub').innerHTML = `Bus terminus &middot; ${f.properties.Ownership || ''}`;
  const key = nm.toLowerCase().split(' ')[0];
  const rel = Object.values(ROUTE_IDX).filter(e => (e.source || '').toLowerCase().includes(key) || (e.dest || '').toLowerCase().includes(key)).slice(0, 80);
  $('card-body').innerHTML = rel.length ? `<div class="seclbl">Routes from here</div><div class="pillwrap">${rel.map(e => tagHTML(e.name, e.category)).join('')}</div>` : '<div class="seclbl">Terminus</div>';
  $('card-body').querySelectorAll('.service-tag').forEach((t, i) => t.addEventListener('click', () => selectRoute(rel[i].name)));
  showCard();
  // glow-highlight every route that uses this terminus, then zoom out to reveal them
  if (selStopMarker) { selStopMarker.remove(); selStopMarker = null; }
  selMarkers.forEach(m => m.remove()); selMarkers = [];
  selectedRoute = null;
  const feats = [], b = new maplibregl.LngLatBounds(); b.extend(c);
  rel.forEach(e => { feats.push(...e.feats); e.coords.forEach(p => b.extend(p)); });
  const many = rel.length > 4;
  activeSel = { kind: 'terminus', feats, many };
  map.getSource('sel').setData({ type: 'FeatureCollection', features: feats });
  map.setPaintProperty('routes', 'line-opacity', feats.length ? 0.1 : 0.7);
  map.setPaintProperty('sel-line', 'line-width', many ? 2.6 : 5);
  map.setPaintProperty('sel-glow', 'line-width', many ? 7 : 15); map.setPaintProperty('sel-glow', 'line-blur', many ? 4 : 9);
  // chevrons only make sense on a single traced line; on a fan of routes from
  // one terminus they overlap into noise
  map.setLayoutProperty('sel-arrows', 'visibility', many ? 'none' : 'visible');
  const pad = fitPad();
  if (feats.length) { try { map.fitBounds(b, { padding: pad, maxZoom: 13, duration: 850 }); } catch (e) { map.flyTo({ center: c, zoom: 12.5, duration: 700 }); } }
  else map.flyTo({ center: c, zoom: Math.max(map.getZoom(), 14), duration: 650 });
}


/* ── search ── */
const rkey = s => String(s || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
function renderHint() { $('results').innerHTML = '<div class="hint">Type a route number (e.g. <b>100</b>, <b>175</b>, <b>Metro Shuttle 17</b>), a bus stop (e.g. <b>Swargate</b>), a place (e.g. <b>Infosys</b>, <b>Hexaware</b>, <b>Pune Railway Station</b>) or a bus registration (e.g. <b>MH12...</b>).</div>'; }
renderHint();
$('q').addEventListener('input', () => {
  const v = $('q').value.trim().toLowerCase();
  if (!v) { renderHint(); return; }
  const q = rkey(v);
  const rank = e => { const k = rkey(e.name), bare = k.replace(/^[A-Z]+(?=\d)/, '');
    return !q ? -1 : k.startsWith(q) ? 0 : bare.startsWith(q) ? 1 : k.includes(q) ? 2 : -1; };
  const rts = Object.values(ROUTE_IDX).map(e => [rank(e), e]).filter(([r]) => r >= 0)
    .sort((a, b) => a[0] - b[0] || a[1].name.localeCompare(b[1].name, undefined, { numeric: true })).map(([, e]) => e).slice(0, 18);
  const sts = ((STOPS && STOPS.features) || []).filter(f =>
    ((f.properties['Stop Name'] || '') + ' ' + (f.properties.alt || '')).toLowerCase().includes(v)).slice(0, 16);
  let h = '';
  if (rts.length) h += '<div class="grp">Routes</div>' + rts.map(e => `<div class="it" data-r="${esc(e.name)}">${tagHTML(e.name, e.category)}<span>${esc(e.source || '')} → ${esc(e.dest || '')}</span></div>`).join('');
  if (sts.length) h += '<div class="grp">Stops</div>' + sts.map((f, i) => `<div class="it" data-s="${i}"><svg width="15" height="15" viewBox="0 0 24 24" style="color:var(--red);flex:0 0 auto" fill="currentColor"><path d="M12 2a8 8 0 0 0-8 8c0 5.4 8 12 8 12s8-6.6 8-12a8 8 0 0 0-8-8zm0 11a3 3 0 1 1 0-6 3 3 0 0 1 0 6z"/></svg><span>${esc(f.properties['Stop Name'])}<div class="sub">${esc(parseRoutes(f.properties['route name']).join(', '))}</div></span></div>`).join('');
  $('results').innerHTML = h || '<div class="hint">Searching Pune places & stops…</div>';
  $('results').querySelectorAll('[data-r]').forEach(el => el.addEventListener('click', () => selectRoute(el.dataset.r)));
  $('results').querySelectorAll('[data-s]').forEach(el => el.addEventListener('click', () => openStop(sts[+el.dataset.s])));
  window.dispatchEvent(new CustomEvent('pune-search-input', { detail: { query: $('q').value.trim() } }));
});
function openMetroStation(f) {
  const c = f.geometry.coordinates, p = f.properties || {};
  $('card-title').innerHTML = `<span class="ttl"><span class="pb-badge" style="background:${esc(p.color || '#0284c7')};color:#fff;font-size:11px;padding:2px 7px;border-radius:6px;margin-right:6px">M ${esc(p.code || '')}</span><span>${esc(p.name)}</span></span>`;
  $('card-sub').innerHTML = `Pune Metro · ${esc(p.line || 'Maha Metro')} · 06:00–23:00 daily (6–10 min)`;
  $('card-body').innerHTML =
    `<div class="pb-fare-box"><b>Maha Metro Operations</b><br>` +
    `<small style="color:var(--muted)">Peak (08:00–11:00, 16:00–20:00): every 6 min · Off-peak: every 10 min</small>` +
    (p.is_interchange ? `<div style="margin-top:5px;color:#7e22ce;font-weight:700">⇄ Interchange between Purple &amp; Aqua Lines</div>` : '') +
    `</div>` +
    `<div class="pb-row2"><button class="pb-go" id="ms-from">Plan From Here</button><button class="pb-go" id="ms-to" style="background:#0284c7">Plan To Here</button></div>`;
  showCard();
  if (selStopMarker) { selStopMarker.remove(); selStopMarker = null; }
  selStopMarker = new maplibregl.Marker({ element: BUSMAP.pinEl(p.color || '#0284c7', 1.15), anchor: 'bottom' }).setLngLat(c).addTo(map);
  map.flyTo({ center: c, zoom: Math.max(map.getZoom(), 14.5), duration: 550 });
  $('ms-from').addEventListener('click', () => window.dispatchEvent(new CustomEvent('pune-pick-place', { detail: { role: 'orig', place: { name: `${p.name} Metro Station`, lat: c[1], lon: c[0], code: p.code } } })));
  $('ms-to').addEventListener('click', () => window.dispatchEvent(new CustomEvent('pune-pick-place', { detail: { role: 'dest', place: { name: `${p.name} Metro Station`, lat: c[1], lon: c[0], code: p.code } } })));
}

window.__PUNE_APP__ = {
  get ROUTE_IDX() { return ROUTE_IDX; },
  get STOPS() { return STOPS; },
  get map() { return map; },
  get selectedRoute() { return selectedRoute; },
  getMapStyle: () => currentMapStyle,
  setMapStyle,
  defaultRoutesOpacity,
  replayRouteReveal: animateRouteReveal,
  ensureFullRoutes: routesFull,
  selectRoute: (...a) => selectRoute(...a),
  openStop: (...a) => openStop(...a),
  clearSelection: (...a) => clearSelection(...a),
  hasActiveSelection: () => Boolean(selectedRoute || (activeSel && activeSel.feats && activeSel.feats.length)),
  hideCardOnly: () => {
    $('card').classList.remove('open');
    document.body.classList.remove('card-open');
    window.dispatchEvent(new Event('pune-layout-change'));
  },
  showCard,
  closeCard,
  setSearch,
};
addEventListener('resize', () => { try { map.resize(); } catch (e) {} });

/* ── layer toggles ── */
const lm = $('layer-menu');
const LAYER_IDS = { routes: ['routes'], labels: ['route-labels'], stops: ['stop-clusters', 'stop-cluster-count', 'stops', 'stop-icons', 'stop-labels'], metro: ['metro-casing', 'metro', 'metro-stations', 'metro-labels'], termini: ['termini-pins'] };
lm.querySelectorAll('button[data-lyr]').forEach(b => b.addEventListener('click', () => {
  const key = b.dataset.lyr; const on = b.classList.toggle('on'); enabled[key] = on;
  LAYER_IDS[key].forEach(id => map.getLayer(id) && map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none'));
}));


