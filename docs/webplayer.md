# Web Player (TECHO5 Echo Show) — órdenes V2 · flujo V4

Página ligera de reproducción bajo el prefijo reservado `/player`
(experimental, `VASS_WEBPLAYER_ENABLED`, apagado por defecto). El contrato
completo vive en `../techo5-va-webplayer/COORDINATION-va-webplayer.md`
(validado por las carriles VA y W); este fichero documenta lo que
implementa VA: **el flujo de órdenes** (V2) y **el flujo de lanzamiento
claim/aprove/start/events/end** (V4).

## El flujo (V2)

Cuando Firefox pide reproducir contenido **protegido** (un plugin declara
DRM) en un destino TECHO5 con la opción `webplayer` encendida, VA no
reserva plaza ni lanza el reproductor nativo: **crea una orden**.

1. Firefox hace `POST /api/play` con `target` del plugin y una
   `request_id` (clave de idempotencia: repetir el gesto devuelve la
   misma orden, no la duplica).
2. El core pregunta al provider, **sin efectos secundarios**, qué necesita
   reproducir ese objetivo: `Registry.playback_requirements(provider, ref)`
   (p. ej. `{"key_system": "com.widevine.alpha"}`). Un provider que no lo
   declara conserva exactamente el comportamiento legacy — el core nunca
   infiere DRM por las pistas del objetivo ni por capacidades del cliente.
3. Si el contenido es protegido y el destino está optado-in, se crea la
   orden `WebLaunch` (tabla `web_launches`, aparte de `PlaybackSession`):
   `launch_id` = UUID v4 público, estado inicial `opening`,
   vencimiento `created + 30 s`.
4. La orden se manda al add-on por la puerta genérica
   (`esphome.<slug>_addon_command`, `addon: techo5-webplayer`,
   `command: play`, `args` como JSON con `{"url": "<origin>/player/r/<launch_id>"}`).
5. Firefox recibe `{"ok": true, "browser": false, "via": "webplayer",
   "launch_id": ..., "state": "opening"}` — **nunca** el medio (ni url,
   ni drm, ni pistas). El frontend no monta Shaka ni da «playing»: solo
   guarda la orden y avisa con el toast «abriendo».
6. El Echo abre el shell `/player/r/<launch_id>` (página pública con el
   estado y nada más: sin título, sin referencia, sin manifest, sin
   licencia). El `launch_id` identifica la orden pero nunca da acceso.

### Origen confiado

La URL de lanzamiento nace de un origen HTTPS de confianza — nunca del
`Host` de la petición, nunca de URLs de medios o licencias:

- `VASS_WEBPLAYER_ORIGIN` manda; debe ser un origen HTTPS limpio (sin
  path, sin query, sin barra final).
- Si está vacío, se usa `VASS_PUBLIC_URL` **solo si ya es HTTPS**. Un
  `VASS_PUBLIC_URL` en HTTP claro (p. ej. `http://192.168.1.10:8099`)
  **nunca** cualifica.
- Sin origen confiado el lanzamiento se rehúsa con 503 y un mensaje
  claro: mejor ningún lanzamiento que abrir un origen no confiado.

### Concurrencia e idempotencia (§5/§11)

- **Una orden viva por destino** (incluidas `opening` y `stopping`): un
  segundo lanzamiento recibe **409 busy** con el `launch_id` de la que
  ocupa.
- **Misma `request_id` → misma orden**, sea cual sea su estado (el add-on
  se comanda una sola vez).
- **Error antes de confirmar el lanzamiento**: la orden pasa a terminal
  `error` con razón sanitizada, se libera la reserva y **las
  reproducciones ya en marcha no se tocan** (ni en Firefox ni en el
  backend).
- **Destino mal configurado** (sin `play_service` del que derivar la
  puerta): 400 **antes** de reservar.
- **Grupos**: contenido protegido nunca se reparte en grupo — se rechaza
  el grupo entero con 400 antes de cualquier resolve.
- **Vencimiento**: `sweep()` pasa a `error/expired` las órdenes que
  pasaron su plazo; nunca relanza. Hay barrido perezoso (al crear, al
  mirar el shell) y al arrancar (lifespan). Un reinicio recupera o
  expira la orden, jamás la repite.

### Controles con alcance (W4)

- **Stop sin `launch_id`**: si hay orden viva en el destino, se cierra por
  el add-on con alcance a su `launch_id`; si no, el camino legacy.
- **Stop con `launch_id`**: id desconocido → 404; id de otro destino →
  409 «stale order» (no se dispara ningún control, la sesión viva queda
  intacta).
- **Pause/resume** de una sesión webplayer van por el add-on con alcance
  al `launch_id` (el `pause_video` del firmware apuntaría al reproductor
  nativo, nunca a la página del navegador).
- **`finish(launch_id)`**: cierre centralizado, idempotente y tolerante a
  carreras — un `finish` tardío de una orden ya terminal es un no-op
  honesto (no dispara ningún control). Si la pantalla falla, VA cierra su
  lado igualmente y el stop físico del dispositivo sigue funcionando.
- Si el add-on (versión antigua) rechaza el stop con alcance, se degrada
  al stop sin alcance en vez de fallar el cierre.

### Disponibilidad y enrutado (V3)

`GET /api/players` ahora trae, por cada Show TECHO5, un resumen
`webplayer: {enabled, installed, ready, key_systems, reason, checked_at}`
sin secretos (`vass/webplayer_status.py`):

- **Emparejado por el nombre real del dispositivo.** Los entity ids del
  complemento nacen del nombre del dispositivo en HA
  (`binary_sensor.despacho_despacho_web_player_showing`), no del slug del
  servicio, así que se emparejan con la misma regla de prefijo de área que
  el descubrimiento (`hadiscover._owns`). Ninguna habitación está codificada
  a mano, y el Picker —que cabalga el **mismo** servicio genérico
  `addon_command`— nunca se cuela: solo cuentan los sensores
  `*_web_player_*`. La presencia del servicio genérico no prueba que exista
  el Web Player.
- **Una sola instantánea para toda la lista.** `ensure_fresh()` mantiene una
  lectura de `get_states`+`get_services` con TTL, refrescada fuera de la
  serialización — nunca una petición de HA por fila. Si HA cae, la
  instantánea anterior se queda y cada destino lleva su motivo; los
  reproductores que no dependen de ello siguen utilizables.
- **Máquina de frescura sellada por VA.** `checked_at` es la hora en que VA
  leyó; una lectura caducada se considera **desconocida**, nunca una
  suposición. El binary_sensor `available` lleva las señales 1+2 del add-on
  (daemon conectado + socket del renderer vivo); la prueba EME de Widevine
  (señal 3) vive solo en VA y se sella con la hora en que se vio. Solo se
  anuncia (`key_systems`) un sistema que realmente pasó la prueba en ese
  Echo. Un add-on anterior a 0.2.0 (sin `available`) deja la disponibilidad
  del renderer en desconocido.
- **Decisión de enrutado pura.** `webplayer_status.decide()` codifica la
  tabla §V3.5 (web convencional / sin DRM → nativo / DRM listo → reserva la
  Web Player / DRM sin complemento-renderer-permiso-EME → error claro sin
  fallback a FFmpeg / grupo con DRM remoto → rechaza el grupo entero /
  proveedor sin cierre individual → ruta desactivada), con sus pruebas de
  tabla. Es una función pura, sin DB ni HA.

`ready` separa «se puede hacer la prueba» de «apto para el canal
comercial»: `demo` puede permitirse con complemento+renderer instalados
aunque falte la comprobación EME, pero solo se anuncia el sistema DRM que
haya pasado la prueba en ese Echo. Como el flujo de prueba EME (V4) aún no
llena el registro, `ready` queda honestamente en falso hasta que hay una
prueba sellada.

### Lo que NO trae este incremento (incrementos siguientes)

- La resolución individual del provider enganchada a `finish` — V5.
- Búsqueda de posición remota en sesiones web (en V4 el `seek` remoto está
  deshabilitado: la implementación externa podría parar y relanzar el medio,
  ocupando otra plaza) — fase posterior, sobre la instancia actual y solo
  para VOD compatible.

## El flujo de lanzamiento (V4)

Desde V4, `/player/r/<launch_id>` sirve la **misma página construida** que
el demo (su script elige modo por la ruta), y es la página de lanzamiento
real: reclama la orden, muestra el código de aprobación, espera al
propietario, pide la descripción de reproducción y reporta fotogramas.
`launch_id` identifica la orden pero nunca da acceso: la credencial de la
página es el **token de reclamación**, válido para una sola orden.

### La API del flujo (`/api/webplayer/<launch_id>/…`)

- **`claim`** (la pantalla): la orden debe estar viva y en `opening`. Abre
  el desafío: devuelve el `code` (6 dígitos que la pantalla muestra) y el
  `token` que firmará sus llamadas. Nada más: sin título, sin referencia.
  Límite de intentos (`MAX_CLAIMS`): una reclamación consumida o una orden
  terminal ya no dan desafío.
- **`approve`** (firmado, solo el usuario de la orden): el propietario
  teclea el código que muestra la pantalla. Otro usuario → 403; código
  erróneo → 400 (no quema el desafío, pero repetir demasiadas veces
  (`MAX_CODE_TRIES`) cierra la puerta con `error`). Aprobado → `loading`
  con plazo de 45 s al primer fotograma.
- **`state`** (público): el estado público de la orden — lo que la página
  sondea mientras espera. Nunca lleva datos de contenido.
- **`start`** (token): la pantalla autorizada pide la descripción. VA
  resuelve el objetivo **una sola vez** (el provider abre exactamente una
  emisión, `release: active`), repunta cada URL al origen de lanzamiento
  confiado y la devuelve. Repetir `/start` devuelve la misma descripción
  (nunca una segunda reproducción). Resuelve con una **vista de navegador**
  del destino (la página del Echo ES la superficie Web), así que la puerta
  DRM y las URLs de relay se comportan igual que en la SPA.
- **`events`** (token): un pulso de telemetría (secuencia, estado,
  posición, duración). Secuencias viejas se rechazan (un evento tardío
  nunca reescribe la historia). **El reloj del servidor es el único reloj**:
  los timestamps del cliente nunca se confían, así que un reloj adelantado
  no estira plazos. El primer pulso `playing` (fotogramas presentados) abre
  la sesión única; cada pulso renueva el plazo de 40 s.
- **`end`** (token o usuario de la orden): cierre idempotente. Una orden
  terminal es un no-op honesto.
- **`eme`** (token): sella la prueba Widevine (señal 3 de V3) desde un
  lanzamiento REAL: la página reprodujo contenido protegido con ese key
  system en este Echo. Solo se graban key systems sensatos.

### Tiempos (§5, los mismos valores que prueban las carriles W)

30 s para abrir, 120 s para aprobar, 45 s al primer fotograma tras aprobar,
un pulso cada 10 s (aunque esté pausado) y 40 s sin pulsos = caducada.

### La sesión única en el primer fotograma (§V4.3)

El primer pulso `playing` (fotogramas presentados creciendo en el vídeo
visible — `requestVideoFrameCallback` si está disponible, alternativa
verificable si no) crea **una** `PlaybackSession` con el `player_id` del
Echo, el usuario original, la referencia y los metadatos. `stream_url`
queda vacío (los enlaces privados nunca viajan al historial). Solo se
superede la sesión previa **deste** destino; los demás no se tocan. Una
orden web viva es dueña de la pantalla: `now_playing` pinta el estado de la
orden (no el `video_state=idle` del nativo), y la reconciliación de
`watch.tick` no cierra una sesión web que funciona.

### Cierre fiable y caducidad (§V4.5)

La página reporta `waiting`/`paused`/`ended`/`error` explícitos y una
señal de vida. Si desaparece, usa parada explícita cuando sea posible
(`pagehide` + `sendBeacon`) con **caducidad como respaldo**: `pagehide` o
`sendBeacon` solos nunca garantizan entrega, así que el plazo de 40 s sin
pulsos es lo que retira una página que desapareció — y la reproducción se
informa detenida aunque la liberación del provider siga pendiente (V5).

### La UI de la aplicación (§V4.2)

- **Filtro central de destinos** (`web/src/lib/destinos.js`): una sola
  función reutilizada por todos los selectores (PlayButton,
  ChannelPlayButton, TVGuideView, GuideProgramDetail, SeriesDetailView,
  FileDetailDialog…). Regla honesta: el DRM se filtra solo cuando se
  **conoce** (el campo `drm` de la tarjeta del plugin, un keySystem); DRM
  desconocido → el backend decide (sigue siendo la autoridad). Un Show sin
  webplayer listo retiene contenido protegido **con su motivo**.
- **Motivos en PlayersView**: el resumen `webplayer` trae `reason_code`
  (código estable) que la SPA traduce (`players.webplayer.reasons.*`) en
  vez de pegar inglés en una UI española.
- **Estado en PlayerBar**: una orden web viva es dueña de la barra — su
  estado (abriendo, esperando aprobación, cargando) se pinta aunque no haya
  fotogramas aún. Cuando la orden espera aprobación, la barra lleva el
  campo del código: el propietario aprueba la pantalla física ahí mismo.
- **Errores de control visibles** (§V4.4): un stop/pause/resume fallido
  viaja con `control_error`/`errors` en la respuesta y la UI lo muestra.
  El estado se confirma con telemetría.
- **Orden pendiente en Firefox** (§V4.1): `playOnInner` guarda el id de la
  orden remota y vigila su estado; al cambiar de destino, una orden que
  nunca llegó a sus primeros fotogramas se cierra con su stop con alcance
  (una que ya reproduce sigue, intacta). Sin secretos en `playCtx`,
  localStorage, depuración ni watch.

## Activar un destino

1. `VASS_WEBPLAYER_ENABLED=1` en el servidor (ya está en el `.env` del
   despliegue del owner).
2. `VASS_WEBPLAYER_ORIGIN=https://va.docampo.net` (origen HTTPS limpi,
   aprobado por el owner).
3. En el jugador TECHO5: `POST /api/players/{id}` con `{"webplayer": true}`
   (la opción solo aplica a jugadores `techo5`; en cualquier otro tipo
   devuelve 400). La clave vive en `config_json` y el descubrimiento de HA
   nunca la toca (no es una clave `_DISC_KEYS`): un rename en HA no la
   borra.

Sin el paso 3, el contenido DRM conserva el rechazo legacy honesto (400
que dice qué tipo de jugador sí puede).

## Advertencia sobre plugins con DRM (owner, 22-12 — §12)

Cuando se añadan plugins con DRM a VA hay que dejar avisado (documentación
y aviso al usuario/equipo):

1. **El reproductor tiene que poder reproducir DRM**: para que el
   contenido DRM se vea en un reproductor, ese reproductor tiene que ser
   capaz de reproducir DRM (EME/Widevine). No todos los reproductores de
   VA pueden.
2. **Lo único probado es techo5 + Web Player**: la reproducción DRM solo
   se ha probado en techo5 (Show 5 `checkers`) y con el plugin de Web
   Player que se está creando (techo5-webplayer; validado en W3: Widevine
   EME, 360p, audio, confirmación física del owner).
3. **Otros clientes, más adelante**: quizá se haga visible en el T85
   Panel u otros clientes de Android, pero no es el alcance actual — de
   entrada solo existe techo5 con este plugin.

En la práctica: `va-movistar` todavía no declara `playback_requirements`,
así que en producción **ninguna ruta webplayer se activa** hasta que el
provider P lo declare — los plugins que no lo hacen siguen por el camino
legacy exacto de siempre.
