# Notas de reproducción en el Panel (desde el firmware)

Hallazgos de la puesta en marcha del vídeo del Panel (2026-11-26, firmware fork
`adocampo/techo5-panel` rama `video` + `adocampo/techo5` rama `video`). El player «Panel»
ya subió solo a kind `techo5` — el upgrade por dispositivo funciona. Queda una cosa para el
lado VA (la sección 2), y una corrección histórica (la 1):

## 1. (Corregido 26/11 tarde) Los fallos a los 30 s no eran el transcode frío: era HTTP cleartext

La nota original culpaba al arranque en frío del transcode. Descartado: los `MediaPlayer
error (what 1)` a los 30 s exactos ocurrían porque el manifiesto del Panel tenía
`usesCleartextTraffic=false` y Android **bloqueaba la conexión del reproductor antes de
salir del dispositivo** (NuCachedSource2 reintentando 10×3 s, ni un paquete en el servidor).
Arreglado en el firmware (fork, rama `video`): cleartext permitido. Plex funcionaba porque
es https. El preheat sigue siendo buena idea de UX (arranque más rápido), pero no era la
causa y no es necesario para que el Panel reproduzca el `/transcode`.

## 2. El perfil techo5 no vale tal cual para el Panel: audio que Android no decoda

Direct-play de un remux MKV (Plex, *12 Monos*): **imagen perfecta, cero sonido, cero error**.
El `MediaPlayer` de Android no decodifica DTS/AC3 y no lo dice — simplemente calla. El Show
se come cualquier cosa porque lleva ffmpeg; el Panel depende del decodificador de Android
(API 29 en el Portal): vídeo h264/h265, audio **AAC/MP3** de calle; AC3/DTS no.

El perfil del player del Panel debería exigir audio decodificable para el directo
(vídeo h264/hevc + audio aac/mp3 → directo; cualquier otra cosa → transcode a
h264+aac+TS, que ya se ha verificado que el Panel reproduce de maravilla). Sin esto,
el auto-remedio no puede ayudar: no hay error que leer.

## 3. Renombrar/reparear deja `volume_entity` señalando a un dispositivo muerto

El Panel se renombró (y luego se volvió a emparejar, con lo que cambió de id de dispositivo:
`techo5_panel_540a85` → `techo5_panel_087f22`). El upgrade `ha`→`techo5` funcionó por la red de
seguridad del token (`by_token`, slug «panel» sobrevive en el entity_id viejo), y `cfg.update`
actualizó servicios y sensores — pero **no** `media_player_entity`/`volume_entity`: `_shows` los
busca por `startswith("media_player.<slug>")` y el media_player conserva el prefijo viejo
(`techo5_panel_…`, no `panel…`), así que el candidato no los llevaba y se quedaron apuntando a
la entidad del dispositivo viejo (`…540a85`, ya `unavailable`). Resultado: el slider de volumen
de la web no controlaba nada.

Sugerencia para hadiscover: al subir un player a techo5 (sobre todo por `by_token`), recasar
`media_player_entity`/`volume_entity` **por dispositivo** (`ent_dev`) o por el slug nuevo, y
descartar candidatos cuyo estado sea `unavailable`. El firmware no puede ayudar aquí: la
entidad muerta y la viva son registros distintos en HA.

Entretanto el config del player «Panel» se ha corregido a mano en la BD (26/11):
`media_player_entity`/`volume_entity` → `media_player.techo5_panel_087f22`, `volume_state` →
`…_speaker`. Verificado: `volume_set` mueve el volumen real de Android.

## Contrato verificado desde el firmware

- `play_video` con URL de transcode TS y directa MP4: apertura, `loading`→`playing`,
  `video pos` cada 5 s, `ended`, `error` con texto legible.
- `video_error` con texto para el auto-remedio: «Android cannot decode it (what 1)»,
  «the stream could not be read», «the app did not answer».
- Pausa/reanuda/stop desde HA; resync tras reconexión del ctl.
