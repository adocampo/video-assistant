# Video Assistant

> **Music Assistant es a la música lo que Video Assistant quiere ser al vídeo.**
>
> **Estado: v0.1 en producción** (desde 2026-11-17). El primer módulo —el proxy de
> transcode— vive funcionando en `samael:8098` y ya se usa por voz desde el Echo
> Show del despacho. Esto no es un boceto: hay código desplegado y en uso.

Un agregador de vídeo con **perfiles de reproductor**: conoce qué traga cada
pantalla y prepara el stream a medida por servidor (audio por idioma, subtítulos
quemados, códec y resolución compatibles) antes de que el reproductor vea nada.

## Qué hay hoy (v0.1)

```
voz / HA script ──► Plex API ──► transcode-proxy (samael:8098) ──► TECHO5 Show
                                   ffmpeg + NVENC/NVDEC (T400)
                                   audio por idioma · subs quemados · 720p H.264
```

- **`transcode-proxy/`** — el servicio (python stdlib + ffmpeg, sin deps).
  Desplegado en `samael:/data/.docker/transcode-proxy` (docker compose, red host,
  GPU reservada). Fuente de verdad: **esta carpeta** (antes vivió en
  techo5-project; mudada el 2026-11-17).
- **Integración HA** — `script.plex_a_despacho` (repo `home-assistant`,
  `config/scripts.yaml`): elige peli de Plex (directa o vía proxy) y la manda al
  Show. Expuesto a Assist: se usa por voz con Mephisto.
- **Verificado en vivo**: HEVC+Opus con subs es quemados, V.O. subtitulada,
  cambio de pista de audio en caliente, caché de subs, NVENC a varias sesiones.

## Uso rápido

```bash
# salud del proxy (GPU, sesiones activas)
curl http://192.168.1.100:8098/health

# transcode manual (src = URL Plex del part con token; item = ratingKey)
curl -D- -o peli.ts "http://192.168.1.100:8098/transcode?src=<url-encoded-plex-url>&item=<ratingKey>&audio=es&subs=es"

# por voz, al Show:
#   «pon en el despacho la última de documentales»
#   «pon Supergirl en el despacho con subtítulos en español»
#   «pon Criaturas luminosas en el despacho»
```

Endpoints, parámetros y respuestas: [`docs/architecture.md`](docs/architecture.md).

## Estructura

```
video-assistant/
├── README.md                 ← estás aquí
├── transcode-proxy/          ← el servicio (app.py, Dockerfile, docker-compose.yml)
└── docs/
    ├── architecture.md       ← endpoints, diseño, decisiones técnicas
    ├── plex-api.md           ← todo lo que duele de la API de Plex 1.43 (lecciones duras)
    ├── ha-integration.md     ← script.plex_a_despacho, Assist/Mephisto, rarezas HA 2026.x
    ├── operations.md         ← despliegue en samael, caché, troubleshooting, incidente OOM
    └── roadmap.md            ← fases pendientes (B dashcast, D YouTube) y v0.2/v1.0
```

## El concepto completo (hacia dónde va)

Las tres capas de Music Assistant, traducidas a vídeo:

| Capa | Estado | Qué |
|---|---|---|
| **Proveedores** | 🟡 solo Plex | Plex API ✅ · Jellyfin · ficheros/LAN · YouTube (yt-dlp) · Twitch |
| **Catálogo** | 🟡 básico | búsqueda por librería en el script HA → `/search` unificado |
| **Perfil reproductor** | ✅ | TECHO5 Show (h264/aac/720p/subs quemados) → más perfiles (DMR, tvOS…) |
| **Superficie HA** | ✅ script+voz | → integración custom con `media_source` propio (aparecería en el Media browser como MA) |

**Muros conocidos** (no hay plan de saltarlos): DRM de Netflix/Disney/HBO
(Widevine, imposible); YouTube/Twitch vía yt-dlp es carrera de mantenimiento;
subtítulos PGS (bitmap) no se queman, solo texto.

## Hardware del entorno (samael)

- Xeon E3-1230 v2 (8 hilos), **16 GB RAM (justo de verdad — ver operations.md)**,
  RAID5 4×16 TB (~243 MB/s), NVIDIA **T400 4 GB** (NVENC h264; NVDEC HEVC/VP9,
  **sin AV1 decode** → AV1 va por CPU con dav1d).
- Plex en `:32400`, media en `/data/files/*`, token en el `secrets.yaml` de HA
  (`plex_token_despacho`).
- El reproductor de referencia: Echo Show 5 con [TECHO5](../techo5-project/) en
  el despacho (`192.168.1.104`).
