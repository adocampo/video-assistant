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
- **F3 navegador-reproductor + resume**: perfil browser (fMP4, audio→AAC),
  `<video>` en la SPA, parámetro `start=` en el proxy, scrobble y resume points
  vía `/:/timeline` de Plex, fila "Seguir viendo".
- **F4**: reproductores gestionables por UI + descubrimiento HA, OAuth2 con HA,
  custom component (media_source para Assist), más fuentes.

## Corto plazo (lo siguiente natural)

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
- **Proveedores de metadatos** (al estilo «Metadata Providers» de MA): TMDB en
  marcha para ficheros sueltos (`va/metadata.py`): parseo de nombre → búsqueda
  → ficha con póster/sinopsis en el diálogo de fichero y en la barra ampliada,
  cacheado en KV por ruta, clave en Ajustes → Sistema. Pendiente: trailers,
  fanart y enriquecimiento de ítems Plex (Plex ya trae sinopsis y géneros), y
  otros proveedores (TVDB) si algún día hacen falta.

### Browse y buscador — TODO
- **Filtros en Browse**: además de filtrar por fuentes, poder filtrar por
  **géneros** y por **clasificación por edad** (content rating).
- **Buscador global por todas las fuentes**: hoy `/api/search` solo consulta
  Plex; debe buscar en todas las fuentes registradas (local, NFS, CIFS,
  Dispatcharr… y las que vengan).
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

- Custom component que registra un **media_source** propio: «Video Assistant»
  aparece en el Media browser con sus fuentes por proveedor (como hace Music
  Assistant), navegable también en modo streamed del Show.
- Posible `media_player` virtual «Despacho Cine» que envuelva play/stop del ESPHome.
- Instalar vía **Marketplace como repo personalizado** (HACS no existe en 2026.x;
  websocket `marketplace/repositories/add` + `marketplace/repository/install`).

## No contar con esto

- DRM (Netflix/Disney/HBO/Prime): imposible por diseño. El VA cubre no-DRM.
- PGS quemado: no (bitmap). Si algún día aprieta, overlay de PNG con filter_complex, qué asco.
- Plex transcodificando para clientes anónimos: no lo va a hacer (probado 4 vías).
