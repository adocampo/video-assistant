# Notas de la API de Plex (1.43.x, verificado 2026-11-17)

Todo lo que hemos aprendido a golpes. Servidor: `http://192.168.1.100:32400`
(samael), token `plex_token_despacho` en el `secrets.yaml` de HA.

## Pin flow (plex.tv/api/v2)

- La API v2 vive en **`plex.tv`**, no `myplex.tv` (ése es el frontend web y
  devuelve HTML).
- `POST /api/v2/pins?pin=XXXX` responde **JSON pelado** (sin `MediaContainer`)
  con `{id, code, authToken, ...}`; Plex genera él solo el código de 4 chars.
- `GET /api/v2/pins/{id}`: `authToken` null = pendiente; 404 = caducado.
- `GET /api/v2/resources` también devuelve una **lista JSON pelada**.

## JSON: pide el Accept o te come XML

Plex responde **XML por defecto**. Sin `-H "Accept: application/json"` los
parsers JSON revientan con «Expecting value: line 1 column 1» (que parece una
respuesta vacía; no lo es).

## Estructura de metadatos que importa

```
/library/sections/                          → librerías (key → título)
/library/sections/<key>/all?query=<t>       → MUERTO en 1.43: el query se ignora
                                              y devuelve la sección entera
/library/search?query=<t>&sectionID=<key>&types=1|2
                                              → búsqueda real (1=película, 2=episodio).
                                              Devuelve MediaContainer.SearchResult[]
                                              con {score, Metadata} (¡dict, no lista!)
/library/sections/<key>/all?X-Plex-Container-Size=250&sort=addedAt:desc&includeDetails=1
                                            → las «recientes» con streams incluidos
/library/metadata/<ratingKey>?includeDetails=1
                                            → item completo con Media[]→Part[]→Stream[]
```

- Claves **capitalizadas**: `MediaContainer`, `Metadata`, `Media`, `Part`, `Stream`.
- `includeDetails=1` es lo que mete los `Stream` de cada `Part` en la lista.
- **`/library/parts/<id>` NO es metadatos: sirve el fichero binario** (y se queda
  streaming hasta tu timeout). Para el detalle del part, ve a
  `/library/metadata/<ratingKey>?includeDetails=1` y busca el Part por `id`.
  (Bug clásico: construir la URL con `?includeDetails=1?X-Plex-Token=` — dos
  `?` = Plex no ve el token = 401. Usa `&`.)
- `/library/search?query=…` global: poco fiable (no encontró «Supergirl» que sí
  está vía `sections/1/all?query=`). Úsalo solo como pista, no como verdad.
- Las queries frías de secciones grandes tardan **~10 s**; bajo carga de disco
  pueden pasarse de 20. El `rest_command` de HA va con `timeout: 45`.

## Campos de Stream que usamos

| Campo | Nota |
|---|---|
| `streamType` | **1=vídeo, 2=audio, 3=subtítulo** (no te fíes de la doc vieja que dice 0=video) |
| `index` | **índice ABSOLUTO del stream en el contenedor** — mapea 1:1 con `-map 0:<index>` de ffmpeg. No es 1-based por tipo |
| `language` / `languageTag` / `languageCode` | «Español» / `es` / `spa` — cazar por tag o code |
| `default`, `selected` | pistas por defecto/seleccionada — fallbacks del proxy |
| `forced` (subs) | subtítulo forzado = solo textos en pantalla; **preferir el completo** |
| `codec` (subs) | `srt`/`subrip`/`ass` quemables; `pgs`/`hdmv_pgs_subtitle` NO |
| `file` (Part) | ruta **en el contenedor de Plex** — con los mounts espejo es válida tal cual en el proxy |

Ejemplo real (Sense and Sensibility): vídeo hevc `index 0`, audios opus
`index 1..3` (¡el español es el 1 y está `default+selected`!), subs `index 4..7`
(srt es, pgs es, srt en, pgs en).

## Lo que NO se puede hacer (probado hasta la saciedad)

- **Plex no transcodifica para clientes anónimos.** Probado por 4 vías
  (`stream.mkv` con parámetros, query-params `Accept-*`, cabeceras
  `Accept-video-codecs`, cabeceras de cliente legacy PHT): siempre responde
  direct-play del original. Solo transcodifica para clientes que reconoce
  (Plex Web/apps oficiales). Un cliente que «solo sabe pedir una URL» no tiene
  forma de convencerle. → Por eso existe este proxy.
- **Conversión de subs vía API muerta**: `/library/streams/<id>?format=srt`
  (y `.srt`, `format=ass`, con cabeceras de cliente) → **501 Not Implemented**
  en 1.43. No hay forma HTTP de sacar un SRT sin leerse el MKV entero.
- **DLNA de Plex inservible en este setup**: el proceso hijo «Plex DLNA Server»
  muere en loop con `Unable to start UPNP server: -22105` porque HA (host
  network) ya tiene UDP 1900 (SSDP). Ambos contenedores son `network_mode: host`
  → conflicto estructural sin arreglo limpio. Y aunque funcionara: no permite
  elegir pista por URL ni transcodifica a demanda. **No reintentar esta vía.**

## «Seguir viendo»: `onDeck`, no `filter=inprogress=1`

- `filter=inprogress=1` sobre una sección TV devuelve **casi la librería
  entera**: cualquier serie con episodios sin ver cuenta como «en progreso»
  (incluidas nunca empezadas, `lastViewedAt=null`). La fila de Discover se
  llenaba de documentales y anime que nadie había tocado.
- `/library/onDeck` es la lista **curada** que enseña la app de Plex: pelis a
  medias + por serie en curso el episodio a reanudar o el siguiente sin ver.
  Una llamada cubre todas las secciones; cada ítem trae `librarySectionID`
  (ojo: `librarySectionKey` viene null) y en episodios `grandparentThumb` es
  el póster del show (el `thumb` del episodio es un fotograma). Los
  «siguiente sin ver» vienen con `lastViewedAt` null → caen al final de la
  fila al ordenar por fecha. Ver `plex.on_deck()`.

## Librerías (keys actuales)

| key | librería | tipo |
|---|---|---|
| 1 | Movies | movie |
| 20 | Documentales | movie |
| 24 | Películas Anime | movie |
| 21 | Películas infantiles | movie |
| 6 | Tutorials | movie |
| 2 | TV Shows | show |
| 18 | Dibujos Animados | show |
| 22 | Series Anime | show |
| 3 | Series Documentales | show |

El script HA solo cubre las 5 de películas; las de `show` están sin integrar
(episodios = ratingKey de episodio para `/transcode`, mismo mecanismo).

## Tokens

- El bueno vive en `secrets.yaml` de HA como `plex_token_despacho`
  (legible también en `.storage/core.config_entries`, entrada plex →
  `data.server_config.token`).
- Tokens pegados a mano por el usuario en chats: verificar siempre contra
  `/library/sections` antes de fiarse (el de una época era inválido, 400).
