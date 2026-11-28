# Roadmap

## Hecho (2026-11-17)

- ✅ **Fase A — voz**: `script.plex_a_despacho` expuesto a Assist; Mephisto rellena
  campos (librería, título, audio, subs) del lenguaje natural.
- ✅ **Fase C — transcode-proxy v0.1**: módulo 1 del Video Assistant, en
  producción en `samael:8098`. Ver `architecture.md`.
- ✅ Integración script↔proxy (direct-play vs proxy, `audio`/`subs` por idioma).
- ✅ Caché de subtítulos no bloqueante + preferencia de subs completos sobre forzados.

## v0.2 — servidor con interfaz (en curso)

Plan completo en la conversación de diseño (no forkear Music Assistant: su core
es música-puro; robarle patrones — Apache-2.0 — y construir propio). Fases:

- ✅ **F0 esqueleto**: FastAPI + SQLite + auth (usuarios locales argon2 + login
  con PAT de HA vía `auth/current_user`) + SPA Vue/Vuetify + transcode-proxy
  absorbido como módulo (`va/transcode/`). Verificado e2e contra Plex real
  (X-Audio-Lang/X-Audio-Matched/X-Subs intactos). Pendiente: desplegar en
  samael (apagar el contenedor proxy-viejo al activar este).
- 🔜 **F1 fuentes**: Plex por pin flow (`MyPlexPinLogin`, token de cuenta),
  listar librerías y añadir/quitar de VA, navegación con pósters, detalle con
  pistas de audio/subtítulos.
- **F2 reproducción TECHO5**: registro de reproductores, direct-play vs proxy
  desde la web, control vía HA (`call_service` ESPHome), "reproduciendo ahora".
- ✅ **F3 navegador-reproductor + resume**: perfil browser (fMP4, audio→AAC),
  `<video>` en la SPA, parámetro `start=` en el proxy, scrobble y resume points
  vía `/:/timeline` de Plex, fila "Seguir viendo". HECHO (2026-11-25):
  `va/watch.py` (corazón web + estimación para aparatos tontos + scrobble a
  Plex) y fila «Seguir viendo» en Discover (`GET /api/watch/resume`).
- **F4**: reproductores gestionables por UI + descubrimiento HA, OAuth2 con HA,
  custom component (media_source para Assist), más fuentes.

## Corto plazo (lo siguiente natural)

### Usabilidad de los patrones de coincidencia (TODO)
- Hoy `partRegex`/`cutRegex`/`junkRegex` (Ajustes → Sistema) son texto
  libre: una regex mala la validas (400), pero una rara la cargas igual y
  solo la entienden frikis e IAs. Idea: interfaz por tokens — el usuario
  escribe marcadores sueltos («pt, cd, disco, parte») y VA monta la regex
  (escaping incluido), con vista previa en vivo: una fila de nombres de
  ejemplo («Zebraman.2004.CD2.DVDRip…») y se pinta en verde lo que la
  regex agrupa/corta. Avanzado (plegable) sigue siendo regex cruda.

### Discover revamp — HECHO (2026-11-25)
- Fuera el banner de bienvenida y la hoja de ruta vieja de la pestaña
  (los `discover.f0..f4` de i18n ya no existen: el roadmap vive AQUÍ).
- **Fila «Seguir viendo»**: todo lo quedado a medias, sea cual sea el origen
  (pelis/series de Plex, ficheros local/NFS/CIFS, y lo que venga: YouTube,
  Dispatcharr…). Carátula con la barra de progreso POR DEBAJO (cuánto queda de
  un vistazo) y «quedan Xh Ym». Clic → ficha de siempre (ItemDetailDialog /
  FileDetailDialog), que pregunta reanudar o empezar de cero.
  Backend: `GET /api/watch/resume` sobre `watch_states` — plex resuelve
  carátula/metas al vuelo, ficheros solo desde la caché TMDB (sin red), y
  cualquier prefijo de `item_key` desconocido sale con el título guardado y
  icono genérico: la fila no espera a ningún proveedor. Y ojo, que lo visto
  FUERA de VA también cuenta: la fila fusiona el `filter=inprogress=1` de
  Plex (`plex.inprogress_items`) — si VA tiene fila de esa copia, manda la
  señal más reciente de las dos (un «visto» nuestro reciente aplasta un
  viewOffset viejo, y un progreso nuevo de la tele sustituye al nuestro).
- **Pendientes que vivían en ese roadmap y se quedan aquí como to-do**:
  - **Autenticación con Home Assistant vía OAuth2**: hoy el login con HA es con
    PAT personal (`auth/current_user`); falta el flujo OAuth2 para que entrar
    sea tan fácil como «continuar con HA». (También lo menciona F4 arriba.)
  - **Gestión de reproductores por UI + descubrimiento HA** (F4): reproductores
    ya editables en Ajustes → Reproductores, pero sin descubrimiento automático
    de `media_players` de HA.
  - **Custom component de HA** (media_source para Assist): viaja a la sección
    v1.0 de este mismo documento.

### Dispatcharr VOD en Pelis y Series — HECHO (2026-11-25)
- El proveedor de Dispatcharr también emite VOD (X-Tream: pelis y series).
  Dispatcharr se lo come por su API REST (JWT) y **proxy propio de reproducción**
  (`/proxy/vod/{movie|episode}/{uuid}`: en LAN no pide credenciales X-Tream,
  o JWT o lista blanca de redes — igual que el directo de canales).
- **Librerías virtuales** (`va/darrvod.py`): dos por fuente Dispatcharr
  («Dispatcharr Pelis», «Dispatcharr Series», `source_key` `vod:movie`/`vod:tv`),
  creadas al vuelo en `GET /api/libraries`. Sus ítems viajan disfrazados de
  Plex (`_darr` como el `_fs` de ficheros), así que rejillas, fichas, ficha de
  temporada, «todos los episodios», favoritos, buscador global y «visto»
  funcionan sin tocar las vistas.
- Endpoints `is_darr` en `routers/plex.py` (items/item/children/leaves/genres/
  refresh/search). Los episodios los importa Dispatcharr perezosamente: si una
  serie llega sin ellos, `children` dispara `provider-info?force_refresh` una
  vez y los resuelve del proveedor.
- **Reproducción**: target `darrvod` en `playback.resolve` + relay
  `GET /play/darrvod/{src}/{ctype}/{uuid}` (JWT con refresco al caducar, 302
  del proxy seguido, Range tal cual para el seek del navegador y `?start=&dur=`
  → tope de bytes para aparatos sin seek). Direct play: el MKV del proveedor
  pasa tal cual.
- Badge `VOD` (verde azulado) en pósters y fichas para todo lo de Dispatcharr.
- Pendiente: refresco programático del catálogo VOD (botón «Actualizar» hoy es
  no-op; `POST /api/m3u/accounts/{id}/refresh-vod/` existe para cuando duela).

### F1 follow-up — TODO
- ✅ **Fuentes por tipo** (hecho): «Ajustes → Fuentes de vídeo» es un hub
  (Plex → subpágina propia) y hay alta de fuentes **local, NFS, CIFS y
  Dispatcharr** (`va/fsutil.py`, `va/dispatcharr.py`, `va/routers/sources.py`).
  Montajes NFS/CIFS dentro del contenedor (SYS_ADMIN) o vía `sudo -n` en
  bare-metal; se re-montan al arrancar. Navegables desde Browse.
  Hecho: reproducción de ficheros y canales, y **EPG de Dispatcharr**
  (grid en `GET /api/darr/{id}/epg`: programa actual + siguiente en la
  lista de canales, y ficha de canal con programación en
  `ChannelDetailDialog.vue`).
- **EPG: días configurables — HECHO (2026-11-22)**: ajuste global `epgDays`
  (1-365, default 30) en Ajustes → Sistema; el refresco de `va/epg.py` lo
  usa para pedir la grid (`/api/epg/grid/?days=`), y el buscador
  «¿cuándo dan X?» cubre todo lo almacenado (`days=0` por defecto). La
  parrilla gana botones ±1 día. Ojo: la clave KV de ajustes globales lleva
  un carácter elipsis literal (`setti…obal`) — escribir en
  `settings::global` «normales» no lo lee nadie.
- **Proveedores de metadatos** (al estilo «Metadata Providers» de MA): TMDB en
  marcha para ficheros sueltos (`va/metadata.py`): parseo de nombre → búsqueda
  → ficha con póster/sinopsis en el diálogo de fichero y en la barra ampliada,
  cacheado en KV por ruta, clave en Ajustes → Sistema. Pendiente: trailers,
  fanart y enriquecimiento de ítems Plex (Plex ya trae sinopsis y géneros), y
  otros proveedores (TVDB) si algún día hacen falta.

### Series estilo «Artistas» de MA — HECHO (2026-11-21)
- Mapeo: **Artista→Serie, Álbum→Temporada, Canción→Episodio**. Ruta nueva
  `/series` (la sidebar «Series» ya apunta ahí; `/library/shows` redirige).
- **`SeriesListView`** (hoy renombrada **`MediaListView`**, ver abajo):
  rejilla/lista/compacta con buscador y el menú de
  opciones de MA en los tres puntos del toolbar (submenús anidados ahora
  soportados por `toolbar.js`/`ShellView`): selección múltiple, filtro por
  género (ids Plex por librería, unión por título), solo favoritos, filtro
  por proveedor (librería), actualizar, ordenación (título/año de
  incorporación/última reproducción/conteo — ordena Plex y re-ordena el
  merged en el cliente) y modo de vista. Todo persistido (localStorage +
  query params).
- **`SeriesDetailView`** (ficha de artista calcada): hero con fanart (art de
  Plex o backdrop TMDB), metadatos, géneros, play al primer episodio sin ver,
  temporadas enriquecidas con TMDB, **series relacionadas** (TMDB
  recommendations; al pinchar busca el título por tus librerías) y **Detalles
  del proveedor** al pie (plex://…, library://…, TMDB).
- **`SeasonView`** (ficha de álbum): póster + sinopsis de TMDB, episodios con
  still/duración/fecha/sinopsis, toggle «todos los episodios» (allLeaves de
  Plex, agrupados por temporada). El clic abre la ficha del capítulo
  (`ItemDetailDialog`: calidad, pistas de audio/subs, reproducción).
- Backend: tabla `favorites` (instantánea por usuario), `GET/POST/DELETE
  /api/favorites`, `GET /api/libraries/{id}/genres`, `GET
  /api/libraries/{id}/leaves/{key}`, `?genre=` en `/items`, y TMDB para
  series: `/api/tmdb/tv/{id}` (+`/season/{n}`, +`/recommendations`) cacheado
  en KV. Verificado e2e contra Plex real (TV Shows) y TMDB en castellano.
- Pendiente de pulir: sinopsis/quality badges por episodio en la vista de
  temporada, acciones de la selección múltiple (más allá de favoritos),
  related→ficha cuando el título coincide borroso.

### Catálogo de Películas con el mismo menú — HECHO (2026-11-21)
- `SeriesListView` → **`MediaListView`** con prop `kind` (`show`/`movie`):
  la misma pantalla MA-style sirve los dos catálogos. Ruta nueva `/movies`
  (sidebar y barra móvil apuntan ahí; `/library/movies` redirige). En pelis el
  clic en la tarjeta abre `ItemDetailDialog` (no hay ficha a pantalla
  completa); en series navega a la ficha como siempre. Claves i18n `movies.*`.
- **Filtro multi-género con AND**: marcar varios géneros en el menú pide a
  Plex los ids separados por comas — Plex intersecta su taxonomía, que es la
  semántica esperada («Action+Adventure+Anime» → 13 series, no media
  biblioteca). Una librería sin alguno de los géneros marcados se salta.
  Ojo: `genre` repetido en Plex es AND, no OR.
- **Géneros clicables por todas partes**: chips en `SeriesDetailView` y en
  `ItemDetailDialog` llevan a `/series?genre=…` / `/movies?genre=…` (la lista
  espera a tener el mapa de géneros antes de cargar: sin eso el `?genre=` de
  entrada no resolvía y salía vacío).

### Browse y buscador — TODO
- **Filtros en Browse**: además de filtrar por fuentes, poder filtrar por
  **géneros** y por **clasificación por edad** (content rating).
- **Buscador global por todas las fuentes**: hoy `/api/search` solo consulta
  Plex; debe buscar en todas las fuentes registradas (local, NFS, CIFS,
  Dispatcharr… y las que vengan).
- **Detección de contenido al añadir fuentes de ficheros — HECHO
  (2026-11-22)**: `va/contentscan.py` clasifica por estructura y nombres
  (SxxExx, carpetas «Season/Temporada N», «Título (Año)») con presupuestos
  de entradas/tiempo; `GET /api/sources/{id}/content-scan` responde
  series/pelis/mixto con ejemplos. El alta de una local/NFS/SMB lanza el
  análisis automáticamente (`ContentScanResult.vue`) y en el detalle de la
  fuente hay botón «Analizar contenido» para re-consultarlo.
- **Librerías sobre fuentes de ficheros — HECHO (2026-11-22)**: sin Plex,
  el contenido NFS/SMB/local ya llena «Series» y «Películas». Una librería
  fs es una fila de `libraries` (source_key = carpeta relativa) y
  `va/fslib.py` imita la forma de los items Plex (ratingKey opaco
  base64url, leafCount, guids tmdb://) enriqueciendo con TMDB cacheado en
  KV; los endpoints de navegación de `plex.py` bifurcan según el tipo de
  fuente. La reproducción de ítems fs sale por el reproductor de ficheros
  (`_fs: {src, path}` en cada item → `kind:'file'` en ItemDetailDialog).
  Alta de librerías: tarjeta «Librerías» en el detalle de fuente, o botón
  directo en el diálogo de análisis post-alta cuando el veredicto es claro.
  Pendiente: géneros filtrables en librerías fs (hoy solo en la ficha),
  selector de subtítulos en la ficha para ítems fs (usa el auto del backend).
- **Atajo de teclado para el buscador**: `Ctrl+K` (en macOS, `Cmd+K`) invoca el
  buscador desde cualquier vista.

### Reproductor web — TODO
- ⏳ **Optimizar la latencia del seek (~7 s por salto)**: cada seek relanza el
  ffmpeg con `-ss` y vuelve a probeear la entrada, y eso es lo que tarda.
  Ideas a evaluar:
  - Bajar `-analyzeduration`/`-probesize` (ahora 20 000 000) para contenedores
    bien indexados (mkv/mp4): el probe es gran parte del coste.
  - Cacheear el resultado del probe por (fichero, parte) para no repetir
    análisis en seeks sucesivos de la misma película.
  - Pre-arrancar la sesión destino durante el arrastre del slider (warm-up
    optimista, matarla si el usuario suelta en otro punto).
  - Verificar que `-ss` va **antes** de `-i` (seek por índice, rápido) y no
    después (decodeo hasta el punto, lento).
- **Navegación prev/next episodio** en la barra (pendiente marcado a mano).
- **Corazón → popup de valoración 1–5 estrellas** enviada a Plex (pendiente).
- **Grupos / streaming multi-destino** (hecho, v0.2): dos formas de agrupar, como
  Music Assistant:
  - *Efímero*: el icono de grupo de la barra marca casillas (primario = el
    reproductor seleccionado); vive en el navegador (playCtx.group), no crea
    entidades. El play/pausa/stop/volumen viajan con `members:[ids]` en cada
    mando y el servidor los abanica (cada perfil resuelve su URL, en paralelo).
  - *Entidad*: grupos con nombre creados en Ajustes → Reproductores
    (`kind="group"`, config members[]), editables desde su tarjeta de la hoja
    de reproductores.
  La hoja de volumen muestra un slider por miembro + uno global cuando hay
  grupo, y el icono de grupo lleva contador. Limitación conocida: sin clock
  sync — el TECHO5 no acepta offset de arranque, así que entre aparatos puede
  haber ~1 s de desfase (el de las llamadas HTTP). El seek futuro con `start=`
  del proxy permitirá realinear tras pausas largas.

### Show (TECHO5) — pausa/seek
- ✅ **Pausa/reanudar desde la web** (2026-11-19): el firmware ya exponía
  `esphome.despacho_pause_video|resume_video` y el sensor de estado reporta
  `paused`. Endpoints `/api/play/pause|resume` (actions sin args vía
  `call_service`), botones en PlayersView y en la hoja de Reproductores de la
  barra. Ojo: un vídeo en pausa >30 min se detiene solo (comportamiento TECHO5).
- ✅ **Volumen del Show desde la web** (2026-11-19): `media_player.volume_set`
  al master del TECHO5 (`volume_entity` en la config del reproductor); el
  nivel real se lee del speaker (`volume_state`, el master no lo reporta).
  Mute nativo no lo expone → el botón de mute queda solo para el reproductor
  Web. Slider en el popup de volumen de la barra, enviado al soltar.
- ✅ **Seek en el Show** (2026-11-20): `POST /api/play/seek` = stop + relanzar
  la misma URL con `start=` del proxy (el aparato no sabe saltar dentro del
  stream). La posición estimada gana ventana de gracia: el "loading" del
  relanzamiento ya no la cuele a 0. Barra arrastrable + botones ±30 s en la
  barra y en la pantalla completa externa; con grupo viaja a los miembros
  externos (y a la pestaña web si la hay). Si el ítem iba en directo, el
  primer seek re-resuelve forzando proxy y avisa del cambio de calidad.
  Ficheros locales/NFS/CIFS: seek vía `/files/?stream=aa&start=N` (el
  endpoint corta con `-ss` antes de `-i`: vídeo copiado, audio a AAC; el
  corte cae en el keyframe previo más cercano, como todo stream copy).
  Excluida: TV en directo (nada que buscar en un stream vivo). El proxy
  sigue hablando solo Plex/Jellyfin-por-venir porque necesita su metadata
  para elegir pistas; los ficheros no la necesitan.

### Visionado — Jellyfin (pendiente)
- El núcleo de visionado (`va/watch.py`, tabla `watch_states`) es agnóstico de
  proveedor: `item_key` ya distingue `plex:` / `file:`. Lo visto por VA se
  propaga a Plex (`/:/scrobble` + `/:/unscrobble`, cuenta de la librería).
  Cuando haya fuente Jellyfin, replicar el trato: claves `jelly:{server}:{item_id}`,
  marcar visto con `POST /Users/{userId}/Items/{itemId}/Played` (y `DELETE`
  para desmarcar), y el respaldo de "visto en Jellyfin" saldría de
  `UserData.Played` en los ítems. Un solo usuario también al principio.
- Favoritos: lo de Plex es el watchlist de cuenta (nube,
  `discover.provider.plex.tv/actions/{add,remove}ToWatchlist`, ítem por guid).
  El equivalente de Jellyfin son sus favoritos de usuario:
  `POST/DELETE /Users/{userId}/FavoriteItems/{itemId}` (y `UserData.IsFavorite`
  como respaldo de lectura). Mismo patrón fire-and-forget en `va/watch.py`.
- Progreso a medias: VA lo guarda en su DB y lo espeja en Plex con
  `/:/progress` (state=paused) al hacer corazón de progreso; al abrir, si VA
  no sabe nada se reanuda del `viewOffset` de Plex. En Jellyfin:
  `POST /Sessions/Playing/Progress` (posición en ticks, 100 ns) y leer
  `UserData.PlaybackPositionTicks` como respaldo.

### Fase B — panel táctil «Cine» en el Show (dashcast)
- Desplegar `dashcast` (existe en el repo techo5, `dashcast/`) junto a HA.
- Vista «Cine» pensada para la pantalla del Show (botones por librería, estado,
  después rejilla de pósters vía API de Plex → cada toque lanza el script).
- Modo *streamed* del Show (ahora está en Tessera; Tessera queda para idle/reloj).
- `dashboard_show` para abrir el panel por voz («abre el panel de pelis»).
- Nota: el Media browser nativo de HA **no** verá Plex nunca (sin media_source de
  Plex y DLNA muerto) — el panel «Cine» a medida es el camino, no un apaño.

### Fase D — YouTube por voz (primer proveedor extra)
- `yt-dlp` en el propio proxy: `GET /youtube/search?q=` + `/youtube/play?id=`
  → URL h264 directa → `play_video`. Sin DRM, sin transcode casi nunca.
- Advertencia permanente: yt-dlp es carrera de mantenimiento (actualizar el
  contenedor cuando Google cambie algo). Twitch: sin OAuth la calidad va capada.

###series por voz
- Añadir librerías `show` (TV Shows=2, Dibujos Animados=18, Series Anime=22,
  Series Documentales=3) al script: elegir serie → último episodio sin ver /
  SxxExx. Mismo mecanismo de proxy (el ratingKey del episodio funciona igual).

### Calidad de vida
- Que el script **devuelva texto** («Reproduciendo X (Y) vía proxy con subs es»)
  para que Mephisto narre bien en vez de alucinar «no lo he encontrado».
- Cron nocturno de pre-calentamiento de subs para las últimas añadidas.
- `mem_limit` en los contenedores de samael + decidir la VM `haos` (ver operations.md).

## v0.2 — extraer a servicio real «video-assistant»

Cuando haya 2+ proveedores (Plex + YouTube), el proxy deja de ser un script
mono-archivo y pasa a:

```
video-assistant/
├── va/
│   ├── providers/        plex.py, youtube.py, (jellyfin.py, local.py…)
│   │     cada provider: search(q) → [Item{ref, título, streams, directo?}]
│   │                    resolve(ref, player_profile) → ffmpeg spec
│   ├── players.py        perfiles: techo5_show (h264/aac/720/subs-quemados), dmr, genérico
│   ├── subs.py           extracción + caché (hoy en app.py)
│   └── server.py         /search /stream /health
└── tests/
```

- `/search` unificado (qué proveedor tiene qué, preferir directo sobre proxy)
  — el Jinja del script HA se simplifica a una llamada.
- Tests de selección (streamType/index/idiomas/forced) con fixtures JSON reales
  — hoy todo eso se verificó a mano contra el servidor.
- Mantener compatibilidad del endpoint `/transcode` actual (el script HA lo usa).

## v1.0 — integración custom de HA (el sueño MA-style)

- ✅ **Custom component** (2026-11-27): una entidad `media_player` por
  reproductor de VA con **`SEARCH_MEDIA`** — la intent nativa
  `HassMediaSearchAndPlay` de HA 2026.x («pon la película X en el panel»)
  busca en VA (`/api/search`) y lanza el primer resultado por `/api/play`
  (directo vs proxy decidido por perfil, como siempre). Sin abrir la web de
  VA. **Desde 2026-11-28 vive en su propio repo**:
  [adocampo/video-assistant-integration](https://github.com/adocampo/video-assistant-integration)
  (arquitectura, media_id `va:*`, anti-bucle en hadiscover, rarezas
  verificadas y puesta en marcha: `docs/architecture.md` allí). Probado e2e
  en HA 2026.11 de pruebas (container local): flow, 4 entidades, search
  «12 monos» → movie+serie rankeadas.
- ✅ **E2E real verificado** (2026-11-28): componente instalado en el HA de
  casa (copia directa a `/data/.docker/home-assistant/config`), alta con URL
  + token `vat_`, 4 entidades «Pantalla X», speakers crudos y DLNA
  desexpuestos a Assist, y la cadena de voz entera con Mephisto funcionando
  («pon la película 12 monos en la pantalla del despacho» → Show
  reproduciendo). **Ojo**: la entrada de HA apunta hoy al VA de desarrollo
  (`malevolo:8099`); al desplegar VA v0.2 en samael se cambia la URL en la
  config entry (renombrar los players en VA antes del alta).
- 🔜 **`media_source` propio**: «Video Assistant» en el Media browser con sus
  fuentes por proveedor (como hace Music Assistant), navegable también en
  modo streamed del Show. El `async_get_browse_image` (pósters vía proxy de
  VA) ya existe para los resultados de búsqueda.
- Posible `media_player` virtual «Despacho Cine» que envuelva play/stop del ESPHome.
- Instalar vía **Marketplace como repo personalizado** (HACS no existe en 2026.x;
  websocket `marketplace/repositories/add` + `marketplace/repository/install`).

## No contar con esto

- DRM (Netflix/Disney/HBO/Prime): imposible por diseño. El VA cubre no-DRM.
- PGS quemado: no (bitmap). Si algún día aprieta, overlay de PNG con filter_complex, qué asco.
- Plex transcodificando para clientes anónimos: no lo va a hacer (probado 4 vías).
