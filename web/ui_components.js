/* PuneBus Design System — Reusable Consumer UI Components
   Exposes window.PBUIComponents shared by Plan, Explore, Live, Saved, AI Assistant, and Map cards. */
'use strict';

window.PBUIComponents = (() => {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  const ICON = {
    plan: '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
    explore: '<path d="M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.212-2.106a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z"/><path d="M15 5.764v15"/><path d="M9 3.236v15"/>',
    search: '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.5" y2="16.5"/>',
    live: '<path d="M4.9 16.1C1 12.2 1 5.8 4.9 1.9"/><path d="M7.8 4.7a6.14 6.14 0 0 0-.8 7.5"/><circle cx="12" cy="9" r="2"/><path d="M16.2 4.8c2 2 2.26 5.11.8 7.47"/><path d="M19.1 1.9a9.96 9.96 0 0 1 0 14.1"/><path d="M9.5 18h5"/><path d="m8 22 4-11 4 11"/>',
    saved: '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/>',
    ai: '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/><path d="M20 3v4"/><path d="M22 5h-4"/><path d="M4 17v2"/><path d="M5 18H3"/>',
    bus: '<path d="M8 6v6M15 6v6M2 12h19.6M18 18h3s.5-1.7.8-2.8c.1-.4.2-.8.2-1.2 0-.4-.1-.8-.2-1.2l-1.4-5C20.1 6.8 19.1 6 18 6H4a2 2 0 0 0-2 2v10h3"/><circle cx="7" cy="18" r="2"/><path d="M9 18h5"/><circle cx="16" cy="18" r="2"/>',
    metro: '<rect x="5" y="3" width="14" height="13" rx="4"/><path d="M8 3.2V6a4 4 0 0 0 8 0V3.2"/><path d="M9 12h.01M15 12h.01M7.5 16 5.5 21M16.5 16l2 5"/>',
    walk: '<circle cx="13" cy="4.5" r="1.5"/><path d="m10 21 2-6-3-3 1.5-4 3.5 2 2 3"/><path d="m14 15 3 6"/><path d="M8 10.5 6 14"/>',
    swap: '<path d="m17 3 4 4-4 4"/><path d="M21 7H9"/><path d="m7 21-4-4 4-4"/><path d="M3 17h12"/>',
    gps: '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.2" fill="currentColor"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    sliders: '<line x1="4" y1="6" x2="20" y2="6"/><line x1="4" y1="12" x2="20" y2="12"/><line x1="4" y1="18" x2="20" y2="18"/><circle cx="8" cy="6" r="2" fill="currentColor"/><circle cx="16" cy="12" r="2" fill="currentColor"/><circle cx="10" cy="18" r="2" fill="currentColor"/>',
    chev: '<polyline points="6 9 12 15 18 9"/>',
    xfer: '<path d="m16 3 4 4-4 4"/><path d="M20 7H4"/><path d="m8 21-4-4 4-4"/><path d="M4 17h16"/>',
    pin: '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="2.8"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    trash: '<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/>',
    rupee: '<path d="M6 3h12M6 8h12M14 3a5 5 0 0 1 0 10H6l8 8"/>',
    alert: '<circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>',
  };

  function iconSvg(name, size = 16) {
    return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[name] || ''}</svg>`;
  }

  /* ── Storage Helpers (Recent Places, Saved Journeys, Saved Stops/Routes) ── */
  const KEYS = {
    recents: 'pbRecentPlaces_v1',
    savedJourneys: 'pbSavedJourneys_v1',
    savedBookmarks: 'pbSavedBookmarks_v1',
  };

  function readJSON(k, fallback) {
    try {
      const raw = localStorage.getItem(k);
      return raw ? JSON.parse(raw) : fallback;
    } catch (e) { return fallback; }
  }
  function writeJSON(k, val) {
    try { localStorage.setItem(k, JSON.stringify(val)); } catch (e) {}
  }

  function addRecentPlace(place) {
    if (!place || !place.name || place.lat == null || place.lon == null) return;
    const list = readJSON(KEYS.recents, []).filter(x => x.name !== place.name);
    list.unshift({ name: place.name, lat: place.lat, lon: place.lon, kind: place.kind || 'Place', subtitle: place.subtitle || '' });
    writeJSON(KEYS.recents, list.slice(0, 6));
  }
  function getRecentPlaces() {
    return readJSON(KEYS.recents, []);
  }

  function getSavedJourneys() {
    return readJSON(KEYS.savedJourneys, []);
  }
  function saveJourneyTrip(item) {
    if (!item || !item.origin || !item.destination) return [];
    const key = `${item.origin.name}|${item.destination.name}`;
    const list = getSavedJourneys().filter(x => `${x.origin.name}|${x.destination.name}` !== key);
    list.unshift({
      id: item.id || `sj_${Date.now()}`,
      label: item.label || `${item.origin.name} → ${item.destination.name}`,
      origin: item.origin,
      destination: item.destination,
      summary: item.summary || '',
      savedAt: new Date().toISOString(),
    });
    const trimmed = list.slice(0, 20);
    writeJSON(KEYS.savedJourneys, trimmed);
    return trimmed;
  }
  function removeSavedJourney(id) {
    const list = getSavedJourneys().filter(x => x.id !== id);
    writeJSON(KEYS.savedJourneys, list);
    return list;
  }
  function isJourneySaved(o, d) {
    if (!o || !d) return false;
    return getSavedJourneys().some(x => x.origin.name === o.name && x.destination.name === d.name);
  }

  function getSavedBookmarks() {
    return readJSON(KEYS.savedBookmarks, []);
  }
  function toggleSavedBookmark(bm) {
    if (!bm || !bm.key) return { saved: false, list: getSavedBookmarks() };
    const list = getSavedBookmarks();
    const exists = list.some(x => x.key === bm.key);
    const next = exists ? list.filter(x => x.key !== bm.key) : [{ ...bm, savedAt: new Date().toISOString() }, ...list].slice(0, 25);
    writeJSON(KEYS.savedBookmarks, next);
    return { saved: !exists, list: next };
  }

  /* ── Shared Design System Renderers ── */
  function showToast(msg) {
    let t = document.getElementById('lv-toast');
    if (!t) {
      t = document.createElement('div');
      t.id = 'lv-toast';
      t.setAttribute('role', 'status');
      t.setAttribute('aria-live', 'polite');
      document.body.appendChild(t);
    }
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.remove('show'), 2400);
  }

  function renderAppHeader(sections, activeTab) {
    return `<div class="pb-hdr-left" style="display:flex;align-items:center;gap:12px;min-width:0">` +
      `<button type="button" class="pb-brand" id="pb-brand-btn" aria-label="PuneBus home, open Plan Trip">` +
      `<span class="pb-brand-mark">${iconSvg('bus', 19)}</span>` +
      `<span class="pb-brand-txt"><strong>PuneBus</strong><span>PMPML · Metro · Walk</span></span>` +
      `</button>` +
      `<nav class="pb-nav-desk" aria-label="Primary sections">` +
      `<span class="pb-nav-indicator" aria-hidden="true"></span>` +
      sections.map(s => `<button type="button" class="pb-nav-btn${s.id === activeTab ? ' on' : ''}" data-pb-nav="${esc(s.id)}" data-tip="${esc(s.tooltip || s.heading || s.label)}" aria-current="${s.id === activeTab ? 'page' : 'false'}">${iconSvg(s.icon, 16)}<span>${esc(s.label)}</span></button>`).join('') +
      `</nav></div>` +
      `<div class="pb-hdr-right">` +
      `<div id="pb-header-live"></div>` +
      `<button type="button" class="pb-hdr-icon" id="pb-theme-btn" title="Toggle Dark Map" aria-label="Toggle Dark Map">${iconSvg('moon', 18)}</button>` +
      `</div>`;
  }

  function renderBottomNav(sections, activeTab) {
    return `<span class="pb-bnav-indicator" aria-hidden="true"></span>` +
      sections.map(s => `<button type="button" class="pb-bnav-btn${s.id === activeTab ? ' on' : ''}" data-pb-nav="${esc(s.id)}" aria-label="${esc(s.label)}" aria-current="${s.id === activeTab ? 'page' : 'false'}">${iconSvg(s.icon, 20)}<span>${esc(s.shortLabel || s.label)}</span></button>`).join('');
  }

  function renderFareBadge(fareStatus, totalFareInr) {
    if (fareStatus === 'VERIFIED' && totalFareInr != null) {
      return `<span class="pb-fare-pill" title="Official verified fare">₹${esc(totalFareInr)} Verified</span>`;
    }
    return `<span class="pb-fare-pill warn" title="Exact fare unavailable or unverified">${esc(fareStatus || 'Check Fare')}</span>`;
  }

  function renderModeSelector(selectedModes) {
    const has = m => selectedModes.has(m);
    const activeNames = [
      has('BUS') ? 'PMPML Bus' : null,
      has('METRO') ? 'Pune Metro' : null,
      has('WALK') ? 'Walking' : null,
    ].filter(Boolean);
    const summary = activeNames.length ? `Using ${activeNames.join(' + ')}` : 'Select at least one transport mode';
    return `<div class="pb-modes-wrap">` +
      `<div class="pb-mchips" role="group" aria-label="Transport modes">` +
      `<button type="button" class="pb-mchip${has('BUS') ? ' on' : ''}" data-mode="BUS" aria-pressed="${has('BUS')}" aria-label="Toggle PMPML Bus mode">${iconSvg('bus', 15)}<span>Bus</span></button>` +
      `<button type="button" class="pb-mchip${has('METRO') ? ' on' : ''}" data-mode="METRO" aria-pressed="${has('METRO')}" aria-label="Toggle Pune Metro mode">${iconSvg('metro', 15)}<span>Metro</span></button>` +
      `<button type="button" class="pb-mchip${has('WALK') ? ' on' : ''}" data-mode="WALK" aria-pressed="${has('WALK')}" aria-label="Toggle Walking mode">${iconSvg('walk', 15)}<span>Walk</span></button>` +
      `</div>` +
      `<div class="pb-modes-hint" id="pb-modes-hint" aria-live="polite">${esc(summary)}</div>` +
      `</div>`;
  }

  function computeVerifiedBadges(journeys) {
    if (!Array.isArray(journeys) || journeys.length === 0) return {};
    const validMin = Math.min(...journeys.map(j => j.total_minutes || Infinity));
    const priced = journeys.filter(j => j.fare_status === 'VERIFIED' && j.total_fare_inr != null);
    const minFare = priced.length ? Math.min(...priced.map(j => Number(j.total_fare_inr))) : null;
    const minWalk = Math.min(...journeys.map(j => j.walk_meters != null ? Number(j.walk_meters) : Infinity));
    const minXfer = Math.min(...journeys.map(j => j.transfers != null ? Number(j.transfers) : Infinity));

    const out = {};
    journeys.forEach((j, idx) => {
      const pre = Array.isArray(j.badges) ? j.badges.slice() : [];
      if (pre.length) {
        out[idx] = pre;
        return;
      }
      const list = [];
      if (j.total_minutes === validMin) list.push('Fastest');
      if (minFare != null && j.fare_status === 'VERIFIED' && Number(j.total_fare_inr) === minFare && journeys.length > 1) list.push('Cheapest');
      if (Number(j.walk_meters) === minWalk && journeys.length > 1) list.push('Least walking');
      if (Number(j.transfers) === minXfer && (j.transfers || 0) === 0 && journeys.length > 1) list.push('Fewest transfers');
      out[idx] = list;
    });
    return out;
  }

  function badgeClass(label) {
    const s = String(label || '').toLowerCase();
    if (s.includes('recommend')) return 'rec';
    if (s.includes('cheap')) return 'cheap';
    if (s.includes('fast')) return 'fast';
    if (s.includes('walk')) return 'walk';
    if (s.includes('metro')) return 'metro';
    return 'xfer';
  }

  function renderJourneyTimeline(j) {
    const legs = j.legs || [];
    const blocks = [];
    legs.forEach((l, li) => {
      if (l.mode === 'WALK' && l.distance_m < 15 && legs.length > 1) return;
      const nxt = legs[li + 1];
      if (l.mode === 'WALK') {
        const wb = (l.walking_basis === 'otp_osm_street' || l.walking_basis === 'valhalla_osm_pedestrian')
          ? 'OSM footpath' : (l.walking_basis === 'osrm_foot' ? 'Footpath' : 'Est. walk');
        const head = l.is_transfer_walk ? 'Transfer walk' : `Walk to ${l.to_name || 'destination'}`;
        blocks.push(
          `<div class="pb-tl-step">` +
          `<div class="pb-tl-rail"><span class="pb-tl-icon walk">${iconSvg('walk', 13)}</span><span class="pb-tl-line walk"></span></div>` +
          `<div class="pb-tl-body">` +
          `<div class="pb-tl-head"><b>${esc(head)}</b><span>${l.duration_min} min</span></div>` +
          `<div class="pb-tl-sub">${l.distance_m} m (${esc(wb)})</div>` +
          `</div></div>`
        );
        if (l.is_transfer_walk && nxt && nxt.mode !== 'WALK') {
          blocks.push(`<div class="pb-xfer-banner">${iconSvg('xfer', 13)}<span>Transfer to ${nxt.mode === 'METRO' ? 'Metro' : 'Bus'} <b>${esc(nxt.short_name)}</b> at ${esc(nxt.from_name)}</span></div>`);
        }
        return;
      }
      if (l.mode === 'METRO') {
        const isAq = String(l.short_name || '').includes('Aqua');
        const cls = isAq ? 'metro-aqua' : 'metro-purple';
        const lf = l.fare && l.fare.included_in_interchange_ticket ? 'Included in Metro ticket' : (l.fare && l.fare.fare != null ? `₹${l.fare.fare}` : 'Verified');
        blocks.push(
          `<div class="pb-tl-step">` +
          `<div class="pb-tl-rail"><span class="pb-tl-icon ${cls}">${iconSvg('metro', 13)}</span><span class="pb-tl-line ${cls}"></span></div>` +
          `<div class="pb-tl-body">` +
          `<div class="pb-tl-head"><span class="pb-badge ${cls}">M ${esc(l.short_name)}</span><span class="pb-time-kind">SCHEDULED · METRO</span></div>` +
          `<div style="margin-top:3px"><b>Board:</b> ${esc(l.from_name)} <small style="color:var(--pb-text-2)">(${esc(l.dep_hhmm)})</small></div>` +
          `<div><b>Alight:</b> ${esc(l.to_name)} <small style="color:var(--pb-text-2)">(${esc(l.arr_hhmm)})</small></div>` +
          `<div class="pb-tl-sub">${l.duration_min} min · ${l.stops_count || '?'} stops · ${esc(lf)}</div>` +
          `</div></div>`
        );
        if (nxt && nxt.mode === 'METRO') {
          blocks.push(`<div class="pb-xfer-banner">${iconSvg('xfer', 13)}<span>Metro interchange at ${esc(l.to_name)} (no extra ticket)</span></div>`);
        } else if (nxt && nxt.mode === 'BUS') {
          blocks.push(`<div class="pb-xfer-banner">${iconSvg('xfer', 13)}<span>Transfer to PMPML ${esc(nxt.short_name)} (separate ticket)</span></div>`);
        }
        return;
      }
      const lf = l.fare && l.fare.status === 'VERIFIED' && l.fare.fare != null ? `₹${l.fare.fare}` : (l.fare ? l.fare.status : '');
      const schedTag = (l.realtime || String(l.schedule_basis || '').includes('LIVE'))
        ? `<span class="pb-time-kind live">LIVE ETA</span>`
        : `<span class="pb-time-kind">SCHEDULED</span>`;
      blocks.push(
        `<div class="pb-tl-step">` +
        `<div class="pb-tl-rail"><span class="pb-tl-icon bus">${iconSvg('bus', 13)}</span><span class="pb-tl-line bus"></span></div>` +
        `<div class="pb-tl-body">` +
        `<div class="pb-tl-head"><span class="pb-badge bus">Bus ${esc(l.short_name)}</span>${schedTag}</div>` +
        `<div style="margin-top:3px"><b>Board:</b> ${esc(l.from_name)} <small style="color:var(--pb-text-2)">(${esc(l.dep_hhmm)})</small></div>` +
        `<div><b>Alight:</b> ${esc(l.to_name)} <small style="color:var(--pb-text-2)">(${esc(l.arr_hhmm)})</small></div>` +
        `<div class="pb-tl-sub">${l.duration_min} min · ${l.stops_count || '?'} stops${l.distance_km ? ` · ${l.distance_km} km` : ''}${lf ? ` · ${esc(lf)}` : ''}</div>` +
        `</div></div>`
      );
      if (nxt && nxt.mode === 'BUS') {
        blocks.push(`<div class="pb-xfer-banner">${iconSvg('xfer', 13)}<span>Transfer at ${esc(l.to_name)} to Bus ${esc(nxt.short_name)}</span></div>`);
      } else if (nxt && nxt.mode === 'METRO') {
        blocks.push(`<div class="pb-xfer-banner">${iconSvg('xfer', 13)}<span>Transfer to Pune Metro ${esc(nxt.short_name)} (separate ticket)</span></div>`);
      }
    });

    const policyNote = j.transfer_fare_policy
      ? `<div class="pb-tl-sub" style="margin-top:6px">Bus ₹${j.total_bus_fare_inr ?? '?'} + Metro ₹${j.total_metro_fare_inr ?? '?'} · ${esc(j.transfer_fare_policy)}</div>`
      : '';
    const passNote = j.pass_recommendation
      ? `<div class="pb-tl-sub" style="margin-top:4px;color:var(--pb-secondary);font-weight:700">${esc(j.pass_recommendation)}</div>`
      : '';
    return `<div class="pb-timeline">${blocks.join('')}${policyNote}${passNote}</div>`;
  }

  function renderJourneyCard(j, idx, opts = {}) {
    const badges = opts.badges || [];
    const isSelected = !!opts.selected;
    const isExpanded = !!opts.expanded;
    const isRec = !!opts.isRec;
    const isSaved = !!opts.saved;
    const attrName = opts.attrName || 'data-jit';
    const attrVal = opts.attrVal != null ? opts.attrVal : idx;

    const badgeRow = [];
    if (isRec) badgeRow.push(`<span class="pb-jtag rec">Recommended</span>`);
    badges.slice(0, 3).forEach(b => {
      if (String(b).toLowerCase() !== 'recommended') {
        badgeRow.push(`<span class="pb-jtag ${badgeClass(b)}">${esc(b)}</span>`);
      }
    });

    const transitLegs = (j.legs || []).filter(l => l.mode === 'BUS' || l.mode === 'METRO');
    const firstBoard = transitLegs[0] ? transitLegs[0].from_name : '';
    const lastAlight = transitLegs.length ? transitLegs[transitLegs.length - 1].to_name : '';
    const stopPairHtml = (firstBoard && lastAlight)
      ? `<div class="pb-jstop-pair">${esc(firstBoard)} → ${esc(lastAlight)}</div>`
      : '';

    const modePills = (j.legs || []).filter(l => l.mode !== 'WALK' || l.distance_m >= 80).map(l => {
      if (l.mode === 'WALK') return `<span class="pb-badge walk">${iconSvg('walk', 11)} ${l.distance_m} m</span>`;
      if (l.mode === 'METRO') {
        const isAq = String(l.short_name || '').includes('Aqua');
        return `<span class="pb-badge ${isAq ? 'metro-aqua' : 'metro-purple'}">${iconSvg('metro', 11)} ${esc(l.short_name)}</span>`;
      }
      return `<span class="pb-badge bus">${iconSvg('bus', 11)} ${esc(l.short_name)}</span>`;
    }).join('<span style="color:var(--pb-text-2);font-weight:700">›</span>');

    const timeRange = (j.start_hhmm && j.end_hhmm) ? `${esc(j.start_hhmm)} – ${esc(j.end_hhmm)}` : 'Scheduled';
    const xferTxt = j.transfers === 0 ? 'Direct' : `${j.transfers} transfer${j.transfers > 1 ? 's' : ''}`;
    const xferWarn = j.exceeds_max_transfers && j.constraint_note
      ? `<div class="pb-xfer-banner" style="margin:6px 0 2px">${iconSvg('alert', 13)}<span>${esc(j.constraint_note)}</span></div>`
      : '';
    const walkWarn = j.exceeds_max_walk && j.walk_note
      ? `<div class="pb-xfer-banner" style="margin:6px 0 2px">${iconSvg('alert', 13)}<span>${esc(j.walk_note)}</span></div>`
      : '';
    const altWhy = !isRec && opts.altReason
      ? `<div class="pb-tl-sub" style="margin:3px 0">${esc(opts.altReason)}</div>`
      : '';

    return `<article class="pb-itin${isRec ? ' pb-ai-rec' : ''}${isSelected ? ' on' : ''}${isExpanded ? ' expanded' : ''}" ${attrName}="${esc(attrVal)}" tabindex="0" aria-expanded="${isExpanded}">` +
      (badgeRow.length ? `<div class="pb-jbadges">${badgeRow.join('')}</div>` : '') +
      `<div class="pb-jcard-head">` +
      `<div><div class="pb-jdur">${j.total_minutes} min</div><div class="pb-jtime">${timeRange}</div></div>` +
      `<div class="pb-jcard-r">${renderFareBadge(j.fare_status, j.total_fare_inr)}</div>` +
      `</div>` +
      altWhy +
      `<div class="pb-jchain">${modePills}</div>` +
      `<div class="pb-jmetrics"><span>${xferTxt}</span><span>·</span><span>${j.walk_meters || 0} m walk</span></div>` +
      stopPairHtml +
      xferWarn +
      walkWarn +
      renderJourneyTimeline(j) +
      `<div class="pb-jfoot">` +
      `<button type="button" class="pb-exp-btn" data-j-expand="${esc(attrVal)}">${isExpanded ? 'Hide steps' : 'Step-by-step'}</button>` +
      (opts.hideSave ? '' : `<button type="button" class="pb-save-btn${isSaved ? ' saved' : ''}" data-j-save="${esc(attrVal)}" aria-label="${isSaved ? 'Saved journey' : 'Save journey'}">${iconSvg('saved', 13)} ${isSaved ? 'Saved' : 'Save'}</button>`) +
      `</div>` +
      `</article>`;
  }

  function renderLiveStatusBadge(status, label) {
    const cls = status === 'online' || status === 'partial' ? 'online'
      : status === 'delayed' ? 'delayed'
      : status === 'stale' ? 'stale' : 'offline';
    return `<span class="pb-live-status ${cls}"><b>${esc(String(status || 'offline').toUpperCase())}</b>${label ? ` · ${esc(label)}` : ''}</span>`;
  }

  function renderVehicleCard(v) {
    const cls = !v.matched ? 'unm' : (v.ac ? 'ac' : '');
    const badgeTxt = v.sn || 'Unmatched';
    const sub = v.dest ? `→ ${v.dest}` : (v.reported_route ? `Reported ${v.reported_route}` : 'Live position');
    const age = v.ageLabel || '';
    return `<button type="button" class="pb-vcard" data-live-reg="${esc(v.reg)}">` +
      `<span class="pb-vcard-route ${cls}">${esc(badgeTxt)}</span>` +
      `<span class="pb-vcard-body"><b>${esc(v.reg)} · ${v.ac ? 'AC Bus' : 'Standard Non-AC'}</b><small>${esc(sub)}${age ? ` · ${esc(age)}` : ''}</small></span>` +
      `<span class="pb-badge place">${esc(v.freshnessLabel || 'Live')}</span>` +
      `</button>`;
  }

  function renderEmptyState(title, message, iconName = 'pin') {
    return `<div class="pb-state-box">${iconSvg(iconName, 24)}<strong>${esc(title)}</strong><p>${esc(message)}</p></div>`;
  }

  function renderErrorState(title, message) {
    return `<div class="pb-state-box" style="border-color:rgba(233,30,77,.35)">${iconSvg('alert', 24)}<strong>${esc(title)}</strong><p>${esc(message)}</p></div>`;
  }

  function renderSkeletonList(count = 3) {
    return Array.from({ length: count }, () =>
      `<div class="pb-skel" aria-hidden="true">` +
      `<div class="pb-skel-bar" style="width:42%;height:16px"></div>` +
      `<div class="pb-skel-bar" style="width:76%"></div>` +
      `<div class="pb-skel-bar" style="width:58%"></div>` +
      `</div>`
    ).join('');
  }

  function metroBadgeEl(label, bg, tip) {
    const el = document.createElement('div');
    el.style.cssText = `background:${bg || '#7C3AED'};color:#fff;font:800 10.5px/1.2 system-ui,sans-serif;padding:3px 8px;border-radius:999px;border:2px solid #fff;box-shadow:0 2px 6px rgba(0,0,0,.28);white-space:nowrap;`;
    el.textContent = label;
    if (tip) el.title = tip;
    return el;
  }

  function busStopPinEl(color = '#E91E4D', scale = 0.85) {
    return window.BUSMAP ? window.BUSMAP.pinEl(color, scale) : document.createElement('div');
  }

  return {
    esc,
    iconSvg,
    showToast,
    renderAppHeader,
    renderBottomNav,
    renderFareBadge,
    renderModeSelector,
    computeVerifiedBadges,
    renderJourneyTimeline,
    renderJourneyCard,
    renderLiveStatusBadge,
    renderVehicleCard,
    renderEmptyState,
    renderErrorState,
    renderSkeletonList,
    MetroStationMarker: metroBadgeEl,
    BusStopMarker: busStopPinEl,
    storage: {
      addRecentPlace,
      getRecentPlaces,
      getSavedJourneys,
      saveJourneyTrip,
      removeSavedJourney,
      isJourneySaved,
      getSavedBookmarks,
      toggleSavedBookmark,
    },
  };
})();
