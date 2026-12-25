# COORDINATION — Ficha de persona (actor) a pantalla completa

Pedido del owner (2026-12-15). Prioridad: lanzar AL CERRAR el trabajo del
buscador/paleta (mismo terreno: fichas, router, i18n).

## Qué
Las fotos del Cast en las fichas (Plex movie/episode/show, plugin TMDB-ficha,
emisiones con reparto si lo hay) pasan a ser **clicables** y abren una
**ficha de persona a pantalla completa** (nueva vista, estilo TmdbDetailView):

- Foto grande (perfil TMDB), nombre, fecha/lugar de nacimiento si constan.
- Biografía TMDB (en el idioma del usuario; fallback inglés).
- Filmografía: películas y series de la persona (TMDB combined_credits),
  ordenadas por popularidad/año desc, póster + título + año + papel
  («Hal Jordan / Hal…»).

## Marcas en la filmografía (la clave del asunto)
Cada título de la filmografía se coteja contra lo que HAY EN LAS BIBLIOTECAS
del usuario, con la lógica de estado que ya usan las bibliotecas:
- **verde**: en la biblioteca (pelicula/serie completa) — con badge de fuente
  (Plex / Dispatcharr VOD / Local, los logos que ya existen).
- **lila**: descarga parcial (darr: temporadas/partes incompletas).
- **naranja**: esperando próxima temporada.
- **rojo**: cancelada.
(Reutilizar el cálculo de estados que ya pintan las vistas de librería/series;
si algún estado no es computable para un título dado, no se pinta, no se
inventa.) Clic en un título marcado → la ficha local correspondiente
(Plex/plugin/darr); clic en un título no tenido → ficha TMDB (TmdbDetailView,
con su botón Seerr).

## Cómo (sugerencia de implementación)
- **Server**: `GET /api/person/{tmdb_id}?lang=es` → metadata.py: TMDB
  `/person/{id}` + `/person/{id}/combined_credits` (cache KV, TTL días).
  Enriquecer cada título con `in_library` (kind+title+year contra el índice de
  títulos de las librerías — ya existe para el dedupe del buscador; reutilizar)
  y el estado darr cuando aplique. Responder rápido: el enriquecimiento sobre
  40+ títulos debe ir contra el índice local, no contra Plex vivo.
- **Cómo se llega**: las fichas que ya tienen match TMDB (append credits con
  `append_to_response=credits,aggregate_credits` al resolver el match, o
  búsqueda `/search/person` por nombre como fallback) pasan `tmdb_person_id`
  al front en la lista del cast. Donde no haya match TMDB (Plex puro sin
  casar), buscar por nombre y ofrecer solo si TMDB devuelve un candidato
  claro (popularidad/known-for), si no el avatar no es clicable.
- **Web**: ruta `/person/:tmdb_id`, vista nueva; los cast thumbnails de
  ItemDetailDialog / series / TmdbDetailView / airing-detail se vuelven
  botones. i18n en/es.

## Tests
- Endpoint con TMDB mockeado (credits, biografía, idioma).
- Enriquecimiento in_library (verde/lila/naranja/rojo con fixtures darr).
- Fallback de nombre → person (candidato claro vs ambiguo).

## Retoque del owner (2026-12-15, cerrado)
- **Orden**: la filmografía viaja **cronológica** (año desc, los sin año al
  final; popularidad solo como desempate dentro del año y como dato que
  viaja). El orden vive en el endpoint (`person_details`); clave de caché
  bump a `tmdb:person2:` para no calentar el orden viejo.
- **Retiro del toggle** (el owner lo tumbó antes de verlo en producción):
  la filmografía es **SOLO rejilla de pósteres grandes** — el estado como
  marco de color + badge de esquina, badge de fuente cuando procede, título
  y año debajo. Nada de modo lista, nada de persistir el look (`personView`
  fuera de las prefs).
- **Dos filtros-chip en la línea del encabezado** (derecha): «En las
  bibliotecas» (títulos marcados, cualquier estado) y Series/Películas
  (excluyentes, cada chip se desactiva a sí mismo; el estilo del chip de la
  paleta). Estado **en memoria de la vista**, sin persistencia; la lógica
  vive en `lib/personview.js` (pura, testeable).
