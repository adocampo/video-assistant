# Pendientes

## Panel (TECHO5 / Facebook Portal) — EN CURSO
- La firmware actual no trae el componente de vídeo ESPHome (ni acciones
  `panel_*_video` ni sensores), y `update…_firmware` dice que no hay update:
  la build del Portal no tiene vídeo. MA solo sabe mandar URLs como radio
  (audio → pantalla «Reproduciendo DLNA»), nunca `videoItem`.
- Plan: cliente DLNA directo en VASS (SOAP SetAVTransportURI con DIDL
  videoItem + Play/Stop/Pause/GetPositionInfo sobre el renderer del Panel).
  Ventaja extra: GetPositionInfo da progreso real para la barra web.
  Falta: IP del renderer (el sensor IP del firmware viene vacío; HA no
  expone SSDP por REST; multicast roto en malevolo). Pedida al usuario.
- Nota MA: `media_player.play_media` con `media_content_type: video/mp4` lo
  rechaza MA (500); con `video` funciona (ya reintentado en playback.py).

## Reproductor Salón (Echo Show 5)
- HECHO: le faltaban los sensores de vídeo en la config (state/title/error
  → sensor.salon_echo_show_5_2nd_gen_video_*). Con eso la barra web verá
  progreso y título al reproducir vía ESPHome.
- Pendiente: el icono de mute del popup de volumen sale silenciado en el
  Salón aunque no lo esté (la entity de volumen no reporta is_volume_muted).
- Ojo: si algo se reproduce «por MA» (radio) en vez de por el reproductor de
  vídeo del firmware, VASS no puede ni verlo ni mandarle transporte.

## Firmware ESPHome (deuda del rebranding)
- El firmware debe adoptar la action `set_vass_config` (antes `set_va_config`)
  o el auto-provisioning del picker (vasspick) queda en manual.

## Búsqueda global estilo Music Assistant (pedido del usuario, 2026-12-10)

**HECHO 2026-12-15** (paleta + fan-out + solicitud):
- `Ctrl/Cmd+K` (o `/` fuera de un campo) abre la paleta desde cualquier
  vista: overlay centrado con el fondo difuminado, chips de filtro (Todo /
  Películas / Series / TV / Plugins), «Búsquedas recientes» persistidas por
  usuario (KV prefs, borrables), «Páginas» con atajos, resultados EN VIVO
  al escribir y barra de teclas abajo. Teclado de punta a punta
  (flechas recorren chips+recientes+páginas+resultados, ↵ actúa, esc
  cierra). El botón «Search Ctrl K» de la barra lateral abre la paleta.
- Al escribir, `/api/search` hace fan-out también a **TMDB** (`search/multi`)
  y responde el grupo `tmdb` («No lo tienes») **deduplicado contra lo
  local** por año exacto + título ORIGINAL (los traducidos tipo «Sonic 3:
  La película» vs «Sonic the Hedgehog 3 [MULTI-SUB]» casan por el original
  de TMDB, nunca por lo pintado; ante duda no dedupea). Cada golpe abre la
  ficha a pantalla completa `/tmdb/:kind/:id`, y la página `/search?q=`
  (a donde lleva ↵ sobre la consulta) agrupa ya por Biblioteca / TV /
  Plugins / No lo tienes.
- El botón de **Seerr** de la ficha TMDB ahora funciona de verdad con el
  proyecto fusionado (`mediaId` en POST /request, `mediaInfo` en
  GET /movie|/tv para el estado; fallback al wire viejo de Overseerr;
  duplicado 409 = ya pedida). Sin configurar, el botón dice dónde
  configurar en vez de callar. Verificado end-to-end contra el Seerr real.

Queda pendiente de esta especificación:
- Búsqueda **por persona** (artista/actor): la búsqueda actual es por
  título; Plex admite más campos pero el core solo usa el nombre.
- Checkbox del modal para activar/desactivar fuentes externas (hoy los
  chips filtran por tipo, no por fuente; TMDB siempre participa).
- Alcance por voz (llm.py de la integración HA): sin decidir.

## Backlog apuntado por el owner (2026-12-14, vía orquestador)
- **Tráilers en la ficha**: reproducir el tráiler de YouTube dentro de la ficha a
  pantalla completa — de TODO lo que tenga tráiler (no solo de lo que no se tiene).
  Depende de la futura integración de YouTube.
- ~~**Búsqueda universal + solicitud**~~: **HECHO 2026-12-15** — ver la
  sección de arriba: el buscador barre todas las fuentes, lo que no se
  tiene sale como ficha TMDB con botón de solicitud a Seerr (wire nuevo,
  verificado end-to-end).
- **Canales en vivo gratuitos**: evaluar plugin de teleonline (tiene EPG Y canales
  en vivo, https://github.com/teleonline/epg) o de iptv-org
  (https://iptv-org.github.io/, canales en vivo gratuitos) como fuente de TV sin
  Dispatcharr. Encajaría con va_tve (plugin ya existente de RTVE).
- **Favoritos de TV**: poder marcar canales como favoritos y añadir una sección
  «Favoritos» en la guía; en «On TV now» (y donde proceda) los favoritos salen
  primero. (Pedido del owner 2026-12-14.)

## Versionado, empaquetado y distribución por Docker (cuando el desarrollo se pause)
Decisión del owner (2026-12-14): durante el desarrollo fuerte sigue el despliegue
directo (commit + restart); cuando el producto se asiente, pasar a releases.
Trabajo por delante:
- **Semver + changelog**: tag `vX.Y.Z` por release, changelog generado de los
  commits (hay skill para esto), rama estable vs desarrollo.
- **Imagen Docker**: python + uvicorn + ffmpeg (el relay lo necesita) + los
  assets web ya compilados dentro de la imagen (el build Node NO hace falta en
  runtime). Publicar en GHCR.
- **Volumen de datos**: `VASS_DATA_DIR` ya es ciudadana ejemplar (DB, KV, cachés
  teleonline, prefs) — montar como volumen; documentar backup/migración.
- **Plugins**: decidir la historia en contenedor (directorio de plugins como
  volumen vs plugins pre-embutidos en imagen; hoy se instalan en el disco).
- **docker-compose de ejemplo** para el usuario final (VA + dependencias locales
  tipo Dispatcharr ya existe en su forma actual; alinear).
- **Actualizaciones**: política de upgrade (migraciones de esquema SQLite en el
  arranque, notas por release). La integración HA y el picker ya versionan por su
  lado; VA era el único que no.
- **Ficha de persona**: cast clicable → ficha TMDB de actor a pantalla
  completa (foto, bio, filmografía con estados de biblioteca y badges de
  fuente). Contrato: COORDINATION-person-ficha.md — lanzar al cerrar el
  buscador/paleta (mismo terreno).
- **Baja de suscripción (UI)**: va-yt 0.10.0 ya sirve
  `POST /api/x-yt/unsubscribe` (ref `ch:UC…`, `dry_run`, verificación por
  re-lectura). Decidir UI: botón «Dejar de seguir» en la ficha de canal con
  confirmación (destructiva) y/o acción por fila en Suscripciones; tras
  `verified:true`, invalidar la caché de la sección. Contrato en la nota
  va-yt del INBOX (18-dic).
