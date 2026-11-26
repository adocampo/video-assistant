# Plan: hadiscover debe seguir los renombrados y mejorar a techo5 por dispositivo

> Encargo del lado del firmware (techo5-panel, `docs/video-plan.md`) al agente que mantiene VA.
> Contexto: el build `panel` de echod va a exponer `play_video` y los sensores de vídeo (F1),
> y el barrido de descubrimiento tiene que absorber ese cambio sin crear duplicados.

## El caso real que lo dispara

El Portal del salón se re-emparejó en HA y se renombró a **«Panel»**. Pasos que ocurrieron y
lo que revela `hadiscover`:

- El `entity_id` del media_player **no cambió** (`media_player.techo5_panel_540a85`: lo fijó el
  título de la config entry al crearla; renombrar después solo cambia el `friendly_name`).
- Los **servicios esphome** sí siguen el título actual: tras el renombrado serán
  `esphome.panel_play_video`, y los sensores nuevos que traiga el firmware saldrán como
  `sensor.panel_video_state` (se crean con el título de hoy).
- El player descubierto en VA (BD, player 3) conserva `name="TECHO5 Panel 540A85"` para siempre,
  y cuando el firmware empiece a exponer `panel_play_video` **no habrá mejora in situ**: el
  candidato techo5 se llamará «panel» y no coincidirá con el viejo → player duplicado.

## Problema 1 — el nombre nunca se refresca

`discover()` (`hadiscover.py:148`) añade y mejora, pero nunca toca el `name` de un player
existente. Si el usuario renombra el aparato en HA, VA se queda con el nombre viejo.

Propuesta:

- Guardar en `config_json` el nombre que dio el último barrido (`"ha_name"`).
- En cada barrido, si el candidato difiere y `Player.name` sigue igual al `ha_name` registrado
  (es decir, el usuario **no** lo personalizó en VA), renombrar el player.
- Si el usuario lo renombró en VA, respetarlo para siempre (name ≠ ha_name → no tocar).

## Problema 2 — la mejora ha→techo5 casa por nombre (`hadiscover.py:165-166`)

`old = by_name.get(cand["name"])`: si el aparato se renombró entre descubrirse como `ha` y
empezar a exponer `*_play_video`, los nombres no cuadran y se crea un duplicado en vez de
subir el existente. Es exactamente lo que pasará con el Panel renombrado.

Propuesta: casar también **por identidad de dispositivo**, no solo por nombre. Opciones, de
barata a correcta:

a) **Prefijo de entidad**: subir el `ha` viejo si su `media_player_entity` empieza por
   `media_player.<slug>` *o* el slug del candidato aparece en el `entity_id` viejo
   (`panel` ⊂ `techo5_panel_540a85`). Simple, pero con falsos positivos posibles
   (slug corto tipo `tv`); exigir que el candidato sea techo5 y haya un solo candidato
   que casa.
b) **Registro de entidades**: `GET /api/config/entity_registry/list` da `entity_id → device_id`;
   con `GET /api/device_registry` se agrupa por aparato. Es el match honesto (dos entidades,
   mismo dispositivo), a cambio de una llamada más por barrido (barato: ya se piden states
   y services cada 120 s).

Decisión libre del agente; con (b) resuelto, (a) sobra. Lo que no vale es dejar el match por
nombre a secas.

## Problema 3 — el nombre del candidato techo5 cae al slug pelado

`_shows()` (`hadiscover.py:112-114`) nombra por el `friendly_name` de la `volume_entity`, y si
no hay media_player que casa con el slug (justo el caso renombrado), cae al slug en minúsculas
(«panel»). Menor, pero feo. Ideas: probar también con el `friendly_name` de los sensores de
vídeo (recortando el sufijo `_video_state`), o con el nombre del dispositivo del registro (si
se implementa la opción b del problema 2, sale gratis).

## Problema 4 — la mejora puede subir un techo5 a medias

`cfg.update(cand["config"])` conserva las claves viejas que el candidato no trae (lo cual es
**bien** para `volume_entity`: la vieja sigue siendo válida). Pero si el candidato aún no ve
`state_sensor` (los sensores de vídeo no existen hasta que el firmware nuevo arranca una vez),
el upgrade deja un kind `techo5` sin seguimiento de sesión. Proponemos: solo mejorar cuando el
candidato traiga al menos `play_service` **y** `state_sensor`; si no, esperar al siguiente
barrido (llegará en ≤120 s).

## Criterios de aceptación

1. Renombrar un aparato en HA → el player de VA sigue el nombre en el siguiente barrido
   (≤120 s), salvo que el usuario lo hubiera renombrado en VA.
2. Un player `ha` de un aparato renombrado se mejora **in situ** a `techo5` cuando aparecen
   los servicios, sin duplicados (caso Panel: «TECHO5 Panel 540A85» → «Panel», kind techo5,
   con `esphome.panel_*` y `sensor.panel_video_*`).
3. Sin regresiones: dismiss sigue respetando los borrados; el Despacho (que ya se mejoró por
   nombre) no se ve afectado; los players `ha` genéricos (TVs, Plex clients excluidos) igual.
4. Prueba viva tras la F1 del panel: en cuanto el Portal corra el fork con vídeo, el player
   del Panel queda kind `techo5` y VA reproduce sin tocar la BD a mano.

## Referencias

- `va/hadiscover.py`: `discover()`, `_shows()`, `_media_players()`, `_referenced()`, `dismiss()`.
- `va/players.py`: `PROFILES["techo5"]` (lo que hereda un player al subir de categoría).
- `techo5-panel` (fork `adocampo/techo5-panel`), `docs/video-plan.md` §4–§8: el contrato de
  firmware (acciones, sensores, `video_state` idle|loading|playing|paused, `video_error`).
- Estado actual de la BD: player 3 `ha` con `media_player_entity=media_player.techo5_panel_540a85`.
