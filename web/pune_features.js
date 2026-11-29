/* PuneBus feature modules:
   - Intelligent Pune Place Search + Nearest PMPML Stops + Pedestrian Walk Paths
   - Origin-to-Destination Bus + Walk Journey Planner (GTFS scheduled legs + official fares)
   - Official Verified PMPML 11-Stage Tariff Calculator & Passes Panel
   Integrates cleanly into mtc-bus-map chrome without altering MapLibre/WebGL live bus loop. */
'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s || '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  let placeMarkers = [];
  const clearPlaceOverlays = () => {
    placeMarkers.forEach(m => m.remove());
    placeMarkers = [];
    if (window.map && map.getSource('pb-walk')) {
      map.getSource('pb-walk').setData({ type: 'FeatureCollection', features: [] });
    }
  };

  const ensureWalkLayer = () => {
    if (!window.map || !map.isStyleLoaded || map.getSource('pb-walk')) return;
    try {
      map.addSource('pb-walk', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
      map.addLayer({
        id: 'pb-walk-line',
        type: 'line',
        source: 'pb-walk',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#2563eb', 'line-width': 3.5, 'line-dasharray': [1.6, 1.8], 'line-opacity': 0.9 },
      });
    } catch (e) {}
  };
  if (window.map) map.on('style.load', ensureWalkLayer);

  if ($('card-close')) $('card-close').addEventListener('click', clearPlaceOverlays);

  /* ── Panel Tab Switching (Explore / Journey / Fares) ── */
  const setTab = tabName => {
    document.querySelectorAll('.pb-tab').forEach(b => b.classList.toggle('on', b.dataset.tab === tabName));
    const panes = { explore: 'results', plan: 'pb-plan-pane', fares: 'pb-fares-pane' };
    Object.entries(panes).forEach(([k, id]) => {
      const el = $(id);
      if (el) el.classList.toggle('on', k === tabName);
    });
    if ($('pb-search-hdr')) $('pb-search-hdr').style.display = tabName === 'explore' ? '' : 'none';
    if ($('plan-fab')) $('plan-fab').classList.toggle('on', tabName === 'plan');
    if (tabName === 'fares') loadFaresPane();
    if (tabName === 'plan') initPlannerPane();
  };

  document.querySelectorAll('.pb-tab').forEach(btn => {
    btn.addEventListener('click', e => { e.stopPropagation(); setTab(btn.dataset.tab); });
  });

  if ($('plan-fab')) {
    $('plan-fab').addEventListener('click', e => {
      e.stopPropagation();
      if (window.__PUNE_APP__) window.__PUNE_APP__.setSearch(true);
      else document.body.classList.add('search-open');
      setTab('plan');
    });
  }

  /* ── Intelligent Place Search inside #results ── */
  let geoTimer = null;
  let lastGeoQuery = '';
  window.addEventListener('pune-search-input', ev => {
    const q = (ev.detail && ev.detail.query) || '';
    lastGeoQuery = q;
    clearTimeout(geoTimer);
    if (q.length < 3) return;
    geoTimer = setTimeout(async () => {
      try {
        const res = await fetch(`api/geocoding/search?q=${encodeURIComponent(q)}&limit=6`);
        if (!res.ok || lastGeoQuery !== q) return;
        const data = await res.json();
        const places = (data && data.results) || [];
        if (!places.length) return;
        const box = $('results');
        if (!box) return;
        const oldGrp = box.querySelector('[data-pb-places]');
        if (oldGrp) oldGrp.remove();
        const noMatch = box.querySelector('.hint');
        if (noMatch) noMatch.remove();

        const wrap = document.createElement('div');
        wrap.dataset.pbPlaces = '1';
        wrap.innerHTML = `<div class="grp">Places (Pune)</div>` + places.map((p, idx) =>
          `<div class="it" data-place-idx="${idx}">` +
          `<svg width="15" height="15" viewBox="0 0 24 24" style="color:#2563eb;flex:0 0 auto" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>` +
          `<span><b>${esc(p.name)}</b><div class="sub">${esc(p.subtitle || p.kind || 'Pune')}</div></span></div>`
        ).join('');
        box.appendChild(wrap);
        wrap.querySelectorAll('[data-place-idx]').forEach(el => {
          el.addEventListener('click', () => openPlaceCard(places[+el.dataset.placeIdx]));
        });
      } catch (e) {}
    }, 240);
  });

  async function openPlaceCard(place) {
    if (!place) return;
    ensureWalkLayer();
    clearPlaceOverlays();
    const pm = new maplibregl.Marker({ element: BUSMAP.pinEl('#2563eb', 1.0), anchor: 'bottom' })
      .setLngLat([place.lon, place.lat]).addTo(map);
    placeMarkers.push(pm);
    if (window.__PUNE_APP__) window.__PUNE_APP__.showCard();

    $('card-title').innerHTML = `<span class="ttl"><span>${esc(place.name)}</span></span>`;
    $('card-sub').innerHTML = `${esc(place.subtitle || 'Pune destination')} &middot; ${place.lat.toFixed(4)}, ${place.lon.toFixed(4)}`;
    $('card-body').innerHTML = `<div class="lv-note">Finding nearby PMPML bus stops &amp; walking routes…</div>`;

    try {
      const r = await fetch(`api/places/nearby-stops?lat=${place.lat}&lon=${place.lon}&limit=8`);
      const d = await r.json();
      const stops = d.stops || [];
      const routes = d.suitable_routes || [];
      const walkFeats = stops.slice(0, 4).filter(s => s.walk_coords && s.walk_coords.length >= 2).map(s => ({
        type: 'Feature', geometry: { type: 'LineString', coordinates: s.walk_coords }, properties: {},
      }));
      if (map.getSource('pb-walk')) map.getSource('pb-walk').setData({ type: 'FeatureCollection', features: walkFeats });

      const b = new maplibregl.LngLatBounds([place.lon, place.lat], [place.lon, place.lat]);
      stops.slice(0, 4).forEach(s => {
        b.extend([s.lon, s.lat]);
        const sm = new maplibregl.Marker({ element: BUSMAP.pinEl('#f01b48', 0.8), anchor: 'bottom' }).setLngLat([s.lon, s.lat]).addTo(map);
        placeMarkers.push(sm);
      });
      map.fitBounds(b, { padding: BUSMAP.fitPad(), maxZoom: 15.5, duration: 750 });

      const basisLbl = stops[0] && stops[0].walking_basis === 'osrm_foot' ? 'OSRM footpath' : 'Approx. walk (straight-line ×1.28)';
      let html = `<div style="margin-bottom:8px"><button class="pb-go" id="pb-plan-to-here" style="padding:7px 10px;font-size:12px">Plan a PMPML bus trip here</button></div>`;
      html += `<div class="seclbl">Nearest PMPML stops (${d.radius_used_m || 500} m radius · ${basisLbl})</div>`;
      if (!stops.length) {
        html += `<div class="lv-note">No PMPML stops found within 2 km of this location.</div>`;
      } else {
        html += `<div class="wklist">` + stops.map((s, idx) =>
          `<div class="it" data-nst="${idx}">` +
          `<span><b>${esc(s.stop_name)}</b><br><small style="color:var(--muted)">${(s.routes || []).slice(0, 6).map(x => esc(x.short_name)).join(', ') || 'No routes'}</small></span>` +
          `<span class="wkmeta">${s.walk_m} m · ${s.walk_min} min</span></div>`
        ).join('') + `</div>`;
      }
      if (routes.length) {
        html += `<div class="seclbl">Ranked suitable PMPML routes</div><div class="pillwrap">` +
          routes.slice(0, 14).map(rt => `<span class="service-tag" data-prt="${esc(rt.short_name)}" title="Board at ${esc(rt.nearest_stop)} (${rt.walk_min} min walk)">${esc(rt.short_name)}</span>`).join('') +
          `</div>`;
      }
      $('card-body').innerHTML = html;
      $('pb-plan-to-here').addEventListener('click', () => {
        if (window.__PUNE_APP__) window.__PUNE_APP__.setSearch(true);
        setTab('plan');
        initPlannerPane();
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
      $('card-body').innerHTML = `<div class="lv-note">Unable to query nearby PMPML stops.</div>`;
    }
  }

  /* ── Verified Route Card Fare Banner + Stop-to-Stop Fare Calculator ── */
  window.addEventListener('pune-route-selected', async ev => {
    const { e } = ev.detail || {};
    const box = $('pb-route-fare');
    if (!box || !e) return;
    box.innerHTML = `<div class="pb-fare-box">Checking official PMPML tariff…</div>`;
    try {
      const r = await fetch(`api/fares/route/${encodeURIComponent(e.code)}`);
      if (!r.ok) { box.innerHTML = ''; return; }
      const d = await r.json();
      const verified = d.status === 'VERIFIED' && d.min_fare != null;
      const badge = verified
        ? `<span class="pb-fare-pill">Verified Ticket: ₹${d.min_fare}–₹${d.max_fare}</span>`
        : `<span class="pb-fare-pill warn">${esc(d.status)}: Confirm with PMPML</span>`;
      const stops = (((window.__PUNE_APP__ && window.__PUNE_APP__.ROUTE_IDX && e.code) ? null : null) || []);
      box.innerHTML =
        `<div class="pb-fare-box">` +
        `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">${badge}<span style="color:var(--muted);font-size:11.5px">${d.km || '?'} km · eff. 2025-06-01</span></div>` +
        `<div style="font-size:11px;color:var(--muted);margin-top:4px">${esc(d.note)} <a href="${esc(d.source_url)}" target="_blank" rel="noopener" style="color:var(--red);font-weight:600">pmpml.org PDF</a></div>` +
        (verified ? `<div id="pb-seg-calc" style="margin-top:7px"><button class="lv-btn" id="pb-calc-toggle" style="margin:0;padding:4px 9px;font-size:11.5px">Calculate stop-to-stop fare</button><div id="pb-calc-form" style="display:none;margin-top:7px"></div></div>` : '') +
        `</div>`;

      const toggleBtn = $('pb-calc-toggle');
      if (toggleBtn) {
        toggleBtn.addEventListener('click', async () => {
          const cf = $('pb-calc-form');
          if (!cf) return;
          if (cf.style.display !== 'none') { cf.style.display = 'none'; return; }
          const rs = await fetch(`data/route_stops.json?v=20261129`).then(x => x.json()).catch(() => ({}));
          const sList = (rs[e.code] && rs[e.code].d && rs[e.code].d[0] && rs[e.code].d[0].s) || [];
          if (sList.length < 2) { cf.style.display = 'block'; cf.innerHTML = '<div class="lv-note">Ordered stop list unavailable.</div>'; return; }
          const opts = sList.map((s, idx) => `<option value="${esc(s[0])}">${idx + 1}. ${esc(s[1])}</option>`).join('');
          const optsEnd = sList.map((s, idx) => `<option value="${esc(s[0])}" ${idx === sList.length - 1 ? 'selected' : ''}>${idx + 1}. ${esc(s[1])}</option>`).join('');
          cf.style.display = 'block';
          cf.innerHTML =
            `<div class="pb-row2"><select id="fc-board" class="pb-sel">${opts}</select><select id="fc-alight" class="pb-sel">${optsEnd}</select></div>` +
            `<div class="pb-row2"><select id="fc-pax" class="pb-sel"><option value="adult">Adult</option><option value="child">Child (3–12 yrs · 50%)</option><option value="senior_citizen">Senior 60+ (50% eff. Nov 2026)</option><option value="student">Student Walk-Up (Pass only)</option></select><button id="fc-run" class="pb-go" style="padding:6px 8px;font-size:12px">Get Fare</button></div>` +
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
    } catch (err) {
      box.innerHTML = '';
    }
  });

  /* ── Origin-to-Destination Journey Planner ── */
  let plannerReady = false;
  let jpOrig = null, jpDest = null;

  const setPlannerDest = place => {
    jpDest = place;
    if ($('jp-dest')) $('jp-dest').value = place.name;
  };

  function initPlannerPane() {
    if (plannerReady) return;
    plannerReady = true;
    const pane = $('pb-plan-pane');
    if (!pane) return;
    pane.innerHTML =
      `<div class="pb-field"><label>From (Origin)</label><input id="jp-orig" class="pb-in" placeholder="e.g. Swargate, Shivajinagar…" autocomplete="off"><div id="jp-orig-ac" class="pb-aclist" style="display:none"></div></div>` +
      `<div style="display:flex;justify-content:flex-end;margin:-4px 0 4px"><button id="jp-swap" class="lv-btn" style="margin:0;padding:3px 9px;font-size:11px">⇅ Swap</button></div>` +
      `<div class="pb-field"><label>To (Destination)</label><input id="jp-dest" class="pb-in" placeholder="e.g. Infosys, Hexaware, Airport…" autocomplete="off"><div id="jp-dest-ac" class="pb-aclist" style="display:none"></div></div>` +
      `<div class="pb-row2"><select id="jp-pax" class="pb-sel"><option value="adult">Adult Fare</option><option value="child">Child 50%</option><option value="senior_citizen">Senior 60+ (50%)</option><option value="student">Student (Pass Only)</option></select>` +
      `<select id="jp-sort" class="pb-sel"><option value="fastest">Fastest</option><option value="least_walking">Least walking</option><option value="fewest_transfers">Fewest transfers</option><option value="cheapest">Cheapest fare</option></select></div>` +
      `<div class="pb-row2"><input id="jp-time" class="pb-in" type="time" value="09:00" title="Departure time (IST)"><select id="jp-walk" class="pb-sel"><option value="800">Walk ≤ 800 m</option><option value="1200" selected>Walk ≤ 1.2 km</option><option value="1800">Walk ≤ 1.8 km</option></select></div>` +
      `<button id="jp-run" class="pb-go">Find PMPML Routes</button>` +
      `<div id="jp-results" style="margin-top:10px"></div>`;

    const bindAC = (inId, listId, setter) => {
      let tm = null;
      $(inId).addEventListener('input', () => {
        setter(null);
        const q = $(inId).value.trim();
        clearTimeout(tm);
        if (q.length < 2) { $(listId).style.display = 'none'; return; }
        tm = setTimeout(async () => {
          const r = await fetch(`api/geocoding/search?q=${encodeURIComponent(q)}&limit=5`).then(x => x.json()).catch(() => ({ results: [] }));
          const list = $(listId);
          if (!r.results || !r.results.length) { list.style.display = 'none'; return; }
          list.style.display = 'block';
          list.innerHTML = r.results.map((it, i) => `<div class="it" data-ac="${i}"><b>${esc(it.name)}</b><br><small style="color:var(--muted)">${esc(it.subtitle || '')}</small></div>`).join('');
          list.querySelectorAll('[data-ac]').forEach(el => el.addEventListener('click', () => {
            const pick = r.results[+el.dataset.ac];
            setter(pick);
            $(inId).value = pick.name;
            list.style.display = 'none';
          }));
        }, 200);
      });
    };
    bindAC('jp-orig', 'jp-orig-ac', v => { jpOrig = v; });
    bindAC('jp-dest', 'jp-dest-ac', v => { jpDest = v; });

    $('jp-swap').addEventListener('click', () => {
      const ov = $('jp-orig').value, dv = $('jp-dest').value;
      const oo = jpOrig, dd = jpDest;
      $('jp-orig').value = dv; $('jp-dest').value = ov;
      jpOrig = dd; jpDest = oo;
    });

    $('jp-run').addEventListener('click', async () => {
      const box = $('jp-results');
      box.innerHTML = `<div class="lv-note">Planning route across PMPML timetable…</div>`;
      if (!jpOrig && $('jp-orig').value.trim()) {
        const r = await fetch(`api/geocoding/search?q=${encodeURIComponent($('jp-orig').value.trim())}&limit=1`).then(x => x.json()).catch(() => ({}));
        if (r.results && r.results[0]) jpOrig = r.results[0];
      }
      if (!jpDest && $('jp-dest').value.trim()) {
        const r = await fetch(`api/geocoding/search?q=${encodeURIComponent($('jp-dest').value.trim())}&limit=1`).then(x => x.json()).catch(() => ({}));
        if (r.results && r.results[0]) jpDest = r.results[0];
      }
      if (!jpOrig || !jpDest) {
        box.innerHTML = `<div class="lv-note" style="color:var(--red)">Select both origin and destination locations in Pune.</div>`;
        return;
      }
      const res = await fetch('api/journey/plan', {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          origin: { lat: jpOrig.lat, lon: jpOrig.lon, name: jpOrig.name },
          destination: { lat: jpDest.lat, lon: jpDest.lon, name: jpDest.name },
          departure_time: $('jp-time').value || undefined,
          max_walk_distance: +$('jp-walk').value,
          passenger_category: $('jp-pax').value,
          sort_by: $('jp-sort').value,
        }),
      });
      const d = await res.json();
      const js = d.journeys || [];
      if (!js.length) {
        box.innerHTML = `<div class="lv-note">${esc(d.message || 'No matching journeys found.')}</div>`;
        return;
      }
      box.innerHTML = js.map((j, idx) => {
        const fareLbl = j.fare_status === 'VERIFIED' && j.total_fare_inr != null
          ? `<span class="pb-fare-pill">₹${j.total_fare_inr}</span>`
          : `<span class="pb-fare-pill warn">${esc(j.fare_status)}</span>`;
        const legHtml = j.legs.map(l => {
          if (l.mode === 'WALK') {
            const wb = l.walking_basis === 'osrm_foot' ? '' : ' (approx)';
            return `<div style="font-size:11.5px;color:var(--muted);padding:2px 0">Walk ${l.distance_m} m${wb} · ${l.duration_min} min → ${esc(l.to_name)}</div>`;
          }
          const lf = l.fare && l.fare.status === 'VERIFIED' ? `₹${l.fare.fare}` : (l.fare ? l.fare.status : '');
          return `<div style="font-size:12px;padding:3px 0"><span class="service-tag" style="font-size:10.5px;padding:1px 6px">${esc(l.short_name)}</span> <b>${esc(l.from_name)}</b> → <b>${esc(l.to_name)}</b><br><small style="color:var(--muted)">${l.dep_hhmm}–${l.arr_hhmm} (${l.duration_min} min, ${l.stops_count} stops, ${l.distance_km} km, ${lf}) <span class="pb-eta-tag">SCHEDULED</span></small></div>`;
        }).join('');
        return `<div class="pb-itin" data-jit="${idx}"><div class="pb-itin-top"><span>${j.total_minutes} min · ${j.transfers === 0 ? 'Direct' : j.transfers + ' transfer'} · ${j.walk_meters} m walk</span>${fareLbl}</div>${legHtml}${j.pass_recommendation ? `<div style="font-size:10.5px;color:#14607f;margin-top:3px">${esc(j.pass_recommendation)}</div>` : ''}</div>`;
      }).join('');

      box.querySelectorAll('[data-jit]').forEach(el => el.addEventListener('click', () => {
        box.querySelectorAll('.pb-itin').forEach(x => x.classList.remove('on'));
        el.classList.add('on');
        highlightJourney(js[+el.dataset.jit], jpOrig, jpDest);
      }));
      if (js[0]) {
        box.querySelector('[data-jit="0"]').classList.add('on');
        highlightJourney(js[0], jpOrig, jpDest);
      }
    });
  }

  function highlightJourney(j, o, d) {
    ensureWalkLayer();
    clearPlaceOverlays();
    const walkFeats = j.legs.filter(l => l.mode === 'WALK' && l.coords && l.coords.length >= 2)
      .map(l => ({ type: 'Feature', geometry: { type: 'LineString', coordinates: l.coords }, properties: {} }));
    if (map.getSource('pb-walk')) map.getSource('pb-walk').setData({ type: 'FeatureCollection', features: walkFeats });
    const b = new maplibregl.LngLatBounds([o.lon, o.lat], [d.lon, d.lat]);
    b.extend([o.lon, o.lat]); b.extend([d.lon, d.lat]);
    placeMarkers.push(new maplibregl.Marker({ element: BUSMAP.pinEl('#16a34a', 1), anchor: 'bottom' }).setLngLat([o.lon, o.lat]).addTo(map));
    placeMarkers.push(new maplibregl.Marker({ element: BUSMAP.pinEl('#2563eb', 1), anchor: 'bottom' }).setLngLat([d.lon, d.lat]).addTo(map));
    const firstBus = j.legs.find(l => l.mode === 'BUS');
    if (firstBus && window.__PUNE_APP__ && window.__PUNE_APP__.ROUTE_IDX && window.__PUNE_APP__.ROUTE_IDX[firstBus.short_name]) {
      window.__PUNE_APP__.selectRoute(firstBus.short_name, firstBus.route_id);
    }
    map.fitBounds(b, { padding: BUSMAP.fitPad(), maxZoom: 14.5, duration: 750 });
  }

  /* ── Official Verified Fares Reference Tab ── */
  let faresLoaded = false;
  async function loadFaresPane() {
    if (faresLoaded) return;
    faresLoaded = true;
    const pane = $('pb-fares-pane');
    if (!pane) return;
    pane.innerHTML = `<div class="lv-note">Loading verified PMPML tariff tables…</div>`;
    try {
      const ov = await fetch('api/fares').then(r => r.json());
      const renderStages = async pax => {
        const st = await fetch(`api/fares/stages?passenger_category=${encodeURIComponent(pax)}`).then(r => r.json());
        const tbl = st.stages && st.stages.length
          ? `<div class="wklist" style="margin-top:6px">` + st.stages.map(s =>
              `<div class="it" style="padding:5px 9px;cursor:default"><span>Stage ${s.stage} · ${s.min_km}–${s.max_km} km</span><b>₹${s.applicable_fare}</b></div>`
            ).join('') + `</div>`
          : `<div class="pb-fare-box"><span class="pb-fare-pill warn">${esc(st.status)}</span> ${esc(st.note)}</div>`;
        $('pb-fare-tbl').innerHTML = tbl;
      };
      pane.innerHTML =
        `<div class="pb-fare-box" style="margin-top:0"><b>Official PMPML Fare Chart</b> (eff. ${esc(ov.effective_from)})<br><small style="color:var(--muted)">Verified ${esc(ov.verification_date)} from <a href="${esc(ov.sources.stage_table_press_note)}" target="_blank" rel="noopener" style="color:var(--red);font-weight:600">pmpml.org</a></small></div>` +
        `<select id="pb-fare-pax" class="pb-sel"><option value="adult">Adult Single Ticket</option><option value="child">Child 3–12 yrs (50%)</option><option value="senior_citizen">Senior Citizen 60+ (50% eff. Nov 2026)</option><option value="student">Student Single Walk-up (Unverified)</option></select>` +
        `<div id="pb-fare-tbl"></div>` +
        `<div class="seclbl" style="margin:10px 0 4px;font-size:10px;font-weight:700;color:var(--muted);text-transform:uppercase">Official Passes</div>` +
        `<div class="wklist">` + (ov.passes || []).map(p => `<div class="it" style="padding:6px 9px;cursor:default"><span>${esc(p.name)}</span><b>₹${p.price_inr}</b></div>`).join('') + `</div>`;
      $('pb-fare-pax').addEventListener('change', e => renderStages(e.target.value));
      renderStages('adult');
    } catch (e) {
      pane.innerHTML = `<div class="lv-note">Unable to load verified fares.</div>`;
    }
  }
})();
