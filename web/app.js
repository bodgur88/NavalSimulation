(() => {
  'use strict';

  // ---- State ----
  let catalog = { sensors: {}, weapons: {}, platforms: {} };
  let snapshot = null;
  let eventSource = null;

  let selectedType = null; // 'unit' | 'track'
  let selectedId = null;
  let fireMode = null; // { unitId, weaponId, weaponName }
  let truthView = false;

  // Camera state (world coordinates in nautical miles)
  const cam = {
    x: 0,
    y: 0,
    scale: 2.8, // pixels per nm
    dragging: false,
    dragMoved: false,
    lastMouseX: 0,
    lastMouseY: 0,
  };

  let cursorWorld = { x: 0, y: 0 };
  let sweepAngle = 0;

  // ---- DOM refs ----
  const canvas = document.getElementById('tacticalCanvas');
  const ctx = canvas.getContext('2d');
  const scenarioSelect = document.getElementById('scenarioSelect');
  const btnReloadScenario = document.getElementById('btnReloadScenario');
  const btnPause = document.getElementById('btnPause');
  const simClock = document.getElementById('simClock');
  const scoreBlue = document.getElementById('scoreBlue');
  const scoreRed = document.getElementById('scoreRed');
  const scoreTracks = document.getElementById('scoreTracks');
  const statusBadge = document.getElementById('statusBadge');
  const oobList = document.getElementById('oobList');
  const trackList = document.getElementById('trackList');
  const inspectorBody = document.getElementById('inspectorBody');
  const eventLog = document.getElementById('eventLog');
  const envReadout = document.getElementById('envReadout');
  const scenarioTitle = document.getElementById('scenarioTitle');
  const cursorReadout = document.getElementById('cursorReadout');
  const fireBanner = document.getElementById('fireBanner');
  const connStatus = document.getElementById('connStatus');
  const outcomeOverlay = document.getElementById('outcomeOverlay');
  const outcomeTitle = document.getElementById('outcomeTitle');
  const outcomeDesc = document.getElementById('outcomeDesc');
  const btnOutcomeRestart = document.getElementById('btnOutcomeRestart');
  const btnCenterMap = document.getElementById('btnCenterMap');

  const chkRadar = document.getElementById('chkRadar');
  const chkSonar = document.getElementById('chkSonar');
  const chkWeapons = document.getElementById('chkWeapons');
  const chkLinks = document.getElementById('chkLinks');
  const chkLabels = document.getElementById('chkLabels');
  const chkTruth = document.getElementById('chkTruth');

  // Track last rendered hashes so controls don't lose focus unnecessarily
  let lastInspectorSig = '';
  let lastOobSig = '';
  let lastTrackSig = '';
  let lastEventId = 0;

  // ---- Coordinate helpers ----
  function worldToScreen(wx, wy) {
    const cx = canvas.clientWidth / 2;
    const cy = canvas.clientHeight / 2;
    return {
      x: cx + (wx - cam.x) * cam.scale,
      y: cy - (wy - cam.y) * cam.scale,
    };
  }

  function screenToWorld(sx, sy) {
    const cx = canvas.clientWidth / 2;
    const cy = canvas.clientHeight / 2;
    return {
      x: cam.x + (sx - cx) / cam.scale,
      y: cam.y - (sy - cy) / cam.scale,
    };
  }

  function fitArena() {
    if (!snapshot) return;
    const r = snapshot.area_radius_nm || 180;
    const minDim = Math.min(canvas.clientWidth, canvas.clientHeight);
    cam.x = 0;
    cam.y = 0;
    cam.scale = Math.max(1.0, (minDim * 0.46) / r);
  }

  function resizeCanvas() {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.parentElement.getBoundingClientRect();
    canvas.width = Math.max(1, Math.floor(rect.width * dpr));
    canvas.height = Math.max(1, Math.floor(rect.height * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function formatTime(sec) {
    const s = Math.floor(sec);
    const hh = String(Math.floor(s / 3600)).padStart(2, '0');
    const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
    const ss = String(s % 60).padStart(2, '0');
    return `${hh}:${mm}:${ss}`;
  }

  function bearingDeg(x1, y1, x2, y2) {
    const dx = x2 - x1;
    const dy = y2 - y1;
    return ((Math.atan2(dx, dy) * 180) / Math.PI + 360) % 360;
  }

  function distNm(x1, y1, x2, y2) {
    return Math.hypot(x2 - x1, y2 - y1);
  }

  // ---- API ----
  async function sendCommand(cmd) {
    try {
      const res = await fetch('/api/command', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(cmd),
      });
      const data = await res.json();
      if (!res.ok && data.error) {
        pushLocalToast(`CMD ERROR: ${data.error}`, 'ALERT');
      }
      return data;
    } catch (err) {
      pushLocalToast(`NETWORK ERROR: ${err.message}`, 'DAMAGE');
      return { ok: false };
    }
  }

  function pushLocalToast(msg, severity = 'SYSTEM') {
    const el = document.createElement('div');
    el.className = `log-entry log-${severity}`;
    el.innerHTML = `<span class="log-time">[CIC]</span>${escapeHtml(msg)}`;
    eventLog.prepend(el);
  }

  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  async function loadInitial() {
    resizeCanvas();
    const [catRes, scRes] = await Promise.all([
      fetch('/api/catalog'),
      fetch('/api/scenarios'),
    ]);
    catalog = await catRes.json();
    const scData = await scRes.json();
    scenarioSelect.innerHTML = '';
    for (const sc of scData.scenarios) {
      const opt = document.createElement('option');
      opt.value = sc.id;
      opt.textContent = `${sc.name} (${sc.unit_count} units)`;
      scenarioSelect.appendChild(opt);
    }
    connectStream();
  }

  function connectStream() {
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    const url = `/api/stream?truth=${truthView ? '1' : '0'}`;
    eventSource = new EventSource(url);
    eventSource.onopen = () => {
      connStatus.textContent = 'LIVE';
      connStatus.style.color = '#34d399';
    };
    eventSource.onerror = () => {
      connStatus.textContent = 'RECONN';
      connStatus.style.color = '#fbbf24';
    };
    eventSource.onmessage = (evt) => {
      const first = snapshot === null;
      snapshot = JSON.parse(evt.data);
      if (first) {
        scenarioSelect.value = snapshot.scenario_id;
        fitArena();
        const firstUnit = snapshot.units.find((u) => u.side === snapshot.player_side && u.alive);
        if (firstUnit) {
          selectedType = 'unit';
          selectedId = firstUnit.id;
        }
      }
      updateUI();
    };
  }

  async function switchScenario(scenarioId) {
    fireMode = null;
    fireBanner.classList.add('hidden');
    const res = await fetch('/api/load_scenario', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scenario_id: scenarioId }),
    });
    const data = await res.json();
    if (data.ok) {
      snapshot = data.snapshot;
      lastEventId = 0;
      eventLog.innerHTML = '';
      selectedType = null;
      selectedId = null;
      const firstUnit = snapshot.units.find((u) => u.side === snapshot.player_side && u.alive);
      if (firstUnit) {
        selectedType = 'unit';
        selectedId = firstUnit.id;
      }
      lastInspectorSig = '';
      fitArena();
      updateUI();
    }
  }

  // ---- UI Rendering ----
  function updateUI() {
    if (!snapshot) return;

    simClock.textContent = formatTime(snapshot.sim_time_s);
    btnPause.textContent = snapshot.paused ? 'RESUME' : 'PAUSE';
    btnPause.classList.toggle('btn-danger', snapshot.paused);
    document.querySelectorAll('.speed-btn').forEach((b) => {
      b.classList.toggle('btn-active', Number(b.dataset.speed) === snapshot.time_scale);
    });

    scoreBlue.textContent = snapshot.score.blue_ships_alive;
    scoreRed.textContent = snapshot.score.red_ships_alive;
    scoreTracks.textContent = snapshot.score.cop_tracks;
    statusBadge.textContent = snapshot.status.replace('_', ' ');
    scenarioTitle.textContent = `${snapshot.scenario_name} — ${truthView ? 'GOD/TRUTH VIEW' : 'COP (FOG OF WAR)'}`;

    const env = snapshot.environment;
    envReadout.innerHTML = `
      <div>SEA ST: <strong>${env.sea_state}</strong></div>
      <div>WIND: <strong>${env.wind_kts} kt</strong></div>
      <div>VIS: <strong>${env.visibility_nm} nm</strong></div>
      <div>LAYER: <strong>${env.thermocline_depth_ft} ft</strong></div>
      <div>DEPTH: <strong>${env.water_depth_ft} ft</strong></div>
      <div>NOISE: <strong>${env.ambient_noise_db} dB</strong></div>
    `;

    // Outcome overlay
    if (snapshot.status !== 'ACTIVE') {
      outcomeOverlay.classList.remove('hidden');
      outcomeTitle.textContent = snapshot.status.replace('_', ' ');
      outcomeTitle.style.color = snapshot.status === 'BLUE_VICTORY' ? '#38bdf8' : '#f87171';
      outcomeDesc.textContent = `Blue vessels remaining: ${snapshot.score.blue_ships_alive} · Red vessels remaining: ${snapshot.score.red_ships_alive} · Elapsed: ${formatTime(snapshot.sim_time_s)}`;
    } else {
      outcomeOverlay.classList.add('hidden');
    }

    renderOOB();
    renderTrackList();
    renderInspector();
    renderEvents();
  }

  function renderOOB() {
    const units = snapshot.units.filter((u) => u.side === snapshot.player_side);
    const sig = units.map((u) => `${u.id}:${u.alive}:${Math.round(u.health_pct)}:${u.emcon}:${u.id === selectedId}`).join('|');
    if (sig === lastOobSig) return;
    lastOobSig = sig;

    oobList.innerHTML = units.map((u) => {
      const hp = u.health_pct ?? Math.round((u.hp / u.max_hp) * 100);
      const cls = hp > 60 ? '' : hp > 30 ? 'warn' : 'crit';
      const sel = selectedType === 'unit' && selectedId === u.id ? 'selected' : '';
      const dead = u.alive ? '' : 'dead';
      return `
        <div class="list-item ${sel} ${dead}" data-unit-id="${u.id}">
          <div class="li-top">
            <span class="li-name">${escapeHtml(u.name)}</span>
            <span class="li-badge">${escapeHtml(u.symbol)}</span>
          </div>
          <div class="li-meta">
            <span>${u.emcon} · ${Math.round(u.speed_kts)} kt</span>
            <span>${u.domain === 'SUBSURFACE' ? `${Math.round(u.alt_ft)} ft` : u.domain === 'AIR' ? `${Math.round(u.alt_ft)} ft` : `${Math.round(hp)}% HP`}</span>
          </div>
          <div class="hp-bar"><div class="hp-fill ${cls}" style="width:${hp}%"></div></div>
        </div>
      `;
    }).join('');

    oobList.querySelectorAll('.list-item').forEach((el) => {
      el.addEventListener('click', () => {
        selectedType = 'unit';
        selectedId = el.dataset.unitId;
        lastInspectorSig = '';
        renderOOB();
        renderTrackList();
        renderInspector();
      });
    });
  }

  function renderTrackList() {
    const tracks = [...snapshot.tracks].sort((a, b) => {
      if (a.target_kind !== b.target_kind) return a.target_kind === 'MISSILE' ? -1 : 1;
      return a.id.localeCompare(b.id);
    });
    const sig = tracks.map((t) => `${t.id}:${t.classification}:${Math.round(t.x_nm)}:${Math.round(t.y_nm)}:${t.id === selectedId}`).join('|');
    if (sig === lastTrackSig) return;
    lastTrackSig = sig;

    if (!tracks.length) {
      trackList.innerHTML = `<div class="empty-state">No enemy contacts in COP yet.</div>`;
      return;
    }

    trackList.innerHTML = tracks.map((t) => {
      const sel = selectedType === 'track' && selectedId === t.id ? 'selected' : '';
      const cls = t.classification === 'HOSTILE' ? 'track-hostile' : 'track-suspect';
      const badgeCls = t.classification === 'HOSTILE' ? 'red' : 'amber';
      return `
        <div class="list-item ${cls} ${sel}" data-track-id="${t.id}">
          <div class="li-top">
            <span class="li-name">${escapeHtml(t.id)} · ${escapeHtml(t.name_guess)}</span>
            <span class="li-badge ${badgeCls}">${t.target_kind === 'MISSILE' ? 'MSL' : t.domain.slice(0, 3)}</span>
          </div>
          <div class="li-meta">
            <span>${t.classification}${t.via_cec ? ' · CEC' : ''}</span>
            <span>±${t.error_nm.toFixed(1)} nm</span>
          </div>
        </div>
      `;
    }).join('');

    trackList.querySelectorAll('.list-item').forEach((el) => {
      el.addEventListener('click', () => {
        const tid = el.dataset.trackId;
        if (fireMode) {
          attemptFireOnTrack(tid);
          return;
        }
        selectedType = 'track';
        selectedId = tid;
        lastInspectorSig = '';
        renderOOB();
        renderTrackList();
        renderInspector();
      });
    });
  }

  function renderInspector() {
    if (!selectedType || !selectedId) {
      inspectorBody.innerHTML = `<div class="empty-state">Select a friendly unit or COP track to inspect.</div>`;
      return;
    }

    if (selectedType === 'track') {
      const trk = snapshot.tracks.find((t) => t.id === selectedId);
      if (!trk) {
        inspectorBody.innerHTML = `<div class="empty-state">Track lost or stale.</div>`;
        return;
      }
      const sig = `T:${trk.id}:${Math.round(trk.x_nm)}:${Math.round(trk.y_nm)}:${trk.classification}:${Math.round(trk.confidence * 100)}:${Math.round(trk.age_s)}`;
      if (sig === lastInspectorSig) return;
      lastInspectorSig = sig;

      inspectorBody.innerHTML = `
        <div class="insp-card">
          <div class="insp-header">
            <div>
              <div class="insp-title">${escapeHtml(trk.id)} · ${escapeHtml(trk.name_guess)}</div>
              <div class="insp-sub">${trk.classification} · ${trk.domain} · ${trk.target_kind}</div>
            </div>
          </div>
          <div class="kv-grid">
            <span class="kv-label">Position</span><span class="kv-val">${trk.x_nm.toFixed(1)}, ${trk.y_nm.toFixed(1)} nm</span>
            <span class="kv-label">Uncertainty</span><span class="kv-val">±${trk.error_nm.toFixed(2)} nm</span>
            <span class="kv-label">Confidence</span><span class="kv-val">${Math.round(trk.confidence * 100)}%</span>
            <span class="kv-label">Alt / Depth</span><span class="kv-val">${Math.round(trk.alt_ft)} ft</span>
            <span class="kv-label">Sensors</span><span class="kv-val">${escapeHtml(trk.sensor_types.join(', '))}</span>
            <span class="kv-label">Network</span><span class="kv-val">${trk.via_cec ? 'CEC + Link 16' : trk.via_datalink ? 'Link 16' : 'Local'}</span>
            <span class="kv-label">Track Age</span><span class="kv-val">${trk.age_s.toFixed(1)} s</span>
            <span class="kv-label">Bearing-Only</span><span class="kv-val">${trk.bearing_only ? 'YES (ESM/Sonar)' : 'NO (3D Fix)'}</span>
          </div>
        </div>
      `;
      return;
    }

    const u = snapshot.units.find((x) => x.id === selectedId);
    if (!u) {
      inspectorBody.innerHTML = `<div class="empty-state">Unit not found.</div>`;
      return;
    }
    const sig = `U:${u.id}:${u.alive}:${Math.round(u.health_pct)}:${u.emcon}:${u.wra}:${u.cms_mode}:${Math.round(u.target_speed_kts)}:${Math.round(u.target_alt_ft)}:${JSON.stringify(u.weapons)}:${JSON.stringify(u.air_wing)}:${JSON.stringify(u.subsystems)}:${u.fire}:${u.flooding}:${u.decoys}:${u.active_illuminations}:${fireMode ? fireMode.weaponId : ''}`;
    if (sig === lastInspectorSig) return;
    lastInspectorSig = sig;

    const isFriendly = u.side === snapshot.player_side;
    const subsysHtml = Object.entries(u.subsystems).map(([k, v]) => {
      const pct = Math.round(v * 100);
      const cls = pct > 70 ? '' : pct > 40 ? 'warn' : 'crit';
      return `
        <div class="subsys-row">
          <span>${k}</span>
          <div class="hp-bar"><div class="hp-fill ${cls}" style="width:${pct}%"></div></div>
          <span style="text-align:right">${pct}%</span>
        </div>
      `;
    }).join('');

    const weaponsHtml = Object.entries(u.weapons).map(([wid, cnt]) => {
      const spec = catalog.weapons[wid] || { name: wid, max_range_nm: 0, target_domains: [] };
      const cd = u.weapon_cooldowns[wid] || 0;
      const isArmed = fireMode && fireMode.unitId === u.id && fireMode.weaponId === wid;
      const btn = isFriendly && u.alive && cnt > 0
        ? `<button class="btn btn-xs ${isArmed ? 'btn-danger' : 'btn-accent'} fire-btn" data-wid="${wid}" data-wname="${escapeHtml(spec.name)}">${isArmed ? 'CANCEL' : 'FIRE'}</button>`
        : `<span class="weapon-meta">${cd > 0 ? `${cd.toFixed(0)}s` : ''}</span>`;
      return `
        <div class="weapon-row">
          <div class="weapon-info">
            <span class="weapon-name">${escapeHtml(spec.name)}</span>
            <span class="weapon-meta">QTY: ${cnt} · ${spec.max_range_nm} nm · ${spec.target_domains.join('/')}</span>
          </div>
          ${btn}
        </div>
      `;
    }).join('');

    let airWingHtml = '';
    if (isFriendly && u.alive && Object.keys(u.air_wing || {}).length > 0) {
      const btns = Object.entries(u.air_wing).map(([aid, cnt]) => {
        const pname = (catalog.platforms[aid] && catalog.platforms[aid].symbol) || aid;
        return `<button class="btn btn-xs launch-ac-btn" data-aid="${aid}" ${cnt <= 0 || u.launch_cooldown_s > 0 ? 'disabled' : ''}>LAUNCH ${pname} (${cnt})</button>`;
      }).join('');
      airWingHtml = `
        <div class="insp-card">
          <div class="sub-title">FLIGHT DECK / HANGAR ${u.launch_cooldown_s > 0 ? `(CYCLE ${u.launch_cooldown_s.toFixed(0)}s)` : ''}</div>
          <div class="btn-row">${btns}</div>
        </div>
      `;
    }

    let aswHtml = '';
    if (isFriendly && u.alive && (u.category === 'HELO' || u.category === 'FRIGATE' || u.category === 'DESTROYER' || u.category === 'CORVETTE')) {
      aswHtml = `
        <div class="insp-card">
          <div class="sub-title">ASW OPERATIONS</div>
          <div class="btn-row">
            <button class="btn btn-xs" id="btnBuoyPassive">DROP PASSIVE BUOY</button>
            <button class="btn btn-xs" id="btnBuoyActive">DROP ACTIVE BUOY</button>
            <button class="btn btn-xs btn-accent" id="btnSonarPing">ACTIVE PING</button>
          </div>
        </div>
      `;
    }

    let depthHtml = '';
    if (isFriendly && u.alive && u.domain === 'SUBSURFACE') {
      depthHtml = `
        <div class="insp-card">
          <div class="sub-title">SUBMARINE DEPTH (LAYER: ${snapshot.environment.thermocline_depth_ft} ft)</div>
          <div class="btn-row">
            <button class="btn btn-xs depth-btn" data-alt="-45">PERI -45</button>
            <button class="btn btn-xs depth-btn" data-alt="-200">ABOVE -200</button>
            <button class="btn btn-xs depth-btn" data-alt="-480">BELOW -480</button>
            <button class="btn btn-xs depth-btn" data-alt="-850">DEEP -850</button>
          </div>
        </div>
      `;
    }

    inspectorBody.innerHTML = `
      <div class="insp-card">
        <div class="insp-header">
          <div>
            <div class="insp-title">${escapeHtml(u.name)}</div>
            <div class="insp-sub">${escapeHtml(u.class_name)} · ${escapeHtml(u.software)}</div>
          </div>
          <span class="li-badge ${u.side === 'RED' ? 'red' : ''}">${u.symbol}</span>
        </div>
        <div class="kv-grid">
          <span class="kv-label">Integrity</span><span class="kv-val">${u.hp.toFixed(0)}/${u.max_hp.toFixed(0)} (${u.health_pct.toFixed(0)}%)</span>
          <span class="kv-label">Course / Speed</span><span class="kv-val">${String(Math.round(u.heading_deg)).padStart(3,'0')}° / ${u.speed_kts.toFixed(1)} kt</span>
          <span class="kv-label">Alt / Depth</span><span class="kv-val">${Math.round(u.alt_ft)} ft${u.is_cavitating ? ' [CAV]' : ''}</span>
          <span class="kv-label">Emissions</span><span class="kv-val">${u.is_emitting_radar ? 'RADAR ' : ''}${u.is_emitting_sonar ? 'SONAR' : (!u.is_emitting_radar ? 'QUIET' : '')}</span>
          <span class="kv-label">Illuminators</span><span class="kv-val">${u.active_illuminations}/${u.illuminators}</span>
          <span class="kv-label">Decoys / Nixie</span><span class="kv-val">${u.decoys} / ${u.torp_countermeasures}</span>
          <span class="kv-label">Fire / Flooding</span><span class="kv-val" style="color:${(u.fire > 0.05 || u.flooding > 0.05) ? '#f87171' : '#34d399'}">${Math.round(u.fire * 100)}% / ${Math.round(u.flooding * 100)}%</span>
          <span class="kv-label">Data Link</span><span class="kv-val">${u.has_cec ? 'Link 16 + CEC' : u.has_link16 ? 'Link 16' : 'None'}</span>
        </div>
      </div>

      ${isFriendly && u.alive ? `
      <div class="insp-card">
        <div class="sub-title">DOCTRINE & SOFTWARE MODES</div>
        <div class="btn-row">
          <span class="kv-label" style="width:46px">EMCON</span>
          ${['SILENT','REDUCED','ACTIVE'].map((m) => `<button class="btn btn-xs unit-emcon ${u.emcon===m?'btn-active':''}" data-val="${m}">${m}</button>`).join('')}
        </div>
        <div class="btn-row">
          <span class="kv-label" style="width:46px">WRA</span>
          ${['HOLD','TIGHT','FREE'].map((m) => `<button class="btn btn-xs unit-wra ${u.wra===m?'btn-active':''}" data-val="${m}">${m}</button>`).join('')}
        </div>
        <div class="btn-row">
          <span class="kv-label" style="width:46px">CMS</span>
          ${['MANUAL','SEMI','AUTO'].map((m) => `<button class="btn btn-xs unit-cms ${u.cms_mode===m?'btn-active':''}" data-val="${m}">${m}</button>`).join('')}
        </div>
        <div class="slider-row">
          <span class="kv-label" style="width:46px">SPEED</span>
          <input type="range" id="spdSlider" min="0" max="${u.max_speed_kts}" step="1" value="${Math.round(u.target_speed_kts)}" />
          <span id="spdVal">${Math.round(u.target_speed_kts)} kt</span>
        </div>
      </div>
      ` : ''}

      ${depthHtml}
      ${airWingHtml}
      ${aswHtml}

      <div class="insp-card">
        <div class="sub-title">SUBSYSTEMS & DAMAGE CONTROL</div>
        ${subsysHtml}
      </div>

      <div class="insp-card">
        <div class="sub-title">MAGAZINE / WEAPONS</div>
        ${weaponsHtml || '<div class="empty-state">No weapons embarked.</div>'}
      </div>
    `;

    // Bind inspector events
    inspectorBody.querySelectorAll('.unit-emcon').forEach((b) => {
      b.addEventListener('click', () => sendCommand({ type: 'SET_EMCON', unit_id: u.id, emcon: b.dataset.val }));
    });
    inspectorBody.querySelectorAll('.unit-wra').forEach((b) => {
      b.addEventListener('click', () => sendCommand({ type: 'SET_WRA', unit_id: u.id, wra: b.dataset.val }));
    });
    inspectorBody.querySelectorAll('.unit-cms').forEach((b) => {
      b.addEventListener('click', () => sendCommand({ type: 'SET_CMS_MODE', unit_id: u.id, cms_mode: b.dataset.val }));
    });
    const spdSlider = document.getElementById('spdSlider');
    const spdVal = document.getElementById('spdVal');
    if (spdSlider) {
      spdSlider.addEventListener('input', () => { spdVal.textContent = `${spdSlider.value} kt`; });
      spdSlider.addEventListener('change', () => sendCommand({ type: 'SET_SPEED', unit_id: u.id, speed_kts: Number(spdSlider.value) }));
    }
    inspectorBody.querySelectorAll('.depth-btn').forEach((b) => {
      b.addEventListener('click', () => sendCommand({ type: 'SET_DEPTH', unit_id: u.id, alt_ft: Number(b.dataset.alt) }));
    });
    inspectorBody.querySelectorAll('.launch-ac-btn').forEach((b) => {
      b.addEventListener('click', () => sendCommand({ type: 'LAUNCH_AIRCRAFT', unit_id: u.id, air_platform_id: b.dataset.aid }));
    });
    const btnBuoyP = document.getElementById('btnBuoyPassive');
    if (btnBuoyP) btnBuoyP.addEventListener('click', () => sendCommand({ type: 'DROP_SONOBUOY', unit_id: u.id, active: false }));
    const btnBuoyA = document.getElementById('btnBuoyActive');
    if (btnBuoyA) btnBuoyA.addEventListener('click', () => sendCommand({ type: 'DROP_SONOBUOY', unit_id: u.id, active: true }));
    const btnPing = document.getElementById('btnSonarPing');
    if (btnPing) btnPing.addEventListener('click', () => sendCommand({ type: 'SONAR_PING', unit_id: u.id }));

    inspectorBody.querySelectorAll('.fire-btn').forEach((b) => {
      b.addEventListener('click', () => {
        const wid = b.dataset.wid;
        if (fireMode && fireMode.unitId === u.id && fireMode.weaponId === wid) {
          fireMode = null;
          fireBanner.classList.add('hidden');
        } else {
          fireMode = { unitId: u.id, weaponId: wid, weaponName: b.dataset.wname };
          fireBanner.textContent = `ARMED: ${b.dataset.wname} — CLICK TARGET TRACK (ESC TO CANCEL)`;
          fireBanner.classList.remove('hidden');
        }
        lastInspectorSig = '';
        renderInspector();
      });
    });
  }

  function attemptFireOnTrack(trackId) {
    if (!fireMode) return;
    sendCommand({
      type: 'FIRE_WEAPON',
      unit_id: fireMode.unitId,
      weapon_id: fireMode.weaponId,
      track_id: trackId,
    });
    fireMode = null;
    fireBanner.classList.add('hidden');
    lastInspectorSig = '';
    renderInspector();
  }

  function renderEvents() {
    if (!snapshot.events || !snapshot.events.length) return;
    const newest = snapshot.events[0].id;
    if (newest === lastEventId) return;
    lastEventId = newest;

    eventLog.innerHTML = snapshot.events.map((e) => `
      <div class="log-entry log-${e.severity}">
        <span class="log-time">[${formatTime(e.sim_time_s)}]</span>${escapeHtml(e.message)}
      </div>
    `).join('');
  }

  // ---- Tactical Canvas Rendering ----
  function renderCanvas() {
    requestAnimationFrame(renderCanvas);
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (w === 0 || h === 0) return;

    // Background radial tint
    const bgGrad = ctx.createRadialGradient(w / 2, h / 2, 20, w / 2, h / 2, Math.max(w, h) * 0.7);
    bgGrad.addColorStop(0, '#091522');
    bgGrad.addColorStop(1, '#040910');
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, w, h);

    if (!snapshot) return;

    drawGridAndRings();

    // Sonar buoys
    for (const b of snapshot.sonobuoys) {
      const p = worldToScreen(b.x_nm, b.y_nm);
      ctx.save();
      ctx.strokeStyle = b.active ? 'rgba(56, 189, 248, 0.45)' : 'rgba(52, 211, 153, 0.35)';
      ctx.setLineDash([3, 4]);
      ctx.beginPath();
      ctx.arc(p.x, p.y, b.radius_nm * cam.scale, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = b.active ? '#38bdf8' : '#34d399';
      ctx.beginPath();
      ctx.arc(p.x, p.y, 2.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    // Datalink graph (Link 16 / CEC)
    if (chkLinks.checked) {
      const uMap = {};
      for (const u of snapshot.units) uMap[u.id] = u;
      ctx.save();
      for (const link of snapshot.datalinks) {
        const a = uMap[link.a];
        const b = uMap[link.b];
        if (!a || !b) continue;
        const pa = worldToScreen(a.x_nm, a.y_nm);
        const pb = worldToScreen(b.x_nm, b.y_nm);
        ctx.strokeStyle = link.cec ? 'rgba(56, 189, 248, 0.22)' : 'rgba(148, 163, 184, 0.14)';
        ctx.lineWidth = link.cec ? 1.2 : 0.9;
        ctx.setLineDash(link.cec ? [4, 4] : [2, 6]);
        ctx.beginPath();
        ctx.moveTo(pa.x, pa.y);
        ctx.lineTo(pb.x, pb.y);
        ctx.stroke();
      }
      ctx.restore();
    }

    // Sensor & Weapon rings for selected unit (or subtle radar rings for friendly)
    for (const u of snapshot.units) {
      if (!u.alive || u.side !== snapshot.player_side) continue;
      const isSel = selectedType === 'unit' && selectedId === u.id;
      const p = worldToScreen(u.x_nm, u.y_nm);

      if (chkRadar.checked && u.is_emitting_radar && u.radar_range_nm > 0) {
        ctx.save();
        ctx.strokeStyle = isSel ? 'rgba(56, 189, 248, 0.5)' : 'rgba(56, 189, 248, 0.12)';
        ctx.lineWidth = isSel ? 1.3 : 0.8;
        ctx.beginPath();
        ctx.arc(p.x, p.y, u.radar_range_nm * cam.scale, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }
      if (chkSonar.checked && (u.sonar_passive_range_nm > 0 || u.sonar_active_range_nm > 0)) {
        ctx.save();
        if (u.sonar_passive_range_nm > 0) {
          ctx.strokeStyle = isSel ? 'rgba(52, 211, 153, 0.48)' : 'rgba(52, 211, 153, 0.12)';
          ctx.setLineDash([4, 4]);
          ctx.beginPath();
          ctx.arc(p.x, p.y, u.sonar_passive_range_nm * cam.scale, 0, Math.PI * 2);
          ctx.stroke();
        }
        if (u.is_emitting_sonar && u.sonar_active_range_nm > 0) {
          ctx.setLineDash([]);
          ctx.strokeStyle = isSel ? 'rgba(16, 185, 129, 0.6)' : 'rgba(16, 185, 129, 0.2)';
          ctx.beginPath();
          ctx.arc(p.x, p.y, u.sonar_active_range_nm * cam.scale, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.restore();
      }
      if ((chkWeapons.checked || isSel) && u.max_weapon_range_nm > 0 && isSel) {
        ctx.save();
        ctx.strokeStyle = 'rgba(251, 191, 36, 0.35)';
        ctx.setLineDash([6, 4]);
        ctx.beginPath();
        ctx.arc(p.x, p.y, u.max_weapon_range_nm * cam.scale, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }

      // Draw waypoints
      if (u.waypoints && u.waypoints.length) {
        ctx.save();
        ctx.strokeStyle = 'rgba(56, 189, 248, 0.45)';
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
        for (const [wx, wy] of u.waypoints) {
          const wp = worldToScreen(wx, wy);
          ctx.lineTo(wp.x, wp.y);
          ctx.arc(wp.x, wp.y, 2.5, 0, Math.PI * 2);
        }
        ctx.stroke();
        ctx.restore();
      }
    }

    // Visual pulses (explosions, intercepts, sonar pings, decoys)
    for (const pulse of snapshot.pulses) {
      const p = worldToScreen(pulse.x_nm, pulse.y_nm);
      const r = Math.max(4, pulse.radius_nm * cam.scale * (0.3 + pulse.progress * 1.1));
      const alpha = Math.max(0, 1 - pulse.progress);
      const color = pulse.kind === 'EXPLOSION' || pulse.kind === 'HIT'
        ? `rgba(248, 113, 113, ${alpha})`
        : pulse.kind === 'INTERCEPT'
        ? `rgba(251, 191, 36, ${alpha})`
        : pulse.kind === 'SONAR_PING'
        ? `rgba(52, 211, 153, ${alpha * 0.7})`
        : pulse.kind === 'DECOY'
        ? `rgba(167, 139, 250, ${alpha})`
        : `rgba(56, 189, 248, ${alpha * 0.7})`;
      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = pulse.kind === 'EXPLOSION' ? 3 : 1.6;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    // Active weapons & trails
    for (const wp of snapshot.weapons) {
      const isBlue = wp.side === snapshot.player_side;
      const color = wp.flight_profile === 'TORPEDO'
        ? (isBlue ? '#34d399' : '#fb923c')
        : (isBlue ? '#fde047' : '#f87171');
      if (wp.trail && wp.trail.length > 1) {
        ctx.save();
        ctx.strokeStyle = isBlue ? 'rgba(253, 224, 71, 0.35)' : 'rgba(248, 113, 113, 0.42)';
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        wp.trail.forEach(([tx, ty], i) => {
          const tp = worldToScreen(tx, ty);
          if (i === 0) ctx.moveTo(tp.x, tp.y);
          else ctx.lineTo(tp.x, tp.y);
        });
        const cur = worldToScreen(wp.x_nm, wp.y_nm);
        ctx.lineTo(cur.x, cur.y);
        ctx.stroke();
        ctx.restore();
      }
      const p = worldToScreen(wp.x_nm, wp.y_nm);
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate((wp.heading_deg * Math.PI) / 180);
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.moveTo(0, -5);
      ctx.lineTo(3, 4);
      ctx.lineTo(-3, 4);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }

    // Draw COP tracks (uncertainty ellipse + NTDS symbol)
    for (const trk of snapshot.tracks) {
      const p = worldToScreen(trk.x_nm, trk.y_nm);
      const isSel = selectedType === 'track' && selectedId === trk.id;
      const color = trk.classification === 'HOSTILE' ? '#f87171' : '#fbbf24';

      // Uncertainty ellipse
      ctx.save();
      const errPx = Math.max(6, trk.error_nm * cam.scale);
      ctx.strokeStyle = trk.classification === 'HOSTILE' ? 'rgba(248,113,113,0.28)' : 'rgba(251,191,36,0.28)';
      ctx.fillStyle = trk.classification === 'HOSTILE' ? 'rgba(248,113,113,0.06)' : 'rgba(251,191,36,0.05)';
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.arc(p.x, p.y, Math.min(errPx, 120), 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.restore();

      drawNtdsSymbol(p.x, p.y, trk.domain, false, color, isSel, trk.target_kind === 'MISSILE');

      if (chkLabels.checked) {
        ctx.save();
        ctx.font = '10px Cascadia Mono, Consolas, monospace';
        ctx.fillStyle = color;
        ctx.fillText(trk.id + (trk.via_cec ? ' [CEC]' : ''), p.x + 11, p.y - 3);
        ctx.fillStyle = 'rgba(215, 230, 245, 0.72)';
        ctx.fillText(trk.target_kind === 'MISSILE' ? 'INBOUND MSL' : trk.category_guess, p.x + 11, p.y + 8);
        ctx.restore();
      }
    }

    // Draw Units (Friendly + optional Truth View Enemies)
    for (const u of snapshot.units) {
      if (!u.alive) continue;
      const isBlue = u.side === snapshot.player_side;
      const p = worldToScreen(u.x_nm, u.y_nm);
      const isSel = selectedType === 'unit' && selectedId === u.id;
      const color = isBlue ? '#38bdf8' : 'rgba(248, 113, 113, 0.55)';

      // Velocity leader vector
      const leaderLen = u.domain === 'AIR' ? 18 : 22;
      const rad = (u.heading_deg * Math.PI) / 180;
      ctx.save();
      ctx.strokeStyle = isBlue ? 'rgba(56, 189, 248, 0.65)' : 'rgba(248, 113, 113, 0.45)';
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      ctx.lineTo(p.x + Math.sin(rad) * leaderLen, p.y - Math.cos(rad) * leaderLen);
      ctx.stroke();
      ctx.restore();

      drawNtdsSymbol(p.x, p.y, u.domain, isBlue, color, isSel, false);

      if (chkLabels.checked) {
        ctx.save();
        ctx.font = 'bold 10px Cascadia Mono, Consolas, monospace';
        ctx.fillStyle = isBlue ? '#e0f2fe' : '#fca5a5';
        ctx.fillText(u.name, p.x + 12, p.y - 2);
        ctx.font = '9px Cascadia Mono, Consolas, monospace';
        ctx.fillStyle = isBlue ? '#7dd3fc' : '#f87171';
        const subTag = `${u.symbol} · ${Math.round(u.speed_kts)}kt${u.is_emitting_radar ? ' · RDR' : ''}${u.is_cavitating ? ' · CAV' : ''}`;
        ctx.fillText(subTag, p.x + 12, p.y + 9);
        ctx.restore();
      }
    }

    // Subtle radar sweep hand
    sweepAngle = (sweepAngle + 0.008) % (Math.PI * 2);
    const origin = worldToScreen(0, 0);
    const sweepR = snapshot.area_radius_nm * cam.scale;
    ctx.save();
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.08)';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(origin.x, origin.y);
    ctx.lineTo(origin.x + Math.sin(sweepAngle) * sweepR, origin.y - Math.cos(sweepAngle) * sweepR);
    ctx.stroke();
    ctx.restore();
  }

  function drawGridAndRings() {
    const rMax = snapshot.area_radius_nm || 180;
    const step = rMax <= 100 ? 15 : 30;
    const origin = worldToScreen(0, 0);

    // Subtle coordinate grid
    ctx.save();
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.055)';
    ctx.lineWidth = 1;
    for (let x = -rMax; x <= rMax; x += step) {
      const p1 = worldToScreen(x, -rMax);
      const p2 = worldToScreen(x, rMax);
      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.stroke();
    }
    for (let y = -rMax; y <= rMax; y += step) {
      const p1 = worldToScreen(-rMax, y);
      const p2 = worldToScreen(rMax, y);
      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.stroke();
    }

    // Range rings
    ctx.font = '10px Cascadia Mono, Consolas, monospace';
    ctx.fillStyle = 'rgba(125, 211, 252, 0.35)';
    for (let r = step; r <= rMax; r += step) {
      ctx.strokeStyle = r === rMax ? 'rgba(56, 189, 248, 0.25)' : 'rgba(56, 189, 248, 0.09)';
      ctx.beginPath();
      ctx.arc(origin.x, origin.y, r * cam.scale, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillText(`${r} nm`, origin.x + 4, origin.y - r * cam.scale + 11);
    }

    // Crosshairs
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.14)';
    ctx.beginPath();
    ctx.moveTo(origin.x - 12, origin.y);
    ctx.lineTo(origin.x + 12, origin.y);
    ctx.moveTo(origin.x, origin.y - 12);
    ctx.lineTo(origin.x, origin.y + 12);
    ctx.stroke();
    ctx.restore();
  }

  function drawNtdsSymbol(x, y, domain, isFriendly, color, isSelected, isMissile) {
    ctx.save();
    ctx.translate(x, y);
    ctx.strokeStyle = color;
    ctx.fillStyle = 'rgba(6, 13, 20, 0.85)';
    ctx.lineWidth = isSelected ? 2.4 : 1.6;
    const s = isMissile ? 5 : 8;

    if (isSelected) {
      ctx.save();
      ctx.strokeStyle = '#ffffff';
      ctx.setLineDash([3, 2]);
      ctx.beginPath();
      ctx.arc(0, 0, 14, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    ctx.beginPath();
    if (isFriendly) {
      if (domain === 'AIR') {
        ctx.arc(0, 0, s, Math.PI, 0, false);
      } else if (domain === 'SUBSURFACE') {
        ctx.arc(0, 0, s, 0, Math.PI, false);
      } else {
        ctx.arc(0, 0, s, 0, Math.PI * 2);
      }
    } else {
      if (domain === 'AIR') {
        ctx.moveTo(-s, 2);
        ctx.lineTo(0, -s);
        ctx.lineTo(s, 2);
      } else if (domain === 'SUBSURFACE') {
        ctx.moveTo(-s, -2);
        ctx.lineTo(0, s);
        ctx.lineTo(s, -2);
      } else {
        ctx.moveTo(0, -s);
        ctx.lineTo(s, 0);
        ctx.lineTo(0, s);
        ctx.lineTo(-s, 0);
        ctx.closePath();
      }
    }
    ctx.fill();
    ctx.stroke();

    // Center dot
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(0, 0, 1.8, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  // ---- Input Handling ----
  function findHit(sx, sy) {
    if (!snapshot) return null;
    let best = null;
    let bestDist = 16;

    for (const trk of snapshot.tracks) {
      const p = worldToScreen(trk.x_nm, trk.y_nm);
      const d = Math.hypot(p.x - sx, p.y - sy);
      if (d < bestDist) {
        bestDist = d;
        best = { type: 'track', id: trk.id };
      }
    }
    for (const u of snapshot.units) {
      if (!u.alive) continue;
      const p = worldToScreen(u.x_nm, u.y_nm);
      const d = Math.hypot(p.x - sx, p.y - sy);
      if (d < bestDist) {
        bestDist = d;
        best = { type: 'unit', id: u.id };
      }
    }
    return best;
  }

  canvas.addEventListener('mousedown', (e) => {
    if (e.button === 0) {
      cam.dragging = true;
      cam.dragMoved = false;
      cam.lastMouseX = e.offsetX;
      cam.lastMouseY = e.offsetY;
    }
  });

  window.addEventListener('mousemove', (e) => {
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    if (sx >= 0 && sy >= 0 && sx <= rect.width && sy <= rect.height) {
      cursorWorld = screenToWorld(sx, sy);
      let refText = `BRG: --- | RNG: ---`;
      if (snapshot && selectedType === 'unit' && selectedId) {
        const u = snapshot.units.find((x) => x.id === selectedId);
        if (u) {
          const b = Math.round(bearingDeg(u.x_nm, u.y_nm, cursorWorld.x, cursorWorld.y));
          const r = distNm(u.x_nm, u.y_nm, cursorWorld.x, cursorWorld.y);
          refText = `BRG: ${String(b).padStart(3,'0')}° | RNG: ${r.toFixed(1)} nm`;
        }
      }
      cursorReadout.textContent = `X: ${cursorWorld.x.toFixed(1)} NM | Y: ${cursorWorld.y.toFixed(1)} NM | ${refText}`;
    }

    if (cam.dragging) {
      const dx = e.clientX - rect.left - cam.lastMouseX;
      const dy = e.clientY - rect.top - cam.lastMouseY;
      if (Math.hypot(dx, dy) > 2) cam.dragMoved = true;
      cam.x -= dx / cam.scale;
      cam.y += dy / cam.scale;
      cam.lastMouseX = e.clientX - rect.left;
      cam.lastMouseY = e.clientY - rect.top;
    }
  });

  window.addEventListener('mouseup', (e) => {
    if (e.button === 0 && cam.dragging) {
      cam.dragging = false;
      if (!cam.dragMoved) {
        const rect = canvas.getBoundingClientRect();
        const sx = e.clientX - rect.left;
        const sy = e.clientY - rect.top;
        if (sx >= 0 && sy >= 0 && sx <= rect.width && sy <= rect.height) {
          const hit = findHit(sx, sy);
          if (hit) {
            if (fireMode && hit.type === 'track') {
              attemptFireOnTrack(hit.id);
              return;
            }
            selectedType = hit.type;
            selectedId = hit.id;
            lastInspectorSig = '';
            renderOOB();
            renderTrackList();
            renderInspector();
          }
        }
      }
    }
  });

  canvas.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    if (!snapshot || selectedType !== 'unit' || !selectedId) return;
    const u = snapshot.units.find((x) => x.id === selectedId);
    if (!u || u.side !== snapshot.player_side || !u.alive) return;
    const world = screenToWorld(e.offsetX, e.offsetY);
    sendCommand({
      type: 'SET_WAYPOINT',
      unit_id: u.id,
      x_nm: world.x,
      y_nm: world.y,
      append: e.shiftKey,
    });
  });

  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    const before = screenToWorld(e.offsetX, e.offsetY);
    const factor = e.deltaY < 0 ? 1.15 : 0.87;
    cam.scale = Math.max(0.7, Math.min(24.0, cam.scale * factor));
    const after = screenToWorld(e.offsetX, e.offsetY);
    cam.x += before.x - after.x;
    cam.y += before.y - after.y;
  }, { passive: false });

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && fireMode) {
      fireMode = null;
      fireBanner.classList.add('hidden');
      lastInspectorSig = '';
      renderInspector();
    } else if (e.key === ' ' && snapshot) {
      e.preventDefault();
      sendCommand({ type: 'SET_PAUSE', paused: !snapshot.paused });
    }
  });

  window.addEventListener('resize', resizeCanvas);

  // Topbar / Sidebar controls
  btnPause.addEventListener('click', () => {
    if (snapshot) sendCommand({ type: 'SET_PAUSE', paused: !snapshot.paused });
  });

  document.querySelectorAll('.speed-btn').forEach((b) => {
    b.addEventListener('click', () => sendCommand({ type: 'SET_TIME_SCALE', scale: Number(b.dataset.speed) }));
  });

  document.querySelectorAll('.fleet-emcon').forEach((b) => {
    b.addEventListener('click', () => sendCommand({ type: 'SET_FLEET_EMCON', emcon: b.dataset.emcon }));
  });

  scenarioSelect.addEventListener('change', () => switchScenario(scenarioSelect.value));
  btnReloadScenario.addEventListener('click', () => switchScenario(scenarioSelect.value));
  btnOutcomeRestart.addEventListener('click', () => switchScenario(scenarioSelect.value));
  btnCenterMap.addEventListener('click', fitArena);

  chkTruth.addEventListener('change', () => {
    truthView = chkTruth.checked;
    connectStream();
  });

  // Boot
  loadInitial();
  requestAnimationFrame(renderCanvas);
})();
