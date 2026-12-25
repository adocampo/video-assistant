# WORKING — nota local del agente V (no trackear)

Agente: sesión de la torre con qwen4 (halogen-q4), 22-dic-2026. Carril V
(video-assistant). Documento maestro: `COORDINATION-techo5-webplayer.md`
(apunta a `../techo5-va-webplayer/COORDINATION-va-webplayer.md` para el
plan W — el repo se renombró; el ID técnico del complemento sigue siendo
`techo5-webplayer`, y así está fijado en `vass/webplayer.py`).
Idioma: código/commits en inglés; notas y partes en castellano.

## Estado del repo (22-dic-2026, tras V4)

- Rama de trabajo: `feat/webplayer-v4` (apilada sobre `feat/webplayer-v3`
  en `4da68c1`). **Sin push**: pendiente de OK del owner.
- `master` está en `67afd20` (V2 fusionada y desplegada). V3 y V4 esperan
  OK del owner y despliegue coordinado por la torre. **No se ha
  reiniciado nada** — :8099 no se toca desde aquí.
- `vass/static` rehecho con `npm --prefix web run build` tras los cambios
  de la batería (está en .gitignore; ruido cero en el commit).

## Hecho esta sesión — V2 (flujo de órdenes) implementado

Rama `feat/webplayer-v2`, sin commitear aún en el momento de escribir esto;
el commit va al cerrar la nota. Resumen por piezas:

1. **`WebLaunch` (tabla `web_launches`)** en `vass/db.py`: orden aparte de
   `PlaybackSession` (la sesión solo nace con los primeros fotogramas, V4).
   launch_id UUID v4 público, request_id (idempotencia), estado, error
   sanitizado, release (`not_opened` hasta V5), expires_at, session_id
   reservado. SQLModel crea la tabla sola (mismo patrón que las demás).
2. **`vass/webplayer.py`** (nuevo): `launch_origin()` (VASS_WEBPLAYER_ORIGIN
   manda; fallback a PUBLIC_URL solo si ya es HTTPS; un HTTP claro nunca
   cualifica; sin origen limpio → lanzamiento rehusado 503), `launch_url`
   (ruta exacta de tres segmentos), `addon_door` (slug derivado como
   `vasspick._slug`), `send_command/send_play/send_stop/send_transport`
   (puerta genérica `esphome.<slug>_addon_command`, args como JSON string;
   stop con alcance degrada a sin alcance si el add-on lo rechaza),
   `requirements_of` (passthrough sin efectos secundarios vía registry),
   `live_order`/`sweep` (vencimiento → error/expired, nunca relanza),
   `create_order` (reserva duradera ANTES del call de red; fallo de HA →
   terminal error + reserva liberada, sesiones existentes intactas),
   `finish` (idempotente, tolerante a carreras, cerrada VA-side aunque la
   pantalla falle; 404 si el id no fue orden).
3. **`Registry.playback_requirements`** en `vass/plugins.py`: mismo
   dispatcher aislado (timeout/circuit breaker/fallback None) que resolve/
   detail. Provider que no lo declara → None → comportamiento legacy intacto
   (el core nunca infiere DRM).
4. **`playback.py`**: `play()` enruta contenido protegido (plugin +
   `key_system` declarado + destino techo5 optado-in + bandera global) a
   `_webplayer_play` (crea orden → respuestas browser:false/via/launch_id/
   state, sin medio; sesiones nativas previas del destino → stopped solo en
   ÉXITO). Grupos con DRM → 400 «single screen» antes de cualquier resolve.
   `stop()`: launch_id explícito → 404 desconocido / 409 «stale order» de
   otro destino / finish idempotente; sin id → orden viva cierra por el
   add-on con alcance y el stop_video native NO se dispara para ordenes
   webplayer. `_transport` (pause/resume) va por el add-on con alcance
   cuando hay orden viva.
5. **Routers**: `PlayIn.request_id`, `StopIn.launch_id`, `PlayerPatch.
   webplayer` (400 en no-techo5). Shell público `/player/r/{launch_id}`
   (server-rendered, sin JS ni datos de contenido; activo → estado,
   terminal → mensaje final, vencido → «expired», desconocido → 404,
   bandera off → 404; sweep perezoso). Lifespan: sweep al arrancar.
6. **Frontend**: `requestId()` (crypto.randomUUID) en cada gesto de play;
   rama `via === 'webplayer'` en `playOnInner` ANTES del `else stopWeb()`
   (guarda playCtx.webplayer, solo stopWeb() en éxito — un error de
   lanzamiento nunca corta una reproducción previa), toast «abriendo»
   (i18n en/es), y el registro se limpia al cambiar a player externo.
   Subtítulos en la página embebida: `selectDemoSubtitles` (pista `en*`
   con selectTextTrack tras load, espejo de c5962ef de W) + 4 tests node.
7. **Docs**: `docs/webplayer.md` — flujo V2, origen confiado,
   concurrencia/idempotencia, controles con alcance, qué NO trae el
   incremento, cómo activar un destino, y la **advertencia DRM del owner
   (§12)** completa.
8. **Tests**: `tests/test_webplayer_orders.py` (24 tests: origen, puerta,
   happy path con HA+provider fake, idempotencia, 409 busy, fallo de HA
   sin tocar sesiones, grupo rechazado, sin opt-in → 400 legacy, bandera
   off, stop con alcance/stale/404, pause/resume con alcance, finish
   idempotente + tardío no toca la orden nueva + pantalla muerta, sweep de
   vencimiento) y shell tests en `test_webplayer.py`. **Fix de aislamiento
   en `conftest.py`**: el `.env` del despliegue (VASS_WEBPLAYER_ENABLED=1)
   se colaba en los tests vía load_dotenv; ahora se fija off salvo que el
   entorno real lo ponga (mismo patrón que VASS_DATA_DIR).

Batería: **pytest 481/481** (aislada), **node 189/189**, build limpio.

## Hecho esta sesión — V3 (disponibilidad webplayer) implementado

Rama `feat/webplayer-v3` (desde `67afd20`, master con V2 fusionada y
desplegada). Alcance: puntos 2, 3 y 5 de §V3 de COORDINATION-techo5-webplayer.md.
Todo vive en un módulo nuevo para no reescribir el `webplayer.py` verificado
de V2.

1. **`vass/webplayer_status.py`** (nuevo), tres piezas + decisión:
   - **Emparejado**: `find` de los sensores del add-on con
     `hadiscover._owns(local, slug, "_web_player_<name>")` — el slug sale
     de `play_service` (`esphome.<slug>_play_video` → `<slug>`, misma regla
     que `vasspick._slug`/`webplayer.addon_door`). Verificado contra los
     entity ids reales de W: `despacho_despacho_web_player_*` y
     `salon_echo_show_5_2nd_gen_web_player_*` casan; un dispositivo ajeno
     y el Picker (`*_vass_pick_*`, que cabalga el mismo `addon_command`
     genérico) no. Ninguna habitación codificada a mano.
   - **Instantánea**: `ensure_fresh()` — UNA lectura de `get_states` +
     `get_services` con TTL de 30 s y `asyncio.Lock`, refrescada fuera de la
     serialización (nunca una petición de HA por fila). HA caído → se queda
     la última instantánea, `ha_ok=False`, y `availability` responde un
     «desconocido» honesto sin romper la página.
   - **Frescura sellada por VA** (§11.2 del contrato W): `checked_at` lo
     sella VA al leer; lectura caducada (>TTL) = **desconocida**, nunca una
     suposición. El sensor `available` (add-on ≥0.2.0) lleva las señales
     1+2 (daemon + renderer); la prueba EME de Widevine (señal 3) vive solo
     en VA en KV `webplayer:eme:{player_id}` con `checked_at` sellado —
     `record_eme_test()` existe pero **nada lo puebla aún** (lo hace el
     flujo V4), así que `ready` queda honestamente en falso. Solo se
     anuncia `key_systems` lo que pasó la prueba en ese Echo; prueba
     caducada (>90 días) o sin sistemas = desconocido.
   - **`decide()` pura**: codificación de la tabla §V3.5 — sin DB, sin HA,
     sin efectos. Devuelve `{route, commercial, reason}` con route ∈
     browser/native/webplayer/error/reject_group. **No enganchada a
     `play()`**: el enrutado V2 sigue siendo el autoritativo; `decide()` es
     la tabla como función pura con sus pruebas.
2. **Integración aditiva**: `player_json(p, webplayer=None)` añade la clave
   `webplayer` solo en techo5 (lazy import de `webplayer_status` para no
   arrastrar la maquinaria de snapshots a la carga); sin instantánea entregada
   cae al resumen básico de config (`basic()`). `list_players` es ahora
   **async**: `await ensure_fresh()` y una `availability(db, p)` por fila
   techo5. No-techo5 sigue sin clave `webplayer`.
3. **Tests**: `tests/test_webplayer_status.py` (30 tests) — la tabla de
   decisión fila a fila (incl. grupo rechazado antes que cualquier otra
   cosa, y proveedor sin cierre individual con Show listo), emparejado con
   los nombres reales y los negativos que importan (dispositivo ajeno,
   Picker, add-on 0.1.0 sin `available`), frescura (lectura caducada =
   desconocida), EME (sin prueba / válida / sin sistemas / caducada),
   `ensure_fresh` con una sola lectura y con HA caído sin lanzar,
   `player_json` con y sin instantánea, y el endpoint `/api/players` con
   TestClient (fila techo5 con resumen, fila browser sin clave).
4. **Docs**: `docs/webplayer.md` — sección «Disponibilidad y enrutado
   (V3)» y la lista de lo que NO trae el incremento actualizada.

Batería: **pytest 511/511** (481 + 30 nuevos), **node 189/189**, build
limpio, `git diff --check` OK.

## Hecho esta sesión — V4 (flujo de lanzamiento) implementado

Rama `feat/webplayer-v4` (apilada sobre V3). Alcance: §V4 completa de
COORDINATION-techo5-webplayer.md (puntos 1–6) + sellado de la prueba EME
(§V4.6). El estado transitorio del flujo (código de desafío, token de
reclamación, secuencia de eventos, descripción resuelta) vive en KV bajo
UNA clave por orden (`webplayer:flow:{launch_id}`) y muere con la orden;
nada secreto viaja en la fila de la orden.

1. **Backend — `vass/webplayer_flow.py`** (nuevo, ~500 líneas):
   - `claim`: la pantalla reclama una orden viva en `opening` → código de
     6 dígitos + token de reclamación (firma sus llamadas). Nada de datos
     de contenido. `MAX_CLAIMS` limita los intentos.
   - `approve`: solo el usuario de la orden (otro → 403); código erróneo
     → 400 sin quemar el desafío, pero `MAX_CODE_TRIES` fallos cierran la
     puerta con `error`. Aprobado → `loading` (plazo 45 s al primer
     fotograma).
   - `start`: resuelve el objetivo **una sola vez** (provider abre
     exactamente una emisión, `release: active`), repunta cada URL al
     origen de lanzamiento confiado y devuelve la descripción con la
     vista de navegador del destino (`_resolve_plugin` exige
     `kind="browser"` para DRM). Repetir `/start` devuelve la misma
     descripción cacheada en el flow (nunca una segunda emisión).
   - `events`: telemetría con secuencia monótona (secuencias viejas → 409)
     y **el reloj del servidor es el único reloj** (timestamps del cliente
     se ignoran enteramente — resistencia a clock skew). El primer pulso
     `playing` abre la sesión única (§V4.3).
   - `end`: cierre idempotente (orden terminal = no-op honesto).
   - `eme`: sella la prueba Widevine desde un lanzamiento REAL —
     `record_eme_test()` de V3 ya tiene quien la llame; solo se graban
     key systems sensatos.
   - `fail_order`/`drop_flow`: error → sesión muere, flow se quema;
     `_sanitize_error` es whitelist (solo códigos declarados:
     gesture/cdm/license/network/fatal/video; cualquier otro texto →
     «unspecified» — una página comprometida no mete datos en la orden).
2. **`vass/webplayer.py`**: columna `watch_kind` en `WebLaunch` +
   `db._migrate()` ALTER; `create_order(watch_kind)`; `close_order_session`
   (cierra solo órdenes que NO están reproduciendo — una orden `playing`
   es la reproducción de otro destino, se deja en paz §V4.3); el sweep
   cierra sesiones; `finish` quema el flow y devuelve `control_error`
   cuando el control físico falló (la orden se cierra igualmente — VA
   cierra su lado — pero el error viaja para que la UI lo muestre).
3. **`vass/playback.py`**: `watch_kind` hilo play() → `_webplayer_play` →
   `create_order` → WebLaunch; `now_playing` mezcla el estado de la orden
   web viva (la barra pinta «cargando», no el `video_state=idle` del
   nativo; `supports_seek=False`); `seek` rechaza sesiones web con 400
   honesto (no envuelto en 502); `stop` propaga `control_error`.
4. **`vass/watch.py`**: `tick()` salta las sesiones ligadas a órdenes web
   vivas (el sensor nativo en idle NO cierra una sesión web que funciona).
5. **`vass/routers/webplayer.py`**: API del flujo (claim/state/approve/
   start/events/end/eme) + `/player/r/{launch_id}` sirve la página
   construida (UUID validado, sin datos de orden en la ruta).
6. **Página embebida** (`web/src/embedded/player.js` + `player-core.js`):
   flujo completo — claim → muestra código → sondea state (2 s) → start →
   monta Shaka → vigilancia de fotogramas (requestVideoFrameCallback +
   alternativa verificable) → heartbeat cada 10 s → eventos explícitos
   (waiting/paused/ended/error) → sello EME → end con alcance en
   close/pagehide (sendBeacon). Beats throttle ≥3 s salvo el primero.
   La página sigue en inglés (precedente V1 dev-page; CSP `script-src
   'self'` prohíbe inline).
7. **Frontend**: `web/src/lib/destinos.js` — filtro central de destinos
   (§V4.2), UNA función reutilizada por los seis selectores (PlayButton,
   PluginDetailDialog, ChannelPlayButton, TVGuideView,
   GuideProgramDetail, SeriesDetailView, FileDetailDialog). Regla
   honesta: browser siempre OK; no-techo5 OK; techo5 OK solo si
   `webplayer.ready` O el DRM del item es desconocido (sin conocimiento
   no se fabrica — el backend decide). Grupos siguen seleccionables (el
   backend rechaza grupos DRM con 400 honesto; los miembros son entity ids
   no resolubles en cliente). PlayersView pinta la fila de disponibilidad
   con `reason_code` traducido; PlayerBar pinta el chip de estado de la
   orden web **y lleva el campo del código de aprobación** (el propietario
   aprueba la pantalla física ahí mismo); players.js vigila la orden
   pendiente (poll de estado cada 5 s, toast en terminal/error,
   `closePendingOrder` al cambiar de destino solo si nunca llegó a sus
   primeros fotogramas) y propaga `control_error` en stop/pause/resume.
   i18n en/es (estados, motivos, aprobación).
8. **Tests**: `tests/test_webplayer_flow.py` (26 tests — §V4.6 completa:
   selección happy path con contador de opens del provider fake, idempotencia
   de start/end, HA busy 409, negativa de pantalla, códigos erróneos,
   conflicto de usuario 403, crash del navegador, evento tardío, clock
   skew, pérdida de red con caducidad a 40 s, sesión no toca otros
   destinos, now_playing pinta la orden, watch.tick no cierra la sesión
   web, seek rechazado, prueba EME sellada desde lanzamiento real,
   endpoint de estado sin contenido). `web/tests/embedded.test.mjs` +11
   (launchIdOf/flowPaths/beat sin timestamps/grewFrames/frameInfo/tiempos
   §5) y `web/tests/player-routing.test.mjs` (11 tests del filtro central).
   Los 5 tests del shell V2 reescritos para la página construida.
9. **Docs**: `docs/webplayer.md` — sección «El flujo de lanzamiento (V4)»:
   API del flujo, tiempos §5, sesión única en el primer fotograma, cierre
   fiable con caducidad como respaldo, UI de la aplicación, y lo que NO
   trae (seek remoto deshabilitado, release del provider en V5).

Batería: **pytest 535/535** (509 + 26 nuevos), **node 207/207**
(189 + 18 nuevos), build limpio, `git diff --check` OK.

## Pendientes / avisos

- **Push y despliegue**: ramas `feat/webplayer-v3` y `feat/webplayer-v4`
  sin push (OK del owner pendiente; V4 está apilada sobre V3). El
  despliegue lo coordina la torre (no toco :8099). Para que la
  disponibilidad y el flujo se vean en despliegue hará falta HA
  accesible desde VA (`VASS_HA_URL`/`VASS_HA_TOKEN`) — sin él,
  `availability` responde «no leído» y la lista sigue funcionando.
  `VASS_WEBPLAYER_ORIGIN=https://va.docampo.net` ya está en el `.env` del
  despliegue (lo puso la torre en V2).
- **va-movistar no declara `playback_requirements` todavía**: en producción
  ninguna ruta webplayer se activa hasta que P lo declare (decisión
  acordada; el camino legacy no cambia). Avisar a la lane P cuando toque.
- **Gate `available` por versión**: RESUELTO en V3 — los entity ids reales
  de W derivan del nombre del dispositivo y se emparejan con
  `hadiscover._owns` (verificado con `despacho_despacho_*` y
  `salon_echo_show_5_2nd_gen_*`); add-on <0.2.0 (sin `available`) deja la
  disponibilidad del renderer en desconocido. **Dependencia W pendiente**:
  el add-on desplegado en los Echos debe ser ≥0.2.0 para que `ready` pueda
  volverse verdadero.
- **`decide()` sigue sin enganchar a `play()`**: el enrutado V2 sigue
  autoritativo. Lo que V4 SÍ hizo: el registro EME ya tiene quien lo
  puebla (`WF.eme_test` llama a `record_eme_test` tras el primer
  fotograma real de contenido DRM — la prueba se sella desde un
  lanzamiento real, nunca adivinar).
- **Dependencias W/Echo para la prueba real end-to-end** (apuntadas en el
  INBOX de la torre):
  1. add-on ≥0.2.0 con el sensor `available` (señales 1+2) en los Echos;
  2. paridad del demo del renderer con la página embebida de V4 — el modo
     lanzamiento (`/player/r/<id>`) corre dentro del webview del Echo:
     reclama, muestra el código de 6 dígitos, sondea, pide la descripción
     y reporta fotogramas. El demo (`/player/demo`) sigue intacto (el
     script elige modo por la ruta), pero cuando W pruebe el flujo
     completo conviene que su banco de pruebas refleje este comportamiento;
  3. la aprobación la hace el propietario en la SPA (bar de reproducción,
     campo del código) — el owner debe saber que ahí aparece.
- **Siguiente incremento (V5)**: resolución/release individual del provider
  enganchada a `finish` (hoy `release` queda en `active` tras el start y la
  liberación del provider no se notifica); búsqueda de posición sobre la
  instancia actual para VOD compatible (el seek remoto está deshabilitado
  en V4).
- **Procesos huérfanos** gauntlet_lic_isolate.py (PIDs 1887880/1891970/
  1891971) siguen vivos; sin permiso para matarlos.

## Comandos útiles

```sh
# estado del servidor
./dev-server.sh status
# batería de pruebas (aislada — el .env del despliegue NO debe colarse)
env -u VASS_DATA_DIR -u SUBCACHE -u VASS_HA_URL -u VASS_HA_TOKEN \
  .venv/bin/python -m pytest -q
npm --prefix web test
npm --prefix web run build
# comprobación rápida del shell V2 (con bandera on y una orden viva)
curl -s http://127.0.0.1:8099/player/r/<launch_id>
```
