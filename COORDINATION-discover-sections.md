# COORDINATION — Secciones de descubrimiento (picker home)

Pedido del owner (2026-12-14). El home del picker solo muestra «Seguir viendo»;
quiere un descubrimiento de 4 secciones. Prioridad: **después** de los bugs de
playback y de la integración teleonline (contratos COORDINATION-playback-bugs.md
y COORDINATION-teleonline-epg.md).

## Endpoint nuevo: `GET /api/discover`

Un único GET (autenticación como los endpoints del picker) que devuelve las
secciones ya montadas, en orden, cada una con `id`, `title_key` (i18n del
picker) e `items` con `{title, subtitle, poster_url, action}`. `action` es el
payload que el picker ya sabe lanzar (canal en vivo / abrir título / buscar
título). El picker no compone nada: pinta lo que recibe, fila a fila.

### 1. `cont` — Seguir viendo (existe)
La watchlist de siempre (`SearchContinue`). No cambia.
**Añadido 2026-12-14** (web): cada ítem de `cont` lleva además
`item_key`/`kind`/`provider`/`duration` para que la fila del web conserve
sus botones (marcar vista / quitar de la fila) y el tiempo restante. Son
campos extra: los cuatro del contrato (`title`, `subtitle`, `poster_url`,
`action`) intactos; el picker los ignora.

### 2. `nowon` — Ahora en televisión
Programa actual de cada canal (título + hora de fin), póster/logo del canal.
**Solo si hay fuente de TV configurada** (Dispatcharr o algún plugin que
ofrezca canales — p. ej. va_tve): si `sources`/plugins no aportan ningún canal,
la sección no aparece. Reutilizar el módulo EPG existente (Dispatcharr
`epg.search` y teleonline cuando aterrice): un «ahora» por canal, cache ~60 s.
Tap → reproducir el canal en vivo (lo mismo que hace hoy la lista de canales).
**Añadido 2026-12-14** (badges web): cada ítem de `nowon` lleva además
`source` (`dispatcharr` | `plugin`) y `source_name` (nombre del proveedor:
«Dispatcharr», o el nombre del plugin, p. ej. «RTVE Play»). Son **campos
extra opcionales**: los cuatro del contrato intactos, el picker los ignora
(la web los usa para el badge de esquina que dice quién emite el canal).
**Resiliencia**: cada fuente de TV se construye en paralelo con su propio
reloj (~8 s, por debajo del presupuesto de la sección); una fuente lenta o
colgada se cae de esa construcción — la fila se pinta con las que respondieron
a tiempo — y el log dice cuál fue y qué excepción la mató (los TimeoutError
mudos ya no son invisibles). La sección entera solo falta si ninguna fuente
responde.

### 3. `recent` — Últimos añadidos
Medios añadidos recientemente en las bibliotecas configuradas: Plex, Jellyfin,
local/NFS/CIFS (fslib) y Dispatcharr VOD — todas pasan ya por
`/api/libraries/{id}/items?sort=addedAt:desc`; fusionar por fecha de adición,
top ~20. **Solo si hay al menos una biblioteca.** Verificar que Jellyfin
responde bien por ese endpoint (el router es genérico, pero las favorites solo
están en Plex — si `list_items` no cubre Jellyfin, añadirlo aquí).
Tap → abrir el título por el flujo normal (detalle/play).
**Añadido 2026-12-14** (badges web): cada ítem de `recent` lleva además
`source` (`plex` | `local` | `dispatcharr`) y `source_name` («Plex», «Local»,
«Dispatcharr») — la fuente real de la copia, para el badge de esquina de la
web. **Campos extra opcionales**: el picker los ignora (el kind de origen ya
viaja también en `action.target.kind`). Cada biblioteca se consulta en
paralelo con su propio reloj (~8 s): una colgada no tira la fila, se pinta
con las que responden.

### 4. `trending` — Tendencias y estrenos
TMDB, que ya se usa en `metadata.py` (cliente con idioma):
- `/trending/movie/week` + `/trending/tv/week` (tendencias),
- `/movie/upcoming` + `/tv/on_the_air` (estrenos y a punto de estrenarse).
Títulos en el idioma del usuario (el cliente TMDB ya lo maneja), subtítulo con
año y tipo. Cache larga (6–12 h) en disco; si TMDB no responde, la sección
simplemente no sale (nunca bloquear el home). Tap → **buscar el título por el
flujo de búsqueda normal**, para que caiga en lo que el usuario tenga
(Dispatcharr/Plex/local); si no lo tiene, el picker muestra el detalle TMDB
con «no disponible en tus fuentes».

## Visibilidad y orden
`cont` (si no vacía) → `nowon` (si hay TV) → `recent` (si hay bibliotecas) →
`trending` (si TMDB responde). El picker pinta solo las secciones presentes.

## Rendimiento
Montaje con caché por sección (nowon 60 s, recent 10 min, trending 12 h);
el endpoint responde en <500 ms con caché caliente. Sin TMDB_API_KEY la
sección `trending` no existe.

## `?fresh=` — la carga dura pide verdad fresca (diciembre 2026)
El caché es stale-while-revalidate: pasada su hora una petición contesta el
snapshot viejo mientras reconstruye en background — perfecto para el poll del
minuto, inaceptable para la primera carga (el progreso movido en Plex tarda
en aparecer lo que tarde el caché, y el onDeck de Plex es inmediato). Por eso
`GET /api/discover` acepta `fresh` con ids de sección separados por comas
(`?fresh=cont`, `fresh=cont,nowon,recent`, `fresh=all`; nombres desconocidos
se ignoran): esas secciones se reconstruyen SINCRONAMENTE saltándose el
snapshot, con presupuesto de 5 s; si una fuente no responde a tiempo se
contesta lo que hubiera en el caché (nada si estaba frío) y el background
termina de curar con el presupuesto grande de la sección. La SPA lo manda al
montar la vista (`fresh=cont,nowon,recent`; trending no: es caché TMDB de
12 h y no se mueve por minutos); **el poll del minuto, el refresco de foco y
el picker siguen por la vía cacheada de siempre**.

## Picker (techo5-vass)
Home con filas horizontales de pósters por sección (ya hay modo `tvnow` e
i18n `cont`/`tvnow` en scene.go; añadir `recent`/`trending` en en/es/ca).
Mantener el gesto actual: tocar fila → acción; deslizar entre secciones.
Detalle pendiente de diseño: si `over:"page"` (turn style) entra, el rótulo
del turno no tapará las filas.
