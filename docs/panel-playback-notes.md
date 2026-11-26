# Notas de reproducción en el Panel (desde el firmware)

Hallazgos de la puesta en marcha del vídeo del Panel (2026-11-26, firmware fork
`adocampo/techo5-panel` rama `video` + `adocampo/techo5` rama `video`). El player «Panel»
ya subió solo a kind `techo5` — el upgrade por dispositivo funciona. Dos cosas que necesita
el lado VA; la segunda es la que más muerde:

## 1. El arranque en frío del transcode mata la reproducción (MediaPlayer ~30 s)

Medido: *12 Monos* con `/transcode` recién nacido (VA recién reiniciado) no dio ni un byte
en 30 s → `MediaPlayer error (what 1)` en el Panel, sesión cerrada. Minutos después, la
misma URL servía 40 MB de TS en 20 s sin despeinarse. El `MediaPlayer` del Panel abandona
si el servidor tarda en dar los primeros bytes; el Show con ffmpeg es más paciente.

Opciones del lado VA (la primera existe ya en la casa):

- **Preheat antes de llamar a `play_video`**: calentar el transcode (`preheat_items`) y solo
  entonces lanzar; con el worker caliente la latencia de primeros bytes es de un par de s.
- O fiarse del auto-remedio: el primer intento falla con `video_error` fresco y el reintento
  (ya caliente) funciona. Feo para el usuario, pero funciona.

## 2. El perfil techo5 no vale tal cual para el Panel: audio que Android no decoda

Direct-play de un remux MKV (Plex, *12 Monos*): **imagen perfecta, cero sonido, cero error**.
El `MediaPlayer` de Android no decodifica DTS/AC3 y no lo dice — simplemente calla. El Show
se come cualquier cosa porque lleva ffmpeg; el Panel depende del decodificador de Android
(API 29 en el Portal): vídeo h264/h265, audio **AAC/MP3** de calle; AC3/DTS no.

El perfil del player del Panel debería exigir audio decodificable para el directo
(vídeo h264/hevc + audio aac/mp3 → directo; cualquier otra cosa → transcode a
h264+aac+TS, que ya se ha verificado que el Panel reproduce de maravilla). Sin esto,
el auto-remedio no puede ayudar: no hay error que leer.

## Contrato verificado desde el firmware

- `play_video` con URL de transcode TS y directa MP4: apertura, `loading`→`playing`,
  `video pos` cada 5 s, `ended`, `error` con texto legible.
- `video_error` con texto para el auto-remedio: «Android cannot decode it (what 1)»,
  «the stream could not be read», «the app did not answer».
- Pausa/reanuda/stop desde HA; resync tras reconexión del ctl.
