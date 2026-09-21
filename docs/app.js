// Estado global de la aplicación
const state = {
  currentTab: 'novedades',
  searchQuery: '',
  isSearchingRemote: false,
  isRemoteResults: false,
  cache: {},
  currentList: [],
  selectedItem: null,
  downloadPanelOpen: false
};

// URL base del backend en Render o entorno local
const BACKEND_BASE = (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
  ? (window.location.port === '7000' ? '' : 'http://127.0.0.1:7000')
  : 'https://stremio-cinestress.onrender.com';

const API_SEARCH_URL = `${BACKEND_BASE}/api/search`;
const API_OPTIONS_URL = `${BACKEND_BASE}/api/media-options`;
const API_DOWNLOAD_URL = `${BACKEND_BASE}/api/download`;

let searchDebounceTimer = null;
let searchAbortController = null;

// Elementos del DOM
const elements = {
  grid: document.getElementById('media-grid'),
  searchInput: document.getElementById('search-input'),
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
  btnTmdb: document.getElementById('btn-open-tmdb'),
  downloadPanel: document.getElementById('download-panel'),
  downloadKeyForm: document.getElementById('download-key-form'),
  downloadContent: document.getElementById('download-content'),
  inputDlKey: document.getElementById('input-dl-key'),
  btnSaveDlKey: document.getElementById('btn-save-dl-key'),
  btnChangeAdKey: document.getElementById('btn-change-ad-key'),
  downloadStatus: document.getElementById('download-status'),
  downloadOptionsList: document.getElementById('download-options-list')
};

// Imagen por defecto si un poster falla o no existe
const FALLBACK_POSTER = 'data:image/svg+xml;charset=UTF-8,%3Csvg%20width%3D%22300%22%20height%3D%22450%22%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%3E%3Crect%20width%3D%22300%22%20height%3D%22450%22%20fill%3D%22%23141a29%22%2F%3E%3Ctext%20x%3D%2250%25%22%20y%3D%2250%25%22%20fill%3D%22%2394a3b8%22%20font-size%3D%2220%22%20text-anchor%3D%22middle%22%20dy%3D%22.3em%22%3ESin%20Car%C3%A1tula%3C%2Ftext%3E%3C%2Fsvg%3E';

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
    elements.grid.innerHTML = `<div style="grid-column: 1/-1; text-align: center; padding: 60px; color: #ef4444;">Error al cargar datos de ${tabName}.</div>`;
  }
}

// Filtra y renderiza la cuadrícula de tarjetas
function renderGrid() {
  const query = state.searchQuery.toLowerCase().trim();
  let listToDisplay = state.currentList;

  if (!state.isRemoteResults && query) {
    listToDisplay = state.currentList.filter(item => {
      const matchTitle = (item.title || '').toLowerCase().includes(query);
      const matchGenre = (item.genres || []).some(g => g.toLowerCase().includes(query));
      const matchYear = (item.year || '').includes(query);
      return matchTitle || matchGenre || matchYear;
    });
  }

  if (listToDisplay.length === 0) {
    if (state.isSearchingRemote) {
      elements.grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 60px; color: #94a3b8;"><div style="font-size: 1.5rem; margin-bottom: 12px;">⏳</div>Buscando en toda la base de datos...</div>';
      return;
    }
    elements.grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 60px; color: #94a3b8;">No se encontraron resultados para tu búsqueda.</div>';
    return;
  }

  elements.grid.innerHTML = listToDisplay.map(item => {
    const posterUrl = item.poster || FALLBACK_POSTER;
    const ratingDisplay = item.rating && item.rating !== '0' ? `★ ${item.rating}` : '';
    const typeLabel = item.type === 'series' ? 'Serie' : 'Película';

    return `
      <article class="media-card" onclick="openDetailsModal(${item.tmdb}, '${item.type}')">
        <div class="poster-wrapper">
          <img class="poster-img" src="${posterUrl}" alt="${item.title}" loading="lazy" onerror="this.src='${FALLBACK_POSTER}'">
          ${ratingDisplay ? `<span class="rating-badge">${ratingDisplay}</span>` : ''}
          <span class="type-badge">${typeLabel}</span>
        </div>
        <div class="card-info">
          <h2 class="card-title" title="${item.title}">${item.title}</h2>
          <div class="card-meta">
            <span>${item.year || 'N/D'}</span>
            <span>${item.category || ''}</span>
          </div>
        </div>
      </article>
    `;
  }).join('');
}

// Abre el modal de detalle del elemento seleccionado
function openDetailsModal(tmdbId, itemType) {
  const item = state.currentList.find(i => i.tmdb === tmdbId && (!itemType || i.type === itemType))
            || state.currentList.find(i => i.tmdb === tmdbId);
  if (!item) return;

  state.selectedItem = item;
  state.downloadPanelOpen = false;

  const backdropEl = document.getElementById('modal-backdrop-img');
  const posterEl = document.getElementById('modal-poster');
  const titleEl = document.getElementById('modal-title');
  const chipsEl = document.getElementById('modal-chips');
  const plotEl = document.getElementById('modal-plot');

  if (backdropEl) backdropEl.src = item.backdrop || item.poster || '';
  if (posterEl) {
    posterEl.src = item.poster || FALLBACK_POSTER;
    posterEl.onerror = () => { posterEl.src = FALLBACK_POSTER; };
  }
  if (titleEl) titleEl.textContent = item.title;
  if (plotEl) plotEl.textContent = item.plot;

  // Generamos etiquetas de información
  const chips = [];
  if (item.year) chips.push(`<span class="chip">📅 ${item.year}</span>`);
  if (item.rating && item.rating !== '0') chips.push(`<span class="chip" style="color:#fbbf24;">★ ${item.rating}</span>`);
  if (item.category) chips.push(`<span class="chip">🏷️ ${item.category}</span>`);
  (item.genres || []).forEach(g => chips.push(`<span class="chip">${g}</span>`));
  if (chipsEl) chipsEl.innerHTML = chips.join('');

  // Enlace a TMDB
  const isRetro = state.currentTab === 'retro' || 
                  item.category === 'Retro' || 
                  item.category === 'Telenovela' || 
                  item.category === 'Reality';

  if (elements.btnTmdb) {
    if (isRetro) {
      elements.btnTmdb.style.display = 'none';
    } else {
      elements.btnTmdb.style.display = 'inline-flex';
      const tmdbType = item.type === 'series' ? 'tv' : 'movie';
      elements.btnTmdb.href = `https://www.themoviedb.org/${tmdbType}/${item.tmdb}`;
    }
  }

  // Enlace directo a Stremio
  if (elements.btnOpenStremio) {
    const sType = item.type === 'series' ? 'series' : 'movie';
    elements.btnOpenStremio.href = `stremio:///detail/${sType}/tmdb:${item.tmdb}`;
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

// Carga las opciones de descarga disponibles para el contenido seleccionado
async function loadDownloadOptions(item) {
  if (!item || !elements.downloadOptionsList) return;

  elements.downloadStatus.textContent = "Consultando calidades y opciones de descarga con el servidor...";
  elements.downloadOptionsList.innerHTML = "";

  try {
    const itemType = item.type || 'movie';
    const res = await fetch(`${API_OPTIONS_URL}?tmdb=${item.tmdb}&type=${itemType}`);
    if (!res.ok) throw new Error(`HTTP error ${res.status}`);
    const data = await res.json();

    if (itemType === 'movie') {
      const options = data.options || [];
      if (options.length === 0) {
        elements.downloadStatus.textContent = "ℹ️ No hay enlaces disponibles en la base de datos para esta película.";
        return;
      }
      elements.downloadStatus.textContent = `Selecciona la calidad deseada (${options.length} disponible${options.length > 1 ? 's' : ''}):`;
      elements.downloadOptionsList.innerHTML = options.map(opt => {
        const audio = opt.audio ? ` [${opt.audio}]` : '';
        const info = opt.info ? ` - ${opt.info}` : '';
        return `
          <button type="button" class="dl-opt-btn" onclick="startDirectDownload(${item.tmdb}, 'movie', ${opt.index})">
            <span>🎬 Calidad ${opt.calidad}${audio}${info}</span>
            <span style="color: #34d399; font-weight: 600;">Descargar archivo 📥</span>
          </button>
        `;
      }).join('');
    } else {
      const structure = data.structure || {};
      const seasons = Object.keys(structure).sort((a, b) => Number(a) - Number(b));
      if (seasons.length === 0) {
        elements.downloadStatus.textContent = "ℹ️ No hay capítulos disponibles para esta serie.";
        return;
      }
      elements.downloadStatus.textContent = "Selecciona temporada y capítulo para descargar (prioridad 1080p, sin 4K y con rotación de espejos):";
      
      let html = '';
      seasons.forEach(s => {
        const episodes = structure[s] || [];
        html += `<div style="margin-top: 8px; font-weight: 600; color: #a5b4fc; font-size: 0.85rem;">Temporada ${s}:</div>`;
        html += `<div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px;">`;
        episodes.forEach(e => {
          html += `
            <button type="button" class="dl-opt-btn" style="padding: 6px 10px; font-size: 0.8rem;" onclick="startDirectDownload(${item.tmdb}, 'series', 0, ${s}, ${e})" title="Descarga directa">
              T${s}xE${e.toString().padStart(2, '0')} 📥
            </button>
          `;
        });
        html += `</div>`;
      });
      elements.downloadOptionsList.innerHTML = html;
    }
  } catch (err) {
    elements.downloadStatus.textContent = "⚠️ Error al conectar con el servidor de descargas. Comprueba tu conexión.";
    console.error(err);
  }
}

// Inicia la descarga directa mediante formulario POST seguro (sin credenciales en URL)
function startDirectDownload(tmdb, type, index = 0, season = 1, episode = 1) {
  const adKey = (localStorage.getItem('cinestress_ad_key') || '').trim();
  if (!adKey) {
    alert("Por favor, introduce tu API Key de AllDebrid primero.");
    return;
  }

  // Creamos un formulario POST invisible para enviar la clave en el body (nunca en la URL ni en el historial)
  const form = document.createElement('form');
  form.method = 'POST';
  form.action = API_DOWNLOAD_URL;
  form.style.display = 'none';

  const fields = {
    tmdb: tmdb,
    type: type,
    ad_key: adKey,
    index: index,
    season: season,
    episode: episode
  };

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
        if (res.ok) {
          const results = await res.json();
          if (state.searchQuery === query && results && Array.isArray(results)) {
            state.isRemoteResults = true;
            state.isSearchingRemote = false;
            state.currentList = results;
            renderGrid();
          }
        }
      } catch (err) {
        if (err.name !== 'AbortError') {
          console.warn("Búsqueda remota no disponible o cancelada:", err);
          state.isSearchingRemote = false;
          renderGrid();
        }
      }
    }, 350);
  }
}

elements.searchInput.addEventListener('input', onSearchInput);
elements.modalClose.addEventListener('click', closeModal);
elements.modal.addEventListener('click', (e) => {
  if (e.target === elements.modal) closeModal();
});

if (elements.btnOfflineDownload) {
  elements.btnOfflineDownload.addEventListener('click', toggleDownloadPanel);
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
