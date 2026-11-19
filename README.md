# CineStress Addon para Stremio (AllDebrid)

Este complemento permite reproducir en **Stremio** el inmenso catálogo de películas y series procedente de la base de datos de CineStress (anteriormente utilizada en Kodi), resolviendo y transmitiendo en streaming de alta velocidad mediante la API oficial de **AllDebrid**.

---

## 🚀 Instalación rápida en Stremio

Para instalar el complemento en cualquier dispositivo (PC, Android, Smart TV, iPad o iPhone):

1. Entra en la web de configuración del addon:  
   **`https://tu-servicio.onrender.com/`** *(o mediante tu despliegue en Vercel)*.
2. Introduce tu clave API de **AllDebrid** (o cópiala directamente si el servidor ya la tiene configurada por defecto).
3. Pulsa en **"Copiar URL del Manifiesto para Stremio"**.
4. Abre la aplicación de **Stremio**, ve a **Complementos (🧩)**, pega el enlace en la barra de búsqueda y pulsa **Instalar**.

> 📖 **¿Necesitas ayuda paso a paso?**  
> Consulta la [Guía de Instalación Detallada (GUIA_INSTALACION.md)](GUIA_INSTALACION.md), donde se explica cómo obtener la API Key de AllDebrid (con 7 días gratis sin tarjeta) e instrucciones específicas para cada tipo de dispositivo.

---

## 🌐 Catálogo Web y Novedades (GitHub Pages)

El proyecto cuenta con un catálogo web público y estático alojado en GitHub Pages para explorar las últimas incorporaciones:
- 🔥 **Novedades, Películas, Series y Anime** con carátulas oficiales en alta resolución (TMDB).
- 🔍 **Buscador en tiempo real** por título, género o año.
- ⚡ **Acceso directo a Stremio** con un solo clic en cada ficha.
- 🔄 **Sincronización desatendida**: GitHub Actions actualiza automáticamente los datos desde Neon PostgreSQL cada 12 horas sin exponer credenciales.

> **Para activar la web en GitHub:**  
> Ve a **Settings** → **Pages** → en *Branch* selecciona `main` y la carpeta `/docs` → pulsa **Save**. Tu catálogo estará activo en `https://esdutiii.github.io/stremio_cinestress/`.

---

## 📁 Estructura del Proyecto

```plaintext
stremio/
├── api/
│   └── index.py            # Servidor Flask compatible con túneles HTTPS y Vercel
├── core/
│   ├── crypto.py           # Descifrado AES-256 (OFB) de enlaces
│   ├── database.py         # Acceso a datos (PostgreSQL en Neon o SQLite)
│   ├── resolvers.py        # Cliente de resolución para AllDebrid y 1fichier
│   ├── id_mapper.py        # Mapeo de IMDb (tt...) a TMDB ID mediante Cinemeta
│   └── downloader.py       # Descargador auxiliar de base de datos
├── static/
│   └── index.html          # Interfaz web de configuración personalizada
├── scripts/
│   ├── download_db.py      # Script de descarga y sincronización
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
   * `DATABASE_URL`: Cadena de conexión a tu base de datos Neon PostgreSQL.
   * `DEBRID_PROVIDER`: `alldebrid`.
   * `ALLDEBRID_API_KEY`: Tu clave API de AllDebrid.
3. **Mantener activo 24/7 con cron-job.org:**
   Para evitar que el plan gratuito de Render se duerma a los 15 minutos:
   * Regístrate gratis en [cron-job.org](https://cron-job.org/).
   * Crea un nuevo cronjob con la URL de salud: `https://tu-servicio.onrender.com/health`.
   * Programa la ejecución cada **5 o 10 minutos**. *(El endpoint `/health` responde al instante sin gastar recursos de la base de datos)*.

---

### Opción 2: Despliegue en Koyeb (24/7 sin necesidad de pings)

1. Conecta tu repositorio en [Koyeb.com](https://www.koyeb.com).
2. Selecciona la región de **Frankfurt** o **París** (Plan Eco Nano gratuito).
3. Configura las variables de entorno (`DATABASE_URL`, `DEBRID_PROVIDER`, `ALLDEBRID_API_KEY`).
4. Koyeb mantendrá el servicio corriendo de forma continua sin entrar en suspensión por inactividad.

---

### Opción 3: Despliegue en Vercel (Serverless)

1. Conecta tu repositorio de GitHub en [Vercel](https://vercel.com).
2. Configura las variables de entorno en el panel de Vercel (Settings → Environment Variables):
   * `DATABASE_URL`: Cadena de conexión a tu base de datos PostgreSQL de Neon.
   * `DEBRID_PROVIDER`: `alldebrid`.
   * `ALLDEBRID_API_KEY`: Tu clave API de AllDebrid.
3. Despliega el proyecto. Vercel te proporcionará un dominio seguro con HTTPS automático (`https://tu-proyecto.vercel.app`).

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
   DATABASE_URL=postgresql://usuario:pass@ep-cool.neon.tech/neondb?sslmode=require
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

1. **Consulta de Stremio**: Stremio solicita los streams de una película o serie enviando su identificador (ejemplo: `tt0111161` o `tmdb:278`).
2. **Mapeo de IDs**: Si el identificador recibido es de IMDb (`tt...`), el addon consulta Cinemeta para obtener el `tmdb_id` equivalente.
3. **Búsqueda en Base de Datos**: Consulta las tablas de películas o episodios en PostgreSQL para obtener los enlaces almacenados.
4. **Descifrado AES**: Descifra los enlaces en memoria usando AES-256 en modo OFB.
5. **Resolución Debrid y Streaming**: El addon genera endpoints de reproducción diferida. Al pulsar Play en Stremio, el servidor conecta con la API de AllDebrid (usando la clave personalizada del usuario si la configuró en la web, o la clave por defecto del servidor) y redirige instantáneamente con un código `HTTP 302` al flujo de vídeo en máxima calidad.

---

## 🔎 Fuentes Extra (estilo Bambi)

Desde la web de configuración se pueden activar dos buscadores adicionales:

- **Torrentio**: el agregador clásico de Stremio, limitado a las webs en castellano **MejorTorrent** y **Wolfmax4k**.
- **Peerflix**: webs en castellano (MejorTorrent, Wolfmax4k, Cinecalidad…).

Las fuentes extra se añaden **después** de las de CineStress y siguen estas reglas:

- Solo se muestran resultados **en caché** de AllDebrid (`[AD+]`).
- Se descarta todo lo que supere **1080p**; se conservan 1080p, 720p, 576p, 480p y 360p.
- Un **máximo de 6 por buscador** y 12 en total.
- Se eliminan duplicados por `infoHash` y los avisos de error que devuelven los addons.
- En series se comprueba que el archivo elegido sea el episodio pedido, para no abrir otro capítulo de un pack.

La clave de AllDebrid viaja en la URL que el addon consulta en el servidor, nunca en los streams que recibe Stremio. Cada enlace se envuelve en un token cifrado y se resuelve en `/ext/<token>`.

> La conversión `tmdb_id → imdb_id` se hace con Cinemeta. Si defines `TMDB_API_KEY`, se usa la API oficial de TMDB, que es más fiable.

---

## 💾 Descarga de Contenidos (Ver sin conexión)

Además de la reproducción directa en streaming, los contenidos resueltos por CineStress se pueden descargar al disco o dispositivo a la máxima velocidad de tu conexión:

### 1. Desde el reproductor de Stremio (PC / Escritorio)
* Durante la reproducción, hacemos clic en el icono de los **tres puntos (`...`)** en la esquina inferior derecha.
* **Descargar vídeo directamente:** Si aparece la opción **"Descargar este vídeo"**, pulsamos sobre ella para que el navegador inicie la descarga del archivo.
* **Mediante gestor de descargas:** Pulsamos en **"Copiar enlace de streaming"** (*Copy stream link*). Pegamos dicho enlace en el navegador o en programas como **JDownloader** o **Internet Download Manager (IDM)** para descargarlo a máxima velocidad.

### 2. Desde el panel web de AllDebrid (El método más cómodo)
Cada vez que abrimos un contenido en CineStress con nuestra cuenta Debrid configurada, el enlace desrestringido de alta velocidad queda guardado en el historial:
* **AllDebrid:** Accedemos a [alldebrid.com/saved-links](https://alldebrid.com/saved-links) para descargar los enlaces procesados.

### 3. En dispositivos móviles (Android)
* En los ajustes de Stremio activamos la opción de **"Reproductor externo"**.
* Al pulsar sobre el enlace, seleccionamos un gestor de descargas compatible (como **1DM** o **ADM**) para guardar la película o episodio directamente en el almacenamiento del dispositivo.

---

