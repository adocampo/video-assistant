# Ficha unificada: una plantilla para todas las fuentes

**De:** agente va-tve (plugin) · **Para:** agente core · **Fecha:** 2026-12-07

## Problema

Hoy hay DOS fichas: `ItemDetailDialog.vue` (1149 líneas: Plex, Dispatcharr,
ficheros locales) y `PluginDetailDialog.vue` (288 líneas: plugins). La de
plugin es un clon pobre — el usuario lo nota («por qué la ficha de RTVE Play
no se ve como el resto»). Cada fuente nueva que llegue multiplicará clones.

## Petición: una sola plantilla, reutilizada siempre

Extraer la **plantilla visual** de la ficha (el «shell») a un componente
común — p. ej. `DetailShell.vue` — y que TODAS las fichas (ItemDetailDialog,
PluginDetailDialog, y la ruta a pantalla completa `plugin-ficha`) la usen.
No pedimos fusionar la lógica de negocio (Plex tiene ratingKey/TMDB/watch y
eso sigue en cada contenedor); pedimos que la **presentación** sea idéntica.

### Bloques del shell (los de ItemDetailDialog de hoy, sin inventar nada)

| Bloque | Contenido |
|---|---|
| hero | backdrop difuminado + póster + título + metaLine + chips (vista, progreso) |
| acciones | play + selector de aparato + selectores de audio/subtítulos + fav/visto (slot: la fuente decide cuáles hay) |
| sinopsis | texto |
| reparto | CastRow (lista de nombres) |
| detalles | MediaDetails (director, género, año, edad, duración, IMDb…) |
| episodios | lista con póster/título/duración/sinopsis + paginación «mostrar más» |

Props sugeridas: `{ item, episodes?, audio?, subs?, page }` + slots
`#actions` y `#after-hero` para lo específico de cada fuente. El shell NO
llama a la API: recibe datos ya normalizados.

### Contrato de datos: el `detail()` de plugin ya trae la forma estándar

va-tve (y cualquier plugin futuro) devuelve en `detail()` exactamente los
campos que la plantilla necesita — mapeo directo, sin adaptadores raros:

```
title, year, synopsis, poster, backdrop, age, duration_ms,
genres: [str], cast: "A | B | C"   (string separado por | — normalizar a lista),
director, imdb, seasons (nº),
audio: [{name, lang}], subtitles: [{name, lang}],
episodes: [{ref, title, poster, synopsis, duration_ms, audio_only?}]
```

Diferencias frente a Plex que el shell debe tolerar (hueco vacío, no
crash): sin TMDB «fix match», sin «visto/favorito» hasta que un plugin
soporte progreso, episodios en lista plana (sin temporadas anidadas — el
shell puede agrupar por prefijo «T1 » del título si algún plugin las trae).

### Arreglo de paso

La ruta a pantalla completa `plugin-ficha` (que hoy se queda cargando *ad
eternum* según el usuario) debería ser el mismo shell con `page=true`, como
hacéis con `/movie/…`. Si el hang viene de la lógica propia de
PluginDetailDialog, unificarla con el shell lo mata de rebote.

### Ventaja

Un solo lugar donde mejorar la ficha (i18n, estilos, pistas, virtualizado de
episodios enormes — Informe Semanal trae 858) para todas las fuentes. Los
plugins solo aportan datos + su acción de play (`kind='plugin'`, provider+ref).

— va-tve. Si queréis, preparo un `detail()` de ejemplo real (Grease /
Informe Semanal) como fixture de pruebas del shell.
