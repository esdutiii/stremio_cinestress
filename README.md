# CineStress (BBDD + Extras) para Stremio (AllDebrid)

Este complemento añade a **Stremio** los enlaces de la **BBDD de CineStress** y fuentes extra de **Torrentio** y **Peerflix** (y **PeLis** opcional), resueltas al instante con tu cuenta de **AllDebrid**. Todo el contenido va **solo en castellano** y puedes elegir las **calidades** (4K, 1080p, 720p y SD) desde la web de configuración.

Desde la versión **1.5.0** vuelve la sección de BBDD. Si el servidor tiene configurada la cola compartida de keepalive, los enlaces ya verificados aparecen con `✓` y los marcados como muertos se ocultan.

Además, desde la **1.7.0** el addon publica unas **filas de catálogo** con lo que se va añadiendo en **wolftorrent.com**: estrenos, películas, series, documentales y animaciones. Cada título se resuelve contra el catálogo real de Stremio, así que al pulsarlo se abre la ficha con carátula y sinopsis, y se pueden pedir los enlaces del addon.

Las fichas, carátulas y sinopsis las aporta **Cinemeta**; este addon solo se encarga de encontrar y abrir las fuentes.

---

## 🚀 Instalación rápida en Stremio

Para instalar el complemento en cualquier dispositivo (PC, Android, Smart TV, iPad o iPhone):

1. Entra en la web de configuración del addon:  
   **`https://stremio-cinestress.vercel.app/`**
2. Introduce tu clave API de **AllDebrid**.
3. Elige las fuentes extra: **Torrentio** (MejorTorrent y Wolfmax4k) y/o **Peerflix**.
4. Pulsa en **"Copiar URL del Manifiesto para Stremio"**.
5. Abre la aplicación de **Stremio**, ve a **Complementos (🧩)**, pega el enlace en la barra de búsqueda y pulsa **Instalar**.

> 📖 **¿Necesitas ayuda paso a paso?**  
> Consulta la [Guía de Instalación Detallada (GUIA_INSTALACION.md)](GUIA_INSTALACION.md), donde se explica cómo obtener la API Key de AllDebrid (con 7 días gratis sin tarjeta) e instrucciones específicas para cada tipo de dispositivo.

---

## 🌐 Catálogo Web y Novedades (GitHub Pages)

El proyecto cuenta con un catálogo web público y estático alojado en GitHub Pages para explorar las últimas incorporaciones:
- 🔥 **Novedades, Películas, Series y Anime** con carátulas oficiales en alta resolución (TMDB).
- 🔍 **Buscador en tiempo real** por título, género o año.
- ⚡ **Acceso directo a Stremio** con un solo clic en cada ficha.
- 🔎 **Comprobar fuentes** por ficha: consulta PeLis/Torrentio/Peerflix y muestra cuántas hay disponibles.
- ⚡ **Filtro “Solo con fuentes extra”** con un índice que se actualiza automáticamente.
- 📥 **Descargas en dos secciones**: enlaces de la BBDD de CineStress y fuentes extra de Torrentio/Peerflix en caché de AllDebrid.
- 🔄 **Sincronización desatendida**: GitHub Actions actualiza automáticamente los datos desde Neon PostgreSQL y TMDB cada 12 horas sin exponer credenciales.

> **Para activar la web en GitHub:**  
> Ve a **Settings** → **Pages** → en *Branch* selecciona `main` y la carpeta `/docs` → pulsa **Save**. Tu catálogo estará activo en `https://esdutiii.github.io/stremio_cinestress/`.

### Actualización sin las actualizaciones de Palantir

El catálogo mantiene la base de Neon y añade encima las novedades de TMDB:

1. `scripts/generate_catalog.py` regenera las secciones desde Neon (si `DATABASE_URL` está configurada).
2. `scripts/merge_tmdb_catalog.py` consulta TMDB, actualiza **Novedades** y añade los títulos nuevos a su pestaña (Películas, Series, Anime, Dibujos, Documentales, Música o Retro). No duplica los que ya existen.

Para activarlo, crea una API Key gratuita en [themoviedb.org/settings/api](https://www.themoviedb.org/settings/api) y añádela como secreto `TMDB_API_KEY` en **GitHub → Settings → Secrets and variables → Actions**.

El script usa `language=es-ES` para títulos y sinopsis, combina tendencias, estrenos y series en emisión de las últimas semanas, y conserva los contadores de Neon en `stats.json`. Si no hay `TMDB_API_KEY`, el catálogo se queda como está.

### Índice de fuentes extra

`scripts/check_extra_sources.py` consulta PeLis/Torrentio/Peerflix para los primeros títulos de cada sección y guarda en el JSON:

- `has_extra_sources`
- `extra_sources_count`
- `extra_sources`
- `extra_sources_checked_at`

La web usa esos campos para el filtro **“Solo con fuentes extra”** y para el badge `⚡` de las carátulas. En series se comprueba **T1xE1**; para otros capítulos hay que usar el botón **Comprobar fuentes** o el panel de descargas.

Para activarlo, añade en GitHub Secrets:

- `ALLDEBRID_API_KEY` (obligatoria para la comprobación).
- `PELIS_URL` (opcional, si usas PeLis).

El workflow reparte los títulos en **round-robin** por sección (hasta 30 por sección) para que ninguna se quede sin comprobar. Si hay `PELIS_URL`, el script baja a **~5,5 peticiones por minuto** (11 s entre títulos) y se corta a los **120 títulos** por ejecución: PeLis bloquea la configuración durante 24 h si se pasan de 60 en 10 minutos. Si detecta un bloqueo, para sin sobrescribir el índice anterior. Se ajusta con `EXTRA_SOURCES_PELIS_INTERVAL` y `EXTRA_SOURCES_PELIS_MAX`. El índice es orientativo: la disponibilidad cambia y el botón **Comprobar fuentes** hace una consulta fresca en el momento.

---

## 📁 Estructura del Proyecto

```plaintext
stremio/
├── api/
│   └── index.py            # Servidor Flask compatible con túneles HTTPS y Vercel
├── core/
│   ├── extra_sources.py    # Torrentio, Peerflix, filtros, caché y resolución debrid
│   ├── crypto.py           # Descifrado AES y tokens de reproducción
│   ├── database.py         # Acceso a datos para el catálogo y los enlaces BBDD
│   ├── bbdd_streams.py     # Enlaces 1fichier de la BBDD, filtros y estado de keepalive
│   ├── rate_limit.py       # Límite de entrada y bloqueos por configuración
│   ├── resolvers.py        # Cliente de resolución para AllDebrid y 1fichier
│   ├── id_mapper.py        # Mapeo de IMDb (tt...) a TMDB ID mediante Cinemeta
│   ├── wolftorrent.py      # Scraper de wolftorrent.com y filas del catálogo
│   └── downloader.py       # Descargador auxiliar de base de datos
├── static/
│   └── index.html          # Interfaz web de configuración personalizada
├── scripts/
│   ├── download_db.py      # Script de descarga y sincronización
│   ├── generate_catalog.py # Genera las secciones desde Neon
│   ├── merge_tmdb_catalog.py # Añade novedades y estrenos desde TMDB
│   ├── check_extra_sources.py # Indexa la disponibilidad en PeLis/Torrentio/Peerflix
│   ├── probe_pelis_limites.py # Comprueba si PeLis bloquea por uid o por IP
│   └── migrate_to_postgres.py # Migrador de SQLite a PostgreSQL (Neon / Supabase)
├── tests/
│   └── test_core.py        # Pruebas unitarias del motor
├── GUIA_INSTALACION.md     # Guía detallada para el usuario final
├── requirements.txt        # Dependencias del proyecto
├── vercel.json             # Configuración para despliegue en Vercel
└── README.md               # Esta documentación
```

---

## ⚙️ Opciones de Alojamiento y Despliegue

### Opción 1: Servidor 24/7 en la Nube con Render.com y cron-job.org (Recomendado)
Esta opción permite tener el servidor online 24/7 sin depender de un móvil ni de ningún ordenador encendido en casa, de forma 100% gratuita:

1. **Crear Web Service en Render:**
   * Regístrate o inicia sesión en [Render.com](https://render.com) y conecta tu repositorio de GitHub.
   * Selecciona la región más cercana (ejemplo: **Frankfurt / EU Central** para mínimo ping).
   * **Build Command:** `pip install -r requirements.txt`
   * **Start Command:** `python api/index.py` (o `gunicorn api.index:app`).
2. **Configurar Variables de Entorno en Render:**
   En la pestaña *Environment Variables*, añade:
   * `DEBRID_PROVIDER`: `alldebrid`.
   * `ALLDEBRID_API_KEY`: Tu clave API de AllDebrid.
3. **Mantener activo 24/7 con cron-job.org:**
   Para evitar que el plan gratuito de Render se duerma a los 15 minutos:
   * Regístrate gratis en [cron-job.org](https://cron-job.org/).
   * Crea un nuevo cronjob con la URL de salud: `https://tu-servicio.onrender.com/health`.
   * Programa la ejecución cada **5 o 10 minutos**. *(El endpoint `/health` responde al instante sin gastar recursos)*.

---

### Opción 2: Despliegue en Koyeb (24/7 sin necesidad de pings)

1. Conecta tu repositorio en [Koyeb.com](https://www.koyeb.com).
2. Selecciona la región de **Frankfurt** o **París** (Plan Eco Nano gratuito).
3. Configura las variables de entorno (`DEBRID_PROVIDER`, `ALLDEBRID_API_KEY`).
4. Koyeb mantendrá el servicio corriendo de forma continua sin entrar en suspensión por inactividad.

---

### Opción 3: Despliegue en Vercel (Serverless)

1. Conecta tu repositorio de GitHub en [Vercel](https://vercel.com).
2. Configura las variables de entorno en el panel de Vercel (Settings → Environment Variables):
   * `DEBRID_PROVIDER`: `alldebrid`.
   * `ALLDEBRID_API_KEY`: Tu clave API de AllDebrid.
3. Despliega el proyecto. Vercel te proporcionará un dominio seguro con HTTPS automático (`https://tu-proyecto.vercel.app`).
4. Si el catálogo se sirve desde otro dominio, configura `ALLOWED_ORIGINS` con los orígenes permitidos separados por comas. Por defecto ya se permiten `https://cinestress.vercel.app` y `https://stremio-cinestress.vercel.app`.

---

### Opción 4: Servidor Local en Móvil Android (Termux) o PC (IP Residencial)

Para pruebas locales o si prefieres utilizar tu conexión doméstica con IP residencial:

1. **Instalar paquetes y dependencias en Termux**:
   ```bash
   pkg update && pkg install python git openssh
   git clone https://github.com/esdutiii/stremio_cinestress.git
   cd stremio_cinestress
   pip install -r requirements.txt
   ```
2. **Configurar variables de entorno** en tu archivo `.env`:
   ```env
   DEBRID_PROVIDER=alldebrid
   ALLDEBRID_API_KEY=tu_api_key
   PORT=7000
   ```
3. **Mantener Termux activo**:
   ```bash
   termux-wake-lock
   ```
4. **Arrancar el servidor** (Sesión 1):
   ```bash
   python api/index.py
   ```
5. **Abrir túnel permanente HTTPS** (Sesión 2):
   ```bash
   while true; do
     ssh -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -R cinestress:80:127.0.0.1:7000 serveo.net
     echo "Conexión perdida. Reconectando en 5 segundos..."
     sleep 5
   done
   ```

---

## 🧠 Cómo Funciona Internamente

1. **Consulta de Stremio**: Stremio pide los streams de una película o serie con su identificador de IMDb (`tt...`).
2. **Enlaces BBDD**: el addon convierte el IMDb a TMDB, descifra los enlaces de Neon y devuelve los mejores (máximo 6). Si existe la cola de keepalive, usa su estado para priorizar y descartar muertos.
3. **Consulta de fuentes extra**: en paralelo se consultan Torrentio y Peerflix con tu clave de AllDebrid en la URL. Así solo recibe los torrents que ya están en caché del debrid.
4. **Filtrado**: se descarta lo que no esté en las calidades marcadas (4K, 1080p, 720p y SD), los torrents no cacheados, los avisos de error, lo marcado como latino y los duplicados; se conservan como máximo 6 por buscador (10 si activas 4K).
5. **Enlace protegido**: cada resultado se envuelve en un token cifrado. Al pulsar Play, `/dl/<token>` resuelve la BBDD con AllDebrid y `/ext/<token>` redirige a la fuente extra, sin exponer tu clave en Stremio.

---

## 🎬 Filas de wolftorrent.com

El addon añade a Stremio unas filas con el contenido que se va SUBIENDO a **wolftorrent.com**, para no tener que entrar en la web y buscar a mano:

| Fila | Qué muestra |
| --- | --- |
| WolfTorrent - Estrenos (Películas) | Lo último añadido al catálogo de películas |
| WolfTorrent - Estrenos (Series) | Lo último añadido a series, animaciones y telenovelas |
| WolfTorrent - Películas | Las últimas películas de la sección de películas |
| WolfTorrent - Series | Las últimas series de la sección de series |
| WolfTorrent - Documentales | Los últimos documentales |
| WolfTorrent - Animaciones | Las últimas animaciones |

Cada fila trae los títulos con su carátula y su sinopsis. Al pulsar uno se abre la **ficha real de Stremio** y se piden los enlaces del addon (BBDD + Torrentio + Peerflix), igual que con cualquier otra película.

**Cómo funciona por dentro:**

- Se rastrean las secciones públicas de la web (`/ultimos`, `/peliculas`, `/series`...) y se leen las tarjetas de cada contenido: título, resumen, año, formatos y fecha de subida.
- Cada título se busca en **TMDB** (en castellano) y se puntúa comparando el título, el resumen y el año. El resumen es lo que desempata los títulos homónimos: "Génesis" es una serie de El Bulli, no la de 1995.
- Del resultado se saca el identificador `tt...` de IMDb, que es el que entiende Stremio y el que espera el addon para devolver los enlaces.
- Si no hay clave de **TMDB** configurada, se usa **Cinemeta** como respaldo. Ahí los títulos vienen traducidos ("Los altruistas" = "The Altruists"), así que se comparan ignorando artículos y plurales, y se acepta el resultado cuando la búsqueda es específica (Cinemeta devuelve un único resultado). Si la búsqueda es ambigua, se descarta antes de equivocar el título.

**Si el servidor está bloqueado:** algunas IP de datacenter (como las de Vercel o Render) las bloquea Cloudflare. Cuando la descarga directa falla, el scraper lee la misma página a través de un proxy que devuelve el HTML original, así que las filas siguen funcionando sin cambiar nada.

**Si no ves las filas en Stremio:** el addon se instalación con una URL privada (la que lleva tu token). Si ya lo tenías instalado antes de que existieran las filas, Stremio conserva el manifiesto antiguo en caché y sigue mostrando la versión sin filas. **Quita el addon** (papelera en Ajustes → Complementos) y **vuelve a instalarlo** con la misma URL: así descargará el manifiesto nuevo.

**Recomendado:** define `TMDB_API_KEY` en el servidor (Render/Vercel). Con ella el emparejamiento es mucho más preciso; sin ella, la fila sale más corta porque descartamos los títulos dudosos.

Las páginas se guardan en memoria 30 minutos (2 horas las secciones fijas) y cada emparejamiento se guarda 24 horas, así que abrir Stremio varias veces seguidas no vuelve a rastrear la web.

Las filas admiten búsqueda: en el buscador de Stremio, escribe el título y aparecerán los resultados que encuentre en la propia web.

---

## 📚 Enlaces de la BBDD

La pestaña de configuración permite activar o desactivar los enlaces de la BBDD. Cuando está activa, el addon consulta las tablas `enlaces_pelis` y `enlaces_series` de Neon y devuelve hasta 6 enlaces por película o episodio:

- Se descifran los enlaces 1fichier y se descarta cualquier host que no sea oficial.
- Se respetan las calidades marcadas; por defecto se descarta el 4K y se prioriza 1080p, después 720p y SD.
- Se prefieren los enlaces con audio en español/castellano.
- Si `KEEPALIVE_DATABASE_URL` está configurada, se consulta `keepalive_queue`: los enlaces `ok` salen con `✓`, los `muerto` se ocultan y los pendientes quedan detrás.
- Al pulsar Play, `/dl/<token>` resuelve el enlace con AllDebrid y redirige al archivo. La API key no viaja en la URL de Stremio.

La BBDD necesita `DATABASE_URL` en el servidor. La cola de keepalive es opcional; sin ella, los enlaces se muestran sin marca de verificación.

La web del catálogo usa el mismo estado: en películas pone `✓` a los enlaces recacheados y oculta los `muerto`; en series marca los episodios con algún enlace verificado y oculta los que están completamente muertos.

## 🎚️ Calidades

La web de configuración incluye un selector con cuatro casillas:

- **4K (2160p)**: desmarcado por defecto. Pesa mucho más y hay menos enlaces cacheados, así que el primer play puede tardar.
- **1080p**, **720p** y **SD (576p o menos)**: marcadas por defecto.

Las calidades se guardan cifradas dentro de tu enlace, igual que la API Key, y se aplican tanto a la BBDD como a las fuentes extra. Un enlace generado antes de esta versión sigue funcionando: se le aplica 1080p, 720p y SD. Las fuentes sin resolución declarada se aceptan solo si tienes marcado 1080p.

## 🛡️ Límites de uso

El addon protege el servidor con un límite de entrada por cuenta:

- Cuenta **títulos o episodios distintos** por cada **10 minutos**: 60 por defecto. Repetir el mismo título (reintentos de Stremio, cambiar de reproductor) no gasta cupo.
- El cupo va con la **huella de tu API Key**, no con la IP ni con el dispositivo, así que un hogar con varias TVs no se estorba.
- Castigos graduados si se reincide en 24 h: **30 min**, **2 h** y **24 h**.
- Se guarda en `rate_eventos` y `rate_bloqueos` de `DATABASE_URL`; sin base de datos, en memoria del proceso (suficiente para local).
- Al agotarse, Stremio muestra "CineStress [Límite]" con la hora de vuelta y un enlace a la web. No tumba la BBDD ni las demás fuentes.

Variables: `RATE_LIMIT_ITEMS`, `RATE_LIMIT_WINDOW`, `RATE_LIMIT_ENABLED`.

### Bloqueos de PeLis

Si tu configuración de PeLis se bloquea, el addon lee la fecha del propio aviso y **desactiva solo esa fuente** hasta que caduque, sin castigar al usuario ni al resto de buscadores. Para saber si PeLis limita por configuración o por IP:

```bash
python scripts/probe_pelis_limites.py --uid1 <uid> --uid2 <otro_uid>
```

## 🔎 Fuentes Extra (estilo Bambi)

Desde la web de configuración se pueden activar tres buscadores adicionales:

- **Torrentio**: el agregador clásico de Stremio, limitado a las webs en castellano **MejorTorrent** y **Wolfmax4k**.
- **Peerflix**: webs en castellano (MejorTorrent, Wolfmax4k, Cinecalidad…).
- **PeLis** (opcional): addon español con su propio catálogo y resolución debrid. Necesita que pegues la URL privada de tu manifiesto de PeLis; se guarda cifrada en tu enlace.

Las fuentes extra siguen estas reglas:

- Solo se muestran resultados **en caché** de AllDebrid.
- En **Peerflix** se exige audio en castellano: se descartan los releases que solo vienen en inglés u otros idiomas. En **Torrentio** solo se descarta lo marcado como latino, porque sus proveedores ya son webs castellanas.
- Se respetan las **calidades marcadas** en la configuración: por defecto 1080p, 720p y SD; el 4K es opcional. Se descarta lo que no encaje.
- Un **máximo de 6 por buscador** y 18 en total (10 y 30 si activas 4K).
- Se eliminan duplicados por `infoHash` (o por nombre de archivo en PeLis) y los avisos de error que devuelven los addons.
- En series se comprueba que el archivo elegido sea el episodio pedido, para no abrir otro capítulo de un pack.

La clave de AllDebrid viaja en la URL que el addon consulta en el servidor, nunca en los streams que recibe Stremio. Cada enlace se envuelve en un token cifrado y se resuelve en `/ext/<token>`.

### PeLis

PeLis no es un addon público: su manifiesto nace vacío y hay que configurarlo en [pelis-addon.com/configure](https://pelis-addon.com/configure) con tu cuenta. Al terminar, copia la URL privada que genera (`https://pelis-addon.com/<tu_uid>/manifest.json`) y pégala en el campo **PeLis** de nuestra web.

Esa URL es una credencial: quien la tenga puede usar y borrar tu configuración de PeLis. Se guarda cifrada y solo se usa en el servidor.

> La conversión `tmdb_id → imdb_id` se hace con Cinemeta. Si defines `TMDB_API_KEY`, se usa la API oficial de TMDB, que es más fiable.

---

## 💾 Descarga de Contenidos (Ver sin conexión)

El panel **Descargar en iPad / Offline** de la web del catálogo tiene dos secciones:

- **📚 Enlaces BBDD**: enlaces 1fichier de la base de datos de CineStress, resueltos con AllDebrid. Necesita `DATABASE_URL` configurada en el servidor del addon.
- **⚡ Fuentes extra (Torrentio / Peerflix)**: torrents en caché de AllDebrid, en castellano y en las calidades marcadas (por defecto sin 4K). Solo aparecen los títulos que esas fuentes tienen disponibles.

En ambos casos se guarda tu API Key de AllDebrid en el navegador y se envía en el cuerpo de la petición, nunca en la URL.

Las fuentes extra también se pueden descargar desde Stremio. Al abrir un título, AllDebrid procesa el enlace y lo deja disponible en el historial de tu cuenta:

- **AllDebrid:** [alldebrid.com/saved-links](https://alldebrid.com/saved-links).

Desde el reproductor de Stremio (PC) también puedes usar los tres puntos (`...`) para copiar el enlace de streaming o descargarlo con JDownloader o IDM.

---

