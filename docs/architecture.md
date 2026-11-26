# Arquitectura del transcode-proxy (v0.1)

## Qué es

Un HTTP server en Python **stdlib puro** (sin dependencias, ni pip) que orquesta
`ffmpeg` para servir vídeo de Plex adaptado a reproductores con capacidades
mínimas. Cada petición `/transcode` monta un pipeline:

```
Plex (direct stream o fichero local) ─► ffmpeg ─► MPEG-TS por pipe ─► reproductor
        decodificación NVDEC (o CPU)   ├─ elige pista de audio por idioma
        quemado de subtítulos          ├─ descarga y quema subs de texto
        codificación NVENC h264        └─ escala a maxh si hace falta
```

## Endpoints

### `GET /transcode`

| Parámetro | Req | Descripción |
|---|---|---|
| `src` | sí | URL Plex del part **con token**: `http://host:32400/library/parts/<partID>/<ts>/file.mkv?X-Plex-Token=...` |
| `item` | sí | `ratingKey` del item de Plex (de ahí salen los streams; ver plex-api.md) |
| `audio` | no | Idioma de pista: `es`, `en`, `ja`, `fr`, `de`, `it`, `pt`, `ca`. Vacío = pista por defecto del archivo |
| `subs` | no | Idioma de subtítulos a quemar (mismos códigos). Vacío = sin subs |
| `fmt` | no | `ts` (default, MPEG-TS) o `mp4` (fragmented MP4) |
| `maxh` | no | Altura máx. (default 720). Solo escala hacia abajo |

Cabeceras de respuesta útiles:

- `X-Audio-Lang`: idioma de la pista finalmente elegida
- `X-Audio-Matched`: `1` si hubo coincidencia con lo pedido, `0` si cayó a defecto
- `X-Subs`: `1` quemados · `pending` (en extracción, esta vez sin subs) · `0` no hay

Errores antes de enviar cabeceras → `502` con JSON `{"error": ...}`.

### `GET /health`

`{"ok": true, "gpu": {"nvenc": bool, "note": str}, "sessions": N}`. El test de
GPU se hace una vez al arrancar (encode de 0.1 s de vídeo sintético con
`h264_nvenc`).

## Decisiones de diseño (y por qué)

**MPEG-TS por defecto.** El reproductor TECHO5 acepta MP4/MKV/TS/HLS; TS es lo
único que se puede emitir por pipe sin contenedor «buscando el moov» ni
fragmentación, y el player lo digiere sin buffering raro. `fmt=mp4` existe por
si algún reproductor lo prefiere (fMP4 con `frag_keyframe+empty_moov`).

**Lectura local del fichero cuando es posible.** El contenedor replica los
mounts de medios de Plex (solo-lectura), así que el campo `file` que devuelve la
API de Plex es una ruta válida dentro del proxy. Ventajas: sin token en la línea
de ffmpeg, sin round-trip HTTP a Plex, y la extracción de subs va a velocidad de
disco (~243 MB/s en el RAID). Si el fichero no está montado, se cae a la URL
`src` por HTTP sin problema.

**Subtítulos: extracción local + caché, nunca bloquear el stream.** El endpoint
de conversión de Plex está muerto (501, ver plex-api.md), así que los subs se
extraen del propio MKV con `ffmpeg -map 0:<index> -c:s srt -f srt`. Eso implica
lectura completa del fichero (~20 s en un RAID para 4 GB) — y el player del Show
abandona si no recibe datos en ~15 s. Por tanto:

1. ¿Está en caché (`subcache/<streamID>.srt`)? → se quema y ya.
2. ¿No está? → se lanza la extracción en un **hilo en background** y esta
   reproducción sale **sin subs** (`X-Subs: pending`). La siguiente, instantánea.
   (Alternativa descartada: bloquear hasta extraer = timeout del player.)

**`pick_sub` prefiere subtítulo completo sobre `forced`.** Los forzados solo
traen textos en pantalla; si se eligen, el usuario cree que los subs «van mal».
(Pillado con Supergirl: el primer SRT es «Castellano Forzado».)

**Selección de audio con fallbacks.** Coincidencia de idioma
(`languageCode` ISO-639-2 o `languageTag` ISO-639-1) → pista `selected` →
pista `default` → primera. Nunca falla por idioma ausente: `X-Audio-Matched: 0`
lo dice, pero reproduce.

**NVENC con fallback a CPU.** Al arrancar se prueba `h264_nvenc`; si no hay GPU
o driver, todo el mundo va con `libx264 -preset veryfast`. Parámetros GPU:
`-hwaccel cuda` (decodificación, auto-download a RAM para poder usar el filtro
`subtitles`), `h264_nvenc -preset p4 -rc vbr -b:v 2500k -maxrate 2500k
-bufsize 6000k -g 50`. Con la T400 esto es holgado para varias sesiones 720p.

**Vida de la sesión ligada a la conexión.** El reproductor para = socket cerrado
= `BrokenPipeError` en el write loop = `proc.kill()` del ffmpeg. No hay API de
cese. Límite `MAX_SESSIONS=4` (devuelve 502 «proxy saturado» al excederse).

**Sin estado más allá de la caché.** `subcache/` es el único estado en disco
(volume en el host). Se puede borrar sin más: se regenera.

## Variables de entorno

| Var | Default | |
|---|---|---|
| `PORT` | 8098 | (8097 está ocupado por Music Assistant en samael) |
| `MAXH` | 720 | altura por defecto |
| `VB` | 2500k | bitrate de vídeo |
| `MAX_SESSIONS` | 4 | concurrencia |
| `SUBCACHE` | /subcache | ruta de caché de subs |

## Decisión de directo, auto-remedio y minas (por qué «antes se veía y ahora no»)

La promesa: **cualquier vídeo se ve en cualquier aparato**. Los ajustes por
reproductor (calidad, canales) afinan; nunca condicionan que se vea. Para
cumplirla hay tres capas, y ninguna depende de ajustes por película:

1. **Decisión de directo con contenedor, bit-depth y minas.** No basta con
   que el aparato decodifique los códecs: tiene que saber DESMONTAR el
   contenedor. Un Xvid+AC-3 dentro de un AVI pasaba el filtro de códecs del
   Show (mpeg4 y ac3 están en su lista) y moría en el aparato con «invalid
   data found when processing input» o «there is no video in it» — el
   reproductor TECHO5 solo desmonta MP4/MKV/TS. Cada perfil declara ahora
   `direct_containers` (y el navegador los suyos: Chrome tampoco desmonta
   AVI); un contenedor desconocido o ausente de la lista NUNCA va en directo.
   Igual para bit-depth: un h264 de 10 bits (high10) tampoco pasa. La ruta
   normalizada es la base garantizada: **h264 + AAC + MPEG-TS** para aparatos
   (`/files/?stream=va&fmt=ts` o `/transcode`), fMP4 para el navegador. Si
   ffprobe no puede sondear el fichero (NFS caído, formato exótico), un
   aparato externo tampoco juega a la ruleta: va normalizado.

2. **Auto-remedio (`va/autoheal.py`).** Los heurísticos fallan; el red de
   seguridad no. El Show deja en su `error_sensor` de HA el motivo del
   rechazo; el latido de `watch` (20 s) mira las sesiones vivas y si una en
   directo estrena error —o nunca llegó a reproducir y hay error— relanza la
   MISMA sesión ya normalizada (`force_proxy` en Plex, `stream=va` en
   ficheros, horno `venc=1` en VOD de Dispatcharr). El sensor de error es
   pegajoso y repite texto: el disparo exige error fresco (`last_updated`
   posterior al arranque) o que el aparato nunca entrara en juego, para no
   relanzar vídeos que el usuario paró a mano. Una reparación por sesión:
   si el remedio también falla, el error se ve y ya.

3. **Minas aprendidas (`va/landmines.py`).** Cada fallo remediado apunta la
   combinación (kind de aparato + contenedor[+códec]) en KV; la próxima vez
   esa combinación nace directamente normalizada y el aparato no pasa por el
   error ni una vez. Un contenedor entero solo se quema tras fallar dos
   códecs distintos dentro de él (una peli HEVC en MKV no envenena todos los
   MKV). Se borra quitando la clave `landmines` de la BD.

## Límites conocidos

- **PGS no se quema** (subtítulos bitmap de Blu-ray): solo texto
  (`subrip/srt/ass/webvtt/mov_text`).
- **AV1**: Turing no lo decodifica por hardware → CPU (`dav1d`); 720p sale justo.
- **Sin API de catálogo** (eso es v0.2): el proxy es «un item, un stream».
- El `src` viaja con el token en la query (sin codificar — tokens de Plex son
  `[A-Za-z0-9_-]`, seguro para parseo con `parse_qs`). Solo LAN, sin auth propia.
- Si el cliente se desconecta durante la extracción en background, esta termina
  igual (y cachea) — es comportamiento deseado.

## Multiplexado de canales de TV (Dispatcharr)

Medido empíricamente (2026-11-21): **Dispatcharr ya multiplexa** — N clientes
que piden el mismo canal comparten **una sola** conexión al proveedor IPTV
(netstat dentro de gluetun-dispatcharr: 4 consumidores → 1 conexión
ESTABLISHED al proveedor; 2 canales distintos → 2). Es su comportamiento de
fábrica, no hace falta tee alguno en VA.

Consecuencias prácticas con los 3 streams contratados:

- Un canal de VA puede verse en N dispositivos (navegadores, Show): todos
  los relays `/play/darr/{src}/{uuid}` de ese canal se alimentan de un único
  stream del proveedor.
- Cada navegador abre su propio relay + ffmpeg (`-c:v copy -af aresample`
  para Web; transcode `vh=` para Show): CPU de malevolo ~1 hilo por
  consumidor en modo copy, despreciable.
- El estado del reproductor Web vive en el navegador (reactivo local de
  `webplayer.js`): dos navegadores reproducen canales distintos de forma
  independiente sin coordinación del servidor.
- Ojo: otros consumidores directos del proveedor (Plex, apps) cuentan cada
  uno lo suyo; lo que no suma es el abanico de VA sobre un mismo canal.
