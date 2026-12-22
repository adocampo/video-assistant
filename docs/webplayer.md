# Web Player (TECHO5 Echo Show) — órdenes V2

Página ligera de reproducción bajo el prefijo reservado `/player`
(experimental, `VASS_WEBPLAYER_ENABLED`, apagado por defecto). El contrato
completo vive en `../techo5-va-webplayer/COORDINATION-va-webplayer.md`
(validado por las carriles VA y W); este fichero documenta lo que
implementa VA en el incremento V2: **el flujo de órdenes**.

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

### Lo que NO trae este incremento (incrementos siguientes)

- claim/approve/start/events/end (el flujo que deja a la pantalla pedir la
  descripción de reproducción y avanzar los estados) — V4.
- La puerta `available` por sensor versionado (los entity ids reales de W
  derivan del nombre y no se emparejan estable por slug) — V3.
- La resolución individual del provider enganchada a `finish` — V5.
- El resumen `player_json.webplayer` y el merge de estado de orden en
  `now_playing` — V3/V4.

Hasta que llegue el flujo de eventos, las órdenes viven en `opening`
hasta que se detienen o vence su plazo; la-release del provider queda
`not_opened`.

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
