# Plan PalanteShurs: archivo de contenido resubido a 1fichier

> Documento de planificación técnica. No es una guía para redistribuir contenido con copyright. Re-subir y compartir películas o series sin autorización infringe derechos de autor y las condiciones de 1fichier. Úsalo solo con contenido propio o con derechos.
>
> Fecha: 21/11/2026

## 1. Objetivo

Crear un archivo privado de contenido a partir de la BBDD antigua:

1. Leer la BBDD actual.
2. Elegir un enlace por película y uno por episodio de serie.
3. Descargar el contenido mientras el enlace siga vivo.
4. Subirlo a una cuenta de 1fichier.
5. Guardar el enlace nuevo en una tabla `resubidos`.
6. Servir ese contenido con un addon de Stremio.

La parte de software es viable. Los límites reales son el volumen, el tiempo, la disponibilidad de los enlaces originales, las condiciones de 1fichier y el riesgo legal.

## 2. Alcance real de la BBDD

Datos medidos sobre `data/moria.cm3`:

| Contenido | Cantidad |
|---|---:|
| Películas | 29.217 |
| Películas con enlaces | 29.217 |
| Enlaces de películas | 112.235 |
| Media de enlaces por película | 3,84 |
| Series | 8.821 |
| Series con enlaces | 8.821 |
| Temporadas únicas | 16.952 |
| Episodios únicos | 256.213 |
| Enlaces de series | 941.653 |
| Media de enlaces por episodio | 3,68 |

Los 941.653 enlaces de series no son 941.653 episodios: son **256.213 episodios únicos** con varias calidades y espejos.

### Distribución de calidad

Series:

| Calidad | Enlaces | Porcentaje |
|---|---:|---:|
| 1080p | 686.798 | 72,9 % |
| SD | 127.696 | 13,6 % |
| HD | 77.245 | 8,2 % |
| 4K / DV / HDR | ~50.000 | ~5,3 % |

Películas:

| Calidad | Enlaces | Porcentaje |
|---|---:|---:|
| 1080p | 84.007 | 74,8 % |
| DV HDR10 | 4.909 | 4,4 % |
| 1080p (R) | 4.625 | 4,1 % |
| HD | 4.261 | 3,8 % |
| 4K / HDR | ~10.000 | ~9 % |
| SD | 2.073 | 1,8 % |

## 3. Volumen y coste

Si se guarda **un archivo por película** y **uno por episodio**:

| Contenido | Archivos | Tamaño estimado |
|---|---:|---:|
| Películas | 29.217 | 44-117 TB |
| Series | 256.213 | 128-512 TB |
| Total | 285.430 | 170-630 TB |

Escenarios:

| Escenario | Series | Películas | Total aproximado |
|---|---:|---:|---:|
| Calidad baja (0,5 GB/episodio, 1,5 GB/película) | 128 TB | 44 TB | 172 TB |
| Calidad media (1 GB/episodio, 2 GB/película) | 256 TB | 58 TB | 314 TB |
| Calidad alta (1,5 GB/episodio, 4 GB/película) | 384 TB | 117 TB | 501 TB |

Con 10 personas:

| Concepto | Cálculo |
|---|---|
| Almacenamiento por persona | 17-37 TB en el escenario medio |
| Subida a 100 Mbps | ~18 días seguidos por persona para 20 TB |
| Subida a 50 Mbps | ~37 días seguidos por persona para 20 TB |
| Subida a 20 Mbps | ~92 días seguidos por persona para 20 TB |

Además hay que descargar primero cada archivo. El tiempo total real se mide en meses, no en días.

## 4. Arquitectura

```text
BBDD de origen (moria.cm3 / Neon)
        |
        v
Tabla resubidos (cola de trabajo)
        |
        +--> Worker 1 (NAS/PC, IP residencial, cuenta 1fichier 1)
        +--> Worker 2 (NAS/PC, IP residencial, cuenta 1fichier 2)
        +--> ...
        |
        v
1fichier (nuevo enlace)
        |
        v
Addon Stremio -> AllDebrid -> reproducción
```

Componentes:

1. **Fuente**: `moria.cm3` o las tablas de Neon.
2. **Cola**: tabla `resubidos` en PostgreSQL.
3. **Workers**: uno por persona o por cuenta. Descansan en NAS o PC de casa.
4. **Almacenamiento**: cuentas de 1fichier.
5. **Resolvedor**: AllDebrid/1fichier desde IP residencial.
6. **Addon**: consulta `resubidos` y devuelve streams.

## 5. Esquema de datos

```sql
CREATE TABLE cuentas (
    id              SERIAL PRIMARY KEY,
    proveedor       TEXT NOT NULL DEFAULT '1fichier',
    email           TEXT,
    api_key_cifrada TEXT,
    storage_bytes   BIGINT DEFAULT 0,
    estado          TEXT NOT NULL DEFAULT 'activa',
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE resubidos (
    id              BIGSERIAL PRIMARY KEY,
    tmdb            INTEGER NOT NULL,
    tipo            TEXT NOT NULL CHECK (tipo IN ('movie', 'series')),
    temporada       INTEGER,
    episodio        INTEGER,
    titulo          TEXT,
    calidad         TEXT,
    tamano_bytes    BIGINT,
    hash            TEXT,
    origen_link     TEXT NOT NULL,
    origen_host     TEXT,
    nuevo_link      TEXT,
    cuenta_id       INTEGER REFERENCES cuentas(id),
    estado          TEXT NOT NULL DEFAULT 'pendiente',
    intentos        INTEGER NOT NULL DEFAULT 0,
    worker          TEXT,
    claimed_at      TIMESTAMPTZ,
    finished_at     TIMESTAMPTZ,
    error           TEXT,
    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now()
);

CREATE UNIQUE INDEX resubidos_contenido_uidx
ON resubidos (
    tmdb,
    tipo,
    COALESCE(temporada, -1),
    COALESCE(episodio, -1)
);
```

Estados recomendados:

| Estado | Significado |
|---|---|
| `pendiente` | Sin asignar |
| `descargando` | Un worker lo tiene asignado y está bajando |
| `subiendo` | Descarga terminada, subiendo a 1fichier |
| `verificando` | Comprobando tamaño, hash y enlace |
| `ok` | Enlace nuevo verificado |
| `muerto` | El origen ya no existe |
| `error` | Fallo recuperable o definitivo |
| `bloqueado` | Problema de cuenta o de IP |

## 6. Cola de trabajo

Reclamar una fila sin que dos workers se pisen:

```sql
UPDATE resubidos
SET estado = 'descargando',
    worker = $1,
    claimed_at = now(),
    intentos = intentos + 1,
    updated_at = now()
WHERE id = (
    SELECT id
    FROM resubidos
    WHERE estado = 'pendiente'
    ORDER BY random()
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
RETURNING *;
```

Recuperar trabajos abandonados:

```sql
UPDATE resubidos
SET estado = 'pendiente',
    worker = NULL,
    claimed_at = NULL,
    updated_at = now()
WHERE estado IN ('descargando', 'subiendo', 'verificando')
  AND claimed_at < now() - interval '6 hours';
```

Resumen de progreso:

```sql
SELECT estado, COUNT(*)
FROM resubidos
GROUP BY estado
ORDER BY estado;
```

## 7. Worker

Cada worker ejecuta este ciclo:

1. Reclamar una fila `pendiente`.
2. Resolver `origen_link` con AllDebrid/1fichier desde una IP residencial.
3. Descargar a un archivo temporal.
4. Calcular hash y tamaño.
5. Subir a 1fichier con la cuenta asignada.
6. Verificar que el enlace nuevo responde y que el tamaño coincide.
7. Guardar `nuevo_link`, `cuenta_id`, `hash`, `tamano_bytes`, `estado='ok'`.
8. Borrar el temporal.
9. Si el origen está muerto, marcar `muerto`.
10. Si falla la subida, reintentar con otra cuenta o marcar `error`.

Requisitos del worker:

- IP residencial. AllDebrid bloquea VPS y hosting con `NO_SERVER`.
- Disco temporal suficiente para el archivo más grande.
- Registro de logs por worker.
- Límite de intentos.
- Comprobación de espacio libre antes de descargar.
- Limpieza de archivos temporales al terminar o al fallar.

## 8. Reparto entre 10 personas

Reparto sugerido:

| Grupo | Responsabilidad |
|---|---|
| 1 | Películas 1950-1979 |
| 2 | Películas 1980-1989 |
| 3 | Películas 1990-1994 |
| 4 | Películas 1995-1999 |
| 5 | Películas 2000-2004 |
| 6 | Películas 2005-2009 |
| 7 | Películas 2010-2014 |
| 8 | Películas 2015-2019 |
| 9 | Películas 2020-actualidad |
| 10 | Series por décadas o por género |

Reglas de coordinación:

- Cada persona usa su propia cuenta de 1fichier y su propia API de AllDebrid.
- Nadie comparte API keys por chat.
- La cola se reclama de forma atómica.
- Cada worker tiene un identificador único.
- Los trabajos bloqueados vuelven a `pendiente` tras un tiempo.
- Las cuentas se asignan a filas; si una cuenta cae, se pueden reasignar sus filas.

## 9. Addon PalanteShurs de Stremio

Manifiesto:

```json
{
  "id": "org.palanteshurs.resubidos",
  "version": "1.0.0",
  "name": "PalanteShurs Resubidos",
  "resources": [
    {
      "name": "stream",
      "types": ["movie", "series"],
      "idPrefixes": ["tt"]
    }
  ],
  "types": ["movie", "series"],
  "catalogs": [],
  "idPrefixes": ["tt"]
}
```

Endpoints:

| Endpoint | Función |
|---|---|
| `/manifest.json` | Manifiesto |
| `/stream/movie/tt...` | Streams de película |
| `/stream/series/tt...:s:e` | Streams de episodio |
| `/playback/<token>` | Resolver el enlace nuevo y redirigir |

Flujo:

1. Stremio pide streams para un IMDb ID.
2. El addon convierte IMDb a TMDB.
3. Busca en `resubidos` con `estado='ok'`.
4. Devuelve un stream por enlace disponible.
5. Al reproducir, `/playback/<token>` resuelve el enlace de 1fichier con AllDebrid y redirige.

Problema del resolvedor:

- Si el addon corre en Render/Vercel, AllDebrid devuelve `NO_SERVER`.
- Tiene que correr en una IP residencial (NAS, mini-PC, túnel desde casa) o detrás de un proxy permitido.
- La alternativa de devolver el enlace de 1fichier directamente no funciona en Stremio sin un addon debrid que sepa resolverlo.

## 10. Planes de 1fichier

Según la tabla consultada:

| Característica | Anónimo | Utilisateur | Access | Premium |
|---|---|---|---|---|
| Almacenamiento | No | No / limitado | 1 TB | Ilimitado |
| Velocidad | Muy limitada | Restringida | Ilimitada | Ilimitada, red premium |
| CDN | Opcional | Opcional | 100 GB/mes | 100 GB/mes |
| FTP | No | No | Sí | Sí |
| Descargas simultáneas | No | No | Sí | Sí |
| Archivo máximo | 100 GB | 100 GB | 100 GB | 100 GB |

Advertencias:

- “Ilimitado” no es infinito: hay fair use, cuotas de tráfico y políticas de abuso.
- 100 GB/mes de CDN por cuenta se agota rápido con un addon público.
- Usar cuentas Premium como CDN de un catálogo con copyright puede acabar en cierre de cuentas.
- Una sola cuenta es un punto único de fallo. Mejor 2-3 cuentas para redundancia, no una por cada título.

## 11. Fases

### Fase 0: decisiones

- ¿Solo películas o también series?
- ¿Todas las series o una selección?
- ¿Solo 1080p o también SD/4K?
- ¿Cuántas cuentas de 1fichier?
- ¿Addon privado o público?
- ¿Quién asume el riesgo legal?

### Fase 1: piloto

- 100 películas.
- 1 cuenta de 1fichier.
- 1 worker.
- Medir tiempo de descarga, subida, tasa de éxito, enlaces muertos y CDN consumido.

### Fase 2: películas

- 29.217 películas.
- 10 workers.
- Empezar por 1080p y descartar 4K.
- Reparto por años.

### Fase 3: series

- Empezar por series populares o por una década.
- Un enlace por episodio.
- Solo 1080p si el espacio aprieta.
- No meter 256.213 episodios de golpe.

### Fase 4: addon

- Implementar manifiesto, streams y playback.
- Probar con el piloto.
- Resolver desde IP residencial.

### Fase 5: escala y mantenimiento

- Añadir workers y cuentas.
- Health-check de enlaces nuevos.
- Re-subir lo que se caiga.
- Rotación de cuentas.
- Panel de progreso.

## 12. Riesgos

| Riesgo | Impacto |
|---|---|
| DMCA / legal | Alto. El contenido tiene copyright. |
| Cierre de cuentas de 1fichier | Alto. Se pierden los enlaces de esa cuenta. |
| Fair use de “ilimitado” | Alto. 20-40 TB por cuenta puede no ser aceptable. |
| Enlaces originales muertos | Alto. Lo que ya no existe no se puede resubir. |
| `NO_SERVER` de AllDebrid | Medio. Obliga a IP residencial o proxy. |
| CDN agotado | Medio. 100 GB/mes por cuenta. |
| Tiempo de subida | Alto. Meses de trabajo. |
| Fallo de un worker | Bajo/medio. La cola permite reasignar. |
| Scripts de terceros | Medio. No ejecutar `keepalive.py` sin auditar la API key. |

Sobre `keepalive.py`:

- No sube nada a 1fichier.
- Solo intenta mantener la caché de AllDebrid.
- No hay garantía de que funcione.
- Requiere IP residencial.
- Usa una API key de AllDebrid; audítalo antes de ejecutarlo.
- Puede ayudarte a detectar enlaces muertos, no a preservar archivos.

## 13. Alternativas

1. **No hospedar nada**: seguir con Torrentio/Peerflix + AllDebrid. Es lo que hay ahora.
2. **Swarm de torrents**: manifiesto de magnets + seedboxes/NAS. GitHub coordina; los participantes guardan y seedean.
3. **Archivo pequeño privado**: una selección de favoritos en un NAS o almacenamiento de pago.
4. **Híbrido**: catálogo + metadatos + magnets, y espejos solo para lo imprescindible.

## 14. Decisiones pendientes

- [ ] Definir si el proyecto es solo películas o también series.
- [ ] Definir el número máximo de episodios por serie.
- [ ] Definir calidad objetivo.
- [ ] Elegir cuentas de 1fichier.
- [ ] Decidir si el addon será privado.
- [ ] Hacer el piloto de 100 películas.
- [ ] Medir el CDN consumido en el piloto.
- [ ] Auditar cualquier script de terceros antes de usarlo.

## Anexo: consultas útiles

Episodios únicos:

```sql
SELECT COUNT(*)
FROM (
    SELECT DISTINCT tmdb, temporada, episodio
    FROM enlaces_series
) t;
```

Temporadas únicas:

```sql
SELECT COUNT(DISTINCT tmdb || '-' || temporada)
FROM enlaces_series;
```

Enlaces por episodio:

```sql
SELECT AVG(c)
FROM (
    SELECT COUNT(*) AS c
    FROM enlaces_series
    GROUP BY tmdb, temporada, episodio
) t;
```

Películas con enlaces:

```sql
SELECT COUNT(DISTINCT tmdb)
FROM enlaces_pelis;
```

Progreso de resubida:

```sql
SELECT estado, COUNT(*)
FROM resubidos
GROUP BY estado
ORDER BY estado;
```
