// PuneBus AI — Conversational Multimodal Journey Assistant UI (AIChatPanel)
// Reuses window.PBUIComponents.renderJourneyCard & LoadingSkeleton; never fabricates fares/GPS.
'use strict';

(() => {
  const UI = window.PBUIComponents;
  const $ = id => document.getElementById(id);
  const esc = UI ? UI.esc : (s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])));

  let inited = false;
  let conversationId = null;
  let userLocation = null;
  let busy = false;

  const SAMPLE_PROMPTS = [
    'Find the cheapest way from Pune Station to Hinjawadi.',
    'Reach Swargate with minimum walking from Kothrud.',
    'Prefer Metro wherever possible from Vanaz to Swargate.',
    'Find the fastest journey from Wakad to Civil Court.',
  ];

  const FOLLOWUP_CHIPS = [
    { label: 'Cheaper option', query: 'Find a cheaper option' },
    { label: 'Minimum walking', query: 'Reach there with minimum walking' },
    { label: 'Max 1 transfer', query: 'Limit to 1 transfer max' },
    { label: 'Prefer Metro', query: 'Prefer Metro wherever possible' },
    { label: 'Why this option?', query: 'Why did you recommend this route?' },
  ];

  function updateStatusBadge(aiStatus, model) {
    const el = $('ai-status');
    if (!el) return;
    if (aiStatus === 'gemini') {
      el.className = 'pb-ai-stat';
      el.innerHTML = `<span class="pb-ai-dot"></span>Gemini Grounded · ${esc(model || 'Flash')}`;
    } else if (aiStatus === 'fallback_deterministic') {
      el.className = 'pb-ai-stat fb';
      el.innerHTML = `<span class="pb-ai-dot"></span>Verified Local Router`;
    }
  }

  function appendUserBubble(text) {
    const thr = $('ai-thread');
    if (!thr) return;
    const div = document.createElement('div');
    div.className = 'pb-ai-msg user';
    div.textContent = text;
    thr.appendChild(div);
    thr.scrollTop = thr.scrollHeight;
  }

  function appendLoadingBubble() {
    const thr = $('ai-thread');
    if (!thr) return null;
    const div = document.createElement('div');
    div.className = 'pb-ai-msg bot';
    div.innerHTML = `<div style="font-size:11.5px;font-weight:700;color:var(--pb-text-2);margin-bottom:6px">Checking PMPML, Pune Metro &amp; OSM schedules…</div>` +
      (UI ? UI.renderSkeletonList(2) : '<div>Loading…</div>');
    thr.appendChild(div);
    thr.scrollTop = thr.scrollHeight;
    return div;
  }

  function appendBotResponse(d) {
    const thr = $('ai-thread');
    if (!thr) return;
    if (d.conversation_id) conversationId = d.conversation_id;
    updateStatusBadge(d.ai_status, d.model);

    const wrap = document.createElement('div');
    wrap.className = 'pb-ai-msg bot';

    if (d.clarification_needed) {
      wrap.innerHTML = `<div class="pb-ai-reason"><b>Need one quick detail:</b> ${esc(d.clarification_needed)}</div>` +
        `<div style="font-size:11.5px;color:var(--pb-text-2)">Name both an origin and destination in Pune/PCMC, or tap <b>Near me</b> above to use your GPS.</div>`;
      thr.appendChild(wrap);
      thr.scrollTop = thr.scrollHeight;
      return;
    }

    const pi = d.parsed_intent || {};
    const rec = d.recommendation || {};
    const recId = rec.recommended_journey_id;
    const js = (d.journeys || []).slice(0, 4);

    const altReasons = {};
    (rec.alternatives || []).forEach(a => {
      if (a && a.journey_id && a.reason) altReasons[a.journey_id] = a.reason;
    });

    const intentTags = [
      d.origin && d.origin.name ? `From: ${d.origin.name}` : null,
      d.destination && d.destination.name ? `To: ${d.destination.name}` : null,
      pi.preference ? `Goal: ${String(pi.preference).replace(/_/g, ' ')}` : null,
      pi.max_transfers != null ? `Max xfers: ${pi.max_transfers}` : null,
      pi.max_walk_distance ? `Max walk: ${pi.max_walk_distance} m` : null,
      pi.max_fare_inr ? `Budget ≤ ₹${pi.max_fare_inr}` : null,
      pi.ac_only ? 'AC preference' : null,
    ].filter(Boolean).map(t => `<span class="pb-ai-tag">${esc(t)}</span>`).join('');

    const warns = (rec.warnings || []).map(w => `<div class="pb-ai-warn">${esc(w)}</div>`).join('');
    const badgeMap = UI ? UI.computeVerifiedBadges(js) : {};
    let chosenIdx = Math.max(0, js.findIndex(x => x.journey_id === recId));
    const expandedSet = new Set([chosenIdx]);

    const buildCards = () => js.map((j, idx) => {
      const isRec = j.journey_id === recId;
      const isSaved = UI && d.origin && d.destination ? UI.storage.isJourneySaved(d.origin, d.destination) : false;
      return UI ? UI.renderJourneyCard(j, idx, {
        badges: j.badges || badgeMap[idx] || [],
        isRec,
        selected: idx === chosenIdx,
        expanded: expandedSet.has(idx),
        saved: isSaved,
        altReason: !isRec ? altReasons[j.journey_id] : '',
        attrName: 'data-ai-jid',
        attrVal: j.journey_id || idx,
      }) : '';
    }).join('');

    const followUps = js.length
      ? `<div class="pb-quick-row" style="margin-top:8px;margin-bottom:0">${FOLLOWUP_CHIPS.map(c => `<button type="button" class="pb-quick-chip" data-ai-prompt="${esc(c.query)}">${esc(c.label)}</button>`).join('')}</div>`
      : '';

    wrap.innerHTML =
      (intentTags ? `<div class="pb-ai-intent">${intentTags}</div>` : '') +
      `<div class="pb-ai-reason">${esc(rec.reason || 'Here are verified public transit options from OTP & official fare tables.')}</div>` +
      warns +
      (js.length ? `<div class="pb-meta" style="margin-top:6px"><span>${js.length} verified option${js.length > 1 ? 's' : ''}</span><button type="button" class="pb-clr ai-clr-map">Clear Map</button></div><div class="ai-cards-mount">${buildCards()}</div>` : '') +
      followUps;

    thr.appendChild(wrap);
    thr.scrollTop = thr.scrollHeight;

    const wireCards = () => {
      const mount = wrap.querySelector('.ai-cards-mount');
      if (!mount) return;
      mount.innerHTML = buildCards();

      mount.querySelectorAll('[data-ai-jid]').forEach((el, idx) => el.addEventListener('click', ev => {
        if (ev.target.closest('[data-j-expand]') || ev.target.closest('[data-j-save]')) return;
        chosenIdx = idx;
        wireCards();
        const target = js[idx];
        if (target && d.origin && d.destination && window.__PUNE_FEATURES__) {
          window.__PUNE_FEATURES__.highlightJourney(target, d.origin, d.destination, { index: idx, source: 'ai' });
        }
      }));

      mount.querySelectorAll('[data-j-expand]').forEach((btn, idx) => btn.addEventListener('click', ev => {
        ev.stopPropagation();
        if (expandedSet.has(idx)) expandedSet.delete(idx);
        else expandedSet.add(idx);
        chosenIdx = idx;
        wireCards();
        if (js[idx] && d.origin && d.destination && window.__PUNE_FEATURES__) {
          window.__PUNE_FEATURES__.highlightJourney(js[idx], d.origin, d.destination, { index: idx, source: 'ai' });
        }
      }));

      mount.querySelectorAll('[data-j-save]').forEach((btn, idx) => btn.addEventListener('click', ev => {
        ev.stopPropagation();
        const j = js[idx];
        if (!UI || !d.origin || !d.destination) return;
        if (UI.storage.isJourneySaved(d.origin, d.destination)) {
          const match = UI.storage.getSavedJourneys().find(x => x.origin.name === d.origin.name && x.destination.name === d.destination.name);
          if (match) UI.storage.removeSavedJourney(match.id);
          UI.showToast('Removed from Saved Journeys');
        } else {
          const fareTxt = j && j.fare_status === 'VERIFIED' && j.total_fare_inr != null ? ` · ₹${j.total_fare_inr}` : '';
          UI.storage.saveJourneyTrip({
            label: `${d.origin.name} → ${d.destination.name}`,
            origin: d.origin,
            destination: d.destination,
            summary: j ? `${j.total_minutes} min${fareTxt}` : '',
          });
          UI.showToast('Journey saved to Saved tab');
        }
        wireCards();
      }));
    };

    wireCards();

    const clr = wrap.querySelector('.ai-clr-map');
    if (clr) {
      clr.addEventListener('click', () => {
        if (window.__PUNE_FEATURES__) window.__PUNE_FEATURES__.clearJourneyLayers();
        chosenIdx = -1;
        wireCards();
      });
    }

    wrap.querySelectorAll('[data-ai-prompt]').forEach(btn => btn.addEventListener('click', () => {
      submitPrompt(btn.dataset.aiPrompt);
    }));

    const chosen = js[chosenIdx] || js[0];
    if (chosen && d.origin && d.destination && window.__PUNE_FEATURES__) {
      window.__PUNE_FEATURES__.highlightJourney(chosen, d.origin, d.destination, { index: chosenIdx >= 0 ? chosenIdx : 0, source: 'ai' });
    }
  }

  async function submitPrompt(text) {
    const q = String(text || '').trim();
    if (!q || busy) return;
    busy = true;
    const inp = $('ai-input');
    const btn = $('ai-send');
    if (inp && text === inp.value) inp.value = '';
    if (btn) { btn.disabled = true; btn.textContent = '…'; }
    if ($('ai-chips')) $('ai-chips').style.display = 'none';

    appendUserBubble(q);
    const loader = appendLoadingBubble();

    try {
      const res = await fetch('api/ai/chat', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          query: q,
          conversation_id: conversationId || undefined,
          user_location: userLocation || undefined,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (loader) loader.remove();
      if (!res.ok) {
        const thr = $('ai-thread');
        if (thr) {
          const errDiv = document.createElement('div');
          errDiv.className = 'pb-ai-msg bot';
          errDiv.innerHTML = UI
            ? UI.renderErrorState(`AI Error (HTTP ${res.status})`, data.detail || 'Normal Journey Planner on the Plan tab works offline/without Gemini.')
            : `<div class="pb-ai-warn">${esc(data.detail || 'Request error')}</div>`;
          thr.appendChild(errDiv);
        }
      } else {
        appendBotResponse(data);
      }
    } catch (e) {
      if (loader) loader.remove();
      const thr = $('ai-thread');
      if (thr) {
        const errDiv = document.createElement('div');
        errDiv.className = 'pb-ai-msg bot';
        errDiv.innerHTML = UI
          ? UI.renderErrorState('Connection interrupted', 'Network error reaching PuneBus AI. Try again or use Plan Trip.')
          : `<div class="pb-ai-warn">Network error reaching PuneBus AI.</div>`;
        thr.appendChild(errDiv);
      }
    } finally {
      busy = false;
      if (btn) { btn.disabled = false; btn.textContent = 'Send'; }
      if (inp) inp.focus();
    }
  }

  function resetChat() {
    conversationId = null;
    const thr = $('ai-thread');
    if (thr) {
      thr.innerHTML =
        `<div class="pb-ai-msg bot">` +
        `<b style="font-size:13px">Hi! Where in Pune or PCMC are you heading?</b>` +
        `<div style="margin-top:4px;color:var(--pb-text-2)">Ask naturally for fastest, cheapest, least-walking, or Metro-first routes. All schedules, stops &amp; fares come strictly from verified backend routers.</div>` +
        `</div>`;
    }
    if ($('ai-chips')) $('ai-chips').style.display = 'flex';
  }

  async function refreshHealth() {
    try {
      const h = await fetch('api/ai/health').then(r => r.json());
      const g = h && h.gemini ? h.gemini : {};
      if (g.enabled) updateStatusBadge('gemini', g.last_model_used || g.configured_model || 'Flash');
      else updateStatusBadge('fallback_deterministic', null);
    } catch (e) {}
  }

  function initAiPane() {
    const pane = $('pb-ai-pane');
    if (!pane || inited) return;
    inited = true;

    pane.innerHTML =
      `<div class="pb-ai-hdr">` +
      `<span id="ai-status" class="pb-ai-stat"><span class="pb-ai-dot"></span>PuneBus AI</span>` +
      `<div style="display:flex;align-items:center;gap:6px">` +
      `<button type="button" id="ai-gps" class="pb-ai-gps" title="Include device GPS coordinates">Near me</button>` +
      `<button type="button" id="ai-new" class="pb-clr">New Chat</button>` +
      `</div></div>` +
      `<div id="ai-thread" class="pb-ai-thread" role="log" aria-live="polite"></div>` +
      `<div id="ai-chips" class="pb-ai-chips">` +
      SAMPLE_PROMPTS.map(p => `<button type="button" class="pb-ai-chip" data-ai-sample="${esc(p)}">${esc(p)}</button>`).join('') +
      `</div>` +
      `<form id="ai-form" class="pb-ai-composer">` +
      `<div style="display:flex;gap:7px;align-items:flex-end">` +
      `<textarea id="ai-input" class="pb-ai-in" rows="2" placeholder="Ask e.g. Cheapest way from Pune Station to Hinjawadi…" aria-label="Message PuneBus AI Assistant"></textarea>` +
      `<button type="submit" id="ai-send" class="pb-ai-send" style="flex:0 0 auto;min-width:74px;padding:0 14px">Send</button>` +
      `</div></form>`;

    resetChat();
    refreshHealth();

    $('ai-new').addEventListener('click', resetChat);

    pane.querySelectorAll('[data-ai-sample]').forEach(btn => btn.addEventListener('click', () => {
      submitPrompt(btn.dataset.aiSample);
    }));

    $('ai-form').addEventListener('submit', e => {
      e.preventDefault();
      submitPrompt($('ai-input').value);
    });

    $('ai-input').addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        submitPrompt($('ai-input').value);
      }
    });

    $('ai-gps').addEventListener('click', () => {
      const btn = $('ai-gps');
      if (userLocation) {
        userLocation = null;
        btn.classList.remove('on');
        btn.textContent = 'Near me';
        return;
      }
      if (!navigator.geolocation) {
        btn.textContent = 'No GPS';
        return;
      }
      btn.textContent = 'Locating…';
      navigator.geolocation.getCurrentPosition(
        pos => {
          userLocation = { lat: +pos.coords.latitude.toFixed(6), lon: +pos.coords.longitude.toFixed(6) };
          btn.classList.add('on');
          btn.textContent = 'GPS On';
        },
        () => {
          userLocation = null;
          btn.classList.remove('on');
          btn.textContent = 'Near me';
        },
        { enableHighAccuracy: true, timeout: 6000 }
      );
    });
  }

  window.addEventListener('pune-tab', e => {
    if (e && e.detail && e.detail.tab === 'ai') initAiPane();
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initAiPane);
  else initAiPane();
})();
