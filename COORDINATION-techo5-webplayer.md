# V — Video Assistant: enviar una reproducción protegida a un Echo Show Linux

Nota local para el agente del servidor. **Empieza en [`../techo5-webplayer/COORDINATION-va-webplayer.md`](../techo5-webplayer/COORDINATION-va-webplayer.md)**. Allí están el objetivo, las fases W, la matriz física y las reglas de seguridad. El cierre individual del proveedor está en [`../video-assistant-plugins/va-movistar/COORDINATION-va-release.md`](../video-assistant-plugins/va-movistar/COORDINATION-va-release.md). Los nombres de rutas y métodos marcados como nuevos son propuestas de trabajo. Comprueba las interfaces actuales antes de llamar a nada.

## 0. Reproduce mentalmente el camino de hoy antes de cambiarlo

1. En `web/src/lib/players.js`, `playPluginItem` forma `{kind:'plugin',provider,ref,...}` y `playOnInner` manda `POST /api/play` con un `player_id`. Si la respuesta incluye `browser:true`, Firefox invoca `playWeb`; en otro caso llama a `stopWeb`. `browserCaps()` describe Firefox, jamás el Echo. El usuario ya ha validado esta ruta en Firefox.
2. En `vass/routers/playback.py`, `PlayIn` y `play` autentican y delegan en `vass/playback.py:play`. Localiza también `StopIn`, `stop`, `pause`, `resume`, `seek` y `now`. Hojea `vass/auth.py` y las pruebas antes de introducir una segunda identidad (la pantalla).
3. En `vass/playback.py`, sigue `targets_of → _play_group` o `resolve → _resolve_plugin`. **Hoy se ejecuta `registry.resolve` antes de comprobar el DRM.** Resolver puede reservar una plaza. No uses esa función para descubrir capacidades, dibujar un menú o comprobar disponibilidad. Revisa también `announced_card`, `announced_extra` y las rutas de detalle para impedir que la nueva integración incremente las resoluciones.
4. Tras `resolve`, `play` envía una URL a `_launch_on_ha` para los destinos externos y persiste un `PlaybackSession` como `playing`. Comprueba el bucle que cierra registros anteriores, el campo `stream_url` y el bloque final que copia `drm` a la respuesta. La nueva ruta debe salir antes de este flujo y tener su propia confirmación de arranque.
5. `vass/players.py:player_json` enumera capacidades; `Player.config_json` guarda ajustes del aparato; `vass/hadiscover.py` actualiza dispositivos. `vass/vasspick.py:_slug` y `_addon_doors` muestran cómo obtener el nombre de servicio. `vass/ha.py` contiene `get_states`, `get_services` y `call_service`. Reutiliza el transporte; no copies el aprovisionamiento de credenciales del Picker ni lo modifiques.
6. `vass/server.py` monta routers, estáticos y finalmente un comodín de SPA. `web/vite.config.js` genera `vass/static` y vacía ese directorio. Trata el resultado de compilación como generado. Revisa `web/src/lib/webplayer.js:createShaka`, `destroyShaka`, `web/src/lib/drm.js`, `web/tests/drm.test.mjs`, `tests/test_plugin_drm.py`, `tests/test_plugin_relay.py`.

### Pruebas iniciales y aislamiento

Parte del `master` actual en una rama de trabajo, por ejemplo `feat/echo-webplayer`. En la torre hay un agente vivo del servidor: coordínate antes de tocarlo. Usa el entorno de pruebas del repo y una base de datos de prueba. No ejecutes pruebas contra la instancia del propietario. En el directorio raíz de `video-assistant`:

```sh
git status -sb
env -u VASS_DATA_DIR -u SUBCACHE -u VASS_HA_URL -u VASS_HA_TOKEN .venv/bin/python -m pytest -q tests/test_plugin_drm.py tests/test_plugin_relay.py tests/test_picker.py tests/test_play_history.py
npm --prefix web test
```

`tests/conftest.py` usa `os.environ.setdefault` al cargar. Por eso se quitan las variables heredadas del proceso de prueba: así se crean rutas temporales antes de importar VA. Verifica que ninguna otra configuración de tu entorno o `.env` dirige las pruebas a producción; simula HA y los proveedores. Si no puedes confirmar el aislamiento, no ejecutes la batería. No imprimas el entorno completo para diagnosticarlo.

Si falta `.venv` en un worktree, revisa las instrucciones del proyecto. Anota fallos previos. Compila únicamente en un árbol aislado: `npm --prefix web run build` vacía `vass/static`. No reinicies el servidor compartido para probar una pantalla nueva.

## V1. Primer cambio vertical: página de prueba, sin login del proveedor

**Resultado:** al abrir `https://va.example.org/player/demo` en un navegador compatible se ve el vídeo público Widevine y el botón de cerrar funciona. La página de VA no carga el catálogo. Esta URL es de desarrollo, desactivada por defecto.

1. Añade una opción de configuración experimental, por ejemplo `VASS_WEBPLAYER_ENABLED`, apagada por defecto. Separa el permiso para la demo del permiso comercial. Cuando estén apagados, las rutas reservadas deben contestar 404; comprueba que el comodín no devuelve `index.html` con HTTP 200.
2. Crea `web/player.html` y `web/src/embedded/player.js` (nuevos). En `web/vite.config.js` configura dos entradas, conservando la actual y la nueva. Comprueba con la versión instalada de Vite el nombre de la opción de compilación. El HTML debe llegar a `vass/static/player.html` con enlaces a los recursos generados. Nada de modificar el HTML compilado a mano.
3. Crea `vass/routers/webplayer.py` (nuevo), regístralo en `vass/server.py` antes del comodín y sirve el HTML para `/player/demo` y, después, `/player/r/{launch_id}`. No aceptes una URL externa como parámetro de esta página. Usa `Cache-Control: no-store`, `Referrer-Policy: no-referrer` y una política de contenido limitada a recursos necesarios. Confirma HTTPS y la cadena de confianza desde el Echo. `localhost` del Echo no es el servidor VA. En desarrollo las rutas deben alcanzar el backend, también `/play` si se utiliza el proxy de Vite.
4. La entrada mínima necesita un único `<video playsinline>` a pantalla completa con `object-fit: contain`, título, estado de carga, mensaje de error y control táctil de cerrar. Usa controles de vídeo compatibles. Si `play()` devuelve `NotAllowedError`, muestra «tocar para reproducir». No fuerces el volumen del dispositivo. No importes `main.js`, el router de la SPA, Vuetify, bibliotecas del catálogo, carátulas, fuentes externas o animaciones. Compruébalo en la pestaña de red de una compilación real.
5. Extrae, si hace falta, un módulo pequeño sin dependencias de Vue que reciba el elemento de vídeo y una descripción de reproducción. Usa la dependencia Shaka ya instalada y conserva las funciones puras de `web/src/lib/drm.js` para las reproducciones de VA. No dupliques toda la barra de reproducción ni las variables globales de Firefox. Los dos consumidores deben poder liberar su propia instancia de Shaka y sus eventos aunque la carga no haya acabado.
6. Para la demo, usa la **misma muestra pública y configuración autorizada** que `techo5-webplayer/cmd/renderer/demo.html`. No pases esa muestra por el proveedor comercial. En el Show 5 empieza con tope de 360p y luego prueba hasta 480p; audio AAC y H.264 cuando los ofrezca el contenido. Valores de partida: `bufferingGoal: 8`, `rebufferingGoal: 2`, `bufferBehind: 6`. Si todas las variantes del proveedor superan el límite, explica el caso y no fuerces una calidad inexistente. Mide antes de ajustar.
7. Pruebas: salida HTTP `Content-Type`, `no-store`, recursos servidos, ausencia de SPA, contexto inseguro, EME ausente, carga abortada, vídeo que no avanza, evento `ended` y destrucción doble. Con Playwright y navegador sin Widevine solo puedes validar la UI y los fallos. Para comprobar DRM real ejecuta **W2 y W3**. No pases al directo hasta verificar que vuelve el reloj.

**Primera PR sugerida:** solo página mínima, demo de desarrollo y pruebas de regresión. Sirve para decidir si la página de VA reduce el coste en el Echo antes de tocar el enrutamiento comercial.

## V2. Autorización de la pantalla

El perfil de Chrome se elimina al cerrar. El Echo no hereda el login de Firefox. No expongas la cuenta del propietario, su sesión, PAT, contraseñas, cabeceras privadas o credenciales del proveedor. No conviertas `launch_id` o la dirección IP del Echo en una llave. La página inicial puede ser una carcasa pública vacía; no debe contener el título, la referencia, el manifiesto o una licencia privada.

**Primera versión comprobable:** permitir confirmación por reproducción desde la interfaz autenticada de Firefox. Implementar con los mecanismos de autenticación y bibliotecas mantenidas disponibles en el proyecto. Si otro carril ya dispone de vinculación de dispositivos revisada, priorizarla. No inventar criptografía. La autorización automática persistente del aparato se revisa después, antes de prometer un único clic.

1. Crea una entidad de lanzamiento adicional, por ejemplo `WebLaunch`, separada de `PlaybackSession`. Antes de modificar `db.py` lee `init_db()`, el patrón de actualización de esquema, el aislamiento de pruebas y las consultas que filtran por `state='playing'`. Guarda `launch_id` público, usuario, destino, estado, creación, caducidad, versión de la orden, último informe, error saneado y vínculo con la sesión de VA. Mantén los secretos en el mecanismo de almacenamiento protegido vigente. No guardes respuestas completas del proveedor. El historial no es un almacén de autorización.
2. Usa una transacción o una reserva única por destino y una clave de idempotencia por petición lógica de Firefox. No mantengas transacciones abiertas durante llamadas de red. Coordina varios workers o restringe expresamente el piloto a uno cuando el registro de reproducción viva en memoria. Un reinicio debe recuperar o caducar la orden sin reproducir automáticamente de nuevo.
3. Con una orden pendiente, la pantalla pide una vinculación temporal. El usuario debe comprobar un código mostrado en esa pantalla antes de aprobar la solicitud concreta en Firefox. El código sirve para comparar; no autoriza por sí solo. Caducidad breve, límite de intentos y un único uso. La sesión de la pantalla se limita a una orden y solo a reproducir, informar de estado y cerrar. La aprobación exige usuario autorizado, protección CSRF y la misma orden, sin aceptar identificadores de usuario enviados por el cliente como prueba. Si dos clientes reclaman la misma orden, nadie obtiene medios antes de una aprobación explícita y solo la instancia aprobada puede continuar.
4. Usar una cookie de pantalla independiente y restringida (`Secure`, `HttpOnly`, `SameSite` apropiado) o el mecanismo equivalente revisado. No conceder permisos de administración, listado, cambio de destino o reproducción de otro título. Invalidar al parar, caducar, desvincular o sustituir una orden. Nunca usar el token del Picker para este cometido.
5. En la versión desatendida el destino deberá estar vinculado y ser revocable mediante un mecanismo de identidad de dispositivo ya aprobado, conservado fuera del perfil efímero. Si no existe, mantener la confirmación explícita y marcar el clic único pendiente. No otorgar permiso persistente a cualquiera que conozca la URL.

### Rutas nuevas propuestas (acordarlas con W antes de fijarlas)

| Ruta | Quién | Resultado y prueba clave |
|---|---|---|
| `POST /api/play` (ya existe) | Usuario VA | Para esta ruta devuelve `opening`, `launch_id`, `browser:false`; no incluye medios. |
| `GET /player/r/{launch_id}` | Navegador de pantalla | Carcasa sin datos de contenido. Caducada: mensaje final. |
| `POST /api/webplayer/{launch_id}/claim` | Pantalla | Inicia la comprobación, sin credenciales de usuario. No resuelve el título. |
| `POST /api/webplayer/{launch_id}/approve` | Usuario de la orden | Aprueba la instancia identificada físicamente. Rechaza otro usuario y código erróneo. |
| `POST /api/webplayer/{launch_id}/start` | Pantalla autorizada | Tras validar capacidades devuelve solo lo necesario para la reproducción web autorizada. Idempotente. |
| `POST /api/webplayer/{launch_id}/events` | Misma pantalla | Estado, número de secuencia, posición, duración y estadísticas resumidas. Rechaza informes antiguos. |
| `POST /api/webplayer/{launch_id}/end` | Misma pantalla o usuario autorizado | Solicita cierre idempotente. También lo invocan internamente `stop`, caducidad y errores. |
| `GET /api/play/now` (ya existe) | Usuario VA | Fusiona estado, conservando las restricciones de visibilidad; nunca devuelve secretos. |

La interfaz de autorización debe distinguir «pendiente de aprobación», «denegada» y «caducada». Si se usa consulta periódica para esperar la aprobación, limitarla, cancelarla al salir y devolver una respuesta de espera sin abrir el stream. Evitar que una repetición de `/start` cree una segunda reproducción. No introducir páginas de acceso universal por LAN.

## V3. Enrutamiento y descubrimiento

1. Mantén `Player.kind == 'techo5'`. Añade una opción explícita por destino, apagada de serie. En `vass/routers/playback.py:PlayerPatch` valida el ajuste, aplica los controles de permisos existentes y conserva el resto de `config_json`. Comprueba que `hadiscover.py` no borre el ajuste cuando cambia el nombre en HA.
2. En `vass/players.py:player_json` expón un resumen sin secretos, por ejemplo `webplayer: {enabled, installed, ready, key_systems, reason, checked_at}`. Detecta el servicio genérico en `vass/ha.py:get_services`, los sensores del complemento en `get_states` y la disponibilidad de W4. No codifiques nombres concretos de habitaciones. El Picker usa el mismo servicio. Su presencia no demuestra que exista el Web Player. Firmware del Panel o ausencia de renderer ≠ destino compatible. Una lectura caducada se considera desconocida.
3. `GET /api/players` debe poder usar una instantánea actualizada fuera de la serialización, sin una petición de HA por cada fila. Si HA falla o el renderer no está listo, deja utilizables los reproductores no afectados y muestra el motivo en los destinos DRM.
   - Separa «se puede hacer la prueba» de «apto para el canal comercial». Permite `demo` cuando están instalados complemento y renderer aunque aún no haya una comprobación EME. Solo anuncia el sistema DRM que realmente haya superado la prueba en ese Echo. La página real lo vuelve a verificar antes de abrir la reproducción.
4. Define con P el método opcional **sin efectos** `playback_requirements(ref)`. Obtén proveedor y referencia del target validado por el servidor. No confíes en `target.drm` o en las capacidades enviadas por Firefox. Una ausencia de metadatos conserva el comportamiento legado; un proveedor que solo revela el DRM al abrir debe manejarse con compensación segura y no ser habilitado para este piloto hasta disponer de declaración previa y cierre específico.
5. Añade una función pura de decisión y pruebas de tabla:

| Caso | Ruta | ¿Puede abrir una emisión comercial nueva en esta fase? |
|---|---|---|
| Web convencional | Actual, sin cambios | Según el flujo ya existente. |
| Contenido sin DRM en TECHO5 | `_launch_on_ha` actual | Según el flujo nativo existente. |
| DRM en TECHO5 habilitado + listo | Reservar W y abrir la página | No, hasta V2 y V5. |
| DRM sin complemento, renderer, permiso o EME | Error claro, sin fallback a FFmpeg | No. |
| Grupo o miembros efímeros con DRM remoto | Rechazar el grupo completo antes de lanzar ningún miembro | No. |
| Proveedor incompatible o sin cierre individual | Desactivar esa ruta comercial | No. |

6. En `vass/playback.py:play`, decide antes de `_play_group` y del `resolve` que abre streams. Mantén el rechazo de `_resolve_plugin` para destinos incompatibles. Extrae la construcción de la respuesta web que comparten Firefox y la pantalla autorizada. No falsees `player.kind`, no resuelvas dos veces, no relajes la protección global y no crees actores ficticios en la base de datos.
7. En un módulo nuevo `vass/webplayer.py`, invoca `ha.call_service` usando el servicio del aparato y `args=json.dumps({...})`. La URL nace de un origen HTTPS de configuración confiable (`VASS_PUBLIC_URL` si cumple); nunca de `Host` aportado por el cliente. Si HA contesta con error o hay timeout, libera la reserva, bloquea una reclamación tardía y devuelve un error manejable. Si se recibe «Opening», la orden aún no está reproduciendo.

## V4. Pantalla, controles y estado de la aplicación

1. En `web/src/lib/players.js:playOnInner`, antes del `else stopWeb()` existente, maneja la orden remota pendiente. Guarda su id y muestra «abriendo» o la aprobación. No montes Shaka en Firefox, ni declares `playing`, ni detengas la reproducción previa por un error de lanzamiento. Evita guardar secretos en `playCtx`, almacenamiento local, mensajes de depuración o `watch`.
2. Centraliza el filtrado de destinos en una sola función y reutilízala en `PlayButton.vue`, `ChannelPlayButton.vue`, `TVGuideView.vue`, `GuideProgramDetail.vue`, `SeriesDetailView.vue` y demás selectores que encuentres. El backend sigue siendo la autoridad aunque llegue un cliente desactualizado. Muestra los motivos en `PlayersView.vue` y el estado en `PlayerBar.vue`. Respeta el sistema de traducción de la aplicación, sin textos incrustados.
3. Al primer avance real de fotogramas, crea o actualiza **una** `PlaybackSession` con el `player_id` del Echo, el usuario original, la referencia y los metadatos. No guardes enlaces privados en `stream_url`. No modifiques los estados del resto de destinos. Evita que un `video_state=idle` del reproductor nativo de TECHO5 cierre una sesión web que sí está funcionando. Revisa `now_playing`, el historial, la reconciliación y `autoheal.py`.
4. `stop` y `_transport` deben consultar el tipo de sesión activa antes de usar `stop_video`, `pause_video` o `resume_video`. Solo para la web remota llama a los comandos de W4, con su id. Un control fallido debe dejar un error visible; el estado se confirma con telemetría. Volumen conserva su flujo actual. En la primera versión deshabilita `seek` remoto; su implementación externa actual puede parar y relanzar el medio, ocupando otra plaza. Añade búsqueda de posición en una fase posterior sobre la instancia actual solo para VOD compatible.
5. La página reporta `playing` cuando aumenta el número de fotogramas presentados en el vídeo visible. Usa `requestVideoFrameCallback` si está disponible, con alternativa verificable. Envía `waiting`, `paused`, `ended` y `error` explícitos y una señal de vida. Comparte el criterio con W. Si desaparece la página, usa parada explícita cuando sea posible y caducidad como respaldo. `pagehide` o `sendBeacon` solos no garantizan entrega. Informa de reproducción detenida aunque la liberación del proveedor aún esté pendiente.
6. Prueba con `ha.call_service` simulado y un proveedor falso que solo cuente aperturas y cierres. Simula selección, HA ocupado, rechazo de pantalla, navegador caído, evento tardío, reloj adelantado, conflicto de usuario y pérdida de red. Ninguna petición denegada debe abrir una reproducción.

## V5. Cierre fiable y proveedor real

Lee la guía P. El actual `POST /api/x-movistar/stop` ejecuta `close_all()`. **No lo conectes a la parada de un jugador.** La nueva ruta necesita que el proveedor permita liberar solo el recurso que abrió. Si ese contrato no está disponible, se queda en pruebas con simuladores y muestra pública.

1. Centraliza en `finish(launch_id, reason)` las salidas: cierre manual, gesto, alarma, final de vídeo, error de carga, error de licencia, caída de renderer, caducidad y apagado de VA. Debe ser idempotente y tolerar llamadas simultáneas. No detener B por una respuesta atrasada de A. No retener un bloqueo global durante una solicitud de red.
2. Marca `stopping`, bloquea nuevos inicios de esa orden, pide cerrar al cliente si procede, cancela sus tareas y llama a la liberación individual del recurso del proveedor. Si la pantalla o HA fallan, el cierre del proveedor debe seguir intentándose. Si el proveedor falla, devuelve el reloj igual. Invalida el acceso temporal y cualquier recurso de entrega asociado. Conserva un estado saneado para reintentar solo la limpieza propia cuando sea seguro.
3. Si `stop` gana la carrera mientras `resolve()` está pendiente y llega un recurso después, ciérralo inmediatamente. Si falla la operación después de reservar la plaza pero antes de entregar la descripción, la capa que la abrió debe compensar. Registra el estado en una transacción corta; prueba también cierre duplicado tras reinicio y las conexiones perdidas durante la autorización.
4. Reutiliza la reproducción autorizada y el contrato web existente. El servidor solo devuelve al cliente vinculado lo que corresponda a su orden. Mantén las comprobaciones de acceso y origen también en las peticiones de medios. Si el proveedor no admite esa combinación, propaga el rechazo con una explicación; no intentes sortearlo. El caso comercial necesita un mecanismo admitido por el proveedor. La demo de Google no acredita todos los servicios.
5. Adapta `vass/plugins.py:Registry` para la extensión P con el mismo aislamiento, validación y plazos del registro existente. En el cierre usa el proveedor que abrió la orden. Si se desactiva o recarga, impide nuevas aperturas y drena antes los recursos propios. Prueba tanto proveedores con extensión como proveedores antiguos que solo tienen `resolve`. No introduzcas una importación directa de `va_movistar` en `vass`.

## V6. Comandos y entrega

Nombres de pruebas **nuevas** sugeridos: `tests/test_webplayer.py`, `tests/test_webplayer_auth.py`, `tests/test_webplayer_lifecycle.py`, `web/tests/embedded.test.mjs`, `web/tests/player-routing.test.mjs`. Evita `pytest` sin fixtures de aislamiento y sin verificar previamente `tests/conftest.py`.

```sh
env -u VASS_DATA_DIR -u SUBCACHE -u VASS_HA_URL -u VASS_HA_TOKEN .venv/bin/python -m pytest -q tests/test_webplayer.py tests/test_webplayer_auth.py tests/test_webplayer_lifecycle.py
env -u VASS_DATA_DIR -u SUBCACHE -u VASS_HA_URL -u VASS_HA_TOKEN .venv/bin/python -m pytest -q tests/test_plugin_drm.py tests/test_plugin_relay.py tests/test_play_history.py tests/test_picker.py
env -u VASS_DATA_DIR -u SUBCACHE -u VASS_HA_URL -u VASS_HA_TOKEN .venv/bin/python -m pytest -q
npm --prefix web test
npm --prefix web run build
git diff --check
```

Haz una prueba real del HTML construido, rutas profundas, recursos, i18n y la SPA convencional. Si el entorno de laboratorio se publica en `:8099`, comprueba que `PORT=8099` y el puerto efectivo coincidan; en otro entorno usa su puerto real. No confundas el puerto HTTP de desarrollo con el origen HTTPS que necesita la pantalla. No copies credenciales ni reinicies la instancia compartida. El despliegue lo coordina la torre.

**Entrega:** PR pequeñas por V1, V2, V3–V4 y V5; enumera archivos nuevos, cambios de esquema, interruptor de desactivación, compatibilidad con versiones anteriores y pruebas reproducibles. Para revertir, impedir nuevos lanzamientos, finalizar solo las órdenes propias, comprobar plazas y devolver el flujo nativo apagando la opción. No borrar tablas, cuentas, contenido ni historial como parte del rollback. Ir a W5 solo con todos los requisitos cumplidos.
