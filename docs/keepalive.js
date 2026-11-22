// Worker de navegador para la cola compartida de keepalive.
// La API key de AllDebrid se queda en localStorage y se envía solo a api.alldebrid.com.

const API_BASE = (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
  ? (window.location.port === '7000' ? '' : 'http://127.0.0.1:7000')
  : 'https://stremio-cinestress.onrender.com';

const LEASE_URL = `${API_BASE}/api/keepalive/lease`;
const REPORT_URL = `${API_BASE}/api/keepalive/report`;
const STATS_URL = `${API_BASE}/api/keepalive/stats`;

const DEAD_CODES = new Set([
  'LINK_DOWN',
  'LINK_HOST_UNAVAILABLE',
  'LINK_NOT_SUPPORTED',
  'LINK_HOST_NOT_SUPPORTED',
  'BAD_LINK',
  'LINK_PASS_PROTECTED',
  'LINK_IS_MISSING',
]);

const FATAL_CODES = new Set([
  'AUTH_MISSING_APIKEY',
  'AUTH_BAD_APIKEY',
  'AUTH_BLOCKED',
  'AUTH_USER_BANNED',
  'NO_SERVER',
  'MUST_BE_PREMIUM',
  'FREE_TRIAL_LIMIT_REACHED',
]);

const state = {
  running: false,
  fatal: false,
  counters: { total: 0, ok: 0, dead: 0, pause: 0, quota: 0, fatal: 0 },
};

const elements = {
  token: document.getElementById('ka-token'),
  adKey: document.getElementById('ka-ad-key'),
  shard: document.getElementById('ka-shard'),
  tipo: document.getElementById('ka-tipo'),
  count: document.getElementById('ka-count'),
  wait: document.getElementById('ka-wait'),
  start: document.getElementById('ka-start'),
  stop: document.getElementById('ka-stop'),
  stats: document.getElementById('ka-stats'),
  status: document.getElementById('ka-status'),
  statsBox: document.getElementById('ka-stats-box'),
  log: document.getElementById('ka-log'),
};

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function log(text, cls = '') {
  const line = document.createElement('div');
  if (cls) line.className = cls;
  line.textContent = `[${new Date().toLocaleTimeString()}] ${text}`;
  elements.log.appendChild(line);
  while (elements.log.childElementCount > 300) {
    elements.log.removeChild(elements.log.firstElementChild);
  }
  elements.log.scrollTop = elements.log.scrollHeight;
}

function setStatus(text) {
  elements.status.textContent = text;
}

function setRunning(running) {
  state.running = running;
  elements.start.disabled = running;
  elements.stop.disabled = !running;
}

function loadSaved() {
  elements.token.value = localStorage.getItem('ka_token') || '';
  elements.adKey.value = localStorage.getItem('cinestress_ad_key') || '';
  elements.shard.value = localStorage.getItem('ka_shard') || '';
  elements.tipo.value = localStorage.getItem('ka_tipo') || '';
}

function saveSettings() {
  localStorage.setItem('ka_token', elements.token.value.trim());
  localStorage.setItem('cinestress_ad_key', elements.adKey.value.trim());
  localStorage.setItem('ka_shard', elements.shard.value.trim());
  localStorage.setItem('ka_tipo', elements.tipo.value);
}

function workerId() {
  let id = localStorage.getItem('ka_worker');
  if (!id) {
    id = 'web-' + Math.random().toString(36).slice(2, 8);
    localStorage.setItem('ka_worker', id);
  }
  return id;
}

function classify(data) {
  if (!data || typeof data !== 'object') {
    return { status: 'pause', detail: 'respuesta no válida' };
  }
  if (data.status === 'success') {
    const link = data.data && data.data.link ? data.data.link : '';
    return { status: 'ok', link, detail: 'unlock OK' };
  }

  const err = data.error;
  if (!err || typeof err !== 'object') {
    return { status: 'pause', detail: 'error sin código' };
  }

  const code = String(err.code || '').toUpperCase();
  const message = String(err.message || '');
  const detail = `${code} ${message}`.trim();

  if (code.startsWith('AUTH') || FATAL_CODES.has(code)) {
    return { status: 'fatal', detail };
  }
  if (code.includes('DAILY')) {
    return { status: 'quota', detail };
  }
  if (code.includes('LIMIT') || code.includes('QUOTA') || code.includes('TOO_MANY')) {
    return { status: 'pause', detail };
  }
  if (DEAD_CODES.has(code)) {
    return { status: 'dead', detail };
  }
  return { status: 'pause', detail: detail || 'error transitorio' };
}

async function validateAdKey(adKey) {
  const agent = 'PalanteShurs-Web/1.0';
  const res = await fetch(`https://api.alldebrid.com/v4/user?agent=${encodeURIComponent(agent)}`, {
    headers: { Authorization: `Bearer ${adKey}` },
  });
  const data = await res.json().catch(() => null);
  if (!res.ok || !data || data.status !== 'success') {
    const detail = data && data.error ? `${data.error.code || ''} ${data.error.message || ''}` : `HTTP ${res.status}`;
    throw new Error(detail.trim());
  }
}

// Espera aleatoria entre peticiones para no mandar ráfagas perfectas.
function pausaAleatoria() {
  return 200 + Math.random() * 1800;
}

async function processItem(item, adKey) {
  const agent = 'PalanteShurs-Web/1.0';
  const url = `https://api.alldebrid.com/v4/link/unlock?agent=${encodeURIComponent(agent)}&link=${encodeURIComponent(item.url)}`;

  try {
    const res = await fetch(url, {
      headers: { Authorization: `Bearer ${adKey}` },
    });

    let data = null;
    try {
      data = await res.json();
    } catch (err) {
      data = null;
    }

    if (!res.ok && !data) {
      return {
        url: item.url,
        status: res.status === 401 || res.status === 403 ? 'fatal' : 'pause',
        detail: `HTTP ${res.status}`,
      };
    }

    const verdict = classify(data);
    return { url: item.url, status: verdict.status, detail: verdict.detail };
  } catch (err) {
    return { url: item.url, status: 'pause', detail: `red: ${err.message || err}` };
  }
}

async function lease(token, worker, shard, tipo, count) {
  const res = await fetch(LEASE_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, worker, shard: shard || null, tipo: tipo || null, count }),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`lease HTTP ${res.status}: ${text.slice(0, 160)}`);
  }
  return res.json();
}

async function report(token, leaseId, worker, results) {
  const res = await fetch(REPORT_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, lease_id: leaseId, worker, results }),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`report HTTP ${res.status}: ${text.slice(0, 160)}`);
  }
  return res.json();
}

function renderStats(stats) {
  if (!stats || !stats.estados) return;
  const labels = {
    pendiente: 'Pendientes',
    procesando: 'En proceso',
    ok: 'OK',
    muerto: 'Muertos',
  };
  const parts = [`<span class="keepalive-stat"><strong>${stats.total || 0}</strong> total</span>`];
  Object.entries(stats.estados).forEach(([estado, total]) => {
    parts.push(`<span class="keepalive-stat"><strong>${total}</strong> ${labels[estado] || estado}</span>`);
  });
  elements.statsBox.innerHTML = parts.join('');
}

async function refreshStats() {
  const token = elements.token.value.trim();
  if (!token) {
    setStatus('Introduce el token de colaborador.');
    return;
  }
  try {
    const res = await fetch(`${STATS_URL}?token=${encodeURIComponent(token)}&shard=${encodeURIComponent(elements.shard.value.trim())}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    renderStats(await res.json());
  } catch (err) {
    setStatus(`No se pudo leer el progreso: ${err.message}`);
  }
}

async function start() {
  const token = elements.token.value.trim();
  const adKey = elements.adKey.value.trim();
  if (!token) {
    setStatus('Falta el token de colaborador.');
    return;
  }
  if (!adKey) {
    setStatus('Falta tu API key de AllDebrid.');
    return;
  }

  saveSettings();
  setStatus('Validando la API key con AllDebrid...');
  try {
    await validateAdKey(adKey);
  } catch (err) {
    setStatus(`AllDebrid rechazó la key: ${err.message}`);
    log(`Validación fallida: ${err.message}`, 'error');
    return;
  }

  state.fatal = false;
  state.counters = { total: 0, ok: 0, dead: 0, pause: 0, quota: 0, fatal: 0 };
  setRunning(true);
  setStatus('Trabajando...');
  log('Worker iniciado.', 'ok');
  void refreshStats();

  const worker = workerId();
  const count = Math.max(1, Math.min(Number(elements.count.value) || 12, 50));

  try {
    while (state.running) {
      const data = await lease(token, worker, elements.shard.value.trim(), elements.tipo.value, count);
      if (!data.items || data.items.length === 0) {
        if (!elements.wait.checked) {
          setStatus('No hay enlaces pendientes.');
          log('No hay enlaces pendientes.', 'pause');
          break;
        }
        setStatus('Sin pendientes; espero 60 segundos...');
        await sleep(60000);
        continue;
      }

      log(`Lote de ${data.items.length} enlaces (${data.lease_id.slice(0, 8)}).`);
      const results = [];

      for (const item of data.items) {
        if (!state.running) break;
        const result = await processItem(item, adKey);
        results.push(result);
        state.counters.total += 1;
        state.counters[result.status] = (state.counters[result.status] || 0) + 1;

        const title = item.titulo || '(sin título)';
        const extra = item.tipo === 'series' ? ` ${item.temporada}x${item.episodio}` : '';
        if (result.status === 'ok') {
          log(`OK  ${title}${extra} [tmdb-${item.tmdb}]`, 'ok');
        } else if (result.status === 'dead') {
          log(`MUERTO  ${title}${extra} [tmdb-${item.tmdb}] -> ${result.detail}`, 'dead');
        } else if (result.status === 'fatal') {
          log(`FATAL  ${result.detail}`, 'error');
          state.fatal = true;
          break;
        } else {
          log(`PAUSA  ${title}${extra} -> ${result.detail}`, 'pause');
        }

        await sleep(pausaAleatoria());
      }

      if (results.length > 0) {
        await report(token, data.lease_id, worker, results);
      }

      await refreshStats();

      if (state.fatal) {
        setStatus('Worker detenido por un error fatal. Revisa la API key o la IP.');
        log('Detenido por error fatal.', 'error');
        break;
      }
    }
  } catch (err) {
    setStatus(`Error: ${err.message}`);
    log(`Error: ${err.message}`, 'error');
  } finally {
    setRunning(false);
    if (!state.fatal) setStatus('Parado.');
  }
}

function stop() {
  state.running = false;
  setStatus('Parando tras el lote actual...');
  log('Parada solicitada.', 'pause');
}

elements.start.addEventListener('click', start);
elements.stop.addEventListener('click', stop);
elements.stats.addEventListener('click', refreshStats);
elements.token.addEventListener('change', saveSettings);
elements.adKey.addEventListener('change', saveSettings);
elements.shard.addEventListener('change', saveSettings);
elements.tipo.addEventListener('change', saveSettings);

loadSaved();
refreshStats();
