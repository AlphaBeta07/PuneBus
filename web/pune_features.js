/* PuneBus Consumer Multimodal UI Controller:
   - 5-Section Consumer Shell: Plan | Explore | Live | Saved | AI Assistant
   - Preserves MapLibre layers, WebGL 3D buses, OTP 2.11 + Valhalla OSM Walk, Chartr Live GPS, and Official Fares
   - Uses window.PBUIComponents to avoid duplicate UI templates */
'use strict';

(() => {
  const UI = window.PBUIComponents;
  const $ = id => document.getElementById(id);
  const esc = UI ? UI.esc : (s => String(s || '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])));

  const SECTIONS = [
    { id: 'plan', label: 'Plan', shortLabel: 'Plan', icon: 'plan', tooltip: 'Plan trip (Bus · Metro · Walk)', kicker: 'Journey Planner', heading: 'Plan your trip' },
    { id: 'explore', label: 'Explore', shortLabel: 'Explore', icon: 'explore', tooltip: 'Search routes, stops & Metro', kicker: 'Network Explorer', heading: 'Routes, stops & Metro' },
    { id: 'live', label: 'Live', shortLabel: 'Live', icon: 'live', tooltip: 'Track live PMPML buses', kicker: 'Real-Time Operations', heading: 'Live PMPML fleet' },
    { id: 'saved', label: 'Saved', shortLabel: 'Saved', icon: 'saved', tooltip: 'Saved trips & official fares', kicker: 'Commutes & Tariffs', heading: 'Saved & official fares' },
    { id: 'ai', label: 'AI Assistant', shortLabel: 'AI', icon: 'ai', tooltip: 'Ask PuneBus AI assistant', kicker: 'Gemini Grounded Assistant', heading: 'Ask PuneBus AI' },
  ];

  const POPULAR_PLACES = [
    { name: 'Pune Railway Station', lat: 18.5289, lon: 73.8744, kind: 'Transit Hub', subtitle: 'Central Rail & PMPML Hub' },
    { name: 'Infosys Limited Hinjawadi Phase 2', lat: 18.5934, lon: 73.7080, kind: 'IT Park', subtitle: 'Hinjawadi Phase 2 IT Park' },
    { name: 'Swargate Bus Stand', lat: 18.5018, lon: 73.8636, kind: 'Transit Hub', subtitle: 'Swargate PMPML & Purple Metro' },
    { name: 'District Court (Civil Court)', lat: 18.5268, lon: 73.8573, kind: 'Metro Interchange', subtitle: 'Purple & Aqua Line Interchange' },
    { name: 'Shivajinagar', lat: 18.5308, lon: 73.8475, kind: 'Transit Hub', subtitle: 'Shivajinagar Bus Stand & Metro' },
    { name: 'Viman Nagar', lat: 18.5679, lon: 73.9143, kind: 'Locality', subtitle: 'Nagar Road & Airport Corridor' },
    { name: 'Deccan Gymkhana', lat: 18.5158, lon: 73.8414, kind: 'Metro Station', subtitle: 'Aqua Line & JM Road' },
    { name: 'Ramwadi Metro Station', lat: 18.5570, lon: 73.9086, kind: 'Metro Terminus', subtitle: 'Aqua Line East Terminus' },
  ];

  const SAVED_PRESETS = [
    {
      label: 'Home to Office (IT Park)',
      subtitle: 'Swargate → Infosys Hinjawadi Phase 2',
      origin: POPULAR_PLACES[2],
      destination: POPULAR_PLACES[1],
    },
    {
      label: 'College Commute',
      subtitle: 'Deccan Gymkhana → Viman Nagar',
      origin: POPULAR_PLACES[6],
      destination: POPULAR_PLACES[5],
    },
    {
      label: 'Railway Station Journey',
      subtitle: 'Hinjawadi Phase 2 → Pune Railway Station',
      origin: POPULAR_PLACES[1],
      destination: POPULAR_PLACES[0],
    },
  ];

  let currentTab = 'plan';
  let savedSubTab = 'trips';
  let placeMarkers = [];
  let selectedModes = new Set(['BUS', 'METRO', 'WALK']);
  let arriveBy = false;
  let currentSort = 'fastest';
  let prefsOpen = false;
  let lastJourneys = [];
  let lastEngine = '';
  let lastRelaxation = null;
  let lastOriginMeta = null;
  let lastDestMeta = null;
  let selectedJourneyIdx = 0;
  let expandedJourneys = new Set([0]);
  let plannerReady = false;
  let faresLoaded = false;
  let jpOrig = null;
  let jpDest = null;
  let liveFilterText = '';
  let activeSelectedRoute = null;
  let activeJourneyData = null;
  let activePlaceWalkFeats = null;
  let activeAutocomplete = null;
  let plannerAcAbort = null;
  let planAbort = null;
  let planSeq = 0;
  let layoutAbort = null;

  const EMPTY_FC = { type: 'FeatureCollection', features: [] };
  const JOURNEY_SOURCES = ['pb-walk', 'pb-jbus', 'pb-jmetro', 'pb-jstops', 'pb-jmetro-stations'];
  const JOURNEY_LAYER_IDS = [
    'pb-jmetro-casing', 'pb-jmetro-line',
    'pb-jbus-glow', 'pb-jbus-line', 'pb-jbus-arrows',
    'pb-walk-casing', 'pb-walk-line',
    'pb-jstops', 'pb-jmetro-stations', 'pb-jmetro-station-labels',
  ];

  const getMap = () => window.map || (window.__PUNE_APP__ && window.__PUNE_APP__.map);

  const syncBaseNetworkIsolation = isIsolated => {
    const m = getMap();
    if (!m || !m.getStyle || !m.getStyle()) return;
    const setPaint = (layerId, prop, val) => {
      try { if (m.getLayer(layerId)) m.setPaintProperty(layerId, prop, val); } catch (e) {}
    };
    if (isIsolated) {
      setPaint('routes', 'line-opacity', 0.06);
      setPaint('route-labels', 'text-opacity', 0.12);
      setPaint('metro', 'line-opacity', 0.14);
      setPaint('metro-casing', 'line-opacity', 0.16);
      setPaint('metro-stations', 'circle-opacity', 0.22);
      setPaint('metro-labels', 'text-opacity', 0.22);
      setPaint('stops', 'circle-opacity', 0.20);
    } else {
      const hasSel = window.__PUNE_APP__ && window.__PUNE_APP__.hasActiveSelection && window.__PUNE_APP__.hasActiveSelection();
      if (!hasSel) {
        const op = window.__PUNE_APP__ && window.__PUNE_APP__.defaultRoutesOpacity
          ? window.__PUNE_APP__.defaultRoutesOpacity()
          : ['interpolate', ['linear'], ['zoom'], 10, 0.34, 13, 0.54, 16, 0.72];
        setPaint('routes', 'line-opacity', op);
      }
      setPaint('route-labels', 'text-opacity', 1);
      setPaint('metro', 'line-opacity', 0.95);
      setPaint('metro-casing', 'line-opacity', 0.88);
      setPaint('metro-stations', 'circle-opacity', 1);
      setPaint('metro-labels', 'text-opacity', 1);
      setPaint('stops', 'circle-opacity', 1);
    }
  };

  /* ── MapLibre Journey Layers (Single Active Route Isolation) ── */
  const clearJourneyLayers = (opts = {}) => {
    activeSelectedRoute = null;
    activeJourneyData = null;
    activePlaceWalkFeats = null;
    placeMarkers.forEach(mk => { try { mk.remove(); } catch (e) {} });
    placeMarkers = [];
    const m = getMap();
    if (m) {
      JOURNEY_SOURCES.forEach(src => {
        try { if (m.getSource(src)) m.getSource(src).setData(EMPTY_FC); } catch (e) {}
      });
      if (!opts.keepRoutesDimmed) {
        syncBaseNetworkIsolation(false);
      }
    }
    if (!opts.keepCardSelection) {
      selectedJourneyIdx = -1;
      document.querySelectorAll('#jp-results .pb-itin.on, #pb-ai-pane .pb-itin.on').forEach(el => el.classList.remove('on'));
    }
  };

  const ensureJourneyLayers = () => {
    const m = getMap();
    if (!m || !m.getStyle || !m.getStyle()) return;
    const isSat = window.__PUNE_APP__ && window.__PUNE_APP__.getMapStyle && window.__PUNE_APP__.getMapStyle() === 'satellite';
    const caseCol = isSat ? '#0f172a' : '#ffffff';
    const beforeId = m.getLayer('live-gl') ? 'live-gl' : undefined;
    try {
      if (!m.getSource('pb-jmetro')) {
        m.addSource('pb-jmetro', { type: 'geojson', data: EMPTY_FC });
      }
      if (!m.getLayer('pb-jmetro-casing')) {
        m.addLayer({
          id: 'pb-jmetro-casing', type: 'line', source: 'pb-jmetro',
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': caseCol, 'line-width': 10, 'line-opacity': 0.96 },
        }, beforeId);
      }
      if (!m.getLayer('pb-jmetro-line')) {
        m.addLayer({
          id: 'pb-jmetro-line', type: 'line', source: 'pb-jmetro',
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': ['coalesce', ['get', 'color'], '#7C3AED'], 'line-width': 5.8, 'line-opacity': 0.99 },
        }, beforeId);
      }

      if (!m.getSource('pb-jbus')) {
        m.addSource('pb-jbus', { type: 'geojson', data: EMPTY_FC });
      }
      if (!m.getLayer('pb-jbus-glow')) {
        m.addLayer({
          id: 'pb-jbus-glow', type: 'line', source: 'pb-jbus',
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': caseCol, 'line-width': 9.5, 'line-opacity': 0.95 },
        }, beforeId);
      }
      if (!m.getLayer('pb-jbus-line')) {
        m.addLayer({
          id: 'pb-jbus-line', type: 'line', source: 'pb-jbus',
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': ['coalesce', ['get', 'color'], '#2563EB'], 'line-width': 5.2, 'line-opacity': 0.99 },
        }, beforeId);
      }
      if (!m.getLayer('pb-jbus-arrows') && m.hasImage && m.hasImage('route-arrow')) {
        m.addLayer({
          id: 'pb-jbus-arrows', type: 'symbol', source: 'pb-jbus', minzoom: 10.5,
          layout: {
            'symbol-placement': 'line',
            'symbol-spacing': ['interpolate', ['linear'], ['zoom'], 10, 70, 15, 130],
            'icon-image': 'route-arrow',
            'icon-size': ['interpolate', ['linear'], ['zoom'], 10, 0.55, 15, 0.85],
            'icon-rotation-alignment': 'map',
            'icon-pitch-alignment': 'map',
            'icon-keep-upright': false,
            'icon-allow-overlap': true,
            'icon-ignore-placement': true,
          },
          paint: { 'icon-opacity': 0.96 },
        }, beforeId);
      }

      if (!m.getSource('pb-walk')) {
        m.addSource('pb-walk', { type: 'geojson', data: EMPTY_FC });
      }
      if (!m.getLayer('pb-walk-casing')) {
        m.addLayer({
          id: 'pb-walk-casing', type: 'line', source: 'pb-walk',
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': caseCol, 'line-width': 6.5, 'line-opacity': 0.94 },
        }, beforeId);
      }
      if (!m.getLayer('pb-walk-line')) {
        m.addLayer({
          id: 'pb-walk-line', type: 'line', source: 'pb-walk',
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': isSat ? '#2dd4bf' : '#0D9488', 'line-width': 3.6, 'line-dasharray': [1.3, 1.9], 'line-opacity': 0.99 },
        }, beforeId);
      }

      if (!m.getSource('pb-jstops')) {
        m.addSource('pb-jstops', { type: 'geojson', data: EMPTY_FC });
      }
      if (!m.getLayer('pb-jstops')) {
        m.addLayer({
          id: 'pb-jstops', type: 'circle', source: 'pb-jstops',
          paint: {
            'circle-radius': ['match', ['get', 'role'], 'board', 6.5, 'alight', 6.5, 4.2],
            'circle-color': ['match', ['get', 'role'], 'board', '#16A34A', 'alight', '#E91E4D', '#2563EB'],
            'circle-stroke-color': caseCol,
            'circle-stroke-width': ['match', ['get', 'role'], 'board', 2.4, 'alight', 2.4, 1.6],
            'circle-opacity': 0.98,
          },
        }, beforeId);
      }

      if (!m.getSource('pb-jmetro-stations')) {
        m.addSource('pb-jmetro-stations', { type: 'geojson', data: EMPTY_FC });
      }
      if (!m.getLayer('pb-jmetro-stations')) {
        m.addLayer({
          id: 'pb-jmetro-stations', type: 'circle', source: 'pb-jmetro-stations',
          paint: {
            'circle-radius': ['match', ['get', 'role'], 'board', 7, 'alight', 7, 'transfer', 7.5, 5],
            'circle-color': ['coalesce', ['get', 'color'], '#7C3AED'],
            'circle-stroke-color': caseCol,
            'circle-stroke-width': 2.2,
            'circle-opacity': 0.99,
          },
        }, beforeId);
      }
      if (!m.getLayer('pb-jmetro-station-labels')) {
        m.addLayer({
          id: 'pb-jmetro-station-labels', type: 'symbol', source: 'pb-jmetro-stations', minzoom: 12,
          layout: {
            'text-field': ['get', 'name'],
            'text-size': 11,
            'text-font': ['Noto Sans Bold'],
            'text-offset': [0, 1.2],
            'text-anchor': 'top',
            'text-optional': true,
          },
          paint: {
            'text-color': isSat ? '#f8fafc' : '#1e293b',
            'text-halo-color': caseCol,
            'text-halo-width': 1.8,
          },
        }, beforeId);
      }
    } catch (e) {}
  };

  function restoreJourneyOverlaysOnStyleReady() {
    ensureJourneyLayers();
    const m = getMap();
    if (!m) return;
    if (activeSelectedRoute) {
      if (m.getSource('pb-walk')) m.getSource('pb-walk').setData({ type: 'FeatureCollection', features: activeSelectedRoute.walkFeats });
      if (m.getSource('pb-jbus')) m.getSource('pb-jbus').setData({ type: 'FeatureCollection', features: activeSelectedRoute.busFeats });
      if (m.getSource('pb-jmetro')) m.getSource('pb-jmetro').setData({ type: 'FeatureCollection', features: activeSelectedRoute.metroFeats });
      if (m.getSource('pb-jstops')) m.getSource('pb-jstops').setData({ type: 'FeatureCollection', features: activeSelectedRoute.stopFeats });
      if (m.getSource('pb-jmetro-stations')) m.getSource('pb-jmetro-stations').setData({ type: 'FeatureCollection', features: activeSelectedRoute.metroStationFeats });
      syncBaseNetworkIsolation(true);
    } else if (activePlaceWalkFeats) {
      if (m.getSource('pb-walk')) m.getSource('pb-walk').setData({ type: 'FeatureCollection', features: activePlaceWalkFeats });
    }
  }

  window.addEventListener('pune-map-style-ready', restoreJourneyOverlaysOnStyleReady);
  if ($('card-close')) $('card-close').addEventListener('click', () => clearJourneyLayers());

  function highlightJourney(j, o, d, meta = {}) {
    if (!j || !o || !d) {
      clearJourneyLayers();
      return;
    }
    if (window.__PUNE_APP__ && window.__PUNE_APP__.clearSelection) {
      window.__PUNE_APP__.clearSelection();
    }
    if (window.__PUNE_APP__ && window.__PUNE_APP__.hideCardOnly) {
      window.__PUNE_APP__.hideCardOnly();
    }
    clearJourneyLayers({ keepCardSelection: true, keepRoutesDimmed: true });
    ensureJourneyLayers();
    const m = getMap();
    if (!m) return;

    const walkFeats = [];
    const busFeats = [];
    const metroFeats = [];
    const stopFeats = [];
    const metroStationFeats = [];
    const seenBusStops = new Set();
    const seenMetroStations = new Set();
    const markerSeen = new Set();
    const coordKey = (lat, lon) => `${Number(lat).toFixed(4)},${Number(lon).toFixed(4)}`;

    const b = new maplibregl.LngLatBounds();
    b.extend([o.lon, o.lat]);
    b.extend([d.lon, d.lat]);

    const addBusStopFeat = (lon, lat, name, role) => {
      if (!Number.isFinite(lon) || !Number.isFinite(lat)) return;
      const k = `${coordKey(lat, lon)}:${role}`;
      if (seenBusStops.has(k)) return;
      seenBusStops.add(k);
      b.extend([lon, lat]);
      stopFeats.push({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: [lon, lat] },
        properties: { name: name || 'Stop', role },
      });
    };

    const addMetroStationFeat = (lon, lat, name, color, role) => {
      if (!Number.isFinite(lon) || !Number.isFinite(lat)) return;
      const k = `${coordKey(lat, lon)}:${role}`;
      if (seenMetroStations.has(k)) return;
      seenMetroStations.add(k);
      b.extend([lon, lat]);
      metroStationFeats.push({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: [lon, lat] },
        properties: { name: name || 'Metro Station', color: color || '#7C3AED', role },
      });
    };

    // Derive explicit transfer markers before stop pills so transfer hubs are never masked
    const legs = j.legs || [];
    const transferPts = Array.isArray(j.transfer_points) && j.transfer_points.length ? j.transfer_points.slice() : [];
    if (!transferPts.length && legs.length > 1) {
      for (let i = 0; i < legs.length - 1; i++) {
        const curL = legs[i], nxtL = legs[i + 1];
        if ((curL.mode === 'BUS' || curL.mode === 'METRO') && (nxtL.mode === 'BUS' || nxtL.mode === 'METRO')) {
          transferPts.push({
            name: curL.to_name || nxtL.from_name || 'Transfer',
            lat: curL.to_lat || nxtL.from_lat,
            lon: curL.to_lon || nxtL.from_lon,
            from_route: curL.short_name,
            to_route: nxtL.short_name,
          });
        } else if ((curL.mode === 'BUS' || curL.mode === 'METRO') && nxtL.mode === 'WALK' && legs[i + 2] && (legs[i + 2].mode === 'BUS' || legs[i + 2].mode === 'METRO')) {
          const aftL = legs[i + 2];
          transferPts.push({
            name: aftL.from_name || curL.to_name || 'Transfer',
            lat: aftL.from_lat || curL.to_lat,
            lon: aftL.from_lon || curL.to_lon,
            from_route: curL.short_name,
            to_route: aftL.short_name,
          });
        }
      }
    }

    let busLegIdx = 0;
    legs.forEach(l => {
      const coords = Array.isArray(l.coords) ? l.coords : [];
      coords.forEach(c => b.extend(c));
      if (l.mode === 'WALK') {
        if (coords.length >= 2) {
          walkFeats.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: coords }, properties: { is_transfer: Boolean(l.is_transfer_walk) } });
        }
      } else if (l.mode === 'BUS') {
        const busColor = busLegIdx % 2 === 0 ? '#2563EB' : '#1D4ED8';
        busLegIdx += 1;
        if (coords.length >= 2) {
          busFeats.push({
            type: 'Feature',
            geometry: { type: 'LineString', coordinates: coords },
            properties: { short_name: l.short_name || '', color: busColor },
          });
        }
        (l.intermediate_stops || []).forEach(st => addBusStopFeat(Number(st.lon), Number(st.lat), st.name, 'stop'));
        addBusStopFeat(Number(l.from_lon), Number(l.from_lat), l.from_name, 'board');
        addBusStopFeat(Number(l.to_lon), Number(l.to_lat), l.to_name, 'alight');
      } else if (l.mode === 'METRO') {
        const hex = l.route_color || (String(l.short_name || '').includes('Aqua') ? '#0284C7' : '#7C3AED');
        if (coords.length >= 2) {
          metroFeats.push({
            type: 'Feature',
            geometry: { type: 'LineString', coordinates: coords },
            properties: { color: hex, line: l.short_name || '' },
          });
        }
        (l.intermediate_stops || []).forEach(st => addMetroStationFeat(Number(st.lon), Number(st.lat), st.name, hex, 'station'));
        addMetroStationFeat(Number(l.from_lon), Number(l.from_lat), l.from_name, hex, 'board');
        addMetroStationFeat(Number(l.to_lon), Number(l.to_lat), l.to_name, hex, 'alight');
      }
    });

    placeMarkers.push(new maplibregl.Marker({ element: UI.MetroStationMarker('Start', '#16A34A', o.name), anchor: 'bottom' }).setLngLat([o.lon, o.lat]).addTo(m));
    placeMarkers.push(new maplibregl.Marker({ element: UI.MetroStationMarker('Dest', '#E91E4D', d.name), anchor: 'bottom' }).setLngLat([d.lon, d.lat]).addTo(m));
    markerSeen.add(coordKey(o.lat, o.lon));
    markerSeen.add(coordKey(d.lat, d.lon));

    transferPts.forEach(xp => {
      if (xp.lon && xp.lat) {
        const k = coordKey(xp.lat, xp.lon);
        markerSeen.add(k);
        b.extend([xp.lon, xp.lat]);
        const tip = xp.from_route && xp.to_route
          ? `Transfer: ${xp.name || ''} (${xp.from_route} → ${xp.to_route})`
          : `Transfer: ${xp.name || ''}`;
        placeMarkers.push(new maplibregl.Marker({
          element: UI.MetroStationMarker('⇄ Transfer', '#D97706', tip),
          anchor: 'center',
        }).setLngLat([xp.lon, xp.lat]).addTo(m));
      }
    });

    legs.forEach(l => {
      if (l.mode === 'BUS') {
        if (l.from_lon && l.from_lat) {
          const fk = coordKey(l.from_lat, l.from_lon);
          if (!markerSeen.has(fk)) {
            markerSeen.add(fk);
            placeMarkers.push(new maplibregl.Marker({
              element: UI.MetroStationMarker(`Bus ${l.short_name}`, '#16A34A', `Board PMPML ${l.short_name} at ${l.from_name}`),
              anchor: 'bottom',
            }).setLngLat([l.from_lon, l.from_lat]).addTo(m));
          }
        }
        if (l.to_lon && l.to_lat) {
          const tk = coordKey(l.to_lat, l.to_lon);
          if (!markerSeen.has(tk)) {
            markerSeen.add(tk);
            placeMarkers.push(new maplibregl.Marker({ element: UI.BusStopMarker('#2563EB', 0.68), anchor: 'bottom' }).setLngLat([l.to_lon, l.to_lat]).addTo(m));
          }
        }
      } else if (l.mode === 'METRO') {
        const hex = l.route_color || (String(l.short_name || '').includes('Aqua') ? '#0284C7' : '#7C3AED');
        if (l.from_lon && l.from_lat) {
          const fk = coordKey(l.from_lat, l.from_lon);
          if (!markerSeen.has(fk)) {
            markerSeen.add(fk);
            placeMarkers.push(new maplibregl.Marker({
              element: UI.MetroStationMarker('M', hex, `Board ${l.short_name} at ${l.from_name}`),
              anchor: 'bottom',
            }).setLngLat([l.from_lon, l.from_lat]).addTo(m));
          }
        }
        if (l.to_lon && l.to_lat) {
          const tk = coordKey(l.to_lat, l.to_lon);
          if (!markerSeen.has(tk)) {
            markerSeen.add(tk);
            placeMarkers.push(new maplibregl.Marker({
              element: UI.MetroStationMarker('M', hex, `Alight ${l.short_name} at ${l.to_name}`),
              anchor: 'bottom',
            }).setLngLat([l.to_lon, l.to_lat]).addTo(m));
          }
        }
      }
    });

    activeSelectedRoute = {
      index: meta.index != null ? meta.index : selectedJourneyIdx,
      sortBy: meta.sortBy || currentSort,
      source: meta.source || 'planner',
      journey: j,
      origin: o,
      destination: d,
      walkFeats,
      busFeats,
      metroFeats,
      stopFeats,
      metroStationFeats,
    };
    activeJourneyData = activeSelectedRoute;

    if (m.getSource('pb-walk')) m.getSource('pb-walk').setData({ type: 'FeatureCollection', features: walkFeats });
    if (m.getSource('pb-jbus')) m.getSource('pb-jbus').setData({ type: 'FeatureCollection', features: busFeats });
    if (m.getSource('pb-jmetro')) m.getSource('pb-jmetro').setData({ type: 'FeatureCollection', features: metroFeats });
    if (m.getSource('pb-jstops')) m.getSource('pb-jstops').setData({ type: 'FeatureCollection', features: stopFeats });
    if (m.getSource('pb-jmetro-stations')) m.getSource('pb-jmetro-stations').setData({ type: 'FeatureCollection', features: metroStationFeats });
    syncBaseNetworkIsolation(true);

    try {
      m.fitBounds(b, { padding: window.BUSMAP && BUSMAP.fitPad ? BUSMAP.fitPad() : 64, maxZoom: 14.5, duration: 700 });
    } catch (e) {}
  }

  /* ── AppHeader, BottomNavigation, Keyboard & VisualViewport Controller, Autocomplete Portals ── */
  let layoutObsBound = false;
  let layoutResizeObs = null;
  let layoutMutObs = null;
  let layoutRaf = 0;
  let kbBaselineVvh = 0;
  let kbLastVw = 0;
  let kbLastVh = 0;
  let kbSawShrink = false;
  let kbLastTextPointerAt = 0;
  let kbDismissedEl = null;
  let kbPrevOpen = false;

  const isTextKeyboardInput = el => {
    if (!el || !el.tagName) return false;
    const tag = el.tagName.toUpperCase();
    if (tag === 'TEXTAREA') return !el.readOnly && !el.disabled;
    if (tag !== 'INPUT') return false;
    const tp = (el.type || 'text').toLowerCase();
    return !el.readOnly && !el.disabled && ['text', 'search', 'url', 'tel', 'email', 'password', 'number', ''].includes(tp);
  };
  const isLocationInput = el => Boolean(el && (el.id === 'jp-orig' || el.id === 'jp-dest'));

  function getVisualMetrics() {
    const vv = window.visualViewport;
    const vw = vv ? Math.round(vv.width) : window.innerWidth;
    const vh = vv ? vv.height : window.innerHeight;
    const offsetTop = vv ? vv.offsetTop : 0;
    const kbBottom = vv ? Math.max(0, Math.round(window.innerHeight - (vh + offsetTop))) : 0;
    return { vv, vw, vh, offsetTop, kbBottom };
  }

  function ensureInputVisibleInPane(el) {
    if (!el) return;
    const pane = el.closest('.pb-pane');
    const field = el.closest('.pb-loc-field') || el;
    if (!pane || !field) return;
    if (isLocationInput(el)) {
      const stack = el.closest('.pb-loc-stack');
      if (stack) {
        const pr = pane.getBoundingClientRect();
        const fr = (el.closest('.pb-loc-box') || field).getBoundingClientRect();
        const padTop = 8;
        const padBot = 10;
        if (fr.top < pr.top + padTop) {
          pane.scrollTop = Math.max(0, pane.scrollTop - (pr.top + padTop - fr.top));
        } else if (fr.bottom > pr.bottom - padBot) {
          pane.scrollTop += (fr.bottom - (pr.bottom - padBot));
        }
        return;
      }
    }
    try { field.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (e) {}
  }

  function hideAutocomplete(listId) {
    if (!listId) return;
    const list = $(listId);
    if (list) {
      list.style.display = 'none';
      list.classList.remove('pb-ac-above');
    }
    if (activeAutocomplete && activeAutocomplete.listId === listId) {
      activeAutocomplete = null;
    }
  }

  function hideAllAutocompletes() {
    hideAutocomplete('jp-orig-ac');
    hideAutocomplete('jp-dest-ac');
  }

  function positionActiveAutocomplete() {
    if (!activeAutocomplete) return;
    const { inId, listId } = activeAutocomplete;
    const inp = $(inId);
    const list = $(listId);
    if (!inp || !list || list.style.display === 'none') return;
    if (!document.body.classList.contains('search-open') || currentTab !== 'plan') {
      hideAutocomplete(listId);
      return;
    }
    const anchor = inp.closest('.pb-loc-box') || inp;
    const r = anchor.getBoundingClientRect();
    if (r.width < 40 || r.bottom <= 0) {
      hideAutocomplete(listId);
      return;
    }

    const { vh, offsetTop } = getVisualMetrics();
    const vvTop = offsetTop;
    const vvBottom = offsetTop + vh;
    const isMob = window.innerWidth < 700;
    const hdr = $('pb-header');
    const hdrBottom = hdr ? Math.ceil(hdr.getBoundingClientRect().bottom) : 58;
    const safeTop = isMob ? Math.max(vvTop + 8, hdrBottom + 6) : Math.max(vvTop + 10, 10);
    const safeBottom = vvBottom - (isMob ? 8 : 12);

    const spaceBelow = safeBottom - (r.bottom + 5);
    const spaceAbove = (r.top - 5) - safeTop;
    const placeAbove = spaceBelow < 136 && spaceAbove > spaceBelow;

    const left = Math.max(8, Math.round(r.left));
    const width = Math.max(180, Math.min(Math.round(r.width), Math.round(window.innerWidth - left - 8)));
    list.style.left = `${left}px`;
    list.style.width = `${width}px`;

    if (placeAbove) {
      const avail = Math.max(108, Math.min(260, Math.floor(spaceAbove)));
      list.classList.add('pb-ac-above');
      list.style.top = 'auto';
      list.style.bottom = `${Math.max(8, Math.round(window.innerHeight - (r.top - 5)))}px`;
      list.style.maxHeight = `${avail}px`;
    } else {
      const avail = Math.max(108, Math.min(280, Math.floor(spaceBelow)));
      list.classList.remove('pb-ac-above');
      list.style.bottom = 'auto';
      list.style.top = `${Math.round(r.bottom + 5)}px`;
      list.style.maxHeight = `${avail}px`;
    }
  }

  function syncLayoutMetrics() {
    const root = document.documentElement;
    const vw = window.innerWidth;
    const { vh, offsetTop, kbBottom } = getVisualMetrics();
    const isMob = vw < 700;
    const isMobNav = vw < 900;

    const activeEl = document.activeElement;
    const inPanelFocus = isTextKeyboardInput(activeEl) && Boolean(activeEl.closest('#panel, #card'));

    const widthChanged = Boolean(kbLastVw && Math.abs(vw - kbLastVw) > 60);
    const expandedSignificantly = Boolean(kbLastVh && (vh - kbLastVh) > 120);

    if (!kbLastVw || (widthChanged && !expandedSignificantly)) {
      kbBaselineVvh = Math.max(vh, window.innerHeight);
      kbSawShrink = false;
    } else if (widthChanged && expandedSignificantly) {
      kbBaselineVvh = Math.max(vh, window.innerHeight);
    }
    kbLastVw = vw;

    const rawDrop = Math.max(kbBottom, Math.max(0, Math.round(kbBaselineVvh - vh)));

    if (isMobNav) {
      if (!inPanelFocus && rawDrop < 70) {
        kbBaselineVvh = Math.max(kbBaselineVvh, vh, window.innerHeight);
      }
      if (kbSawShrink && (rawDrop <= 60 || expandedSignificantly)) {
        // Android / mobile IME was explicitly closed while the input retained DOM focus
        kbSawShrink = false;
        if (inPanelFocus) {
          kbDismissedEl = activeEl;
          try { activeEl.blur(); } catch (e) {}
          hideAllAutocompletes();
        }
      } else if (rawDrop > 110) {
        kbSawShrink = true;
        kbDismissedEl = null;
      }
    } else {
      kbSawShrink = false;
      kbDismissedEl = null;
    }
    kbLastVh = vh;

    const nowActive = document.activeElement;
    const locFocus = isLocationInput(nowActive) && nowActive !== kbDismissedEl;
    const userTappedOther = isTextKeyboardInput(nowActive) && Boolean(nowActive.closest('#panel, #card')) && nowActive !== kbDismissedEl && (Date.now() - kbLastTextPointerAt < 950 || rawDrop > 100);
    const kbOpen = Boolean(isMobNav && (rawDrop > 110 || locFocus || userTappedOther));

    if (document.body.classList.contains('pb-kb-open') !== kbOpen) {
      document.body.classList.toggle('pb-kb-open', kbOpen);
    }
    const locMobFocus = Boolean(isMobNav && kbOpen && isLocationInput(nowActive));
    if (document.body.classList.contains('pb-loc-focus') !== locMobFocus) {
      document.body.classList.toggle('pb-loc-focus', locMobFocus);
    }

    root.style.setProperty('--pb-vvh', `${Math.round(vh)}px`);
    root.style.setProperty('--pb-vv-top', `${Math.round(offsetTop)}px`);
    root.style.setProperty('--pb-kb-bottom', `${isMob && kbBottom > 50 ? kbBottom : 0}px`);

    if (kbOpen && !kbPrevOpen) {
      if ($('layer-menu')) $('layer-menu').classList.remove('open');
      if ($('pb-layer-backdrop')) $('pb-layer-backdrop').classList.remove('open');
      if ($('layers-btn')) {
        $('layers-btn').classList.remove('on');
        $('layers-btn').setAttribute('aria-expanded', 'false');
      }
      if ($('pb-map-info')) $('pb-map-info').classList.remove('open');
      if ($('pb-info-btn')) $('pb-info-btn').setAttribute('aria-expanded', 'false');
      ensureInputVisibleInPane(nowActive);
    }
    kbPrevOpen = kbOpen;

    const bnav = $('pb-bnav');
    const bnavVis = bnav && !kbOpen && getComputedStyle(bnav).display !== 'none' && getComputedStyle(bnav).visibility !== 'hidden';
    const bnavRect = bnavVis ? bnav.getBoundingClientRect() : null;
    const navH = bnavRect && bnavRect.height > 1 ? Math.max(Math.ceil(bnavRect.height), Math.ceil(window.innerHeight - bnavRect.top)) : 0;
    root.style.setProperty('--pb-nav-height', `${navH}px`);
    const hasBnav = navH > 0;
    if (document.body.classList.contains('pb-has-bnav') !== hasBnav) {
      document.body.classList.toggle('pb-has-bnav', hasBnav);
    }

    const hdr = $('pb-header');
    const hdrBottom = hdr ? Math.ceil(hdr.getBoundingClientRect().bottom) : 58;
    root.style.setProperty('--pb-header-clear', `${hdrBottom}px`);

    const btns = document.querySelector('.mapbtns');
    const btnsBottom = btns && parseFloat(getComputedStyle(btns).opacity || '1') > 0.05
      ? Math.ceil(btns.getBoundingClientRect().bottom)
      : hdrBottom;
    root.style.setProperty('--pb-mapbtns-bottom', `${btnsBottom}px`);

    const panel = $('panel');
    const card = $('card');
    const strip = $('lv-strip');
    const reopen = $('pb-reopen-pill');
    const trf = $('traffic-card');
    const ctrlBr = document.querySelector('.maplibregl-ctrl-bottom-right');

    const panelOpen = document.body.classList.contains('search-open') && panel;
    const cardOpen = document.body.classList.contains('card-open') && card && card.classList.contains('open');

    if (isMob) {
      const stripVis = strip && strip.classList.contains('show') && !panelOpen && !cardOpen && !kbOpen;
      const stripElTarget = stripVis ? (strip.querySelector('.key') || strip) : null;
      const stripRect = stripElTarget ? stripElTarget.getBoundingClientRect() : null;
      const stripH = stripRect && stripRect.height > 1 ? Math.ceil(stripRect.height + 10) : 0;
      root.style.setProperty('--pb-strip-h', `${stripH}px`);

      const reopenVis = !panelOpen && !cardOpen && !kbOpen && reopen;
      const reopenRect = reopenVis ? reopen.getBoundingClientRect() : null;
      const reopenH = reopenRect && reopenRect.height > 1 ? Math.ceil(reopenRect.height + 10) : 0;
      root.style.setProperty('--pb-reopen-h', `${reopenH}px`);

      const activeSheet = cardOpen ? card : (panelOpen ? panel : null);
      const sheetRect = activeSheet ? activeSheet.getBoundingClientRect() : null;
      const sheetH = sheetRect && sheetRect.height > 1 ? Math.ceil(sheetRect.height) : 0;
      root.style.setProperty('--pb-sheet-h', `${sheetH}px`);

      let ctrlBrH = 0;
      if (ctrlBr && !kbOpen) {
        const children = [...ctrlBr.children].filter(el => getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().height > 0);
        const natH = children.reduce((acc, el) => acc + el.getBoundingClientRect().height, 0) + Math.max(0, children.length - 1) * 8;
        ctrlBrH = Math.ceil(natH + 10);
      }
      root.style.setProperty('--pb-ctrl-br-h', `${ctrlBrH}px`);
      root.style.setProperty('--pb-ctrl-stack-h', `${Math.max(stripH + reopenH, ctrlBrH)}px`);

      const useTopLeft = Boolean(
        !kbOpen &&
        sheetRect && sheetRect.height > 1 && ctrlBr &&
        (sheetRect.top - btnsBottom) < Math.max(ctrlBrH, 92) &&
        (sheetRect.top - hdrBottom) >= 64
      );
      if (document.body.classList.contains('pb-ctrl-top-left') !== useTopLeft) {
        document.body.classList.toggle('pb-ctrl-top-left', useTopLeft);
      }
    } else {
      if (document.body.classList.contains('pb-ctrl-top-left')) {
        document.body.classList.remove('pb-ctrl-top-left');
      }
      root.style.setProperty('--pb-strip-h', '0px');
      root.style.setProperty('--pb-reopen-h', '0px');
      root.style.setProperty('--pb-sheet-h', '0px');
      root.style.setProperty('--pb-ctrl-br-h', '0px');
      root.style.setProperty('--pb-ctrl-stack-h', '0px');

      let deskLeft = 14;
      if (panelOpen) {
        const pr = panel.getBoundingClientRect();
        if (pr.width > 10 && pr.bottom > window.innerHeight - 135) {
          deskLeft = Math.max(deskLeft, Math.ceil(pr.right + 14));
        }
      }
      let minRightLeft = vw - 14;
      if (ctrlBr) {
        const cr = ctrlBr.getBoundingClientRect();
        if (cr.width > 1 && cr.bottom > window.innerHeight - 150) minRightLeft = Math.min(minRightLeft, cr.left);
      }
      if (cardOpen) {
        const kr = card.getBoundingClientRect();
        if (kr.width > 10 && kr.bottom > window.innerHeight - 150) minRightLeft = Math.min(minRightLeft, kr.left);
      }
      if (trf && trf.classList.contains('show')) {
        const tr = trf.getBoundingClientRect();
        if (tr.width > 10 && tr.bottom > window.innerHeight - 210) minRightLeft = Math.min(minRightLeft, tr.left);
      }
      const deskRight = Math.max(72, Math.ceil(vw - minRightLeft + 14));
      root.style.setProperty('--pb-desk-left', `${deskLeft}px`);
      root.style.setProperty('--pb-desk-right', `${deskRight}px`);
    }

    positionActiveAutocomplete();
  }

  function scheduleLayoutSync() {
    if (layoutRaf) return;
    layoutRaf = requestAnimationFrame(() => {
      layoutRaf = 0;
      syncLayoutMetrics();
    });
  }

  function bindLayoutObservers() {
    if (layoutObsBound) return;
    layoutObsBound = true;
    if (layoutAbort) layoutAbort.abort();
    layoutAbort = new AbortController();
    const sig = layoutAbort.signal;

    window.addEventListener('resize', scheduleLayoutSync, { passive: true, signal: sig });
    window.addEventListener('pune-layout-change', scheduleLayoutSync, { signal: sig });
    window.addEventListener('pune-live-update', scheduleLayoutSync, { signal: sig });
    window.addEventListener('pune-map-style-selected', scheduleLayoutSync, { signal: sig });
    if (window.visualViewport) {
      window.visualViewport.addEventListener('resize', scheduleLayoutSync, { passive: true, signal: sig });
      window.visualViewport.addEventListener('scroll', scheduleLayoutSync, { passive: true, signal: sig });
    }
    document.addEventListener('pointerdown', ev => {
      const inp = ev.target && ev.target.closest ? ev.target.closest('input, textarea') : null;
      if (inp && isTextKeyboardInput(inp) && inp.closest('#panel, #card')) {
        kbLastTextPointerAt = Date.now();
        kbDismissedEl = null;
      }
    }, { capture: true, passive: true, signal: sig });
    document.addEventListener('focusin', ev => {
      if (isTextKeyboardInput(ev.target) && ev.target.closest('#panel, #card')) {
        kbDismissedEl = null;
        ensureInputVisibleInPane(ev.target);
        scheduleLayoutSync();
        setTimeout(scheduleLayoutSync, 140);
        setTimeout(scheduleLayoutSync, 320);
      }
    }, { signal: sig });
    document.addEventListener('focusout', ev => {
      if (isTextKeyboardInput(ev.target)) {
        setTimeout(scheduleLayoutSync, 90);
        setTimeout(scheduleLayoutSync, 240);
      }
    }, { signal: sig });

    const panel = $('panel');
    if (panel) {
      panel.addEventListener('transitionend', () => {
        scheduleLayoutSync();
      }, { signal: sig });
    }
    const bnavEl = $('pb-bnav');
    if (bnavEl) {
      bnavEl.addEventListener('transitionend', () => {
        scheduleLayoutSync();
      }, { passive: true, signal: sig });
    }
    const planPane = $('pb-plan-pane');
    if (planPane) {
      planPane.addEventListener('scroll', positionActiveAutocomplete, { passive: true, signal: sig });
    }
    window.addEventListener('pagehide', () => {
      cancelAnimationFrame(layoutRaf);
      if (layoutResizeObs) { layoutResizeObs.disconnect(); layoutResizeObs = null; }
      if (layoutMutObs) { layoutMutObs.disconnect(); layoutMutObs = null; }
      if (plannerAcAbort) { plannerAcAbort.abort(); plannerAcAbort = null; }
      if (layoutAbort) { layoutAbort.abort(); layoutAbort = null; }
      layoutObsBound = false;
    }, { once: true });

    if (typeof ResizeObserver !== 'undefined') {
      layoutResizeObs = new ResizeObserver(scheduleLayoutSync);
      ['#pb-bnav', '#pb-header', '.mapbtns', '#pb-reopen-pill', '#lv-strip', '#panel', '#card', '#traffic-card', '.maplibregl-ctrl-bottom-right']
        .forEach(sel => {
          const el = document.querySelector(sel);
          if (el) layoutResizeObs.observe(el);
        });
    }
    if (typeof MutationObserver !== 'undefined') {
      let lastBodyLayoutKey = document.body.className.replace(/\bpb-map-busy\b/g, '').trim();
      layoutMutObs = new MutationObserver(muts => {
        if (muts.every(m => m.target === document.body && m.attributeName === 'class')) {
          const nextKey = document.body.className.replace(/\bpb-map-busy\b/g, '').trim();
          if (nextKey === lastBodyLayoutKey) return;
          lastBodyLayoutKey = nextKey;
          scheduleLayoutSync();
        } else if (muts.some(m => m.target !== document.body)) {
          scheduleLayoutSync();
        }
      });
      layoutMutObs.observe(document.body, { attributes: true, attributeFilter: ['class'] });
      ['#pb-bnav', '#lv-strip', '#card', '#traffic-card'].forEach(sel => {
        const el = document.querySelector(sel);
        if (el) layoutMutObs.observe(el, { attributes: true, attributeFilter: ['class', 'style'] });
      });
    }
  }

  function openPanel(open) {
    const wasOpen = document.body.classList.contains('search-open');
    if (open && window.innerWidth < 1160 && document.body.classList.contains('card-open') && $('card-close')) {
      $('card-close').click();
    }
    if (window.__PUNE_APP__) window.__PUNE_APP__.setSearch(open);
    else document.body.classList.toggle('search-open', open);
    if (!open) {
      hideAllAutocompletes();
      if (document.activeElement && document.activeElement.closest && document.activeElement.closest('#panel')) {
        try { document.activeElement.blur(); } catch (e) {}
      }
      document.body.classList.remove('pb-sheet-peek');
      document.body.classList.remove('pb-sheet-full');
      if (wasOpen) {
        window.dispatchEvent(new CustomEvent('pune-map-navigate', { detail: { reason: 'panel-close' } }));
      }
    }
    scheduleLayoutSync();
    setTimeout(() => {
      scheduleLayoutSync();
      try { const m = getMap(); if (m) m.resize(); } catch (e) {}
    }, 220);
  }

  function positionNavIndicator(containerSelector, activeSelector, indicatorSelector, opts = {}) {
    const container = document.querySelector(containerSelector);
    const indicator = container ? container.querySelector(indicatorSelector) : null;
    const activeBtn = container ? container.querySelector(activeSelector) : null;
    if (!container || !indicator || !activeBtn) return;
    const width = activeBtn.offsetWidth;
    if (!width) {
      container.classList.remove('has-indicator');
      return;
    }
    const insetX = opts.insetX || 0;
    const x = activeBtn.offsetLeft + insetX;
    const w = Math.max(0, width - insetX * 2);
    container.classList.add('has-indicator');
    indicator.style.width = `${w.toFixed(1)}px`;
    indicator.style.transform = `translate3d(${x.toFixed(1)}px, 0, 0)`;
    indicator.style.opacity = '1';
  }

  let navIndicatorsBound = false;
  function syncNavIndicators() {
    requestAnimationFrame(() => {
      positionNavIndicator('.pb-nav-desk', '.pb-nav-btn.on', '.pb-nav-indicator');
      positionNavIndicator('#pb-bnav', '.pb-bnav-btn.on', '.pb-bnav-indicator', { insetX: 0 });
    });
  }

  function bindNavMicrointeractions() {
    if (navIndicatorsBound) return;
    navIndicatorsBound = true;
    window.addEventListener('resize', syncNavIndicators, { passive: true });
    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(syncNavIndicators);
      const desk = document.querySelector('.pb-nav-desk');
      const bnav = $('pb-bnav');
      if (desk) ro.observe(desk);
      if (bnav) ro.observe(bnav);
    }
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(syncNavIndicators).catch(() => {});
    }
    const clearPress = btn => {
      if (!btn) return;
      clearTimeout(btn._pressTimer);
      btn.classList.remove('is-pressed');
    };
    document.addEventListener('pointerdown', ev => {
      const navBtn = ev.target.closest('.pb-nav-btn, .pb-bnav-btn');
      if (!navBtn) return;
      clearTimeout(navBtn._pressTimer);
      navBtn.classList.add('is-pressed');
      navBtn._pressTimer = setTimeout(() => navBtn.classList.remove('is-pressed'), 180);
    }, { passive: true });
    ['pointerup', 'pointercancel'].forEach(evt => {
      document.addEventListener(evt, ev => {
        const navBtn = ev.target.closest('.pb-nav-btn, .pb-bnav-btn');
        if (navBtn) setTimeout(() => clearPress(navBtn), 90);
      }, { passive: true });
    });
    document.addEventListener('pointerout', ev => {
      const navBtn = ev.target.closest('.pb-nav-btn, .pb-bnav-btn');
      if (navBtn && (!ev.relatedTarget || !navBtn.contains(ev.relatedTarget))) clearPress(navBtn);
    }, { passive: true });
    document.addEventListener('keydown', ev => {
      const navBtn = ev.target.closest('.pb-nav-btn, .pb-bnav-btn');
      if (!navBtn) return;
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(ev.key)) return;
      const container = navBtn.closest('.pb-nav-desk, #pb-bnav');
      if (!container) return;
      const list = [...container.querySelectorAll('.pb-nav-btn, .pb-bnav-btn')];
      const idx = list.indexOf(navBtn);
      if (idx < 0 || !list.length) return;
      ev.preventDefault();
      let nextIdx = idx;
      if (ev.key === 'ArrowRight') nextIdx = (idx + 1) % list.length;
      else if (ev.key === 'ArrowLeft') nextIdx = (idx - 1 + list.length) % list.length;
      else if (ev.key === 'Home') nextIdx = 0;
      else if (ev.key === 'End') nextIdx = list.length - 1;
      list[nextIdx].focus();
    });
  }

  function syncNavChrome() {
    const hdr = $('pb-header');
    const bnav = $('pb-bnav');
    if (hdr && !hdr.dataset.built) {
      hdr.dataset.built = '1';
      hdr.innerHTML = UI.renderAppHeader(SECTIONS, currentTab);
      const pill = document.getElementById('live-pill');
      const slot = $('pb-header-live');
      if (pill && slot && pill.parentElement !== slot) slot.appendChild(pill);

      if ($('pb-brand-btn')) {
        $('pb-brand-btn').addEventListener('click', () => setTab('plan'));
      }
      if ($('pb-theme-btn')) {
        const updateThemeIcon = () => {
          const isDark = document.body.classList.contains('bm-dark');
          $('pb-theme-btn').innerHTML = UI.iconSvg(isDark ? 'sun' : 'moon', 18);
          $('pb-theme-btn').setAttribute('aria-pressed', String(isDark));
        };
        updateThemeIcon();
        $('pb-theme-btn').addEventListener('click', () => {
          const darkItem = document.querySelector('#layer-menu [data-dark]');
          if (darkItem) darkItem.click();
          setTimeout(updateThemeIcon, 40);
        });
      }
    }
    if (bnav && !bnav.dataset.built) {
      bnav.dataset.built = '1';
      bnav.innerHTML = UI.renderBottomNav(SECTIONS, currentTab);
    }

    document.querySelectorAll('[data-pb-nav]').forEach(btn => {
      const active = btn.dataset.pbNav === currentTab;
      btn.classList.toggle('on', active);
      btn.setAttribute('aria-current', active ? 'page' : 'false');
    });

    bindNavMicrointeractions();
    syncNavIndicators();
    bindLayoutObservers();
    scheduleLayoutSync();

    const sec = SECTIONS.find(s => s.id === currentTab) || SECTIONS[0];
    if ($('pb-panel-kicker')) $('pb-panel-kicker').textContent = sec.kicker;
    if ($('pb-panel-heading')) $('pb-panel-heading').textContent = sec.heading;
    if ($('pb-reopen-pill')) {
      $('pb-reopen-pill').innerHTML = `${UI.iconSvg(sec.icon, 16)}<span>${esc(sec.label)}</span>`;
    }
  }

  document.addEventListener('click', ev => {
    const navBtn = ev.target.closest('[data-pb-nav]');
    if (navBtn) {
      ev.stopPropagation();
      setTab(navBtn.dataset.pbNav);
    }
  });

  if ($('pb-panel-close')) {
    $('pb-panel-close').addEventListener('click', e => {
      e.stopPropagation();
      openPanel(false);
    });
  }
  if ($('pb-reopen-pill')) {
    $('pb-reopen-pill').addEventListener('click', e => {
      e.stopPropagation();
      openPanel(true);
    });
  }
  if ($('pb-sheet-size-btn')) {
    $('pb-sheet-size-btn').addEventListener('click', e => {
      e.stopPropagation();
      const isPeek = document.body.classList.toggle('pb-sheet-peek');
      document.body.classList.remove('pb-sheet-full');
      $('pb-sheet-size-btn').textContent = isPeek ? 'Expand' : 'Map';
      if (isPeek) {
        window.dispatchEvent(new CustomEvent('pune-map-navigate', { detail: { reason: 'sheet-map' } }));
      }
      scheduleLayoutSync();
      setTimeout(() => {
        scheduleLayoutSync();
        try { const m = getMap(); if (m) m.resize(); } catch (err) {}
      }, 240);
    });
  }
  if ($('pb-sheet-handle')) {
    $('pb-sheet-handle').addEventListener('click', () => {
      if (window.innerWidth >= 700) return;
      if (document.body.classList.contains('pb-sheet-peek')) {
        document.body.classList.remove('pb-sheet-peek');
        if ($('pb-sheet-size-btn')) $('pb-sheet-size-btn').textContent = 'Map';
      } else {
        const isFull = document.body.classList.toggle('pb-sheet-full');
        if (!isFull && $('pb-sheet-size-btn')) $('pb-sheet-size-btn').textContent = 'Map';
      }
      scheduleLayoutSync();
      setTimeout(() => {
        scheduleLayoutSync();
        try { const m = getMap(); if (m) m.resize(); } catch (err) {}
      }, 240);
    });
  }

  if ($('pb-info-btn') && $('pb-map-info')) {
    $('pb-info-btn').addEventListener('click', e => {
      e.stopPropagation();
      const open = $('pb-map-info').classList.toggle('open');
      $('pb-info-btn').setAttribute('aria-expanded', String(open));
      if ($('layer-menu')) $('layer-menu').classList.remove('open');
      if ($('pb-layer-backdrop')) $('pb-layer-backdrop').classList.remove('open');
      if ($('layers-btn')) {
        $('layers-btn').classList.remove('on');
        $('layers-btn').setAttribute('aria-expanded', 'false');
      }
      scheduleLayoutSync();
    });
    if ($('pb-info-close')) {
      $('pb-info-close').addEventListener('click', () => {
        $('pb-map-info').classList.remove('open');
        $('pb-info-btn').setAttribute('aria-expanded', 'false');
      });
    }
    document.addEventListener('click', e => {
      if (!$('pb-map-info').contains(e.target) && !e.target.closest('#pb-info-btn')) {
        $('pb-map-info').classList.remove('open');
        $('pb-info-btn').setAttribute('aria-expanded', 'false');
      }
    });
  }

  let tabBootstrapped = false;

  function setTab(tabName, opts = {}) {
    if (!SECTIONS.some(s => s.id === tabName)) tabName = 'plan';
    const prevTab = currentTab;
    const isNavReturn = tabBootstrapped && tabName === 'plan' && prevTab !== 'plan';
    tabBootstrapped = true;
    currentTab = tabName;
    if (tabName !== 'plan') hideAllAutocompletes();
    if (tabName === 'saved' && opts.subtab) savedSubTab = opts.subtab;

    const panes = {
      plan: 'pb-plan-pane',
      explore: 'results',
      live: 'pb-live-pane',
      saved: 'pb-saved-pane',
      ai: 'pb-ai-pane',
    };
    Object.entries(panes).forEach(([k, id]) => {
      const el = $(id);
      if (el) el.classList.toggle('on', k === tabName);
    });

    if ($('pb-search-hdr')) $('pb-search-hdr').style.display = tabName === 'explore' ? '' : 'none';
    document.body.classList.remove('pb-sheet-peek');
    if ($('pb-sheet-size-btn')) $('pb-sheet-size-btn').textContent = 'Map';

    syncNavChrome();
    openPanel(true);

    if (tabName === 'plan') initPlannerPane();
    else if (tabName === 'explore') {
      initExploreIdle();
      if (opts.focusSearch && $('q')) setTimeout(() => $('q').focus(), 100);
    } else if (tabName === 'live') renderLivePane();
    else if (tabName === 'saved') renderSavedPane();

    window.dispatchEvent(new CustomEvent('pune-tab', { detail: { tab: tabName } }));
    if (isNavReturn) {
      window.dispatchEvent(new CustomEvent('pune-map-navigate', { detail: { reason: 'tab-plan', from: prevTab } }));
    }
  }

  /* ── Explore Empty Landing + Place Search Integration ── */
  function initExploreIdle() {
    const box = $('results');
    const qVal = ($('q') && $('q').value || '').trim();
    if (!box || qVal) return;
    if (box.dataset.pbExploreReady === '1' && box.children.length) return;
    box.dataset.pbExploreReady = '1';

    box.innerHTML =
      `<div style="margin-bottom:10px">` +
      `<div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--pb-text-2);margin-bottom:6px">Search anything in Pune</div>` +
      `<div class="pb-quick-row">` +
      `100,115,383,Swargate,Civil Court`.split(',').map(q =>
        `<button type="button" class="pb-quick-chip" data-exp-q="${esc(q)}">${esc(q)}</button>`
      ).join('') +
      `</div></div>` +
      `<div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--pb-text-2);margin-bottom:6px">Major Pune Hubs &amp; IT Parks</div>` +
      `<div class="wklist" style="margin-bottom:12px">` +
      POPULAR_PLACES.slice(0, 6).map((p, idx) =>
        `<div class="it" data-exp-hub="${idx}"><span><b>${esc(p.name)}</b><div class="sub">${esc(p.subtitle)}</div></span><span class="pb-badge place">${esc(p.kind)}</span></div>`
      ).join('') +
      `</div>` +
      `<div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--pb-text-2);margin-bottom:6px">Pune Metro Lines (06:00–23:00 daily)</div>` +
      `<div class="wklist" style="margin-bottom:12px">` +
      `<div class="it" data-exp-q="PCMC"><span class="pb-badge metro-purple">Purple Line</span><span><b>PCMC → Swargate</b><div class="sub">14 stations · Civil Court interchange</div></span></div>` +
      `<div class="it" data-exp-q="Vanaz"><span class="pb-badge metro-aqua">Aqua Line</span><span><b>Vanaz → Ramwadi</b><div class="sub">16 stations · Civil Court interchange</div></span></div>` +
      `</div>` +
      `<button type="button" id="exp-fares-shortcut" class="pb-exp-btn" style="width:100%;justify-content:center;min-height:42px">${UI.iconSvg('rupee', 15)} Open Official PMPML &amp; Metro Fares</button>`;

    box.querySelectorAll('[data-exp-q]').forEach(el => el.addEventListener('click', () => {
      if ($('q')) {
        $('q').value = el.dataset.expQ;
        $('q').dispatchEvent(new Event('input'));
      }
    }));
    box.querySelectorAll('[data-exp-hub]').forEach(el => el.addEventListener('click', () => {
      openPlaceCard(POPULAR_PLACES[+el.dataset.expHub]);
    }));
    const fBtn = $('exp-fares-shortcut');
    if (fBtn) fBtn.addEventListener('click', () => setTab('saved', { subtab: 'fares' }));
  }

  if ($('q')) {
    $('q').addEventListener('input', () => {
      if (!$('q').value.trim()) {
        if ($('results')) $('results').dataset.pbExploreReady = '0';
        initExploreIdle();
      }
    });
  }

  let geoTimer = null;
  let lastGeoQuery = '';
  window.addEventListener('pune-search-input', ev => {
    const q = (ev.detail && ev.detail.query) || '';
    lastGeoQuery = q;
    if (!q && $('results')) {
      $('results').dataset.pbExploreReady = '0';
      initExploreIdle();
      return;
    }
    clearTimeout(geoTimer);
    if (q.length < 2) return;
    geoTimer = setTimeout(async () => {
      try {
        const res = await fetch(`api/geocoding/search?q=${encodeURIComponent(q)}&limit=8`);
        if (!res.ok || lastGeoQuery !== q) return;
        const data = await res.json();
        const places = (data && data.results) || [];
        const box = $('results');
        if (!box) return;
        const oldGrp = box.querySelector('[data-pb-places]');
        if (oldGrp) oldGrp.remove();
        if (data && data.outside_service_area) {
          const outWrap = document.createElement('div');
          outWrap.dataset.pbPlaces = '1';
          outWrap.innerHTML = UI.renderErrorState('Outside Pune & PCMC service area', `"${q}" is outside PMPML & Pune Metro coverage.`);
          box.appendChild(outWrap);
          return;
        }
        if (!places.length) return;
        const noMatch = box.querySelector('.hint');
        if (noMatch) noMatch.remove();

        const wrap = document.createElement('div');
        wrap.dataset.pbPlaces = '1';
        wrap.innerHTML = `<div class="grp">Pune Places &amp; Metro Stations</div>` + places.map((p, idx) => {
          const isM = p.kind === 'Metro Station';
          const cls = isM ? (String(p.subtitle || '').includes('Purple') ? 'metro-purple' : 'metro-aqua') : 'place';
          return `<div class="it" data-place-idx="${idx}">` +
            `<span class="pb-badge ${cls}">${isM ? 'Metro' : 'Place'}</span>` +
            `<span><b>${esc(p.name)}</b><div class="sub">${esc(p.subtitle || p.kind || 'Pune')}</div></span></div>`;
        }).join('');
        box.appendChild(wrap);
        wrap.querySelectorAll('[data-place-idx]').forEach(el => {
          el.addEventListener('click', () => openPlaceCard(places[+el.dataset.placeIdx]));
        });
      } catch (e) {}
    }, 220);
  });

  async function openPlaceCard(place) {
    if (!place) return;
    UI.storage.addRecentPlace(place);
    ensureJourneyLayers();
    clearJourneyLayers();
    const m = getMap();
    const pm = new maplibregl.Marker({ element: UI.BusStopMarker('#2563EB', 1.0), anchor: 'bottom' })
      .setLngLat([place.lon, place.lat]).addTo(m);
    placeMarkers.push(pm);
    if (window.__PUNE_APP__) window.__PUNE_APP__.showCard();

    $('card-title').innerHTML = `<span class="ttl"><span>${esc(place.name)}</span></span>`;
    $('card-sub').innerHTML = `${esc(place.subtitle || place.kind || 'Pune location')} &middot; ${place.lat.toFixed(4)}, ${place.lon.toFixed(4)}`;
    $('card-body').innerHTML = UI.renderSkeletonList(2);

    try {
      const r = await fetch(`api/places/nearby-stops?lat=${place.lat}&lon=${place.lon}&limit=8`);
      const d = await r.json();
      const stops = d.stops || [];
      const metros = d.metro_stations || [];
      const routes = d.suitable_routes || [];

      const walkFeats = [
        ...stops.slice(0, 3).filter(s => s.walk_coords && s.walk_coords.length >= 2),
        ...metros.slice(0, 2).filter(s => s.walk_coords && s.walk_coords.length >= 2),
      ].map(s => ({ type: 'Feature', geometry: { type: 'LineString', coordinates: s.walk_coords }, properties: {} }));
      activePlaceWalkFeats = walkFeats;
      if (m && m.getSource('pb-walk')) m.getSource('pb-walk').setData({ type: 'FeatureCollection', features: walkFeats });

      const b = new maplibregl.LngLatBounds([place.lon, place.lat], [place.lon, place.lat]);
      stops.slice(0, 4).forEach(s => {
        b.extend([s.lon, s.lat]);
        placeMarkers.push(new maplibregl.Marker({ element: UI.BusStopMarker('#E91E4D', 0.8), anchor: 'bottom' }).setLngLat([s.lon, s.lat]).addTo(m));
      });
      metros.slice(0, 2).forEach(ms => {
        b.extend([ms.lon, ms.lat]);
        placeMarkers.push(new maplibregl.Marker({ element: UI.MetroStationMarker(`M ${ms.name}`, ms.color || '#7C3AED'), anchor: 'bottom' }).setLngLat([ms.lon, ms.lat]).addTo(m));
      });
      if (m) m.fitBounds(b, { padding: BUSMAP.fitPad(), maxZoom: 15.5, duration: 700 });

      const firstBasis = (stops[0] && stops[0].walking_basis) || (metros[0] && metros[0].walking_basis) || '';
      const basisLbl = firstBasis === 'valhalla_osm_pedestrian' ? 'Valhalla OSM footpath'
        : firstBasis === 'osrm_foot' ? 'OSRM footpath' : 'Approx. walk';

      let html = `<div class="pb-row2"><button class="pb-go" id="pb-plan-from-here" style="min-height:40px;font-size:12.5px">Plan From Here</button><button class="pb-go" id="pb-plan-to-here" style="min-height:40px;font-size:12.5px;background:var(--pb-secondary)">Plan To Here</button></div>`;
      if (metros.length) {
        html += `<div class="seclbl">Nearest Pune Metro stations</div><div class="wklist">` + metros.map(ms =>
          `<div class="it" style="cursor:default"><span><span class="pb-badge ${String(ms.line).includes('Purple') ? 'metro-purple' : 'metro-aqua'}">M ${esc(ms.code)}</span> <b>${esc(ms.name)}</b><br><small style="color:var(--muted)">${esc(ms.line)}</small></span><span class="wkmeta">${ms.walk_m} m · ${ms.walk_min} min</span></div>`
        ).join('') + `</div>`;
      }
      html += `<div class="seclbl">Nearest PMPML stops (${d.radius_used_m || 500} m · ${basisLbl})</div>`;
      if (!stops.length) {
        html += UI.renderEmptyState('No nearby stops', 'No PMPML bus stops found within 2 km of this pin.');
      } else {
        html += `<div class="wklist">` + stops.map((s, idx) =>
          `<div class="it" data-nst="${idx}">` +
          `<span><b>${esc(s.stop_name)}</b><br><small style="color:var(--muted)">${(s.routes || []).slice(0, 6).map(x => esc(x.short_name)).join(', ') || 'No routes'}</small></span>` +
          `<span class="wkmeta">${s.walk_m} m · ${s.walk_min} min</span></div>`
        ).join('') + `</div>`;
      }
      if (routes.length) {
        html += `<div class="seclbl">Direct &amp; nearby PMPML routes</div><div class="pillwrap">` +
          routes.slice(0, 14).map(rt => `<span class="service-tag" data-prt="${esc(rt.short_name)}" title="Board at ${esc(rt.nearest_stop)} (${rt.walk_min} min walk)">${esc(rt.short_name)}</span>`).join('') +
          `</div>`;
      }
      $('card-body').innerHTML = html;
      $('pb-plan-from-here').addEventListener('click', () => {
        setTab('plan');
        setPlannerOrigin(place);
      });
      $('pb-plan-to-here').addEventListener('click', () => {
        setTab('plan');
        setPlannerDest(place);
      });
      $('card-body').querySelectorAll('[data-nst]').forEach(el => {
        el.addEventListener('click', () => {
          const st = stops[+el.dataset.nst];
          if (st && window.__PUNE_APP__) {
            window.__PUNE_APP__.openStop({
              type: 'Feature', geometry: { type: 'Point', coordinates: [st.lon, st.lat] },
              properties: { 'Stop Name': st.stop_name, stop_id: st.stop_id, ids: st.stop_id, 'route name': (st.routes || []).map(x => x.short_name).join(', ') },
            });
          }
        });
      });
      $('card-body').querySelectorAll('[data-prt]').forEach(el => {
        el.addEventListener('click', () => window.__PUNE_APP__ && window.__PUNE_APP__.selectRoute(el.dataset.prt));
      });
    } catch (e) {
      $('card-body').innerHTML = UI.renderErrorState('Lookup failed', 'Unable to query nearby transit stops right now.');
    }
  }

  /* ── Route & Stop Card Enhancements (Verified Fare + Save Bookmark + Plan From/To Stop) ── */
  window.addEventListener('pune-route-selected', async ev => {
    const { name, e } = ev.detail || {};
    const box = $('pb-route-fare');
    if (!box || !e) return;

    const bmKey = `route:${name}`;
    const isSaved = UI.storage.getSavedBookmarks().some(x => x.key === bmKey);
    const body = $('card-body');
    if (body && !$('pb-card-actions')) {
      body.insertAdjacentHTML('afterbegin',
        `<div id="pb-card-actions" style="display:flex;justify-content:flex-end;margin:6px 0 4px">` +
        `<button type="button" id="pb-bm-btn" class="pb-save-btn${isSaved ? ' saved' : ''}">${UI.iconSvg('saved', 13)} ${isSaved ? 'Saved route' : 'Save route'}</button></div>`
      );
      $('pb-bm-btn').addEventListener('click', () => {
        const res = UI.storage.toggleSavedBookmark({ key: bmKey, kind: 'route', name: `Route ${name}`, subtitle: `${e.source || ''} → ${e.dest || ''}`, routeName: name });
        $('pb-bm-btn').classList.toggle('saved', res.saved);
        $('pb-bm-btn').innerHTML = `${UI.iconSvg('saved', 13)} ${res.saved ? 'Saved route' : 'Save route'}`;
        UI.showToast(res.saved ? `Saved Route ${name}` : `Removed Route ${name}`);
        if (currentTab === 'saved') renderSavedPane();
      });
    }

    box.innerHTML = `<div class="pb-fare-box">Checking official PMPML tariff…</div>`;
    try {
      const r = await fetch(`api/fares/route/${encodeURIComponent(e.code)}`);
      if (!r.ok) { box.innerHTML = ''; return; }
      const d = await r.json();
      const verified = d.status === 'VERIFIED' && d.min_fare != null;
      const badge = verified
        ? `<span class="pb-fare-pill">Verified Fare: ₹${d.min_fare}–₹${d.max_fare}</span>`
        : `<span class="pb-fare-pill warn">${esc(d.status)}: Confirm with PMPML</span>`;
      box.innerHTML =
        `<div class="pb-fare-box">` +
        `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">${badge}<span style="color:var(--muted);font-size:11.5px">${d.km || '?'} km · eff. 2025-06-01</span></div>` +
        `<div style="font-size:11px;color:var(--muted);margin-top:4px">${esc(d.note)} <a href="${esc(d.source_url)}" target="_blank" rel="noopener" style="color:var(--red);font-weight:600">pmpml.org PDF</a></div>` +
        (verified ? `<div id="pb-seg-calc" style="margin-top:7px"><button class="lv-btn" id="pb-calc-toggle" style="margin:0;padding:4px 9px;font-size:11.5px">Stop-to-stop fare calculator</button><div id="pb-calc-form" style="display:none;margin-top:7px"></div></div>` : '') +
        `</div>`;

      const toggleBtn = $('pb-calc-toggle');
      if (toggleBtn) {
        toggleBtn.addEventListener('click', async () => {
          const cf = $('pb-calc-form');
          if (!cf) return;
          if (cf.style.display !== 'none') { cf.style.display = 'none'; return; }
          const rs = window.__loadRouteStops
            ? await window.__loadRouteStops()
            : await fetch(`data/route_stops.json?v=20261129b`).then(x => x.json()).catch(() => ({}));
          const sList = (rs[e.code] && rs[e.code].d && rs[e.code].d[0] && rs[e.code].d[0].s) || [];
          if (sList.length < 2) { cf.style.display = 'block'; cf.innerHTML = '<div class="lv-note">Ordered stop list unavailable.</div>'; return; }
          const opts = sList.map((s, idx) => `<option value="${esc(s[0])}">${idx + 1}. ${esc(s[1])}</option>`).join('');
          const optsEnd = sList.map((s, idx) => `<option value="${esc(s[0])}" ${idx === sList.length - 1 ? 'selected' : ''}>${idx + 1}. ${esc(s[1])}</option>`).join('');
          cf.style.display = 'block';
          cf.innerHTML =
            `<div class="pb-row2"><select id="fc-board" class="pb-sel">${opts}</select><select id="fc-alight" class="pb-sel">${optsEnd}</select></div>` +
            `<div class="pb-row2"><select id="fc-pax" class="pb-sel"><option value="adult">Adult</option><option value="child">Child (3–12 yrs · 50%)</option><option value="senior_citizen">Senior 60+ (50% eff. Nov 2026)</option><option value="student">Student Walk-Up (Pass only)</option></select><button id="fc-run" class="pb-go" style="min-height:38px;font-size:12px">Get Fare</button></div>` +
            `<div id="fc-out" style="margin-top:6px;font-size:12px"></div>`;
          const runCalc = async () => {
            const outEl = $('fc-out');
            const res = await fetch('api/fares/calculate', {
              method: 'POST', headers: { 'content-type': 'application/json' },
              body: JSON.stringify({
                route_id: e.code, boarding_stop_id: $('fc-board').value,
                alighting_stop_id: $('fc-alight').value, passenger_category: $('fc-pax').value,
              }),
            });
            const jr = await res.json();
            if (!res.ok) { outEl.innerHTML = `<span style="color:var(--red)">${esc(jr.detail || 'Select alighting stop after boarding stop')}</span>`; return; }
            outEl.innerHTML = jr.status === 'VERIFIED'
              ? `<b>₹${jr.fare} INR</b> &middot; Stage ${jr.stage} (${jr.stage_range_km} km) &middot; ${jr.distance_km} km (${jr.stops_traveled} stops)<br><small style="color:var(--muted)">${esc(jr.note)} · Verified ${esc(jr.verification_date)}</small>`
              : `<span class="pb-fare-pill warn">${esc(jr.status)}</span> ${esc(jr.note)}`;
          };
          $('fc-run').addEventListener('click', runCalc);
          runCalc();
        });
      }
    } catch (err) { box.innerHTML = ''; }
  });

  window.addEventListener('pune-stop-selected', ev => {
    const { feature, coords } = ev.detail || {};
    if (!feature || !coords || !$('card-body')) return;
    const stopName = (feature.properties && feature.properties['Stop Name']) || 'Bus Stop';
    const bmKey = `stop:${coords[1].toFixed(4)},${coords[0].toFixed(4)}`;
    const isSaved = UI.storage.getSavedBookmarks().some(x => x.key === bmKey);
    const wrap = document.createElement('div');
    wrap.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 10px';
    wrap.innerHTML =
      `<button type="button" id="st-from" class="pb-exp-btn">From this stop</button>` +
      `<button type="button" id="st-to" class="pb-exp-btn">To this stop</button>` +
      `<button type="button" id="st-save" class="pb-save-btn${isSaved ? ' saved' : ''}">${UI.iconSvg('saved', 13)} ${isSaved ? 'Saved' : 'Save stop'}</button>`;
    $('card-body').prepend(wrap);
    $('st-from').addEventListener('click', () => {
      setTab('plan');
      setPlannerOrigin({ name: stopName, lat: coords[1], lon: coords[0], kind: 'Bus Stop' });
    });
    $('st-to').addEventListener('click', () => {
      setTab('plan');
      setPlannerDest({ name: stopName, lat: coords[1], lon: coords[0], kind: 'Bus Stop' });
    });
    $('st-save').addEventListener('click', () => {
      const res = UI.storage.toggleSavedBookmark({ key: bmKey, kind: 'stop', name: stopName, subtitle: `${coords[1].toFixed(4)}, ${coords[0].toFixed(4)}`, lat: coords[1], lon: coords[0] });
      $('st-save').classList.toggle('saved', res.saved);
      $('st-save').innerHTML = `${UI.iconSvg('saved', 13)} ${res.saved ? 'Saved' : 'Save stop'}`;
      UI.showToast(res.saved ? `Saved stop: ${stopName}` : 'Removed bookmark');
    });
  });

  /* ── Journey Planner (Plan Section) ── */
  const setPlannerOrigin = place => {
    jpOrig = place;
    initPlannerPane();
    if ($('jp-orig')) $('jp-orig').value = place.name;
    UI.storage.addRecentPlace(place);
  };
  const setPlannerDest = place => {
    jpDest = place;
    initPlannerPane();
    if ($('jp-dest')) $('jp-dest').value = place.name;
    UI.storage.addRecentPlace(place);
  };

  window.addEventListener('pune-pick-place', ev => {
    const { role, place } = ev.detail || {};
    if (!place) return;
    setTab('plan');
    if (role === 'orig') setPlannerOrigin(place);
    else setPlannerDest(place);
  });

  function updatePrefSummary() {
    const el = $('pb-pref-summary');
    if (!el) return;
    const wEl = $('jp-walk'), xEl = $('jp-xfers'), pEl = $('jp-pax'), tEl = $('jp-time');
    const wTxt = wEl ? (wEl.value >= 1000 ? `${(+wEl.value / 1000).toFixed(1)}km` : `${wEl.value}m`) : '1.5km';
    const xTxt = xEl ? (xEl.value === '0' ? 'Direct' : `≤${xEl.value} xfer`) : '≤2 xfer';
    const pTxt = pEl ? pEl.options[pEl.selectedIndex].text.split(' ')[0] : 'Adult';
    el.textContent = `${arriveBy ? 'Arrive' : 'Leave'} ${(tEl && tEl.value) || '09:00'} · Walk ≤ ${wTxt} · ${xTxt} · ${pTxt}`;
  }

  function syncModeButtons() {
    const mount = $('pb-modes-mount');
    if (!mount) return;
    mount.innerHTML = UI.renderModeSelector(selectedModes);
    mount.querySelectorAll('.pb-mchip').forEach(btn => btn.addEventListener('click', () => {
      const md = btn.dataset.mode;
      if (selectedModes.has(md)) {
        if (selectedModes.size === 1) {
          UI.showToast('Keep at least one transport mode selected');
          return;
        }
        selectedModes.delete(md);
      } else {
        selectedModes.add(md);
      }
      syncModeButtons();
      const box = $('jp-results');
      const hasResultsOrErr = lastJourneys.length > 0 || (box && box.querySelector('.pb-state-box'));
      const hasInputs = ($('jp-orig')?.value?.trim() || jpOrig) && ($('jp-dest')?.value?.trim() || jpDest);
      if (hasResultsOrErr && hasInputs) runPlan();
    }));
  }

  function applyPlannerAction(act) {
    if (!act) return;
    if (Array.isArray(act.modes) && act.modes.length) {
      selectedModes = new Set(act.modes.map(m => String(m).toUpperCase()));
      syncModeButtons();
    }
    if (act.max_walk_distance != null && $('jp-walk')) {
      const val = String(act.max_walk_distance);
      const sel = $('jp-walk');
      if (!Array.from(sel.options).some(o => o.value === val)) {
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = act.max_walk_distance >= 1000 ? `Walk ≤ ${(act.max_walk_distance / 1000).toFixed(1)}km` : `Walk ≤ ${act.max_walk_distance}m`;
        sel.appendChild(opt);
      }
      sel.value = val;
    }
    if (act.max_transfers != null && $('jp-xfers')) {
      const val = String(act.max_transfers);
      const sel = $('jp-xfers');
      if (!Array.from(sel.options).some(o => o.value === val)) {
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = val === '0' ? 'Direct' : `≤ ${val} xfers`;
        sel.appendChild(opt);
      }
      sel.value = val;
    }
    if (act.departure_time && $('jp-time')) {
      $('jp-time').value = act.departure_time;
    }
    updatePrefSummary();
    runPlan();
  }

  function renderSuggestedActions(actions) {
    if (!Array.isArray(actions) || !actions.length) return '';
    return `<div class="pb-suggest-actions" style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin-top:8px">` +
      actions.map((a, idx) => `<button type="button" class="pb-exp-btn" data-pb-act="${idx}">${esc(a.label || 'Adjust & Retry')}</button>`).join('') +
      `</div>`;
  }

  function wireSuggestedActions(container, actions) {
    if (!container || !Array.isArray(actions) || !actions.length) return;
    container.querySelectorAll('[data-pb-act]').forEach(btn => btn.addEventListener('click', () => {
      const act = actions[+btn.dataset.pbAct];
      applyPlannerAction(act);
    }));
  }

  function renderPlanIntro() {
    const recents = UI.storage.getRecentPlaces();
    const recentHtml = recents.length
      ? `<div style="margin-bottom:8px"><div style="font-size:10.5px;font-weight:800;text-transform:uppercase;color:var(--pb-text-2);margin-bottom:5px">Recent Places</div>` +
        `<div class="pb-quick-row">${recents.slice(0, 4).map((r, i) => `<button type="button" class="pb-quick-chip" data-pick-rec="${i}">${UI.iconSvg('pin', 12)} ${esc(r.name)}</button>`).join('')}</div></div>`
      : '';
    const box = $('jp-results');
    if (!box) return;
    box.innerHTML =
      recentHtml +
      `<div style="font-size:10.5px;font-weight:800;text-transform:uppercase;color:var(--pb-text-2);margin-bottom:6px">Popular Trips</div>` +
      `<div class="wklist" style="margin-bottom:10px">` +
      SAVED_PRESETS.map((pr, idx) =>
        `<div class="it" data-preset-go="${idx}"><span><b>${esc(pr.origin.name)} → ${esc(pr.destination.name)}</b><div class="sub">${esc(pr.label)}</div></span><span class="pb-badge place">Try</span></div>`
      ).join('') +
      `</div>` +
      `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">` +
      `<button type="button" id="plan-fares-btn" class="pb-exp-btn">${UI.iconSvg('rupee', 13)} Official Fares &amp; Passes</button>` +
      `<button type="button" id="plan-ai-btn" class="pb-exp-btn" style="color:var(--pb-secondary)">${UI.iconSvg('ai', 13)} Try AI Assistant</button>` +
      `</div>`;

    box.querySelectorAll('[data-pick-rec]').forEach(btn => btn.addEventListener('click', () => {
      const p = recents[+btn.dataset.pickRec];
      if (!p) return;
      if (!jpOrig) setPlannerOrigin(p);
      else setPlannerDest(p);
    }));
    box.querySelectorAll('[data-preset-go]').forEach(el => el.addEventListener('click', () => {
      const pr = SAVED_PRESETS[+el.dataset.presetGo];
      if (!pr) return;
      setPlannerOrigin(pr.origin);
      setPlannerDest(pr.destination);
      runPlan();
    }));
    if ($('plan-fares-btn')) $('plan-fares-btn').addEventListener('click', () => setTab('saved', { subtab: 'fares' }));
    if ($('plan-ai-btn')) $('plan-ai-btn').addEventListener('click', () => setTab('ai'));
  }

  function initPlannerPane() {
    if (plannerReady) return;
    plannerReady = true;
    const pane = $('pb-plan-pane');
    if (!pane) return;

    pane.innerHTML =
      `<div class="pb-loc-stack">` +
      `<div class="pb-loc-field"><div class="pb-loc-box"><span class="pb-loc-dot orig" aria-hidden="true"></span>` +
      `<div class="pb-loc-input-col"><label class="pb-loc-lbl" for="jp-orig">From</label><input id="jp-orig" class="pb-loc-in" placeholder="Stop, Metro, or landmark" autocomplete="off"></div>` +
      `<button type="button" id="jp-loc" class="pb-in-btn" title="Use current GPS location" aria-label="Use my current location">${UI.iconSvg('gps', 14)}<span>Near me</span></button></div></div>` +
      `<button type="button" id="jp-swap" class="pb-swap-btn" title="Swap origin and destination" aria-label="Swap origin and destination">${UI.iconSvg('swap', 15)}</button>` +
      `<div class="pb-loc-field"><div class="pb-loc-box"><span class="pb-loc-dot dest" aria-hidden="true"></span>` +
      `<div class="pb-loc-input-col"><label class="pb-loc-lbl" for="jp-dest">To</label><input id="jp-dest" class="pb-loc-in" placeholder="Where in Pune or PCMC?" autocomplete="off"></div></div></div>` +
      `</div>` +
      `<div id="pb-modes-mount">${UI.renderModeSelector(selectedModes)}</div>` +
      `<div class="pb-pref-box" id="pb-pref-box">` +
      `<button type="button" class="pb-pref-toggle" id="pb-pref-toggle" aria-expanded="false"><span>${UI.iconSvg('sliders', 13)} Preferences</span><span class="pb-pref-summary" id="pb-pref-summary">Leave 09:00 · ≤1.5km · Adult</span><span class="pb-pref-chev">${UI.iconSvg('chev', 14)}</span></button>` +
      `<div class="pb-pref-body">` +
      `<div class="pb-row2"><div class="pb-segbtn"><button type="button" id="jp-dep-btn" class="on">Depart at</button><button type="button" id="jp-arr-btn">Arrive by</button></div><input id="jp-time" class="pb-in" type="time" value="09:00" aria-label="Departure or arrival time IST"></div>` +
      `<div class="pb-row3"><select id="jp-walk" class="pb-sel" aria-label="Maximum walking distance"><option value="800">Walk ≤ 800m</option><option value="1500" selected>Walk ≤ 1.5km</option><option value="2500">Walk ≤ 2.5km</option></select>` +
      `<select id="jp-xfers" class="pb-sel" aria-label="Maximum transfers"><option value="0">Direct</option><option value="1">≤ 1 xfer</option><option value="2" selected>≤ 2 xfers</option><option value="3">≤ 3 xfers</option></select>` +
      `<select id="jp-pax" class="pb-sel" aria-label="Passenger category"><option value="adult">Adult</option><option value="child">Child 50%</option><option value="senior_citizen">Senior 60+</option><option value="student">Student</option></select></div>` +
      `</div></div>` +
      `<button type="button" id="jp-run" class="pb-go">${UI.iconSvg('plan', 17)}<span>Plan Journey</span></button>` +
      `<div class="pb-sorts" id="jp-sorts" style="display:none">` +
      `<button type="button" class="pb-sort on" data-sort="fastest">Fastest</button>` +
      `<button type="button" class="pb-sort" data-sort="cheapest">Cheapest</button>` +
      `<button type="button" class="pb-sort" data-sort="least_walking">Least walk</button>` +
      `<button type="button" class="pb-sort" data-sort="fewest_transfers">Fewest xfers</button>` +
      `<button type="button" class="pb-sort" data-sort="earliest_departure">Earliest</button></div>` +
      `<div id="jp-results" style="margin-top:10px"></div>`;

    renderPlanIntro();
    updatePrefSummary();

    $('pb-pref-toggle').addEventListener('click', () => {
      prefsOpen = !prefsOpen;
      $('pb-pref-box').classList.toggle('open', prefsOpen);
      $('pb-pref-toggle').setAttribute('aria-expanded', String(prefsOpen));
    });
    ['jp-time', 'jp-walk', 'jp-xfers', 'jp-pax'].forEach(id => {
      if ($(id)) $(id).addEventListener('change', updatePrefSummary);
    });

    $('jp-loc').addEventListener('click', () => {
      if (!navigator.geolocation) {
        $('jp-results').innerHTML = UI.renderErrorState('Location unsupported', 'Browser GPS geolocation is unavailable.');
        return;
      }
      $('jp-orig').value = 'Locating…';
      navigator.geolocation.getCurrentPosition(pos => {
        const lat = +pos.coords.latitude.toFixed(6), lon = +pos.coords.longitude.toFixed(6);
        jpOrig = { name: 'My Current Location', lat, lon };
        $('jp-orig').value = `My Location (${lat.toFixed(4)}, ${lon.toFixed(4)})`;
      }, () => {
        $('jp-orig').value = '';
        UI.showToast('Unable to read GPS location. Enter any Pune landmark or stop.');
      }, { enableHighAccuracy: true, timeout: 6000 });
    });

    syncModeButtons();

    $('jp-dep-btn').addEventListener('click', () => {
      arriveBy = false;
      $('jp-dep-btn').classList.add('on');
      $('jp-arr-btn').classList.remove('on');
      updatePrefSummary();
    });
    $('jp-arr-btn').addEventListener('click', () => {
      arriveBy = true;
      $('jp-arr-btn').classList.add('on');
      $('jp-dep-btn').classList.remove('on');
      updatePrefSummary();
    });

    pane.querySelectorAll('.pb-sort').forEach(btn => btn.addEventListener('click', () => {
      pane.querySelectorAll('.pb-sort').forEach(b => b.classList.remove('on'));
      btn.classList.add('on');
      currentSort = btn.dataset.sort;
      if ((jpOrig || $('jp-orig').value.trim()) && (jpDest || $('jp-dest').value.trim())) runPlan();
    }));

    const ensurePortalEl = (listId, label) => {
      const old = $(listId);
      if (old && old.parentNode) old.parentNode.removeChild(old);
      const el = document.createElement('div');
      el.id = listId;
      el.className = 'pb-aclist';
      el.setAttribute('role', 'listbox');
      el.setAttribute('aria-label', label);
      el.style.display = 'none';
      document.body.appendChild(el);
      return el;
    };

    const showPortalList = (inId, listId, html) => {
      const inp = $(inId);
      const list = $(listId);
      if (!inp || !list) return;
      hideAllAutocompletes();
      list.innerHTML = html;
      list.scrollTop = 0;
      list.style.display = 'block';
      activeAutocomplete = { inId, listId };
      ensureInputVisibleInPane(inp);
      positionActiveAutocomplete();
      requestAnimationFrame(positionActiveAutocomplete);
    };

    if (plannerAcAbort) plannerAcAbort.abort();
    plannerAcAbort = new AbortController();
    const acSig = plannerAcAbort.signal;

    const showSuggestionsMenu = (inId, listId, setter) => {
      const list = $(listId);
      if (!list) return;
      const recents = UI.storage.getRecentPlaces();
      const items = [
        ...recents.slice(0, 3).map(r => ({ ...r, _grp: 'Recent searches' })),
        ...POPULAR_PLACES.slice(0, 4).map(p => ({ ...p, _grp: 'Suggested Pune destinations' })),
      ];
      let curGrp = '';
      const html = items.map((it, idx) => {
        const hdr = it._grp !== curGrp ? `<div class="pb-ac-grp">${esc(it._grp)}</div>` : '';
        curGrp = it._grp;
        const isM = it.kind === 'Metro Station' || it.kind === 'Metro Terminus' || it.kind === 'Metro Interchange';
        const badgeCls = isM ? (String(it.subtitle || '').includes('Purple') ? 'metro-purple' : 'metro-aqua') : (it.kind === 'Bus Stop' ? 'bus' : 'place');
        return `${hdr}<div class="it" role="option" data-ac="${idx}"><span class="pb-badge ${badgeCls}">${esc(it.kind || 'Place')}</span><span class="pb-ac-meta"><b>${esc(it.name)}</b><small>${esc(it.subtitle || '')}</small></span></div>`;
      }).join('');
      showPortalList(inId, listId, html);
      list.querySelectorAll('[data-ac]').forEach(el => el.addEventListener('click', ev => {
        ev.stopPropagation();
        const pick = items[+el.dataset.ac];
        if (!pick) return;
        setter(pick);
        $(inId).value = pick.name;
        hideAutocomplete(listId);
        try { $(inId).blur(); } catch (e) {}
      }));
    };

    const bindAC = (inId, listId, setter, ariaLabel) => {
      let tm = null;
      let listPointerAt = 0;
      const list = ensurePortalEl(listId, ariaLabel);
      const inp = $(inId);
      if (!inp) return;

      list.addEventListener('pointerdown', () => {
        listPointerAt = Date.now();
      }, { passive: true, signal: acSig });

      inp.addEventListener('focus', () => {
        kbDismissedEl = null;
        ensureInputVisibleInPane(inp);
        scheduleLayoutSync();
        if (!inp.value.trim()) {
          showSuggestionsMenu(inId, listId, setter);
        } else if (inp.value.trim().length >= 2) {
          inp.dispatchEvent(new Event('input'));
        }
      }, { signal: acSig });

      inp.addEventListener('input', () => {
        setter(null);
        const q = inp.value.trim();
        clearTimeout(tm);
        if (!q) { showSuggestionsMenu(inId, listId, setter); return; }
        if (q.length < 2) { hideAutocomplete(listId); return; }
        tm = setTimeout(async () => {
          const curInp = $(inId);
          if (!curInp || document.activeElement !== curInp || curInp.value.trim() !== q) return;
          const r = await fetch(`api/geocoding/search?q=${encodeURIComponent(q)}&limit=6`).then(x => x.json()).catch(() => ({ results: [] }));
          if (!$(inId) || document.activeElement !== $(inId) || $(inId).value.trim() !== q) return;
          const portal = $(listId);
          if (!portal) return;
          if (r && r.outside_service_area) {
            showPortalList(
              inId,
              listId,
              `<div class="it" style="cursor:default"><span class="pb-badge warn">Outside</span><span class="pb-ac-meta"><b>Outside Pune / PCMC</b><small>Only Pune &amp; Pimpri-Chinchwad locations are routed</small></span></div>`
            );
            return;
          }
          if (!r.results || !r.results.length) { hideAutocomplete(listId); return; }
          const html = r.results.map((it, i) => {
            const isM = it.kind === 'Metro Station';
            const cls = isM ? (String(it.subtitle || '').includes('Purple') ? 'metro-purple' : 'metro-aqua') : (it.kind === 'Bus Stop' ? 'bus' : 'place');
            const lbl = isM ? 'Metro' : (it.kind === 'Bus Stop' ? 'Stop' : 'Place');
            return `<div class="it" role="option" data-ac="${i}"><span class="pb-badge ${cls}">${lbl}</span><span class="pb-ac-meta"><b>${esc(it.name)}</b><small>${esc(it.subtitle || '')}</small></span></div>`;
          }).join('');
          showPortalList(inId, listId, html);
          portal.querySelectorAll('[data-ac]').forEach(el => el.addEventListener('click', ev => {
            ev.stopPropagation();
            const pick = r.results[+el.dataset.ac];
            if (!pick) return;
            setter(pick);
            UI.storage.addRecentPlace(pick);
            $(inId).value = pick.name;
            hideAutocomplete(listId);
            try { $(inId).blur(); } catch (e) {}
          }));
        }, 180);
      }, { signal: acSig });

      inp.addEventListener('keydown', ev => {
        if (ev.key === 'Escape') {
          const portal = $(listId);
          if (portal && portal.style.display !== 'none') {
            ev.stopPropagation();
          }
          hideAutocomplete(listId);
          try { inp.blur(); } catch (e) {}
        }
      }, { signal: acSig });

      inp.addEventListener('blur', () => {
        clearTimeout(tm);
        setTimeout(() => {
          if (document.activeElement === inp) return;
          if (Date.now() - listPointerAt < 280) return;
          hideAutocomplete(listId);
        }, 180);
      }, { signal: acSig });

      document.addEventListener('pointerdown', ev => {
        if (!ev.target.closest(`#${inId}`) && !ev.target.closest(`#${listId}`)) {
          hideAutocomplete(listId);
        }
      }, { passive: true, signal: acSig });
    };
    bindAC('jp-orig', 'jp-orig-ac', v => { jpOrig = v; }, 'Origin suggestions');
    bindAC('jp-dest', 'jp-dest-ac', v => { jpDest = v; }, 'Destination suggestions');

    $('jp-swap').addEventListener('click', () => {
      hideAllAutocompletes();
      const ov = $('jp-orig').value, dv = $('jp-dest').value;
      const oo = jpOrig, dd = jpDest;
      $('jp-orig').value = dv;
      $('jp-dest').value = ov;
      jpOrig = dd;
      jpDest = oo;
    });

    $('jp-run').addEventListener('click', runPlan);
  }

  function renderPlanResults() {
    const box = $('jp-results');
    if (!box) return;
    if (!lastJourneys.length) return;
    const badgeMap = UI.computeVerifiedBadges(lastJourneys);
    const engLbl = lastEngine === 'opentripplanner_2.11' ? 'OTP 2.11 + OSM Street' : 'GTFS Schedule Router';
    const isSaved = UI.storage.isJourneySaved(lastOriginMeta, lastDestMeta);

    let html = `<div class="pb-meta"><span>${lastJourneys.length} verified option${lastJourneys.length > 1 ? 's' : ''} · ${esc(engLbl)}</span><button type="button" id="jp-clear-map" class="pb-clr">Clear Map</button></div>`;
    if (lastRelaxation && lastRelaxation.note) {
      html += `<div class="pb-xfer-banner" style="margin:6px 0 8px;flex-wrap:wrap">${UI.iconSvg('alert', 14)}<span>${esc(lastRelaxation.note)}</span></div>`;
      html += renderSuggestedActions(lastRelaxation.actions);
    }
    html += lastJourneys.map((j, idx) =>
      UI.renderJourneyCard(j, idx, {
        badges: badgeMap[idx] || [],
        selected: idx === selectedJourneyIdx,
        expanded: expandedJourneys.has(idx),
        saved: isSaved,
      })
    ).join('');
    box.innerHTML = html;
    if (lastRelaxation && lastRelaxation.actions) wireSuggestedActions(box, lastRelaxation.actions);

    if ($('jp-clear-map')) {
      $('jp-clear-map').addEventListener('click', () => {
        selectedJourneyIdx = -1;
        clearJourneyLayers();
        box.querySelectorAll('.pb-itin').forEach(x => x.classList.remove('on'));
      });
    }

    const activateJourneyCard = (idx, toggleExpand = false) => {
      if (!lastJourneys[idx]) return;
      if (toggleExpand) {
        if (expandedJourneys.has(idx)) expandedJourneys.delete(idx);
        else expandedJourneys.add(idx);
      }
      selectedJourneyIdx = idx;
      renderPlanResults();
      highlightJourney(lastJourneys[idx], lastOriginMeta, lastDestMeta, { index: idx, sortBy: currentSort, source: 'planner' });
    };

    box.querySelectorAll('.pb-itin').forEach(card => {
      const idx = +card.dataset.jit;
      card.addEventListener('click', ev => {
        if (ev.target.closest('[data-j-expand]') || ev.target.closest('[data-j-save]')) return;
        activateJourneyCard(idx, false);
      });
    });

    box.querySelectorAll('[data-j-expand]').forEach(btn => {
      btn.addEventListener('click', ev => {
        ev.stopPropagation();
        activateJourneyCard(+btn.dataset.jExpand, true);
      });
    });

    box.querySelectorAll('[data-j-save]').forEach(btn => {
      btn.addEventListener('click', ev => {
        ev.stopPropagation();
        const idx = +btn.dataset.jSave;
        const j = lastJourneys[idx];
        if (!lastOriginMeta || !lastDestMeta) return;
        if (UI.storage.isJourneySaved(lastOriginMeta, lastDestMeta)) {
          const match = UI.storage.getSavedJourneys().find(x => x.origin.name === lastOriginMeta.name && x.destination.name === lastDestMeta.name);
          if (match) UI.storage.removeSavedJourney(match.id);
          UI.showToast('Removed from Saved Journeys');
        } else {
          const fareTxt = j && j.fare_status === 'VERIFIED' && j.total_fare_inr != null ? ` · ₹${j.total_fare_inr}` : '';
          UI.storage.saveJourneyTrip({
            label: `${lastOriginMeta.name} → ${lastDestMeta.name}`,
            origin: lastOriginMeta,
            destination: lastDestMeta,
            summary: j ? `${j.total_minutes} min${fareTxt}` : '',
          });
          UI.showToast('Journey saved to Saved tab');
        }
        renderPlanResults();
        if (currentTab === 'saved') renderSavedPane();
      });
    });
  }

  async function runPlan() {
    initPlannerPane();
    if (document.activeElement && (document.activeElement.id === 'jp-orig' || document.activeElement.id === 'jp-dest')) {
      document.activeElement.blur();
    }
    hideAllAutocompletes();
    if (planAbort) planAbort.abort();
    planAbort = new AbortController();
    const mySeq = ++planSeq;
    const sig = planAbort.signal;
    clearJourneyLayers();
    const box = $('jp-results');
    box.innerHTML = UI.renderSkeletonList(3);

    try {
      if (!jpOrig && $('jp-orig').value.trim()) {
        const r = await fetch(`api/geocoding/search?q=${encodeURIComponent($('jp-orig').value.trim())}&limit=1`, { signal: sig }).then(x => x.json()).catch(() => ({}));
        if (mySeq !== planSeq) return;
        if (r.outside_service_area) {
          box.innerHTML = UI.renderErrorState('Origin outside Pune region', 'Please select a location inside Pune or Pimpri-Chinchwad.');
          return;
        }
        if (r.results && r.results[0]) jpOrig = r.results[0];
      }
      if (!jpDest && $('jp-dest').value.trim()) {
        const r = await fetch(`api/geocoding/search?q=${encodeURIComponent($('jp-dest').value.trim())}&limit=1`, { signal: sig }).then(x => x.json()).catch(() => ({}));
        if (mySeq !== planSeq) return;
        if (r.outside_service_area) {
          box.innerHTML = UI.renderErrorState('Destination outside Pune region', 'Please select a location inside Pune or Pimpri-Chinchwad.');
          return;
        }
        if (r.results && r.results[0]) jpDest = r.results[0];
      }
      if (!jpOrig || !jpDest) {
        box.innerHTML = UI.renderErrorState('Enter origin & destination', 'Pick valid Pune / PCMC start and destination stops, stations, or landmarks.');
        return;
      }

      UI.storage.addRecentPlace(jpOrig);
      UI.storage.addRecentPlace(jpDest);

      const res = await fetch('api/journey/plan', {
        method: 'POST', headers: { 'content-type': 'application/json' },
        signal: sig,
        body: JSON.stringify({
          origin: { lat: jpOrig.lat, lon: jpOrig.lon, name: jpOrig.name },
          destination: { lat: jpDest.lat, lon: jpDest.lon, name: jpDest.name },
          departure_time: $('jp-time').value || undefined,
          arrive_by: arriveBy,
          max_walk_distance: +$('jp-walk').value,
          max_transfers: +$('jp-xfers').value,
          modes: Array.from(selectedModes),
          passenger_category: $('jp-pax').value,
          sort_by: currentSort,
        }),
      });
      if (mySeq !== planSeq) return;
      const d = await res.json();
      if (mySeq !== planSeq) return;
      const js = d.journeys || [];
      lastJourneys = js;
      lastEngine = d.routing_engine || '';
      lastRelaxation = d.constraint_relaxed
        ? { title: d.failure_title || '', note: d.relaxation_note || d.message || '', actions: d.suggested_actions || [] }
        : null;
      lastOriginMeta = jpOrig;
      lastDestMeta = jpDest;
      selectedJourneyIdx = js.length ? 0 : -1;
      expandedJourneys = new Set(js.length ? [0] : []);
      if ($('jp-sorts')) $('jp-sorts').style.display = js.length ? 'flex' : 'none';
      if (!js.length) {
        clearJourneyLayers();
        const errTitle = d.failure_title || 'No matching transit journeys';
        const errMsg = d.message || 'Try increasing walking limit, transfers, or enabling additional modes.';
        box.innerHTML = UI.renderEmptyState(errTitle, errMsg, 'plan') + renderSuggestedActions(d.suggested_actions);
        wireSuggestedActions(box, d.suggested_actions);
        return;
      }
      renderPlanResults();
      highlightJourney(js[0], jpOrig, jpDest, { index: 0, sortBy: currentSort, source: 'planner' });
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      if (mySeq !== planSeq) return;
      clearJourneyLayers();
      box.innerHTML = UI.renderErrorState('Planner temporarily unavailable', 'Unable to reach the routing backend. Please retry in a moment.');
    }
  }

  /* ── Dedicated Live Fleet Section (#pb-live-pane) ── */
  function formatIstTime(raw) {
    if (!raw) return 'Not available';
    try {
      const d = typeof raw === 'number' ? new Date(raw * 1000) : new Date(raw);
      if (isNaN(d.getTime())) return 'Not available';
      return d.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' }) + ' IST';
    } catch (e) { return 'Not available'; }
  }

  function renderLivePane() {
    const pane = $('pb-live-pane');
    if (!pane) return;
    const L = window.__PUNE_LIVE__;
    if (!L) {
      pane.innerHTML = UI.renderSkeletonList(2);
      return;
    }

    const st = String(L.getStatus() || 'offline').toLowerCase();
    const feed = L.getFeed() || {};
    const h = feed.health || {};
    const filts = L.getFilters();
    const isStale = st === 'stale';
    const isOffline = st === 'offline';

    const statusLabel = st === 'online' ? 'ONLINE — Live GPS flowing'
      : st === 'partial' ? 'ONLINE (PARTIAL) — Fresh GPS active'
      : st === 'delayed' ? 'DELAYED — Update slower than 3 min'
      : st === 'stale' ? 'STALE — Historical snapshot withheld'
      : 'OFFLINE — Live vehicle data unavailable';

    const freshN = h.fresh_vehicles != null ? h.fresh_vehicles : (feed.v ? feed.v.length : 0);
    const staleN = h.stale_vehicles != null ? h.stale_vehicles : 0;
    const matchedN = h.matched_vehicles != null ? h.matched_vehicles : (h.vehicles_matched != null ? h.vehicles_matched : 0);
    const delayedN = h.delayed_vehicles != null ? h.delayed_vehicles : 0;
    const lastGps = formatIstTime(h.last_gps_update || h.last_vehicle_timestamp || feed.upstream_t);

    const rows = [];
    const qNorm = liveFilterText.trim().toUpperCase().replace(/[^A-Z0-9]/g, '');
    if (filts.on && L.TRACK && L.TRACK.size) {
      for (const [reg, tr] of L.TRACK.entries()) {
        if (!L.passes(tr.v[6])) continue;
        const fl = tr.v[6] || '';
        const code = tr.v[1] || '';
        const sn = code ? L.busSn(tr) : (tr.v[8] || '');
        const f = code ? L.codeFeat(code) : null;
        const dest = f ? f.properties.destinatio : '';
        if (qNorm) {
          const hay = (reg + ' ' + sn + ' ' + dest).toUpperCase().replace(/[^A-Z0-9]/g, '');
          if (!hay.includes(qNorm)) continue;
        }
        rows.push({
          reg,
          sn,
          matched: !!code,
          ac: fl.includes('a'),
          dest,
          reported_route: tr.v[8] || '',
          freshnessLabel: fl.includes('s') ? 'Stale' : (fl.includes('u') ? 'Waiting' : 'Live'),
          ageLabel: L.ago(L.now() - tr.v[5]) + ' ago',
          fix: tr.v[5] || 0,
        });
      }
      rows.sort((a, b) => b.fix - a.fix);
    }

    const activeStd = !filts.off.includes('std');
    const activeAc = !filts.off.includes('ac');

    pane.innerHTML =
      `<div class="pb-live-banner ${esc(st)}">` +
      `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">` +
      `<strong style="font-size:13px">${esc(statusLabel)}</strong>` +
      `<label style="display:inline-flex;align-items:center;gap:6px;font-size:11.5px;font-weight:700;cursor:pointer"><input type="checkbox" id="lv-pane-master" ${filts.on ? 'checked' : ''}> Map Layer</label>` +
      `</div>` +
      `<div style="font-size:11.5px;color:var(--pb-text-2)">Provider: <b>${esc(h.provider || 'chartr_live_web')}</b> &middot; Updated: ${esc(lastGps)}</div>` +
      (isStale ? `<div><button type="button" id="lv-pane-stale-btn" class="pb-exp-btn">${filts.inspectStale ? 'Hide frozen vehicles' : 'Inspect frozen positions'}</button></div>` : '') +
      `</div>` +
      `<div class="pb-stat-grid">` +
      `<div class="pb-stat-card"><small>Fresh GPS Vehicles</small><b>${Number(freshN).toLocaleString('en-IN')}</b></div>` +
      `<div class="pb-stat-card"><small>Matched to Route</small><b>${Number(matchedN).toLocaleString('en-IN')}</b></div>` +
      `<div class="pb-stat-card"><small>Delayed Fixes</small><b>${Number(delayedN).toLocaleString('en-IN')}</b></div>` +
      `<div class="pb-stat-card"><small>Stale Withheld</small><b>${Number(staleN).toLocaleString('en-IN')}</b></div>` +
      `</div>` +
      `<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px">` +
      `<button type="button" class="pb-quick-chip" data-lv-grp="std" style="${activeStd ? 'background:var(--pb-success-soft);border-color:var(--pb-success);color:var(--pb-success)' : ''}">${UI.iconSvg('bus', 13)} Non-AC (${activeStd ? 'On' : 'Off'})</button>` +
      `<button type="button" class="pb-quick-chip" data-lv-grp="ac" style="${activeAc ? 'background:var(--pb-secondary-soft);border-color:var(--pb-secondary);color:var(--pb-secondary)' : ''}">AC (${activeAc ? 'On' : 'Off'})</button>` +
      `<button type="button" class="pb-quick-chip" id="lv-pane-nt" style="${filts.ng ? 'background:var(--pb-text);color:var(--pb-surface)' : ''}">${filts.ng ? 'Unassigned hidden' : 'Hide no-trip'}</button>` +
      `</div>` +
      `<div class="pb-loc-box" style="min-height:42px;margin-bottom:8px">` +
      `${UI.iconSvg('search', 16)}` +
      `<input id="lv-pane-search" class="pb-loc-in" value="${esc(liveFilterText)}" placeholder="Filter live buses by route (100, 115) or MH12…" aria-label="Search live buses by route or registration">` +
      `</div>` +
      (!filts.on ? UI.renderEmptyState('Live layer paused', 'Enable "Map Layer" above to resume live GPS vehicle tracking.', 'live')
        : (isOffline ? UI.renderErrorState('No live vehicles reporting', 'Live feed unavailable; static schedules & journey planner remain operational.')
        : (!rows.length ? UI.renderEmptyState('No matching live buses', 'Try clearing the route/registration filter or enabling Non-AC / AC buses.', 'bus')
        : `<div style="font-size:11px;font-weight:700;color:var(--pb-text-2);margin-bottom:4px">Showing ${Math.min(rows.length, 30)} of ${rows.length.toLocaleString('en-IN')} buses &middot; tap to track</div>` +
          `<div class="pb-vlist">${rows.slice(0, 30).map(v => UI.renderVehicleCard(v)).join('')}</div>`)));

    const master = $('lv-pane-master');
    if (master) master.addEventListener('change', () => { L.setOn(master.checked); renderLivePane(); });
    const staleBtn = $('lv-pane-stale-btn');
    if (staleBtn) staleBtn.addEventListener('click', () => { L.toggleInspectStale(); renderLivePane(); });
    pane.querySelectorAll('[data-lv-grp]').forEach(b => b.addEventListener('click', () => { L.toggleGroup(b.dataset.lvGrp); renderLivePane(); }));
    if ($('lv-pane-nt')) $('lv-pane-nt').addEventListener('click', () => { L.toggleNoTrip(); renderLivePane(); });

    const srch = $('lv-pane-search');
    if (srch) {
      srch.addEventListener('input', () => {
        liveFilterText = srch.value;
        renderLivePane();
        const freshEl = $('lv-pane-search');
        if (freshEl) { freshEl.focus(); freshEl.setSelectionRange(liveFilterText.length, liveFilterText.length); }
      });
    }

    pane.querySelectorAll('[data-live-reg]').forEach(btn => btn.addEventListener('click', () => {
      L.focusBus(btn.dataset.liveReg);
    }));
  }

  window.addEventListener('pune-live-update', () => {
    if (currentTab === 'live') renderLivePane();
  });

  /* ── Saved Journeys + Official Verified Fares (#pb-saved-pane) ── */
  function renderSavedPane() {
    const pane = $('pb-saved-pane');
    if (!pane) return;

    const topSwitch =
      `<div class="pb-seg2" role="tablist" aria-label="Saved and Official Fares">` +
      `<button type="button" id="sv-tab-trips" class="${savedSubTab === 'trips' ? 'on' : ''}" role="tab" aria-selected="${savedSubTab === 'trips'}">Saved Trips</button>` +
      `<button type="button" id="sv-tab-fares" class="${savedSubTab === 'fares' ? 'on' : ''}" role="tab" aria-selected="${savedSubTab === 'fares'}">Official Fares</button>` +
      `</div>` +
      `<div id="sv-body"></div>`;
    pane.innerHTML = topSwitch;

    $('sv-tab-trips').addEventListener('click', () => { savedSubTab = 'trips'; renderSavedPane(); });
    $('sv-tab-fares').addEventListener('click', () => { savedSubTab = 'fares'; renderSavedPane(); });

    if (savedSubTab === 'fares') {
      faresLoaded = false;
      loadFaresPane($('sv-body'));
      return;
    }

    const svBody = $('sv-body');
    const savedTrips = UI.storage.getSavedJourneys();
    const bookmarks = UI.storage.getSavedBookmarks();

    let html = `<div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--pb-text-2);margin-bottom:6px">Saved Journeys</div>`;
    if (!savedTrips.length) {
      html += UI.renderEmptyState('No saved journeys yet', 'Plan a trip and tap "Save" on any itinerary card to keep your daily commute one tap away.', 'saved');
    } else {
      html += savedTrips.map((st, idx) =>
        `<div class="pb-saved-card">` +
        `<div class="pb-saved-card-main"><b>${esc(st.label)}</b><small>${esc(st.origin.name)} → ${esc(st.destination.name)}${st.summary ? ` · ${esc(st.summary)}` : ''}</small></div>` +
        `<button type="button" class="pb-exp-btn" data-run-saved="${idx}">Plan</button>` +
        `<button type="button" class="pb-clr" data-del-saved="${esc(st.id)}" aria-label="Remove saved journey">${UI.iconSvg('trash', 13)}</button>` +
        `</div>`
      ).join('');
    }

    html += `<div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--pb-text-2);margin:14px 0 6px">Quick Commute Templates</div>`;
    html += SAVED_PRESETS.map((pr, idx) =>
      `<div class="pb-saved-card">` +
      `<div class="pb-saved-card-main"><b>${esc(pr.label)}</b><small>${esc(pr.subtitle)}</small></div>` +
      `<button type="button" class="pb-exp-btn" data-run-preset="${idx}">Try</button>` +
      `<button type="button" class="pb-save-btn" data-add-preset="${idx}">Save</button>` +
      `</div>`
    ).join('');

    if (bookmarks.length) {
      html += `<div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:var(--pb-text-2);margin:14px 0 6px">Bookmarked Routes &amp; Stops</div>`;
      html += bookmarks.map((bm, idx) =>
        `<div class="pb-saved-card">` +
        `<div class="pb-saved-card-main"><b>${esc(bm.name)}</b><small>${esc(bm.subtitle || bm.kind)}</small></div>` +
        `<button type="button" class="pb-exp-btn" data-open-bm="${idx}">View</button>` +
        `<button type="button" class="pb-clr" data-del-bm="${esc(bm.key)}" aria-label="Remove bookmark">${UI.iconSvg('trash', 13)}</button>` +
        `</div>`
      ).join('');
    }

    svBody.innerHTML = html;

    svBody.querySelectorAll('[data-run-saved]').forEach(b => b.addEventListener('click', () => {
      const st = savedTrips[+b.dataset.runSaved];
      if (!st) return;
      setPlannerOrigin(st.origin);
      setPlannerDest(st.destination);
      setTab('plan');
      runPlan();
    }));
    svBody.querySelectorAll('[data-del-saved]').forEach(b => b.addEventListener('click', () => {
      UI.storage.removeSavedJourney(b.dataset.delSaved);
      renderSavedPane();
    }));
    svBody.querySelectorAll('[data-run-preset]').forEach(b => b.addEventListener('click', () => {
      const pr = SAVED_PRESETS[+b.dataset.runPreset];
      if (!pr) return;
      setPlannerOrigin(pr.origin);
      setPlannerDest(pr.destination);
      setTab('plan');
      runPlan();
    }));
    svBody.querySelectorAll('[data-add-preset]').forEach(b => b.addEventListener('click', () => {
      const pr = SAVED_PRESETS[+b.dataset.addPreset];
      if (!pr) return;
      UI.storage.saveJourneyTrip({ label: pr.label, origin: pr.origin, destination: pr.destination });
      UI.showToast(`Saved "${pr.label}"`);
      renderSavedPane();
    }));
    svBody.querySelectorAll('[data-open-bm]').forEach(b => b.addEventListener('click', () => {
      const bm = bookmarks[+b.dataset.openBm];
      if (!bm || !window.__PUNE_APP__) return;
      if (bm.kind === 'route' && bm.routeName) window.__PUNE_APP__.selectRoute(bm.routeName);
      else if (bm.kind === 'stop' && bm.lat != null) {
        window.__PUNE_APP__.openStop({ type: 'Feature', geometry: { type: 'Point', coordinates: [bm.lon, bm.lat] }, properties: { 'Stop Name': bm.name, 'route name': '[]' } });
      }
    }));
    svBody.querySelectorAll('[data-del-bm]').forEach(b => b.addEventListener('click', () => {
      UI.storage.toggleSavedBookmark({ key: b.dataset.delBm });
      renderSavedPane();
    }));
  }

  async function loadFaresPane(targetEl) {
    const pane = targetEl || $('sv-body');
    if (!pane || faresLoaded) return;
    faresLoaded = true;
    pane.innerHTML = UI.renderSkeletonList(2);
    try {
      const [ov, metroMeta] = await Promise.all([
        fetch('api/fares').then(r => r.json()),
        fetch('api/metro/stations').then(r => r.json()).catch(() => ({ stations: [], schedule: {} })),
      ]);
      const stList = metroMeta.stations || [];
      const mOpts = stList.map(s => `<option value="${esc(s.code)}">${esc(s.name)} (${esc(s.line.split(' ')[0])})</option>`).join('');
      const mOptsEnd = stList.map((s, i) => `<option value="${esc(s.code)}" ${i === stList.length - 1 ? 'selected' : ''}>${esc(s.name)} (${esc(s.line.split(' ')[0])})</option>`).join('');

      pane.innerHTML =
        `<div class="pb-fare-box" style="margin-top:0"><b>Pune Metro Official Fare Calculator</b><br>` +
        `<small style="color:var(--muted)">06:00–23:00 daily · 6 min peak / 10 min off-peak · <a href="https://www.punemetrorail.org/fare_chart.aspx" target="_blank" rel="noopener" style="color:var(--pb-aqua);font-weight:700">punemetrorail.org</a></small>` +
        (stList.length ? `<div class="pb-row2" style="margin-top:8px"><select id="mf-from" class="pb-sel" aria-label="Metro origin station">${mOpts}</select><select id="mf-to" class="pb-sel" aria-label="Metro destination station">${mOptsEnd}</select></div><div class="pb-row2" style="margin-bottom:0"><select id="mf-type" class="pb-sel" aria-label="Metro ticket type"><option value="token">Token / QR Ticket</option><option value="ncmc">One Pune NCMC Card (-10%)</option></select><div id="mf-out" style="display:flex;align-items:center;font-weight:700;font-size:13px"></div></div>` : '') +
        `</div>` +
        `<div class="pb-fare-box"><b>Official PMPML Stage Fare Chart</b> (eff. ${esc(ov.effective_from)})<br><small style="color:var(--muted)">Verified ${esc(ov.verification_date)} from <a href="${esc(ov.sources.stage_table_press_note)}" target="_blank" rel="noopener" style="color:var(--red);font-weight:700">pmpml.org</a></small></div>` +
        `<select id="pb-fare-pax" class="pb-sel" style="width:100%" aria-label="Passenger category for PMPML fares"><option value="adult">Adult Single Ticket</option><option value="child">Child 3–12 yrs (50%)</option><option value="senior_citizen">Senior Citizen 60+ (50% eff. Nov 2026)</option><option value="student">Student Single Walk-up (Unverified)</option></select>` +
        `<div id="pb-fare-tbl"></div>` +
        `<div class="seclbl" style="margin:12px 0 6px;font-size:10.5px;font-weight:800;color:var(--muted);text-transform:uppercase">Official Passes</div>` +
        `<div class="wklist">` + (ov.passes || []).map(p => `<div class="it" style="padding:7px 10px;cursor:default"><span>${esc(p.name)}</span><b>₹${p.price_inr}</b></div>`).join('') + `</div>`;

      const updateMetroFare = async () => {
        if (!$('mf-from')) return;
        const r = await fetch(`api/metro/fares?from_station=${encodeURIComponent($('mf-from').value)}&to_station=${encodeURIComponent($('mf-to').value)}&ticket_type=${encodeURIComponent($('mf-type').value)}`).then(x => x.json()).catch(() => null);
        if ($('mf-out') && r) {
          $('mf-out').innerHTML = r.verified
            ? `<span class="pb-fare-pill">₹${r.fare_inr} INR</span>`
            : `<span class="pb-fare-pill warn">${esc(r.status)}</span>`;
        }
      };
      if ($('mf-from')) {
        $('mf-from').addEventListener('change', updateMetroFare);
        $('mf-to').addEventListener('change', updateMetroFare);
        $('mf-type').addEventListener('change', updateMetroFare);
        updateMetroFare();
      }

      const renderStages = async pax => {
        const st = await fetch(`api/fares/stages?passenger_category=${encodeURIComponent(pax)}`).then(r => r.json());
        const tbl = st.stages && st.stages.length
          ? `<div class="wklist" style="margin-top:8px">` + st.stages.map(s =>
              `<div class="it" style="padding:6px 10px;cursor:default"><span>Stage ${s.stage} · ${s.min_km}–${s.max_km} km</span><b>₹${s.applicable_fare}</b></div>`
            ).join('') + `</div>`
          : `<div class="pb-fare-box"><span class="pb-fare-pill warn">${esc(st.status)}</span> ${esc(st.note)}</div>`;
        $('pb-fare-tbl').innerHTML = tbl;
      };
      $('pb-fare-pax').addEventListener('change', e => renderStages(e.target.value));
      renderStages('adult');
    } catch (e) {
      pane.innerHTML = UI.renderErrorState('Fares unavailable', 'Unable to load verified tariff tables right now.');
    }
  }

  window.__PUNE_FEATURES__ = {
    setTab,
    openPlaceCard,
    highlightJourney,
    clearJourneyLayers,
    hasActiveJourney: () => Boolean(activeSelectedRoute),
    getActiveJourney: () => activeSelectedRoute,
    getActiveMarkerCount: () => placeMarkers.length,
    syncLayoutMetrics,
    getMap,
    openFares: () => setTab('saved', { subtab: 'fares' }),
  };

  /* ── Google Maps-Style Layer Selector Controller (DEFAULT / SATELLITE / TRANSIT / TRAFFIC) ── */
  const STYLE_LABELS = {
    default: 'Default map',
    satellite: 'Satellite imagery',
    transit: 'Transit network',
    traffic: 'Traffic & corridor speeds',
  };
  function syncStyleCards(styleKey) {
    document.querySelectorAll('[data-map-style]').forEach(btn => {
      const active = btn.dataset.mapStyle === styleKey;
      btn.classList.toggle('on', active);
      btn.setAttribute('aria-checked', String(active));
    });
  }
  document.querySelectorAll('[data-map-style]').forEach(btn => {
    btn.addEventListener('click', e => {
      e.stopPropagation();
      const targetStyle = btn.dataset.mapStyle;
      if (!targetStyle || !window.__PUNE_APP__ || !window.__PUNE_APP__.setMapStyle) return;
      syncStyleCards(targetStyle);
      window.__PUNE_APP__.setMapStyle(targetStyle);
      if (window.__PUNE_TRAFFIC__ && window.__PUNE_TRAFFIC__.setOn) {
        window.__PUNE_TRAFFIC__.setOn(targetStyle === 'traffic');
      }
      if (UI && UI.showToast) UI.showToast(`Map type: ${STYLE_LABELS[targetStyle] || targetStyle}`);
    });
  });
  window.addEventListener('pune-map-style-selected', ev => {
    if (ev && ev.detail && ev.detail.style) syncStyleCards(ev.detail.style);
  });
  if (window.__PUNE_APP__ && window.__PUNE_APP__.getMapStyle) {
    syncStyleCards(window.__PUNE_APP__.getMapStyle());
  }

  /* Boot: Plan is always default landing section; open docked panel cleanly on desktop & mobile */
  syncNavChrome();
  setTab('plan');
})();
