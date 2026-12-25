# COORDINATION — teleonline EPG: la rejilla nacional como fuente genérica

Estado: **implementado** (lanzado por el orquestador 2026-12-14; commit
`6045879`, sin push — el orquestador pusha y reinicia el 8099).

## Por qué

RTVE no publica qué episodio emiten sus canales rápidos ni rejilla completa
(sólo ventana de tarde, y `manana`/`2-dias` están rotos). Llevamos una semana
parcheando rótulos de bloque («Cine», «Comedia - », «La película de la
semana»…) y cada prefijo nuevo arregla un canal y rompe otro. El orquestador
ha investigado fuentes externas y **`teleonline/epg` gana con diferencia**:

- Feed XMLTV: `https://teleonline.github.io/epg/epg.xml.gz` (GitHub Pages,
  sin auth, gratuito, actualizado a diario).
- 667 canales españoles, ~86.000 programas, ~79.000 con sinopsis **a nivel
  de episodio**. Ventana: hoy−2 … hoy+6 días.
- Cubre exactamente lo que falta: canales TVE generalistas **y los rápidos**
  con IDs limpios (ver mapeo abajo), más Antena 3/Telecinco/Cuatro/La Sexta/
  autonómicos.

## Fuente de datos (verificado por el orquestador, 2026-12-14)

- `epg.xml.gz` ≈ 5 MB comprimido, ≈ 45 MB XML. Formato XMLTV estándar:
  `<programme start="YYYYMMDDHHMMSS +0100" stop="..." channel="La 1 HD">`
  con hijos `<title>`, `<desc>`, `<category>`, `<icon src=...>`.
  **El atributo `channel` es el id de canal** (no hay elementos `<channel>`
  útiles: parsear sólo `<programme>`).
- `<desc>` trae estructura aprovechable (datos, no prosa — no traducir):
  `"Género1,Género2 | AAAA | *6.2/10\n· Sinopsis...\n· País: España"`.
  Extraer defensivamente: categorías, año, rating y sinopsis; si algo falta,
  guardar el desc crudo como sinopsis.
- Muestra real: `/tmp/opencode/epg.xml` (copia local de 45 MB del orquestador).

## Mapeo de canales (IDs verificados en el feed)

Semilla (nombre nuestro → id teleonline). Normalizar para casar: minúsculas,
sin acentos, quitar «RTVE Play» al principio/final de los nombres del plugin:

| nuestro (plugin va-tve / Dispatcharr) | id teleonline |
|---|---|
| La 1 | La 1 HD |
| La 2 | La 2 |
| La 2 Catalunya / La 2 Cataluña | La 2 Cataluña |
| Clan | Clan |
| 24 Horas / 24h | 24 Horas |
| Teledeporte | Teledeporte |
| La Promesa | La Promesa |
| Cocina | Cocina |
| Cuéntame | Cuéntame |
| Al cielo con ella | Al cielo con ella |
| La Revuelta | La Revuelta |
| Somos Cine | Somos Cine |
| Conciertos / Los Conciertos de Radio 3 | Los Conciertos de Radio 3 |
| Antena 3 | Antena 3 HD |
| La Sexta | La Sexta HD |
| Telecinco | Telecinco HD |
| Cuatro | Cuatro HD |

Los nombres exactos de los canales del plugin están en
`../video-assistant-plugins/va-tve/va_tve/__init__.py` (leerlos ahí, no los
dupliqueis de memoria). Canales sin mapeo: log una vez por refresh, tarjeta
con el comportamiento actual (sin regresión).

## Contrato de diseño

1. **Nuevo módulo `vass/teleonline.py`** (stdlib + dependencias existentes;
   **prohibido añadir dependencias pip**):
   - `refresh()`: descargar el .gz, `gzip.decompress`, `xml.etree.iterparse`
     con `elem.clear()` (no cargar 45 MB en memoria de golpe). Guardar sólo
     canales mapeados y ventana `now−24h … now+7d`. Purgar viejos en cada
     refresh. Si la descarga falla, conservar datos anteriores (stale-while-
     error) y reintentar en el siguiente ciclo.
   - Tabla nueva (mismo engine SQLite que el resto):
     `tele_programme(channel TEXT, start REAL, stop REAL, title TEXT,
     synopsis TEXT, category TEXT, year TEXT, rating TEXT, icon TEXT)` con
     índice `(channel, start)`.
   - Programación del refresh: en arranque como tarea de fondo **no
     bloqueante** (la UI no puede esperar 45 MB) + cada 12 h + endpoint
     manual de refresco.
   - Lookup: `now_next(channel_name, ts)` y `upcoming(title, days)` con
     normalización del mapeo.
2. **Endpoints** (patrón de `routers/sources.py`, auth `require_user`):
   - `GET /api/tv/tele/now?channel=…` → `{now, next}` o 404 si canal sin
     mapeo/datos.
   - `GET /api/tv/tele/upcoming?title=…&days=7` → franjas futuras por canal.
3. **Integración en la ficha** (`GuideProgramDetail.vue` + flujo backend):
   - Canales **plugin** (va-tve): prioridad teleonline (ahora/próximo con
     sinopsis de episodio) → `epg.upcoming` del plugin (guide scrape RTVE,
     se conserva como fallback) → tarjeta vacía con nombre de canal.
   - Canales **Dispatcharr**: no cambiar la prioridad actual (EPG Dispatcharr
     + TMDB). Teleonline sólo puede refinar la sinopsis si la de Dispatcharr
     viene vacía — si complica, no hacerlo.
   - Cuando teleonline dé título limpio + año, usarlo para el match TMDB
     (póster/voto) en las fichas de plugin.
   - «Next on TV» de canales plugin sale de teleonline cuando haya mapeo.
4. **Ajustes**: toggle `settings:global` `teleEpgEnabled` (default `true`);
   si está off, todo el flujo se comporta como hoy.
5. **Reglas del proyecto** (innegociables): código y comentarios en inglés;
   los literales de datos en español (ids de canal, «Cataluña», sinopsis)
   son datos y se quedan tal cual. Sin trabajo manual por dispositivo.
6. **Tests**: parseo de fragmento XML de muestra (usar recorte de la copia
   local), normalización del mapeo (incluidos nombres «RTVE Play X» y
   «X RTVE Play»), ventana now/next, purga, endpoints con datos sembrados.
   Suite completa en verde antes de push.
7. **No reiniciar el servidor vivo** (8099): lo hace el orquestador tras el
   push. No tocar el repo de plugins.

## Cierre

Al terminar: actualizar este fichero con lo implementado (endpoints reales,
tabla, comportamiento de fallback) y dejar nota en `INBOX-orchestrator.md`.

### Implementado — 2026-12-14 (commit `6045879`)

**Módulo `vass/teleonline.py`** (stdlib puro):

- `CHANNEL_MAP`: los 17 canales de la tabla de arriba, verificados contra el
  feed real. `normalize()` (minúsculas, sin acentos, quita «RTVE Play» por
  ambos lados) y `tele_id()`; los canales sin mapeo se registran una sola vez
  por refresh.
- `refresh()`: descarga el `.gz`, `iterparse` con `elem.clear()`, y reemplaza
  la tabla entera al terminar (self-purgante: sólo guarda canales mapeados
  dentro de `now−24h … now+7d`). Si la descarga falla conserva lo viejo
  (stale-while-error) y reintenta a los 600 s; en arranque es tarea de fondo
  no bloqueante + bucle de 12 h.
- Tabla `tele_programme(channel, start, stop, title, synopsis, category,
  year, rating, icon)` con índice `(channel, start)`, mismo engine SQLite.
- `parse_desc()` extrae del `<desc>` las variantes de cabecera vistas
  (`Géneros | AAAA | TP | *6.2/10`, `AAAA | +16`, sin cabecera) y quita las
  viñetas de créditos (País/Dirección/Reparto…); si no hay sinopsis, guarda
  el desc crudo.
- `now_next(db, channel, ts)` y `upcoming(db, title, days)`: match por título
  normalizado (prefiltro SQL de runs ASCII con fallback `{2,}` porque
  `lower()` de SQLite no dobla acentos).

**Endpoints** (`routers/sources.py`, `require_user`):

- `GET /api/tv/tele/now?channel=…&ts=…` → `{now, next}`; 404 si el toggle
  está off, el canal no está mapeado o no hay datos → la ficha degrada al
  comportamiento viejo sin regresión.
- `GET /api/tv/tele/upcoming?title=…&days=7` → franjas futuras por canal.
- `POST /api/tv/tele/refresh` (refresco manual).
- Toggle `teleEpgEnabled` en `settings:global` (default `true`), apagador en
  Ajustes → TV; con él off `tele/now` y `tele/upcoming` dan 404 y la UI se
  comporta como antes de teleonline (el refresh manual sigue disponible).

**Ficha** (`GuideProgramDetail.vue`): para canales plugin, `tele/now` manda
(solapamiento con el programa abierto), el título limpio de teleonline también
alimenta el match TMDB, y «Next on TV» usa `tele/upcoming` primero. Nota:
tras COORDINATION-playback-bugs.md §4, el `epg.upcoming` del plugin ya no es
fuente de «Next on TV» (la rejilla del canal no responde a «¿cuándo repiten
esto?»). Dispatcharr sin cambios.

**Tests**: `tests/test_teleonline.py` (15) con fixture recortada del feed
real (28 programas). Smoke contra el feed de verdad: 2473 filas / 17 canales
en 3.2 s. Curiosidad esperada: `upcoming('La Promesa')` devuelve 0 porque el
feed rotula los episodios «Episodio 136» — no es un bug.

**Pendiente del orquestador**: push de los 5 commits (teleonline + 4 bugs de
reproducción) y reinicio del 8099.
