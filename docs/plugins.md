# Sistema de plugins

Un plugin es un paquete Python (o un fichero `.py` suelto) que añade
funcionalidad a Video Assistant **sin que el core tenga constancia de su
existencia hasta que arranca**. La regla que lo gobierna todo:

> Un plugin roto añade cero funcionalidad, pero también cero disfunción.

El core jamás llama al código de un plugin a pelo: cada llamada pasa por el
dispatcher de `vass/plugins.py`, que pone try/except, timeout y circuit breaker.
Si un plugin revienta, se le ve en `/api/health` (`plugins_broken`) y en
`/api/plugins`, y el resto del sistema ni se entera.

## Anatomía de un plugin

El plugin expone `register(api)`, donde `api` es su única superficie hacia el
core:

| Método | Para qué |
|---|---|
| `api.add_provider(proveedor, timeout=15)` | contenido buscable/reproducible |
| `api.add_router(router)` | endpoints FastAPI propios (relays, login, estado) |
| `api.on_startup(fn)` / `api.on_shutdown(fn)` | tareas de fondo (sync, healthchecks) |
| `api.config()` / `api.set_config(patch)` | configuración persistente del plugin (KV propio) |

`register` puede ser sync o async. Los hooks también. Todo con timeout:
30 s en carga/arranque/paro, 15 s por llamada a proveedor (configurable por
registro).

### El proveedor (lo que será YouTube)

```python
class Provider:
    id: str      # único en todo VASS, p. ej. "youtube"
    title: str   # nombre para la UI

    async def search(self, query: str, limit: int) -> list[dict]: ...
    async def resolve(self, ref: str) -> dict: ...
```

* Cada item es un dict con al menos `{"ref": str, "title": str}`; `poster` y
  lo que al plugin le dé la gana se pasa tal cual a la UI.
* `ref` es **opaco para el core**: lo produce el plugin en `search` y solo el
  plugin lo interpreta en `resolve`.
* `resolve` devuelve `{"url": str, "headers": {...}?}` — lo que un reproductor
  necesita para tragar. Y puede anunciar la **ficha del contenido**, que el
  core reenvía hasta el aparato y la barra (así el Echo/Panel muestra el
  título y la carátula reales, no un genérico):

  | Clave | Qué es |
  |---|---|
  | `title` | título del vídeo concreto (manda sobre el que traía el item) |
  | `thumbnail` | url de la carátula (también se aceptan `thumb`/`poster`) |
  | `duration` | duración en **segundos** (o `duration_ms`) |
  | `description` | descripción del vídeo: la ficha la pinta como sinopsis |
  | `audio` / `subs` | pistas que el stream anuncia: listas de `{name, lang, default?, vtt?}` — el índice en la lista es lo que la web manda de vuelta como `audio`/`subs`; un `vtt` en un subtítulo es la url de un sidecar que el navegador monta como pista de texto |
  | `qualities` | escalera de resolución que el stream ofrece de verdad: lista de `{q: altura, label?}` (p. ej. `[{q: 240, label: "240p"}, …]`). La ficha cuelga de aquí su selector de resolución y la reproducción devuelve la elección como `?q=<altura>` en la url del master (el contrato del plugin para subir el peldaño de entrada de la escalera). Sin anuncio no hay selector: el suelo del plugin manda |
  | `channel_ref` / `channel_name` | el canal al que pertenece el vídeo: `channel_ref` es un ref que **el mismo proveedor** sabe abrir con su `detail()` (p. ej. `ch:UC…`), `channel_name` su nombre para pintarlo. Con ref, la ficha pinta el nombre del canal **clicable** y abre la ficha de canal; sin `channel_ref` el nombre (el que traiga el item o `channel`) queda como texto plano — nunca un enlace muerto. Viaja igual en las fichas con `detail()` propia: el core lo injerta desde el resolve cuando la ficha no lo anuncia (misma caché que `qualities`) |
  | `file` | los hechos del stream que va a sonar, para el bloque «Detalles del archivo» de la ficha: dict con claves todas opcionales — `duration` (segundos), `resolutions` (las alturas servidas de verdad, de mayor a menor), `video_codec` / `audio_codec` (etiquetas normalizadas, p. ej. `H.264`, `AAC`), `container` (`hls`, `mp4`, `webm`…), `size_mb` (solo cuando el tamaño se sabe: un master HLS no lo dice sin descargar), `live: true` para directos. La ficha pinta una fila por clave anunciada y ninguna por las que falten: un directo anuncia `live` + `container` y se queda tan honesto como corto. Como las demás extras, viaja a las fichas con `detail()` propia por injerto del core |
  | `license_url` + `keySystem` | **el contenido es DRM** (fase 3): la url del licensor y el keySystem EME (hoy `com.widevine.alpha`). `url` debe ser un **manifest DASH** (`.mpd`) con el PSSH embebido, y `headers` lo que licensor y CDN exigen (p. ej. `x-tcdn-token` + `nv-authorizations` en Movistar). El core relayea **todo** — manifest, segmentos y licencia (`POST /play/plugin/{token}/license`, el body binario reenviado con las headers del resolve) — así el navegador nunca habla cross-origin ni ve los tokens; el web player monta Shaka con `servers{keySystem: relay}` y un request filter que enruta manifest/segmentos por el relay. **Honestidad**: un item DRM solo lo reproduce el reproductor Web; mandarlo a otro aparato es un 400 con mensaje claro, y la ficha lo declara (`drm: <keySystem>`, injertada también en las `detail()` propias). Un resolve sin `license_url` no nota nada de esto |

  Lo que el plugin no anuncie no se inventa: sin pistas anunciadas (y sin que
  el master HLS las muestre) el popup de pistas no ofrece selectores. En HLS
  lo que anuncia el propio master manda por encima del `resolve` (es lo que
  el relay puede cambiar de verdad); el anuncio del `resolve` rellena los
  huecos — p. ej. subtítulos sidecar que la playlist no lleva.

* **Ficha sin `detail()`**: un proveedor sin método `detail` no se queda sin
  ficha — `GET /api/plugins/{id}/detail` responde con lo que su `resolve`
  anuncia (título, duración, carátula, `description` como sinopsis y las
  pistas con su sidecar `vtt`), en la misma forma que una `detail()` normal.
  El core guarda el anuncio diez minutos por `ref` para no pedir una
  extracción al plugin en cada visita. Las extras del resolve — la escalera
  `qualities`, el `channel_ref`/`channel_name` y el `file` — viajan igual en
  las fichas que el plugin pinta con su `detail()`: el core las injerta desde
  el resolve (misma caché, y en silencio si el resolve no las ofrece).

### Refs externos (`ref_prefixes`)

Un proveedor puede declarar qué prefijos de `ref` acepta su `resolve`:

```python
class YoutubeProvider:
    id = "youtube"
    ref_prefixes = ["yt:"]
```

El core usa la declaración para entregarle refs externos sin conocer ninguna
marca: un `ref` con prefijo declarado se enruta a su proveedor sin más
conocimiento de marcas. La ficha ya NO usa la declaración para el tráiler
(owner, 20-dic): el tráiler suena dentro de la propia ficha para todo el
mundo, sin pasar por proveedor alguno (ver abajo), y el botón que lo enviaba
a otro aparato murió unificado con ese comportamiento. `GET
/api/tmdb/{kind}/{id}/trailer` sigue dando `{yt, name}` para quien lo
necesite.

**El tráiler dentro de la propia ficha** (owner, 20-dic): en pantalla
completa, la ficha de CUALQUIER fuente (Plex, plugin, y la ficha TMDB de lo
que aún no tienes — la de «Pedir») lleva el tráiler como header: botón de
play sobre el hero y el vídeo a sangre en todo el hero (recortando lo que
toque, como el backdrop), con el gradiente encima para que el texto siga
legible. La fuente es TMDB: una peli Plex usa su propio id TMDB, las de
plugin (Pluto, Runtime, RTVE…) el que casa el enriquecimiento por
título+año, y la ficha TMDB el suyo — mismo endpoint `{kind}/{id}/trailer`,
sin declarante `yt:` ni pantalla aparte. La pantalla completa del tráiler
usa el ajuste natural del reproductor (proporción correcta, sin estirar).
Y desde el 21-dic hay **interruptores globales** en Settings → Interface
(viajan en `/api/settings`), independientes y mutuamente excluyentes:
`heroAuto` (`"off"` | `"trailer"` | `"theme"`: qué se autoreproduce al abrir
la ficha; `off` = solo fanart), `heroTrailerSound` / `heroThemeSound` (el
tráiler / la sintonía arrancan con sonido cuando intervienen por su cuenta,
rebote incluido; tras un clic los navegadores lo permiten, en carga
directa/F5 arrancan en mudo con invitación), y `heroFallback` (si lo
preferido no está, se intenta EL OTRO con sus propios ajustes; apagado, el
hero se queda en el fanart). El viejo `trailerAutoplay` (los cuatro modos, y
el booleano anterior) sigue aceptándose en POST y se migra solo al leer. Sin
tráiler en TMDB no hay botón de tráiler, y sin sintonía no hay botón musical
(nunca uno fantasma). Al cerrar lo que suene, el hero vuelve a su estado por
defecto según el ajuste — jamás se queda vacío. La orden de voz vive en HA y
no depende de nada de esto.

### Fuentes navegables (`browse`) — el paginado lo pone la casa

Un proveedor puede añadir un tercer método opcional: el catálogo navegable.
El core lo trata como una fuente más (Browse, el filtro de Películas/Series
y la rejilla por defecto) y el contrato es una ventana sobre una lista:

```python
class Provider:
    async def browse(self, query: str | None, limit: int,
                     offset: int = 0, genre: str | None = None) -> list[dict]: ...
```

* El `offset` es **opcional y se detecta por firma** (igual que en `section`):
  un proveedor que no lo acepta sigue funcionando, pero su primera página es
  la única que hay.
* El `genre` es **opcional y se detecta por firma** (owner, 20-dic — el mismo
  patrón del offset: keyword con defecto, `genre=None` o `**kwargs`): un
  proveedor que lo declara **filtra en origen** — recibe el nombre del género
  pedido y debe responder solo con filas de ese género, casando con sus
  propios nombres (la casa no impone vocabulario). El endpoint responde
  `genre_filtered: true` cuando el proveedor declaró el parámetro Y se pidió
  género: esa promesa es la verdad de la fuente y la casa la acata tal cual.
  Quien no lo declara **no se queda fuera**: sus filas siguen entrando y la
  casa las corta por el campo de género que traigan (`genres`/`genre`/
  `category`, casados por normalizado — «Acción» también es «Acción y
  aventuras» o «Action»). Y la norma de honestidad: **una fila sin ningún
  dato de género no entra en una rejilla filtrada por género** — mejor fuera
  que mentir; solo la palabra del proveedor que filtra en origen la salva.
  Un proveedor que no pueda filtrar de verdad no debe declarar el parámetro.
* El core responde `GET /api/plugins/browse/{provider}?q=&limit=&offset=`
  con `{items, offset, limit, more}`: `more` vale true solo con página llena
  **y** proveedor que pagina — la SPA no adivina nada.
* **El plugin solo declara offset; el scroll infinito lo pone la casa**
  (owner, 19-dic). La SPA encadena sola la página siguiente al acercarse el
  usuario al fondo de la rejilla (IntersectionObserver sobre un centinela,
  guarda anti-doble-fetch y cero duplicados entre páginas), y el botón
  «Cargar más» no es la vía: queda solo como *fallback* — un navegador sin
  observer, o una página que falló y pide un reintento deliberado. Un
  proveedor que no pagina (`more: false`) no llega a ofrecer botón: no hay
  segunda página que encadenar. Ningún futuro plugin tiene que lidiar con
  el paginado: es responsabilidad del core, no del proveedor.
* **Los badges de género filtran TAMBIÉN a los plugins** (owner, 20-dic): con
  un género elegido la rejilla sigue siendo mixta — nativas filtradas por Plex
  más las filas de cada navegable que casen con ese género. El casado es por
  normalizado, token a token, con tablas de traducción (la casa casa «Acción»
  con «Acción y aventuras», «Action» y «Aventura» con «Aventuras», «Terror»
  con «Horror»…): si las filas traen `genres`/`genre`/`category`, la casa
  corta por ahí al pintar; si el proveedor declaró el `genre` del contrato,
  filtra en origen y su palabra manda. Una fila sin dato de género **no
  entra** en la rejilla filtrada (mejor fuera que mentir), así que una fuente
  muda de género simplemente no aporta nada mientras el filtro esté puesto.
  Sin género elegido, el escaparate mixto queda intacto.
* **Ritmo honesto**: una página vacía termina el apartado aunque `more` siga
  prometiendo (una promesa mentirosa no puede significar martillear al
  plugin), y cada proveedor de terceros corre con timeout propio para que
  uno lento no congele la rejilla de los demás.
* **Una fuente navegable aparece en la rejilla por defecto de Películas y
  Series sin que el usuario la active** (owner, 19-dic): la rejilla hace
  fan-out en paralelo a las librerías nativas y al `browse()` de cada
  proveedor cuyo media declarado sea movie/show, intercala las filas con
  el logo de cada plugin, y el scroll infinito encadena páginas de TODAS
  las fuentes activas. El filtro de proveedor son **badges acumulativos**
  (multi-selección, como en la guía de TV): cero seleccionados = todas las
  fuentes (el escaparate mixto); con varios seleccionados la rejilla
  pertenece a esos solo. Quien no quiera salir, que se apague por manifest
  (`capabilities.browse: false`, ver más abajo), no por un interruptor del
  usuario.
* **La caja «Buscar película…/Buscar serie…» de la vista barre los plugins
  igual que la paleta Ctrl+K** (owner, 19-dic): sin filtro de proveedor,
  cada búsqueda lanza `browse(q)` de los navegables del tipo **en paralelo**
  con la búsqueda nativa (`/api/search`) y las filas se tejen en la rejilla
  con el mismo abanico, timeout propio por proveedor incluido (uno lento
  jamás congela la respuesta nativa). Con fuentes seleccionadas la caja
  busca **dentro de esas fuentes** (con una sola, solo en ella). El scroll
  encadena páginas por fuente también buscando, y limpiar la caja devuelve
  al escaparate mixto. Todo el disparador va **debounced ~300 ms desde la
  última tecla** (un fan-out por letra hacía daño al escribir). Con filtro
  de género la caja busca en las mismas fuentes filtradas: las filas del
  proveedor pasan por el mismo corte de género que la rejilla (arriba).
* **Los filtros de Películas/Series viven en un panel «Filtros» invisible
  hasta el clic** (owner, 19-dic): proveedores (badges con el icono de la
  fuente, acumulativos), géneros (badges multi-selección) y favoritos. El
  estado viaja en la query de la ruta (`libs`, `plugins`, `genre`, `fav`),
  así que F5 y los links pegados pintan exactamente la misma rejilla; los
  links viejos (`lib`, `plugin`) siguen valiendo.

### Secciones de hub (la barra lateral Plugins)

Cada proveedor que declare rincones propios obtiene una **entrada directa en
la barra lateral** (grupo Plugins, con el arte del plugin), y la entrada abre
su **vista con pestañas**: la página principal es la sección que el proveedor
declare como **principal** y las pestañas son las demás, **en el orden
declarado**. **El plugin es el padre (dueño, 19-dic): la vista de pestañas es
la raíz** — sin flecha de atrás (el breadcrumb «Plugins · YouTube · apartado»
del header es miga de pan, no botón) y la vieja vista de tarjetas de plugins
murió sin dejar rastro: `/plugins` solo sobrevive como puerta para enlaces
viejos y redirige a la vista de pestañas del primer declarante. Dentro de
cada pestaña, la rejilla de items abre la ficha de siempre (`/plugin-ficha`).
El contrato son dos métodos opcionales del proveedor, con guarda de
dispatcher igual que el resto:

```python
class Provider:
    async def sections(self) -> list[dict]:
        # [{"id": "sugeridos", "title": "Sugeridos", "main": True},
        #  {"id": "suscripciones", "title": "Suscripciones"}, …]
        ...
    async def section(self, section_id: str, limit: int,
                      offset: int = 0) -> list[dict]:
        # items con la forma de siempre: {"ref", "title", "poster"?…}
        ...
```

* La entrada solo sale si el proveedor declara **ambos** métodos (una
  sección que no se puede rellenar no es una sección); el core lo publica
  como `providers_detail[].sections` en `GET /api/plugins`. Quien no los
  declara no aparece en la barra lateral — degradación por construcción, sin
  código por plugin.
* **Orden y principal**: la posición en la lista de `sections()` es el orden
  de las pestañas — el core y la SPA no reordenan nunca. Una sección puede
  declarar `main: true`: esa es la página que se abre al entrar (sin `?sec=`
  en la URL). Nadie declara `main` → la primera de la lista; varias → la
  primera que lo declare. El flag viaja tal cual en
  `GET /api/plugins/{id}/sections`.
* `section` responde items en la forma habitual (el `ref` es opaco y lo abre
  el propio proveedor); el offset es opcional, detectado como en `browse`, y
  el endpoint dice `more` solo con página llena y proveedor que pagina.
* La rejilla de un apartado es la del canal (lote 4 del owner): miniatura
  16:9, título y la línea `canal · fecha · vistas`. Cada parte sale solo si
  el item la anuncia — `channel`, `upload_date` (las mismas formas que en
  `episodes[]`: `YYYYMMDD`, ISO, epoch…) y `view_count`; una fila sin fecha
  no pinta fecha, nada se inventa. El paginado es scroll infinito: página
  vacía termina el apartado aunque `more` siga prometiendo.
* **Cambiar de pestaña no recarga lo ya visitado**: las páginas acumuladas y
  el scroll de cada apartado viven en memoria (la misma caché del canal);
  volver a una pestaña visitada pinta al instante, cero llamadas. Un F5
  empieza honrado.
* Una **lista de reproducción** es un item más del apartado: su `detail(ref)`
  responde con `episodes[]` (los vídeos, con sus `upload_date`/`view_count`)
  y `episodes_more` si pagina — la ficha la pinta con la misma rejilla. El
  core no conoce el concepto: es el contrato de `detail` de siempre.
* Endpoints: `GET /api/plugins/{id}/sections?provider=` y `GET
  /api/plugins/{id}/section?provider=&id=&limit=&offset=`. Proveedor que no
  declara las secciones, apagado o muerto: 404 con motivo claro — la SPA
  avisa y no pinta medias tintas.

### Mutaciones por sección (acciones por fila)

Mismo patrón que la baja de suscripción: **el endpoint es la declaración**.
Un proveedor puede anunciar en cada sección las acciones que admite por fila
(quitar de Ver más tarde, dejar de dar like…), y el plugin las sirve todas
por una única ruta propia:

```python
# en sections():
{"id": "ver-mas-tarde", "title": "Ver más tarde",
 "mutations": [{"action": "remove", "label": "Quitar de Ver más tarde",
                "kind": "remove"}]}
# (el `icon` no hace falta: la casa pinta el menos en toda acción de quitar;
#  `kind` es opcional — sin él, las palabras del action/label deciden)

# en el router del plugin:
@router.post("/section/mutate")
async def section_mutate(body: dict):
    # body: {"section": "ver-mas-tarde", "ref": "yt:…",
    #        "action": "remove", "dry_run": bool?}
    return {"ok": True, "verified": True, "section": "ver-mas-tarde",
            "ref": "yt:…", "action": "remove"}
```

* El core detecta `POST <router>/section/mutate` en los routers montados del
  plugin (igual que `unsubscribe`) y publica `section_mutations: true` en
  `GET /api/plugins`. **Una sección que declare `mutations` sin montar la
  ruta miente**: el core retira la declaración al responder `sections()` —
  sin endpoint no hay botones muertos.
* Cada mutación: `action` (opaco, viaja tal cual al endpoint; sin él no
  cuenta), `label` (texto del botón y de la confirmación), `icon` (opcional,
  glifo mdi — ver la política de la casa abajo), `confirm` (opcional, texto
  propio de la confirmación) y `kind` (opcional: `"remove"` o `"add"` — fija
  lo grueso sin depender del nombre: `remove` es quite pase lo que pase;
  `add` dice «no es quite», pero las palabras siguen pueden nombrarla — un
  `like` con `kind: "add"` sigue vistiendo el pulgar de la casa). Una acción
  declarada = botón por tile; varias = menú por tile.
* **La casa pinta el icono (dueño, 19-dic)**: el `action` es opaco pero sus
  palabras son humanas, y la UI queda unificada por ellas. **Toda acción de
  quitar lleva el MENOS** (`mdi-minus`) — el unlike pierde su pulgar hacia
  abajo: un menos es coherente con «quitar de Ver más tarde». Las de añadir
  llevan el glifo claro que dicta la casa: like → `mdi-thumb-up-outline`,
  watch later → `mdi-clock-plus-outline`. La lectura: las palabras del
  `action`/`label` nombran lo fino — quitar: `unlike`, `remove`, `delete`,
  `clear`, `hide`, `forget`, `quitar`, `borrar`, `ocultar`, `eliminar` (la
  lectura de quite gana, así «quitar de Ver más tarde» es quite y no
  añadido); like: `like` / «me gusta»; watch later: `watchlater`/
  `watch later`/`watch-later`/`wlater`/«más tarde». `kind` fija lo grueso:
  `"remove"` es quite pase lo que digan las palabras; `"add"` dice «no es
  quite» pero las palabras siguen pueden afinar a like/watch later (y
  vestir su glifo); si no nombran nada, `mdi-plus`. El `icon` declarado solo
  habla para acciones que la casa no nombra (si no, `mdi-dots-horizontal`).
* **Qué hace un `verified:true` depende de la semántica**: solo las de
  **quitar** vacían la fila. Un `verified:true` en una de **añadir** (like,
  watch later) confirma el cambio con su toast y **la fila se queda** — el
  vídeo no abandona Sugeridos por darle like — y la familia de apartados del
  proveedor se retira de la caché (el apartado que ahora lista la fila, Me
  gusta o Ver más tarde, re-lee en la próxima visita).
* La rejilla ofrece la acción en cada tile con **confirmación ligera** antes
  de enviar (la mutación cambia la cuenta real del usuario; la SPA nunca
  manda `dry_run`).
* **La ficha del vídeo viste las mismas acciones del apartado del que salió**
  (dueño, 19-dic: «añadir a Ver más tarde» y «me gusta» se deciden en la
  ficha, no solo en el tile). El core pasa el apartado y sus mutaciones
  declaradas a la ficha (por query en modo página: F5 y links pegados pintan
  igual); el POST viaja idéntico — `{section, ref, action}` contra la misma
  ruta del plugin. Mismos sabores de `verified`, misma coreografía: un quite
  confirmado saca la fila del grid en el sitio (modo popup) o retira la
  caché del apartado (modo página); un añadido confirmado deja la ficha
  abierta y la rejilla intacta. Un item abierto desde fuera de cualquier
  apartado (búsqueda, paleta) no viste acciones: no hay apartado que las
  declare.
* **La caché retirada manda sobre la quita optimista (dueño, 19-dic)**: un
  `verified:true` de quite saca la fila del grid en el sitio, pero retira la
  caché del apartado y **nada la vuelve a guardar**. Así, si el plugin mintió
  (dijo `verified:true` pero al re-leer la lista la entrada sigue ahí), al
  reabrir el apartado el core re-lee la realidad y **la entrada vuelve a
  pintarse**: la rejilla miente una vista como mucho, la memoria nunca. Un
  `verified:false`/`null` **no quita la fila por ningún camino** (avisa con
  honestidad y la deja); ningún otro camino quita una fila sin un
  `verified:true` explícito.
* La respuesta admite los tres sabores de `verified` de la baja: `true` es
  la única que confirma (quita la fila si la acción es de quite, con el
  contador del apartado ajustado, y retira la caché que corresponda —
  la vuelta desde la ficha re-lee la realidad); `false`/`null` se dicen
  honestamente y la fila queda; un error (400/404/502 con `detail`) muestra
  el motivo del plugin y no toca ninguna caché.
* `dry_run:true` prueba el cable sin mutar nada: la UI nunca lo usa; es la
  puerta de las pruebas.

### «Continuar viendo»: progreso por item y la fila de Discover

Un apartado puede llevar la marca de reanudación de su proveedor (el contrato
que la lane de va-yt declaró el 18-dic para su «Continuar viendo»): el id del
apartado es opaco para el core, que no conoce ninguna marca — todo va por
declaración.

```python
# en sections(): la casilla del plugin («aparecer en el Continuar viendo
# de Discover») se declara como bandera en la sección que presta sus filas
{"id": "continuar-viendo", "title": "Continuar viendo", "discover": True}

# en section(): cada fila que el proveedor sabe a medias anuncia
{"ref": "yt:…", "title": "…", "poster": "…", "duration_ms": 742000,
 "progress_pct": 42,      # entero 0–100: la marca del proveedor
 "resume_seconds": 311}   # entero; solo cuando el punto se sabe
```

* **Barra en el tile**: la rejilla de un apartado pinta la barrita de progreso
  al pie de la miniatura (la misma de la fila on-the-go de Discover) cuando el
  item trae `progress_pct`. Sin marca no hay barra: nada se inventa.
* **Reanudar al reproducir**: la ficha pasa `start=resume_seconds` al play de
  plugin VOD (el mecanismo ya existía: el relay corta ahí, el reproductor web
  busca ahí). Un item directo (`live`) nunca reanuda: su `start` cuenta
  segundos hacia atrás desde el borde, que es otro animal.
* **Doble fuente — manda la mayor**: el core lleva su propio libro
  (`plugin:{provider}:{ref}` en `watch_states`). Toda reproducción de un ref
  de plugin registra progreso y visto AQUÍ, sea cual sea el plugin (corazón
  del reproductor web y estimación de los aparatos tontos). Al responder
  `section` y `detail` el core injerta la verdad fusionada:
  `progress_pct`/`resume_seconds` viajan con el MAYOR entre lo anunciado por
  el proveedor (la verdad de fuera al cargar) y lo registrado aquí (en vivo).
  Un vídeo terminado aquí borra el resume aunque el proveedor aún lo liste a
  medias — visto es visto.
* **La casilla de Discover**: una sección que declara `"discover": true`
  presta sus items a la fila «Continuar viendo» de `GET /api/discover`,
  conviviendo con Plex y con lo que la fila ya tuviera (por frescura; lo que
  el proveedor lista sin marca de tiempo propia cierra la fila en su orden).
  La bandera viaja tal cual en `GET /api/plugins/{id}/sections`. **Sin la
  bandera la sección no se consulta siquiera**: la casilla OFF es el
  comportamiento de siempre, cero llamadas extra. Cada proveedor corre con su
  reloj dentro de la sección (8 s): un portal perezoso pierde su sitio en ese
  refresco, no la fila entera.
* **La casilla del plugin (`continue_watching`)**: el atributo de proveedor
  decide si el plugin aparece en «Continuar viendo» **sin necesidad de hub**.
  Por defecto **sí**: el core presta su propio libro (`plugin:{provider}:`)
  a la fila, así que la media película de Movistar o de Pluto del dueño
  aparece sin que el plugin escriba una línea. Un plugin se declara fuera
  con `continue_watching = False` en la clase del proveedor, y entonces el
  core no lo pregunta nunca — ni su libro ni sus secciones. **La fila es VOD
  only**: las referencias `live:` (la convención de directos de va-tve y
  va-pluto) quedan fuera del libro al montar la fila, porque un directo
  también late y su sitio es la guía, no la fila de reanudación.
* **Lo visto aquí que el proveedor aún no lista** (YouTube no lo ha marcado)
  también monta en la fila, con el progreso del libro de VA: «visto también
  aquí» sin esperar a nadie. Un vídeo terminado aquí, o retirado de la fila
  (`POST /watch/hide`), sale de ella y vuelve solo con progreso más nuevo.
* El sync hacia fuera (marcar el visto en el proveedor) es negocio del plugin
  (va-yt: `sync_watched`, on por defecto): el core no marca nada fuera; su
  libro es local.

### La fila «Popular en tus servicios» (el escaparate viaja a casa)

Quinta sección de `GET /api/discover` (`title_key: "plugins"`), entre `cont`
y `nowon`: **cada proveedor con apartados de hub presta su escaparate** — el
apartado que se declare `popular: true` (el nombre común de «lo que este
servicio quiere que veas»: los «Tendencias» de Movistar son *popular* aquí,
llámese como se llame en su casa); si nadie se marca `popular`, presta su
apartado principal (`main: true`, o el primero de la lista si nadie lo marca).
La declaración del hub es el opt-in — un plugin sin `sections()` no existe en
esta fila, y uno sin escaparate que mostrar tampoco. Reglas de la fila:

* **El apartado puede negarse** (`showcase: false`, el dueño 27-dic: «quiero
  que ahí aparezca lo que yo quiero»): un `main` que es un feed, no un
  escaparate, no presta nada. va-yt lo declara **por defecto** — su inicio
  es un feed de YouTube; un `showcase=on` en la config del plugin lo mete.
* **Mezcla redonda**: las filas se alternan entre proveedores (la regla de
  `nowon`) para que un escaparate no se coma la fila; tope de 12 filas por
  proveedor y 30 en total.
* **La forma es la de siempre**: `action` de play con target `plugin` (el
  picker lanza directo) y `detail` con `page: "plugin"` (la web abre la ficha
  del plugin, el mismo viaje que las filas de cont prestadas). Las referencias
  `live:` no montan: el escaparate es VOD, el directo ya tiene su fila.
* **Un proveedor lento o muerto pierde su sitio este refresco**, no la fila
  (8 s por proveedor dentro de los 12 s de la sección). Caché de 30 min:
  los escaparates envejecen despacio porque reconstruirlos cuesta.
* **Apagar es borrar** (el dueño, 27-dic): al des/habilitar un plugin o un
  proveedor la caché de Discover se invalida, y además cada respuesta filtra
  sus filas contra los proveedores vivos — no queda ni un póster que abrir
  para enterarse de que ya no está. Sin hard refresh.
* **«Ver más»**: `GET /api/discover/plugins/all` responde la rejilla completa
  (cada proveedor presta una página entera, tope 240, caché propia de 10 min);
  la web la monta en `/discover/plugins` desde el botón de la cabecera.
* El picker aún no tiene rótulo para `plugins` (lo pintará sin cabecera hasta
  que su lane añada la palabra); la web ya lo rotula («Popular en tus
  servicios»).


### Dónde se ve (`tmdb_providers`): la ficha TMDB salta al plugin

El dueño lo pidió el 27-dic: «dime ágilmente si lo tengo en biblioteca o si
está en algún servicio al que estoy suscrito». El core ya marcaba lo primero
(plex/ficheros/Dispatcharr); lo segundo sale de **TMDB `watch/providers`**
(lectura del país de Ajustes → Externos, `whereCountry`, ES por defecto),
que en España conoce hasta lo que Seerr no ve porque solo lee `flatrate`:
rtve (541), Pluto TV (300) y Runtime (1875) viven en `free`/`ads`.

La boda con los plugins es **por declaración, nunca por mapa del core**:

```python
class MiProvider:
    tmdb_providers = (541,)   # los ids TMDB del servicio que este provider
                              # frontea (TVP VOD serán otros números en PL)
```

* El core construye el mapa inverso `id TMDB → providers vivos`: los que
  declaran `media` responden solo a ese tipo (la peli al provider de pelis);
  los que no, a cualquier tipo sobre el que se declaren.
* `GET /api/tmdb/where/{kind}/{id}` responde los servicios del país con su
  logo, su paquete (`flatrate`/`free`/`ads`/`buy`) y su `va` (los providers
  que lo frontean). Caché KV 24 h: el escaparate se mueve despacio.
* `GET /api/tmdb/where/{kind}/{id}/open?provider_id=&title=&year=` busca el
  título en el plugin (similitud + año del palette) y responde el `ref` para
  abrir la ficha directa. El primer clic resuelve y **la ficha lo recuerda**
  (`tmdb:openref:…` en la KV, una semana): los siguientes aterrizan en el ref
  sin buscar ni casar. Y si el título de la tarjeta no cuaja, el
  `original_title` de TMDB tiene su turno antes de rendirse. Si los catálogos
  divergieron, responde la búsqueda honesta en vez de un play equivocado.
* `POST /api/tmdb/where/batch` es la pregunta de las rejillas (¿cuáles de
  estos están en un servicio con plugin?) — el **marco cian** de las
  carátulas. Solo responden los servicios con plugin: el marco dice «tuyo»,
  no «el mundo lo tiene».
* La ficha TMDB pinta «Otras formas de ver» con los logos clicables; la
  ficha de persona pinta el marco cian en lo que no tienes descargado pero
  sí en un servicio tuyo. Un plugin sin `tmdb_providers` no aparece: nadie
  le presupone un servicio que no ha dicho tener.
* **La ficha del plugin también se fusiona** (el dueño, 27-dic: «si veo la
  ficha de Ice Age en Netflix y la tengo en Plex, quiero verlo ahí»): cuando
  el enrich le da id TMDB, la ficha pregunta por su biblioteca y por `where`
  y pinta la misma banda — la copia propia sale **primera** (reproducir lo
  tuyo no gasta un slot del servicio), el servicio de la ficha no se repite
  (ya estamos en su casa) y los demás logos con plugin saltan de un clic.


### La ficha de canal (`detail` con `channel_meta`)

Un proveedor puede decorar su `detail()` como ficha de canal: avatar,
nombre, `@handle`, nº de suscriptores y de vídeos, descripción propia. La
declaración es `channel_meta` en la respuesta de `detail` — sin ella la
ficha no se inventa nada y pinta lo que haya; el core no adivina canales.
Lo que NO depende de la declaración: el listado de vídeos **siempre** es la
rejilla estilo YouTube (miniaturas 16:9) y un click **siempre** abre la
ficha — la lista estrecha murió el 17-dic por orden del owner («no quiero
listado, quiero thumbnails»):

```python
async def detail(self, ref, page=0):
    return {"title": "Canal tal",
            "channel_meta": {"avatar": "https://…", "handle": "@canal",
                             "subscribers": 1930000, "videos": 4200,
                             "description": "Canal oficial de…"},
            "episodes": [{"ref": "yt:…", "title": "…", "poster": "…",
                          "duration_ms": 123000, "upload_date": "20261210"}],
            "episodes_more": page == 0}
```

* `channel_meta` decora el héroe (avatar redondo, `@handle · 1,9 M
  suscriptores · 4,2 K vídeos` como línea de metadatos, su `description`
  como sinopsis). La rejilla de episodios — miniatura 16:9 con la duración
  en la esquina, título debajo (cortado a dos líneas, entero con el ratón
  encima) y fecha de subida — es la forma de TODO listado de plugin,
  declarado o no: una ficha degradada (el canal cuyo `channel_meta` no
  llegó) pinta rejilla igual, nunca la lista estrecha de antes.
  `subscribers` y `videos` son enteros (el core los formatea por idioma);
  todo campo que falte no se pinta — la ficha degrada con lo que haya.
* Cada episodio puede traer `upload_date`. El core acepta `YYYYMMDD` (la
  forma de yt-dlp), `YYYYMMDDHHMMSS`, ISO (`2026-03-12`, `2026-03-12T18:30[:30]`,
  con `Z` respetada) y epoch en segundos o milisegundos; lo pinta como
  YouTube: minutos y horas si la fecha trae hora, «hoy», «ayer», «antes de
  ayer», días hasta la semana y semanas hasta el mes — y de ahí en adelante
  fecha absoluta («12 de marzo de 2024»), que es donde YouTube deja de ser
  relativo. Una fila sin fecha no pinta hueco ni se inventa nada; basura
  nunca se pinta. Si tu superficie conoce la hora de subida, manda el
  timestamp completo: con `YYYYMMDD` el suelo es «hoy».
* Cada episodio puede traer también `view_count` (entero): la rejilla lo
  suma a la línea del tile — `canal · fecha · vistas` — en formato compacto
  y localizado («12 mil vistas»); sin él, esa parte no se pinta.
* **Paginación**: si el `detail` acepta segundo argumento (`detail(ref,
  page=0)`, detectado por firma como el `offset` de `browse`), el core pasa
  la página de `GET /api/plugins/{id}/detail?provider=&ref=&page=`. El
  proveedor anuncia `episodes_more: true` mientras le queden páginas. La
  rejilla del canal la agota sola: al llegar abajo carga la siguiente página
  sin botón (IntersectionObserver; el «Cargar más» queda solo como fallback
  sin observador o para reintentar una página que falló). Una página que
  llega vacía es el fin del canal: el cargador se para aunque `episodes_more`
  siga prometiendo — no se martillea al proveedor. Quien no pagina nunca ve
  `page`.
* **Temporadas (plantilla de serie, 19-dic)**: el contrato no cambia — la
  ficha pinta la **lista de temporadas expandible** sola, sin campos nuevos,
  cuando los episodios traen marcador de temporada: cada fila con `season`
  (y opcionalmente `episode`) basta, y `seasons: N` en la ficha rellena las
  que aún no han llegado. La paginación se lee entonces **por temporadas**:
  al expandir la temporada nº *k* el core pide `page = i` siendo *i* su
  índice entre las temporadas anunciadas en orden (página 0 = la primera);
  si la respuesta anuncia su `season`, el core la acoge aunque el índice
  no cuadre (va-pluto pagina así: `page` indexa su lista de temporadas).
  Una ficha cuyos episodios **no** traen marcador —un canal, un programa
  de RTVE que declara `seasons` pero los sirve planos en una página— se
  queda con la rejilla 16:9 de siempre: la lista de temporadas solo existe
  cuando los datos la justifican, nunca se inventa.
* **Temporadas bajadas de TMDB (20-dic)**: hay una segunda forma de
  justificarlas. Si la ficha no trae marcadores pero el enriquecimiento por
  título+año la casa contra una **serie TMDB de dos o más temporadas**, la
  casa agrupa los episodios planos con la estructura de temporadas de TMDB
  (póster y recuento de cada una viajan en `seasons` de `/api/tmdb/enrich`):
  los episodios se ordenan por el número que traiga su título («Episodio
  972» → 972; si la lista no numera, se invierte el orden newest-first del
  proveedor) y los recuentos acumulados de TMDB hacen los cortes. El
  excedente viaja con la última temporada. El marcador propio de la fuente
  manda siempre sobre el plan de TMDB; una ficha que TMDB no conoce, o
  conoce como película o de una sola temporada, conserva la rejilla — los
  planos tipo documental siguen como estaban. El estante también sale del
  dato: una ficha que declara `seasons > 1` o cuyo `program_type` dice
  «serie» se enriquece como **TV**, no como película (así «La Promesa» de
  RTVE aterriza en la serie de TMDB y no en el cortometraje homónimo).
* **Estado al volver**: la ficha con episodios recuerda en memoria (vida de
  la página) las páginas acumuladas y el scroll; volver de un vídeo con la
  flecha del navegador pinta todo al instante sin recargar — también cuando
  la respuesta venía degradada (sin `channel_meta`), que se cachea igual.
  Un F5 empieza honradamente de cero. Y una respuesta que llega tarde, para
  una ficha que el usuario ya dejó, no pinta nada: la generación manda.
* Un click en cualquier episodio — de canal o de programa, declarado o
  degradado— abre **su ficha** a pantalla completa (con su descripción),
  nunca reproduce a pelo: la regla global de la ficha manda en toda vista
  de plugin; el botón Play de la ficha es la única mano que empieza un
  stream.

### Dejar de seguir (baja de suscripción)

La UI de baja nace del endpoint, no de la marca: un plugin que monta
`POST <router>/unsubscribe` (body `{"channel": "ch:UC…", "dry_run": bool?}`)
recibe el botón «Dejar de seguir» en la ficha de canal y la acción por fila
en los apartados del hub — el core detecta la ruta en los routers montados
del plugin y publica `unsubscribe: true` en `GET /api/plugins`. La SPA no
puede sondearlo por su cuenta: un GET sin ruta cae en el catch-all de la SPA
y responde HTML 200.

* La respuesta debe ser `{"ok": true, "verified": true|false|null, "channel",
  "name"}`: `verified:true` (la lista re-leída de YouTube, canal ausente) es
  la única que borra la fila de la rejilla y retira las páginas cacheadas de
  los apartados del proveedor — y la única que **cierra la ficha de canal
  por sí sola**: la caché del apartado se retira antes del regreso, así que
  el listado se re-lee ya sin esa entrada (desde la rejilla, la fila sale
  en el sitio, sin recargar la página, y el contador del apartado se ajusta).
  `false`/`null` se dicen honestamente («sigue listado» / «no se pudo
  verificar»), la ficha sigue abierta y la fila queda.
* Los errores (400 sin sesión o ref malo, 404 no suscrito, 502 YouTube
  rechazó) muestran el motivo en un toast y no tocan ninguna caché.
* La acción es destructiva (muta la cuenta real del owner): confirmación
  explícita antes de enviar, y la fila se borra **por `ref`** — canales que
  comparten nombre no son daño colateral (el owner sigue a dos «Alán
  Barroso» de verdad).
* `dry_run:true` prueba el cable sin mutar nada: la UI nunca lo usa; es la
  puerta de las pruebas.

### La sesión del servicio del plugin (`<router>/login` + `<router>/status`)

Un plugin con router propio puede tener sesión en su servicio (la cuenta de
RTVE, la de YouTube…). La SPA no pregunta a nadie: **por convención**, al
expandir el plugin (página de ajustes del plugin o hub de fuentes) llama
`GET <router>/status`, y al pulsar «Iniciar sesión» llama `POST <router>/login`.
Lo que pinta la SPA lo decide la respuesta del `/status` por su clave `login`:

| `login` en `/status` | Qué pinta la SPA |
|---|---|
| **ausente** | La sección «Iniciar sesión» de siempre, con `logged`/`user`/`login_error` tal cual — retrocompatible: va-tve y va-yt no la declaran y no cambia nada para ellas |
| `true` | Idéntico a ausente |
| `false` | **La sección «Iniciar sesión» se oculta entera**: el plugin declara honradamente que no hay sesión que iniciar (va-pluto 0.1.3: la cuenta solo añadiría una watchlist; la fase 2 se omitió a propósito). `login: false` **manda sobre cualquier otra clave**: aunque el `/status` traiga además `logged`/`logged_in`, la sección sigue oculta |

* Solo el `false` literal oculta: cualquier otro valor (o su ausencia) deja
  el comportamiento actual intacto. Sin banderas raras ni alias.
* La sección, cuando existe, pinta `logged` (icono + «Sesión iniciada
  como…»), `user` y `login_error` del `/status` como siempre; el botón
  dispara `POST <router>/login`.
* Un plugin que declara `login: false` debería además responder a
  `POST /login` con **501 y el motivo**, no dejar el 405 pelado que produce
  la ruta inexistente (captura del owner, 20-dic: «Sin sesión · Method Not
  Allowed» en rojo — feo y mentiroso). La SPA ya no ofrece el botón, pero
  el 501 honrado cubre a quien llame a la ruta directamente.

### Ejemplo mínimo (drop-in)

`examples/vass_hola.py`, copiable tal cual a `<VASS_DATA_DIR>/plugins/`:

```python
class HolaProvider:
    id = "hola"
    title = "Saludos"

    async def search(self, query, limit):
        return [{"ref": f"hola:{query}", "title": f"Hola, {query}!"}]

    async def resolve(self, ref):
        return {"url": f"say:{ref.split(':', 1)[1]}"}

def register(api):
    api.add_provider(HolaProvider())
```

## Descubrimiento

Dos vías, en este orden (un entry-point gana a un .py del mismo id):

1. **Entry-points**: grupo `vass.plugins` en el `pyproject.toml` del paquete:

   ```toml
   [project.entry-points."vass.plugins"]
   vass-youtube = "vass_youtube"
   ```

   Así se instalará `vass-streaming` (roadmap) y cualquier plugin de terceros:
   `pip install vass-youtube` dentro del venv de VASS y reinicio.

2. **Drop-in**: ficheros `*.py` en `<VASS_DATA_DIR>/plugins/` — útil para
   desarrollo y para plugins de un fichero. Se cargan con
   `importlib.util.spec_from_file_location`.

## Aislamiento de fallos (lo que garantiza el core)

| Qué pasa | Qué hace el core |
|---|---|
| El plugin no importa (falta una dep, syntax error) | estado `failed`, log con la traza, arranque normal |
| `register()` revienta | idem; lo registrado a medias se descarta |
| Un hook de arranque falla | estado `degraded`; el plugin sigue sirviendo |
| `search`/`resolve` revientan o se cuelgan | esa llamada devuelve vacío/404; el fallo se cuenta |
| 5 fallos consecutivos | **circuit breaker**: pasa a `failed` y ni se le llama |
| 60 s después | un intento *half-open*: si va bien, `ok`; si no, otra vez `failed` |
| El usuario lo apaga desde la UI | `disabled` hasta que lo reactive (admin) |

La búsqueda (`GET /api/plugins/search?q=`) es **fan-out**: se lanza contra
todos los proveedores en paralelo; los caídos aportan `{"items": [],
"error": ...}` y los sanos sus resultados. Un proveedor Lento no retrasa a
los demás más que en el gather, y uno Colgado muere por su timeout.

## El manifest (al estilo Music Assistant)

Un plugin empaquetado puede llevar `manifest.json` **dentro del paquete** (los
drop-in de un fichero usan `<stem>.manifest.json` a su lado). El core lo lee
para la UI; si es inválido se ignora con un aviso, nunca tumba al plugin:

```json
{
  "domain": "vass_hello",
  "name": "Hola Mundo",
  "description": "Convierte cualquier búsqueda en saludos.",
  "version": "0.1.0",
  "provides": ["search"],
  "stage": "experimental",
  "documentation": "https://…/docs/plugins.md"
}
```

`domain` debe coincidir con el id del entry-point (si no, se avisa). La
`version` del manifest manda sobre `__version__`. Todo ello sale por
`GET /api/plugins` (name, description, provides, stage, documentation).

### Capacidades declaradas (`capabilities`)

El manifest puede declarar qué papeles juega el plugin, y el core se calla
lo que el plugin no declara — regla por declaración, nunca por nombre:

```json
{ "capabilities": { "browse": false } }
```

* **`browse` (por defecto `true`)**: si vale `false`, el plugin **no es una
  fuente navegable** aunque sus proveedores implementen `browse()`. No sale
  en la lista de Navegar, ni en el popup «Añadir fuente» de Ajustes→Fuentes,
  ni como filtro de proveedor en Películas/Series; `GET
  /api/plugins/browse/{provider}` responde 404 para él. La búsqueda, la
  reproducción y los muestreos internos (p. ej. la fila «Ahora» de Discover
  sondeando los canales live del plugin) siguen intactas: la declaración
  silencia los listados, no el dispatcher. Es el caso YouTube: se busca y se
  reproduce, no se navega. El core publica la respuesta resuelta como
  `navigable` en `GET /api/plugins` y la deja reflejada en
  `providers_detail[].browsable`.

## Instalar un plugin de terceros

Dos caminos, ambos con reinicio cero para el core:

**Desde la UI (recomendado)** — Ajustes del panel Plugins: VASS descarga el
catálogo (`catalog.json` de un repo al estilo del community catalog de Music
Assistant), lista lo disponible y al pulsar «Instalar» hace `pip install` en
su venv y **carga el plugin en caliente**. El catálogo por defecto es
[adocampo/video-assistant-plugins](https://github.com/adocampo/video-assistant-plugins);
la URL es configurable para apuntar al de quien te dé la gana. Endpoints:
`GET/PUT /api/plugins/marketplace`, `POST .../install|update|uninstall`
(admin). El código del ejemplo `vass-hello` vive allí.

**A mano** — como cualquier paquete pip en el venv de VASS:

```bash
pip install vass-hello                              # de PyPI
pip install git+https://github.com/x/vass-hello.git # de una fuente
```

Reinicio de VASS y `GET /api/plugins` lo lista con su estado. Para quitarlo,
`pip uninstall` y reinicio.

## Endpoints

| Método | Ruta | Quién |
|---|---|---|
| GET | `/api/plugins` | usuario: estado de todos los plugins |
| GET | `/api/plugins/search?q=` | usuario: fan-out de búsqueda |
| GET | `/api/plugins/browse/{provider}?q=&limit=&offset=&genre=` | usuario: rejilla navegable de un proveedor (ventana `{items, offset, limit, more, genre_filtered}`) |
| GET | `/api/plugins/{id}/resolve?provider=&ref=` | usuario: resolver un `ref` |
| GET | `/api/plugins/{id}/sections?provider=` | usuario: apartados del hub del plugin |
| GET | `/api/plugins/{id}/section?provider=&id=&limit=&offset=` | usuario: items de un apartado |
| POST | `/api/plugins/{id}/enable` / `disable` | admin: interruptor manual |
| GET/PUT | `/api/plugins/{id}/config` | admin: config persistente del plugin |

## Lo que un plugin NO puede hacer

* Tocar internals del core: solo conoce el objeto `api` escopado a su id.
* Robar el id de otro plugin (los entry-points y ficheros se descargan antes
  de llamar a `register`; un `register` que lanza deja al plugin en `failed`).
* Registrar un `Provider.id` duplicado: se rechaza en el registro.
* Colgar el event loop con código síncrono largo: para eso están los hooks de
  arranque (con timeout) y los routers propios; el contrato de proveedor es
  100 % async.

## Límites conocidos (v1)

* In-process: un plugin con un segfault (C) tumbaría el proceso. Para lo
  realmente frágil (Chromium del roadmap) el diseño ya prevé sidecar HTTP.
* `add_router` solo funciona durante `register()` (antes de servir).
* El config del plugin no tiene validación: cada plugin valida el suyo.
