// Estado global de la aplicación
const state = {
  currentTab: 'novedades',
  searchQuery: '',
  isSearchingRemote: false,
  isRemoteResults: false,
  cache: {},
  currentList: [],
  selectedItem: null,
  downloadPanelOpen: false,
  extraOptions: [],
  onlyWithExtraSources: false
};

// URL base del backend en Render o entorno local
const BACKEND_BASE = (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
  ? (window.location.port === '7000' ? '' : 'http://127.0.0.1:7000')
  : 'https://stremio-cinestress.onrender.com';

const API_SEARCH_URL = `${BACKEND_BASE}/api/search`;
const API_OPTIONS_URL = `${BACKEND_BASE}/api/media-options`;
const API_DOWNLOAD_URL = `${BACKEND_BASE}/api/download`;
const API_EXTRA_OPTIONS_URL = `${BACKEND_BASE}/api/extra-options`;
const API_EXT_URL = `${BACKEND_BASE}/ext`;

let searchDebounceTimer = null;
let searchAbortController = null;

// Elementos del DOM
const elements = {
  grid: document.getElementById('media-grid'),
  searchInput: document.getElementById('search-input'),
  filterExtraSources: document.getElementById('filter-extra-sources'),
  tabButtons: document.querySelectorAll('.tab-btn'),
  modal: document.getElementById('item-modal'),
  modalClose: document.getElementById('modal-close'),
  statMovies: document.getElementById('stat-movies'),
  statSeries: document.getElementById('stat-series'),
  statDocu: document.getElementById('stat-docu'),
  statCartoons: document.getElementById('stat-cartoons'),
  statAnime: document.getElementById('stat-anime'),
  statMusic: document.getElementById('stat-music'),
  statRetro: document.getElementById('stat-retro'),
  btnOpenStremio: document.getElementById('btn-open-stremio'),
  btnOfflineDownload: document.getElementById('btn-offline-download'),
  btnCheckSources: document.getElementById('btn-check-sources'),
  sourcesCheckResult: document.getElementById('sources-check-result'),
  btnTmdb: document.getElementById('btn-open-tmdb'),
  downloadPanel: document.getElementById('download-panel'),
  downloadKeyForm: document.getElementById('download-key-form'),
  downloadContent: document.getElementById('download-content'),
  inputDlKey: document.getElementById('input-dl-key'),
  btnSaveDlKey: document.getElementById('btn-save-dl-key'),
  btnChangeAdKey: document.getElementById('btn-change-ad-key'),
  downloadStatus: document.getElementById('download-status'),
  bbddStatus: document.getElementById('bbdd-status'),
  bbddOptions: document.getElementById('bbdd-options'),
  extraStatus: document.getElementById('extra-status'),
  extraOptions: document.getElementById('extra-options')
};

// Imagen por defecto si un poster falla o no existe
const FALLBACK_POSTER = 'data:image/svg+xml;charset=UTF-8,%3Csvg%20width%3D%22300%22%20height%3D%22450%22%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%3E%3Crect%20width%3D%22300%22%20height%3D%22450%22%20fill%3D%22%23141a29%22%2F%3E%3Ctext%20x%3D%2250%25%22%20y%3D%2250%25%22%20fill%3D%22%2394a3b8%22%20font-size%3D%2220%22%20text-anchor%3D%22middle%22%20dy%3D%22.3em%22%3ESin%20Car%C3%A1tula%3C%2Ftext%3E%3C%2Fsvg%3E';

// Escapamos cualquier dato que venga de la BBDD o de la API antes de insertarlo como HTML.
function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// Solo aceptamos pósters de TMDB o el fallback local para evitar URLs arbitrarias.
function safeImageUrl(value) {
  const url = String(value || '').trim();
  if (url.startsWith('https://image.tmdb.org/') || url.startsWith('data:image/')) {
    return url;
  }
  return FALLBACK_POSTER;
}

// Carga las estadísticas iniciales desde stats.json
async function loadStats() {
  try {
    const res = await fetch('data/stats.json');
    if (!res.ok) return;
    const data = await res.json();
    if (elements.statMovies) elements.statMovies.textContent = Number(data.movies || 0).toLocaleString();
    if (elements.statSeries) elements.statSeries.textContent = Number(data.series || 0).toLocaleString();
    if (elements.statDocu) elements.statDocu.textContent = Number(data.documentaries || 0).toLocaleString();
    if (elements.statCartoons) elements.statCartoons.textContent = Number(data.cartoons || 0).toLocaleString();
    if (elements.statAnime) elements.statAnime.textContent = Number(data.anime || 0).toLocaleString();
    if (elements.statMusic) elements.statMusic.textContent = Number(data.music || 0).toLocaleString();
    if (elements.statRetro) elements.statRetro.textContent = Number(data.retro || 0).toLocaleString();
  } catch (err) {
    console.warn('No se pudieron cargar las estadísticas:', err);
  }
}

// Carga los datos de la pestaña seleccionada
async function loadTabData(tabName) {
  state.currentTab = tabName;
  state.searchQuery = '';
  state.isRemoteResults = false;
  state.isSearchingRemote = false;
  if (elements.searchInput) elements.searchInput.value = '';
  if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
  if (searchAbortController) searchAbortController.abort();

  elements.tabButtons.forEach(btn => {
    btn.classList.toggle('active', btn.dataset.tab === tabName);
  });

  if (state.cache[tabName]) {
    state.currentList = state.cache[tabName];
    renderGrid();
    return;
  }

  elements.grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 60px; color: #94a3b8;">Cargando contenido...</div>';

  try {
    const res = await fetch(`data/${tabName}.json`);
    if (!res.ok) throw new Error(`HTTP error ${res.status}`);
    const items = await res.json();
    state.cache[tabName] = items;
    state.currentList = items;
    renderGrid();
  } catch (err) {
    elements.grid.innerHTML = `<div style="grid-column: 1/-1; text-align: center; padding: 60px; color: #ef4444;">Error al cargar datos de ${escapeHtml(tabName)}.</div>`;
  }
}

// Filtra una lista por título, género o año
function filtrarLista(lista, query) {
  const q = (query || '').toLowerCase().trim();
  if (!q) return lista;

  return (lista || []).filter(item => {
    const matchTitle = (item.title || '').toLowerCase().includes(q);
    const matchGenre = (item.genres || []).some(g => g.toLowerCase().includes(q));
    const matchYear = (item.year || '').includes(q);
    return matchTitle || matchGenre || matchYear;
  });
}

// Une resultados locales (Neon + TMDB) y remotos sin duplicar por tmdb + tipo
function mergeResultados(locales, remotos) {
  const vistos = new Set();
  const salida = [];

  [...(locales || []), ...(remotos || [])].forEach(item => {
    if (!item || !item.tmdb) return;
    const clave = `${item.type || 'movie'}|${item.tmdb}`;
    if (vistos.has(clave)) return;
    vistos.add(clave);
    salida.push(item);
  });

  return salida;
}

// Filtra y renderiza la cuadrícula de tarjetas
function renderGrid() {
  const query = state.searchQuery.toLowerCase().trim();
  let listToDisplay = state.currentList;

  if (!state.isRemoteResults) {
    listToDisplay = filtrarLista(state.currentList, query);
  }

  if (state.onlyWithExtraSources) {
    listToDisplay = listToDisplay.filter(item => item.has_extra_sources === true);
  }

  if (listToDisplay.length === 0) {
    if (state.isSearchingRemote) {
      elements.grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 60px; color: #94a3b8;"><div style="font-size: 1.5rem; margin-bottom: 12px;">⏳</div>Buscando en toda la base de datos...</div>';
      return;
    }
    if (state.onlyWithExtraSources) {
      elements.grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 60px; color: #94a3b8;">No hay títulos con fuentes extra comprobadas en esta sección.</div>';
      return;
    }
    elements.grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 60px; color: #94a3b8;">No se encontraron resultados para tu búsqueda.</div>';
    return;
  }

  elements.grid.innerHTML = listToDisplay.map(item => {
    const posterUrl = safeImageUrl(item.poster);
    const ratingDisplay = item.rating && item.rating !== '0' ? `★ ${escapeHtml(item.rating)}` : '';
    const typeLabel = item.type === 'series' ? 'Serie' : 'Película';
    const tmdbId = Number(item.tmdb) || 0;
    const itemType = item.type === 'series' ? 'series' : 'movie';
    const extraCount = Number(item.extra_sources_count) || 0;
    const title = escapeHtml(item.title);

    return `
      <article class="media-card" data-tmdb="${tmdbId}" data-type="${itemType}" role="button" tabindex="0">
        <div class="poster-wrapper">
          <img class="poster-img" src="${escapeHtml(posterUrl)}" alt="${title}" loading="lazy">
          ${ratingDisplay ? `<span class="rating-badge">${ratingDisplay}</span>` : ''}
          ${item.has_extra_sources ? `<span class="extra-badge" title="Fuentes extra comprobadas">⚡ ${extraCount}</span>` : ''}
          <span class="type-badge">${typeLabel}</span>
        </div>
        <div class="card-info">
          <h2 class="card-title" title="${title}">${title}</h2>
          <div class="card-meta">
            <span>${escapeHtml(item.year || 'N/D')}</span>
            <span>${escapeHtml(item.category || '')}</span>
          </div>
        </div>
      </article>
    `;
  }).join('');
}

// Abre el modal de detalle del elemento seleccionado
function openDetailsModal(tmdbId, itemType) {
  const targetTmdb = Number(tmdbId) || 0;
  const item = state.currentList.find(i => Number(i.tmdb) === targetTmdb && (!itemType || i.type === itemType))
            || state.currentList.find(i => Number(i.tmdb) === targetTmdb);
  if (!item) return;

  const itemTmdb = Number(item.tmdb) || 0;
  state.selectedItem = item;
  state.downloadPanelOpen = false;
  state.extraOptions = [];

  if (elements.sourcesCheckResult) {
    if (item.has_extra_sources) {
      const fuentes = (item.extra_sources || []).join(', ');
      const fecha = item.extra_sources_checked_at ? ` · ${item.extra_sources_checked_at}` : '';
      elements.sourcesCheckResult.textContent =
        `⚡ ${item.extra_sources_count || 0} fuentes extra comprobadas${fuentes ? ` (${fuentes})` : ''}${fecha}.`;
    } else {
      elements.sourcesCheckResult.textContent = "";
    }
  }
  if (elements.btnCheckSources) {
    elements.btnCheckSources.disabled = false;
  }

  const backdropEl = document.getElementById('modal-backdrop-img');
  const posterEl = document.getElementById('modal-poster');
  const titleEl = document.getElementById('modal-title');
  const chipsEl = document.getElementById('modal-chips');
  const plotEl = document.getElementById('modal-plot');

  if (backdropEl) backdropEl.src = safeImageUrl(item.backdrop || item.poster);
  if (posterEl) {
    posterEl.src = safeImageUrl(item.poster);
    posterEl.onerror = () => { posterEl.src = FALLBACK_POSTER; };
  }
  if (titleEl) titleEl.textContent = item.title;
  if (plotEl) plotEl.textContent = item.plot;

  // Generamos etiquetas de información
  const chips = [];
  if (item.year) chips.push(`<span class="chip">📅 ${escapeHtml(item.year)}</span>`);
  if (item.rating && item.rating !== '0') chips.push(`<span class="chip" style="color:#fbbf24;">★ ${escapeHtml(item.rating)}</span>`);
  if (item.category) chips.push(`<span class="chip">🏷️ ${escapeHtml(item.category)}</span>`);
  (item.genres || []).forEach(g => chips.push(`<span class="chip">${escapeHtml(g)}</span>`));
  if (chipsEl) chipsEl.innerHTML = chips.join('');

  // Enlace a TMDB
  const isRetro = state.currentTab === 'retro' || 
                  item.category === 'Retro' || 
                  item.category === 'Telenovela' || 
                  item.category === 'Reality';

  if (elements.btnTmdb) {
    if (isRetro || !itemTmdb) {
      elements.btnTmdb.style.display = 'none';
    } else {
      elements.btnTmdb.style.display = 'inline-flex';
      const tmdbType = item.type === 'series' ? 'tv' : 'movie';
      elements.btnTmdb.href = `https://www.themoviedb.org/${tmdbType}/${itemTmdb}`;
    }
  }

  // Enlace directo a Stremio
  if (elements.btnOpenStremio) {
    const sType = item.type === 'series' ? 'series' : 'movie';
    elements.btnOpenStremio.href = `stremio:///detail/${sType}/tmdb:${itemTmdb}`;
  }

  // Ocultamos el panel de descarga al abrir nuevo modal
  if (elements.downloadPanel) {
    elements.downloadPanel.style.display = 'none';
  }

  elements.modal.classList.add('active');
  document.body.style.overflow = 'hidden';
}

// Cierra el modal de detalle
function closeModal() {
  elements.modal.classList.remove('active');
  document.body.style.overflow = '';
  state.selectedItem = null;
  state.downloadPanelOpen = false;
}

// Alterna la visualización del panel de descarga para iPad/offline
function toggleDownloadPanel() {
  if (!elements.downloadPanel) return;
  state.downloadPanelOpen = !state.downloadPanelOpen;
  elements.downloadPanel.style.display = state.downloadPanelOpen ? 'block' : 'none';

  if (!state.downloadPanelOpen) return;

  const savedKey = (localStorage.getItem('cinestress_ad_key') || '').trim();
  if (!savedKey) {
    elements.downloadKeyForm.style.display = 'block';
    elements.downloadContent.style.display = 'none';
    if (elements.inputDlKey) elements.inputDlKey.focus();
  } else {
    elements.downloadKeyForm.style.display = 'none';
    elements.downloadContent.style.display = 'block';
    loadDownloadOptions(state.selectedItem);
  }
}

// Guarda la API Key de AllDebrid en el almacenamiento local del dispositivo
function saveDownloadKey() {
  const key = (elements.inputDlKey.value || '').trim();
  if (!key) {
    alert("Por favor, introduce tu API Key de AllDebrid.");
    return;
  }
  localStorage.setItem('cinestress_ad_key', key);
  elements.downloadKeyForm.style.display = 'none';
  elements.downloadContent.style.display = 'block';
  loadDownloadOptions(state.selectedItem);
}

// Permite al usuario modificar o borrar su API Key
function changeDownloadKey() {
  localStorage.removeItem('cinestress_ad_key');
  elements.downloadKeyForm.style.display = 'block';
  elements.downloadContent.style.display = 'none';
  if (elements.inputDlKey) {
    elements.inputDlKey.value = '';
    elements.inputDlKey.focus();
  }
}

// Formatea la resolución de una fuente extra
function etiquetaCalidad(quality) {
  return quality ? `${quality}p` : 'HD';
}

// Formatea el tamaño del archivo en GB o MB
function etiquetaTamano(bytes) {
  if (!bytes) return '';
  const gb = bytes / (1024 ** 3);
  if (gb >= 1) return ` · ${gb.toFixed(1)} GB`;
  return ` · ${Math.round(bytes / (1024 ** 2))} MB`;
}

// Reinicia las dos secciones del panel de descargas
function resetDownloadSections() {
  if (elements.bbddStatus) elements.bbddStatus.textContent = "Consultando la base de datos...";
  if (elements.bbddOptions) elements.bbddOptions.innerHTML = "";
  if (elements.extraStatus) elements.extraStatus.textContent = "Consultando fuentes en caché...";
  if (elements.extraOptions) elements.extraOptions.innerHTML = "";
  state.extraOptions = [];
}

// Traduce un error HTTP del backend en un mensaje entendible
function mensajeError(res, seccion) {
  if (res.status === 503) return "La BBDD no está configurada en el servidor.";
  if (res.status === 401) return "Falta la API Key de AllDebrid.";
  if (res.status === 429) return "Demasiadas peticiones. Espera un momento.";
  return `No se pudo consultar ${seccion} (HTTP ${res.status}).`;
}

// Carga las dos secciones de descarga del título seleccionado
async function loadDownloadOptions(item) {
  if (!item) return;

  const adKey = (localStorage.getItem('cinestress_ad_key') || '').trim();
  if (!adKey) return;

  resetDownloadSections();
  elements.downloadStatus.textContent = "Consultando la BBDD y las fuentes extra...";

  if (item.type === 'series') {
    await loadSeriesDownloadOptions(item);
  } else {
    elements.downloadStatus.textContent = "Elige una sección para descargar:";
    await Promise.all([
      cargarBbddPelicula(item),
      cargarExtraPelicula(item, adKey)
    ]);
  }
}

// Sección BBDD para películas
async function cargarBbddPelicula(item) {
  try {
    const res = await fetch(`${API_OPTIONS_URL}?tmdb=${item.tmdb}&type=movie`);
    if (!res.ok) {
      elements.bbddStatus.textContent = `⚠️ ${mensajeError(res, 'la BBDD')}`;
      return;
    }
    const data = await res.json();
    const options = data.options || [];
    if (options.length === 0) {
      elements.bbddStatus.textContent = "No hay enlaces en la BBDD para esta película.";
      return;
    }
    const verificados = options.filter(opt => opt.verificado).length;
    const resumen = verificados > 0
      ? `${verificados} de ${options.length} recacheados`
      : `${options.length} enlace${options.length > 1 ? 's' : ''} sin recachear`;
    elements.bbddStatus.textContent = `${resumen}. Los enlaces muertos se ocultan.`;
    const tmdbId = Number(item.tmdb) || 0;
    elements.bbddOptions.innerHTML = options.map((opt, idx) => {
      const audio = opt.audio ? ` [${escapeHtml(opt.audio)}]` : '';
      const info = opt.info ? ` - ${escapeHtml(opt.info)}` : '';
      const optionIndex = Number(opt.index);
      const marca = opt.verificado ? '✓ ' : '';
      const estado = opt.verificado
        ? ' · recacheado'
        : (opt.estado === 'pendiente' || opt.estado === 'procesando' ? ' · pendiente' : '');
      return `
        <button type="button" class="dl-opt-btn" data-action="direct" data-token="${escapeHtml(opt.token || '')}" data-tmdb="${tmdbId}" data-type="movie" data-index="${Number.isFinite(optionIndex) ? optionIndex : idx}">
          <span>${marca}🎬 Calidad ${escapeHtml(opt.calidad)}${audio}${info}${estado}</span>
          <span style="color: #34d399; font-weight: 600;">Descargar archivo 📥</span>
        </button>
      `;
    }).join('');
  } catch (err) {
    elements.bbddStatus.textContent = "⚠️ No se pudo conectar con la BBDD.";
    console.error(err);
  }
}

// Sección de fuentes extra para películas
async function cargarExtraPelicula(item, adKey) {
  try {
    const res = await fetch(API_EXTRA_OPTIONS_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        tmdb: item.tmdb,
        type: 'movie',
        ad_key: adKey,
        title: item.title,
        year: item.year
      })
    });
    if (!res.ok) {
      elements.extraStatus.textContent = `⚠️ ${mensajeError(res, 'las fuentes extra')}`;
      return;
    }
    const data = await res.json();
    state.extraOptions = data.options || [];
    if (state.extraOptions.length === 0) {
      elements.extraStatus.textContent = "No hay fuentes extra cacheadas para este título.";
      return;
    }
    elements.extraStatus.textContent = `${state.extraOptions.length} fuente${state.extraOptions.length > 1 ? 's' : ''} en caché:`;
    elements.extraOptions.innerHTML = state.extraOptions.map((opt, idx) => `
      <button type="button" class="dl-opt-btn" data-action="extra" data-index="${idx}">
        <span>⚡ ${escapeHtml(opt.source)} · ${escapeHtml(etiquetaCalidad(opt.quality))}${escapeHtml(etiquetaTamano(opt.size))}</span>
        <span style="color: #34d399; font-weight: 600;">Descargar archivo 📥</span>
      </button>
    `).join('');
  } catch (err) {
    elements.extraStatus.textContent = "⚠️ No se pudo conectar con las fuentes extra.";
    console.error(err);
  }
}

// Series: estructura de la BBDD y botones de episodios para ambas secciones
async function loadSeriesDownloadOptions(item) {
  try {
    const res = await fetch(`${API_OPTIONS_URL}?tmdb=${item.tmdb}&type=series`);
    if (!res.ok) {
      elements.bbddStatus.textContent = `⚠️ ${mensajeError(res, 'la BBDD')}`;
      mostrarSelectorExtraManual();
      return;
    }

    const data = await res.json();
    const structure = data.structure || {};
    const availability = data.availability || {};
    const seasons = Object.keys(structure).sort((a, b) => Number(a) - Number(b));

    if (seasons.length === 0) {
      elements.bbddStatus.textContent = "No hay capítulos en la BBDD para esta serie.";
      mostrarSelectorExtraManual();
      return;
    }

    elements.downloadStatus.textContent = "Selecciona temporada y capítulo en la sección que prefieras:";
    elements.bbddStatus.textContent = "Prioridad 1080p, sin 4K. ✓ = recacheado; los episodios sin enlaces vivos se ocultan.";
    elements.extraStatus.textContent = "Solo se muestran capítulos cacheados en AllDebrid.";

    let bbddHtml = '';
    let extraHtml = '';
    const tmdbId = Number(item.tmdb) || 0;
    seasons.forEach(s => {
      const season = Number(s);
      if (!Number.isFinite(season)) return;
      const episodes = structure[s] || [];
      let seasonBbddHtml = '';
      let seasonExtraHtml = '';

      episodes.forEach(e => {
        const episode = Number(e);
        if (!Number.isFinite(episode)) return;
        const label = `T${season}xE${episode.toString().padStart(2, '0')}`;
        const estado = (availability[String(season)] || {})[String(episode)] || null;
        const ok = estado ? Number(estado.ok) || 0 : 0;
        const pendientes = estado
          ? (Number(estado.pendiente) || 0) + (Number(estado.procesando) || 0)
          : 0;
        const muertos = estado ? Number(estado.muerto) || 0 : 0;
        const desconocidos = estado ? Number(estado.desconocido) || 0 : 0;
        const todosMuertos = estado && muertos > 0 && ok === 0 && pendientes === 0 && desconocidos === 0;

        if (!todosMuertos) {
          const marca = ok > 0 ? '✓ ' : '';
          const detalle = ok > 0
            ? `${ok} enlace${ok > 1 ? 's' : ''} recacheado${ok > 1 ? 's' : ''}`
            : (pendientes > 0 ? 'pendiente de recachear' : 'sin comprobar');
          seasonBbddHtml += `
            <button type="button" class="dl-opt-btn" style="padding: 6px 10px; font-size: 0.8rem;" data-action="direct" data-tmdb="${tmdbId}" data-type="series" data-index="0" data-season="${season}" data-episode="${episode}" title="${escapeHtml(detalle)}">
              ${marca}${label} 📥
            </button>
          `;
        }

        seasonExtraHtml += `
          <button type="button" class="dl-opt-btn" style="padding: 6px 10px; font-size: 0.8rem;" data-action="series-extra" data-season="${season}" data-episode="${episode}" title="Descarga desde fuentes extra">
            ${label} 📥
          </button>
        `;
      });

      if (seasonBbddHtml) {
        bbddHtml += `<div style="margin-top: 8px; font-weight: 600; color: #a5b4fc; font-size: 0.85rem;">Temporada ${season}:</div>`;
        bbddHtml += `<div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px;">${seasonBbddHtml}</div>`;
      }
      extraHtml += `<div style="margin-top: 8px; font-weight: 600; color: #a5b4fc; font-size: 0.85rem;">Temporada ${season}:</div>`;
      extraHtml += `<div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px;">${seasonExtraHtml}</div>`;
    });
    elements.bbddOptions.innerHTML = bbddHtml;
    elements.extraOptions.innerHTML = extraHtml;
  } catch (err) {
    elements.bbddStatus.textContent = "⚠️ No se pudo conectar con la BBDD.";
    mostrarSelectorExtraManual();
    console.error(err);
  }
}

// Si la BBDD no da la estructura, permitimos buscar un capítulo concreto en las fuentes extra
function mostrarSelectorExtraManual() {
  elements.downloadStatus.textContent = "Elige una sección para descargar:";
  elements.extraStatus.textContent = "Indica temporada y episodio para buscar en las fuentes extra:";
  elements.extraOptions.innerHTML = `
    <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
      <label style="font-size: 0.8rem; color: #cbd5e1;">Temporada
        <input type="number" min="1" value="1" id="extra-season" style="width: 70px; margin-left: 4px; background: rgba(30, 41, 59, 0.8); border: 1px solid rgba(255, 255, 255, 0.15); border-radius: 6px; padding: 5px 8px; color: #fff;">
      </label>
      <label style="font-size: 0.8rem; color: #cbd5e1;">Episodio
        <input type="number" min="1" value="1" id="extra-episode" style="width: 70px; margin-left: 4px; background: rgba(30, 41, 59, 0.8); border: 1px solid rgba(255, 255, 255, 0.15); border-radius: 6px; padding: 5px 8px; color: #fff;">
      </label>
      <button type="button" class="dl-opt-btn" style="padding: 6px 12px; font-size: 0.8rem;" data-action="series-extra-manual">
        Buscar y descargar 📥
      </button>
    </div>
  `;
}

// Descarga una opción de las fuentes extra ya cargada (películas)
function startExtraDownload(index) {
  const opt = state.extraOptions[index];
  if (!opt || !opt.token) {
    alert("No se encontró la fuente seleccionada. Vuelve a abrir el panel de descargas.");
    return;
  }
  window.location.href = `${API_EXT_URL}/${opt.token}`;
}

// Busca el mejor enlace extra de un episodio y lo abre para descargar
async function startSeriesExtraDownload(season, episode) {
  const item = state.selectedItem;
  const adKey = (localStorage.getItem('cinestress_ad_key') || '').trim();
  if (!item || !adKey) {
    alert("Por favor, introduce tu API Key de AllDebrid primero.");
    return;
  }

  elements.extraStatus.textContent = `Buscando T${season}xE${episode} en las fuentes extra...`;
  try {
    const res = await fetch(API_EXTRA_OPTIONS_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        tmdb: item.tmdb,
        type: 'series',
        ad_key: adKey,
        title: item.title,
        year: item.year,
        season: season,
        episode: episode
      })
    });
    if (!res.ok) {
      elements.extraStatus.textContent = `⚠️ ${mensajeError(res, 'las fuentes extra')}`;
      return;
    }
    const data = await res.json();
    const options = data.options || [];
    if (options.length === 0) {
      elements.extraStatus.textContent = `No hay fuentes extra cacheadas para T${season}xE${episode}.`;
      return;
    }
    elements.extraStatus.textContent = `${options.length} fuente${options.length > 1 ? 's' : ''} para T${season}xE${episode}. Abriendo la mejor...`;
    window.location.href = `${API_EXT_URL}/${options[0].token}`;
  } catch (err) {
    elements.extraStatus.textContent = "⚠️ No se pudo conectar con las fuentes extra.";
    console.error(err);
  }
}

// Variante manual cuando la BBDD no aporta la lista de capítulos
function startSeriesExtraManualDownload() {
  const season = Number(document.getElementById('extra-season')?.value || 1);
  const episode = Number(document.getElementById('extra-episode')?.value || 1);
  startSeriesExtraDownload(season, episode);
}

// Comprueba las fuentes extra del título abierto y actualiza el índice en memoria
async function checkSources() {
  const item = state.selectedItem;
  if (!item) return;

  const adKey = (localStorage.getItem('cinestress_ad_key') || '').trim();
  if (!adKey) {
    if (elements.sourcesCheckResult) {
      elements.sourcesCheckResult.innerHTML =
        'Configura tu API Key de AllDebrid para comprobar fuentes. <button type="button" class="sources-check-link" data-action="toggle-download-panel">Abrir panel de descargas</button>';
    }
    return;
  }

  const esSerie = item.type === 'series';
  const season = esSerie ? 1 : null;
  const episode = esSerie ? 1 : null;

  if (elements.btnCheckSources) elements.btnCheckSources.disabled = true;
  if (elements.sourcesCheckResult) {
    elements.sourcesCheckResult.textContent = esSerie
      ? "Consultando fuentes para T1xE1..."
      : "Consultando fuentes extra...";
  }

  try {
    const res = await fetch(API_EXTRA_OPTIONS_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        tmdb: item.tmdb,
        type: item.type || 'movie',
        ad_key: adKey,
        title: item.title,
        year: item.year,
        season: season,
        episode: episode
      })
    });

    if (!res.ok) {
      if (elements.sourcesCheckResult) {
        elements.sourcesCheckResult.textContent = `⚠️ ${mensajeError(res, 'las fuentes extra')}`;
      }
      return;
    }

    const data = await res.json();
    const options = data.options || [];
    const fuentes = [...new Set(options.map(o => o.source).filter(Boolean))];

    actualizarDisponibilidadExtra(item, options, fuentes);

    if (options.length > 0) {
      if (elements.sourcesCheckResult) {
        elements.sourcesCheckResult.textContent = esSerie
          ? `⚡ ${options.length} fuente${options.length > 1 ? 's' : ''} para T1xE1${fuentes.length ? `: ${fuentes.join(', ')}` : ''}.`
          : `⚡ ${options.length} fuente${options.length > 1 ? 's' : ''} extra${fuentes.length ? `: ${fuentes.join(', ')}` : ''}.`;
      }
    } else {
      if (elements.sourcesCheckResult) {
        elements.sourcesCheckResult.textContent = esSerie
          ? "Sin fuentes extra cacheadas para T1xE1. Prueba otro capítulo en el panel de descargas."
          : "Sin fuentes extra cacheadas para este título.";
      }
    }
  } catch (err) {
    if (elements.sourcesCheckResult) {
      elements.sourcesCheckResult.textContent = "⚠️ No se pudo conectar con las fuentes extra.";
    }
    console.error(err);
  } finally {
    if (elements.btnCheckSources) elements.btnCheckSources.disabled = false;
  }
}

// Actualiza el título en la caché local para que el filtro y el badge reflejen la comprobación
function actualizarDisponibilidadExtra(item, options, fuentes) {
  if (!item) return;
  // En series no marcamos negativo por un solo capítulo: puede haber fuentes en otros
  if (item.type === 'series' && options.length === 0) return;

  const datos = {
    has_extra_sources: options.length > 0,
    extra_sources_count: options.length,
    extra_sources: fuentes,
    extra_sources_checked: true,
    extra_sources_checked_at: new Date().toISOString().slice(0, 19).replace('T', ' ')
  };

  const clave = `${item.type || 'movie'}|${item.tmdb}`;
  const actualizar = (lista) => {
    (lista || []).forEach(elemento => {
      if (`${elemento.type || 'movie'}|${elemento.tmdb}` === clave) {
        Object.assign(elemento, datos);
      }
    });
  };

  actualizar(state.currentList);
  Object.values(state.cache).forEach(actualizar);
  renderGrid();
}

// Inicia la descarga directa mediante formulario POST seguro (sin credenciales en URL)
function startDirectDownload(tmdb, type, index = 0, season = 1, episode = 1, token = '') {
  const adKey = (localStorage.getItem('cinestress_ad_key') || '').trim();
  if (!adKey) {
    alert("Por favor, introduce tu API Key de AllDebrid primero.");
    return;
  }

  const tmdbId = Number(tmdb);
  if (!Number.isFinite(tmdbId) || tmdbId <= 0) {
    alert("No se pudo identificar el título.");
    return;
  }

  // Normalizamos los valores que vienen de los atributos data-* antes de enviarlos.
  const downloadIndex = Number(index);
  const downloadSeason = Number(season);
  const downloadEpisode = Number(episode);

  // Creamos un formulario POST invisible para enviar la clave en el body (nunca en la URL ni en el historial)
  const form = document.createElement('form');
  form.method = 'POST';
  form.action = API_DOWNLOAD_URL;
  form.style.display = 'none';

  const fields = {
    tmdb: tmdbId,
    type: type === 'series' ? 'series' : 'movie',
    ad_key: adKey,
    index: Number.isFinite(downloadIndex) ? downloadIndex : 0,
    season: Number.isFinite(downloadSeason) ? downloadSeason : 1,
    episode: Number.isFinite(downloadEpisode) ? downloadEpisode : 1
  };
  if (token) {
    fields.token = token;
  }

  for (const [key, val] of Object.entries(fields)) {
    const input = document.createElement('input');
    input.type = 'hidden';
    input.name = key;
    input.value = val;
    form.appendChild(input);
  }

  document.body.appendChild(form);
  form.submit();
  setTimeout(() => form.remove(), 2000);
}

// Abrimos el modal desde la tarjeta sin usar onclick inline (compatible con CSP).
elements.grid.addEventListener('click', (event) => {
  const card = event.target.closest('.media-card');
  if (!card) return;
  const tmdb = Number(card.dataset.tmdb);
  if (tmdb) openDetailsModal(tmdb, card.dataset.type);
});

elements.grid.addEventListener('keydown', (event) => {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  const card = event.target.closest('.media-card');
  if (!card) return;
  event.preventDefault();
  const tmdb = Number(card.dataset.tmdb);
  if (tmdb) openDetailsModal(tmdb, card.dataset.type);
});

// Sustituimos los pósters rotos por el fallback sin usar onerror inline.
elements.grid.addEventListener('error', (event) => {
  const img = event.target;
  if (!(img instanceof HTMLImageElement) || !img.classList.contains('poster-img')) return;
  if (img.dataset.fallbackApplied === '1') return;
  img.dataset.fallbackApplied = '1';
  img.src = FALLBACK_POSTER;
}, true);

// Delegamos las acciones de los botones generados dinámicamente.
document.addEventListener('click', (event) => {
  const button = event.target.closest('[data-action]');
  if (!button) return;

  const action = button.dataset.action;
  if (action === 'direct') {
    startDirectDownload(
      Number(button.dataset.tmdb) || 0,
      button.dataset.type === 'series' ? 'series' : 'movie',
      Number(button.dataset.index) || 0,
      Number(button.dataset.season) || 1,
      Number(button.dataset.episode) || 1,
      button.dataset.token || ''
    );
  } else if (action === 'extra') {
    startExtraDownload(Number(button.dataset.index) || 0);
  } else if (action === 'series-extra') {
    startSeriesExtraDownload(Number(button.dataset.season) || 1, Number(button.dataset.episode) || 1);
  } else if (action === 'series-extra-manual') {
    startSeriesExtraManualDownload();
  } else if (action === 'toggle-download-panel') {
    toggleDownloadPanel();
  }
});

// Event Listeners para pestañas
elements.tabButtons.forEach(btn => {
  btn.addEventListener('click', () => {
    const tab = btn.dataset.tab;
    if (tab && tab !== state.currentTab) {
      loadTabData(tab);
    }
  });
});

// Manejador de búsqueda con debounce y consulta remota
function onSearchInput(e) {
  const query = (e.target.value || '').trim();
  state.searchQuery = query;

  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer);
  }

  if (!query) {
    if (searchAbortController) {
      searchAbortController.abort();
      searchAbortController = null;
    }
    state.isRemoteResults = false;
    state.isSearchingRemote = false;
    state.currentList = state.cache[state.currentTab] || [];
    renderGrid();
    return;
  }

  state.isRemoteResults = false;
  state.isSearchingRemote = query.length >= 2;
  renderGrid();

  if (query.length >= 2) {
    searchDebounceTimer = setTimeout(async () => {
      if (searchAbortController) {
        searchAbortController.abort();
      }
      searchAbortController = new AbortController();

      try {
        const url = `${API_SEARCH_URL}?q=${encodeURIComponent(query)}&limit=40`;
        const res = await fetch(url, { signal: searchAbortController.signal });
        if (!res.ok) {
          // Si la búsqueda remota no está disponible, seguimos filtrando los datos locales.
          state.isSearchingRemote = false;
          state.currentList = state.cache[state.currentTab] || [];
          renderGrid();
          return;
        }
        const results = await res.json();
        if (state.searchQuery === query && Array.isArray(results)) {
          const locales = filtrarLista(state.cache[state.currentTab] || [], query);
          state.isRemoteResults = true;
          state.isSearchingRemote = false;
          state.currentList = mergeResultados(locales, results);
          renderGrid();
        } else if (state.searchQuery === query) {
          state.isSearchingRemote = false;
          state.currentList = state.cache[state.currentTab] || [];
          renderGrid();
        }
      } catch (err) {
        if (err.name !== 'AbortError') {
          console.warn("Búsqueda remota no disponible o cancelada:", err);
          state.isSearchingRemote = false;
          state.currentList = state.cache[state.currentTab] || [];
          renderGrid();
        }
      }
    }, 350);
  }
}

elements.searchInput.addEventListener('input', onSearchInput);

if (elements.filterExtraSources) {
  elements.filterExtraSources.checked = state.onlyWithExtraSources;
  elements.filterExtraSources.addEventListener('change', (e) => {
    state.onlyWithExtraSources = e.target.checked;
    renderGrid();
  });
}

elements.modalClose.addEventListener('click', closeModal);
elements.modal.addEventListener('click', (e) => {
  if (e.target === elements.modal) closeModal();
});

if (elements.btnOfflineDownload) {
  elements.btnOfflineDownload.addEventListener('click', toggleDownloadPanel);
}

if (elements.btnCheckSources) {
  elements.btnCheckSources.addEventListener('click', checkSources);
}

if (elements.btnSaveDlKey) {
  elements.btnSaveDlKey.addEventListener('click', saveDownloadKey);
}

if (elements.btnChangeAdKey) {
  elements.btnChangeAdKey.addEventListener('click', changeDownloadKey);
}

if (elements.inputDlKey) {
  elements.inputDlKey.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      saveDownloadKey();
    }
  });
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && elements.modal.classList.contains('active')) {
    closeModal();
  }
});

// Inicialización de la aplicación
document.addEventListener('DOMContentLoaded', () => {
  loadStats();
  loadTabData('novedades');
});
