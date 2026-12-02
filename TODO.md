# Pendientes

## Panel (TECHO5 / Facebook Portal) — EN CURSO
- La firmware actual no trae el componente de vídeo ESPHome (ni acciones
  `panel_*_video` ni sensores), y `update…_firmware` dice que no hay update:
  la build del Portal no tiene vídeo. MA solo sabe mandar URLs como radio
  (audio → pantalla «Reproduciendo DLNA»), nunca `videoItem`.
- Plan: cliente DLNA directo en VASS (SOAP SetAVTransportURI con DIDL
  videoItem + Play/Stop/Pause/GetPositionInfo sobre el renderer del Panel).
  Ventaja extra: GetPositionInfo da progreso real para la barra web.
  Falta: IP del renderer (el sensor IP del firmware viene vacío; HA no
  expone SSDP por REST; multicast roto en malevolo). Pedida al usuario.
- Nota MA: `media_player.play_media` con `media_content_type: video/mp4` lo
  rechaza MA (500); con `video` funciona (ya reintentado en playback.py).

## Reproductor Salón (Echo Show 5)
- HECHO: le faltaban los sensores de vídeo en la config (state/title/error
  → sensor.salon_echo_show_5_2nd_gen_video_*). Con eso la barra web verá
  progreso y título al reproducir vía ESPHome.
- Pendiente: el icono de mute del popup de volumen sale silenciado en el
  Salón aunque no lo esté (la entity de volumen no reporta is_volume_muted).
- Ojo: si algo se reproduce «por MA» (radio) en vez de por el reproductor de
  vídeo del firmware, VASS no puede ni verlo ni mandarle transporte.

## Firmware ESPHome (deuda del rebranding)
- El firmware debe adoptar la action `set_vass_config` (antes `set_va_config`)
  o el auto-provisioning del picker (vasspick) queda en manual.
