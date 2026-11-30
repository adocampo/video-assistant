# Contexto — picker techo5: lo que le toca al servidor VA

> Para el agente de este repo. Escrito 2026-11-28 desde el lado techo5, con el
> lado del aparato **ya implementado y testeado**. Plan original completo:
> techo5 `docs/video-search-pick-plan.md` (rama `video-search-pick`).

## Estado: qué hay ya hecho

**techo5** (fork `adocampo/techo5`, rama **`video-search-pick`** sobre
`upstream/main` v1.6.55, commit `195fd174`): la feature nativa `feature/vapick`
está terminada. El aparato:

- Expone la acción ESPHome **`show_pick {q}`** (con respuesta).
- Busca en VA (`GET /api/search?q=` con el Bearer), dibuja la lista con pósters
  (póster + título + año / `SxxExx · serie` / «serie»), táctil, swipe para más
  filas, × para cerrar, 75 s de timeout sin tocar.
- Al tocar: **`POST /api/play`** con su `player_id` y el target elegido — y
  aquí entras tú: VA debe resolver y lanzar por el `play_service` de siempre.
- Ajustes del aparato (página setup, Screen → Video → Video Assistant): URL de
  VA, token `vat_…`, `player_id` de VA de este aparato.

El aparato es tonto sobre el contenido a propósito: no sabe de librerías ni
resuelve streams. Todo el conocimiento se queda aquí.

## El contrato, verificado contra el servidor dev en vivo

Lo que el aparato manda a VA, tal cual sale hoy de `va/routers/plex.py` y
`va/routers/playback.py`:

1. **`GET /api/search?q=…`** — funciona tal cual. Tres detalles que salieron de la
   prueba en vivo (búsqueda «dune», 2026-11-28):
   - Los ítems `kind:"airing"` (sin `ratingKey` ni `library_id`) los filtra el
     aparato al parsear; no molestan.
   - `year` unas librerías lo mandan como número (`2021`) y otras como string
     (`"2021"`); el aparato lee ambos.
   - **Duplicados entre fuentes**: «dune» devolvió 6 ítems donde Dune y Dune:
     Parte dos salían dos veces — una desde Plex (`library_id` 2) y otra desde
     la librería de ficheros (`library_id` 4, `ratingKey` base64 del nombre
     `.mkv`; y `library_id` 5 otra vez Parte dos). El dedupe por
     `(fuente, ratingKey)` no los caza porque son fuentes distintas, y el
     aparato tampoco los une (no es su papel decidir qué es «la misma peli»):
     **la lista quedó con filas repetidas en pantalla**. Decisión para VA:
     ¿unificar por título/año/tipo entre fuentes (¿Plex gana?), o ¿son de
     verdad opciones distintas (calidad, remux)? El aparato ya deduplica
     `ratingKey` repetidos dentro de la misma respuesta, que es lo único que
     puede saber sin opinar de contenido.
2. **`GET /api/plex/image/{library_id}?path=…`** — funciona tal cual con el
   Bearer. Ojo: el aparato pide el path de PLEX tal cual viene en `thumb`
   (`/library/metadata/37755/thumb/1795661378`); las variantes con tamaño
   (`/thumb/300/…`) dan 404 por el proxy y el aparato **no** las usa: decodifica
   el póster entero a escala (≤160×240). Sin cambios necesarios.
3. **`POST /api/play`** con body
   `{"player_id":3,"target":{"kind":"plex","lib_id":2,"rating_key":"9641"},"start":0}`
   — es exactamente el `PlayIn` de hoy. El aparato cierra la lista con cualquier
   2xx; con 4xx muestra «no se ha podido empezar» y deja elegir otra fila.
   Un target `show` resuelve al próximo episodio sin ver: comportamiento
   querido, la lista puede ofrecer series enteras.
4. El lanzamiento sigue siendo por `players.config_json.play_service`
   (`esphome.panel_play_video` etc.) — flujo intacto, nada que tocar en
   `playback.py` para esto.

## Lo que le toca hacer a VA (la lista)

0. **La búsqueda es lenta a plazos** (medido 2026-11-30 desde el propio
   servidor: `GET /api/search?q=dune` tardó **9,2 s** de repente, cuando
   antes valía ~1 s; el health lo cuenta bien). El aparato corta a los 15 s
   desde hoy, pero un pico peor mata el picker y el LLM cae al «lo reproduzco
   yo» — que es lo que vio el usuario como «el asistente habla y no sale la
   lista». Sospechas: el `/library/search` de Plex rebuscando en todas las
   secciones (el comentario de `plex.py` ya avisa de que filtra a mano),
   llamadas síncronas al media server dentro del evento async, y el hilo de
   sondeo NVENC que el propio health reporta roto (`hread with error: Invalid
   argument`). Cronometrar el tramo Plex vs el tramo propio y acotar lo
   síncrono.

1. **Publicar el servicio del picker por player.** El disparador desde HA tiene
   que saber a qué servicio llamar. Decisión del plan: que VA exponga el nombre
   en el JSON del player. Concretamente:
   - Añadir **`pick_service`** derivado del `play_service` en `va/players.py`
     (mismo prefijo, sufijo `_show_pick`: `esphome.panel_play_video` →
     `esphome.panel_show_pick`), solo cuando exista `play_service` (techo5).
   - Sacarlo en el JSON de players que consume la integración de HA
     (`/api/players` y el `player_json` de `/api/play/now`), con un
     **`supports_pick`** booleano para que la integración sepa qué pantallas
     ofrecen el picker sin tentar servicios.
2. **Probar el toque simulado** (sin aparato): con la lista ya saliendo en el
   Panel real, o a mano:

   ```bash
   curl -s -X POST -H "Authorization: Bearer $VA_TOKEN" -H "Content-Type: application/json" \
        -d '{"player_id":3,"target":{"kind":"plex","lib_id":2,"rating_key":"37755"},"start":0}' \
        http://192.168.1.10:8099/api/play
   ```

   Debe lanzar por `esphome.panel_play_video` como siempre (esto ya funciona;
   es la regresión a vigilar).
3. **Identificación de player**: el aparato guarda su `player_id` numérico
   (dev: Panel=3, Despacho=6, Salón=7). Si algún día VA renumera players, el
   toque iría a la pantalla equivocada — si se toca el JSON de players,
   valorar identificar también por nombre. No bloqueante.
4. **e2e**: cuando la integración tenga su tool (ver el fichero de contexto de
   `video-assistant-integration`), la prueba de punta a punta es: «busca Dune en
   el panel» → lista en el Panel → toque → VA resuelve (directo o proxy ≤720p
   por perfil) → reproduce. Sin toque, a los 75 s la lista se cierra sola y no
   suena nada.

## Auto-provisión: cero config a mano en el aparato (2026-11-29)

Pregunta del usuario con toda la razón: si el aparato ya está casado con HA,
¿por qué escribir URL/token/player_id a mano? Respuesta: no hace falta — VA
ya descubre los Shows (`hadiscover`) y les habla por ESPHome; solo faltaba
el camino inverso. **Implementado en VA** (`va/vapick.py`, enganchado al
bucle de descubrimiento, cada 2 min):

VA llama, por el mismo canal que `play_video`:

```
esphome.<slug>_set_va_config
  {"url": "<VA_PUBLIC_URL>", "token": "vat_…", "player_id": <n>}
```

- **Token por aparato**: VA cuaja un ApiToken dedicado (`picker:<nombre>`,
  revocable desde Ajustes → tokens) la primera vez y lo reenvía siempre del
  config del player. No se usa el token del usuario.
- Reintento una vez por hora si falla (Show apagado, firmware viejo); cuando
  el aparato responde ok, no se vuelve a molestar.
- La página de setup sigue existiendo como **fallback y override manual**
  (y para cuando `VA_PUBLIC_URL` no esté).

**Lo que le toca a firmware (rama `video-search-pick`)**: una acción ESPHome
nueva por Show, `<slug>_set_va_config`, con args `url` (string), `token`
(string) y `player_id` (number). Debe:

1. Persistir los tres en los mismos ajustes que lee la página de setup
   (Screen → Video → Video Assistant), marcándolos como *auto-provisionados*
   para que la página los muestre rellenos (con un aviso de «puesto por
   Home Assistant» y poder sobrescribirlos a mano).
2. Contestar ok (la acción no necesita respuesta).
3. Si `Play videos` está apagado, guardar igualmente: la config no depende
   de que el vídeo esté activo.

Verificado del lado VA (2026-11-29, servidor dev): los tres Shows reciben el
intento en el ciclo de descubrimiento y cada uno guarda su token propio;
con la firmware actual el `service_not_found` se traga en silencio (log a
Debug) y reintenta a la hora. En cuanto exista la acción, el e2e es:
encender el Show → en ~2 min aparece la config sola → «busca Dune en el
panel» → lista → toque → reproduce.

## Referencias

- Plan completo (lado techo5): techo5 `docs/video-search-pick-plan.md`.
- Doc de usuario: techo5 `docs/video.md` → «Choosing a search by touch».
- Implementación: techo5 rama `video-search-pick`, commit `195fd174`
  (`echod/internal/feature/vapick/`).
