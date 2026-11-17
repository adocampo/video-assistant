# Operaciones (samael)

## Despliegue / actualización

El servicio vive en `samael:/data/.docker/transcode-proxy/` (docker compose,
patrón de la casa: red host + GPU reservada + restart always).

```bash
# desde la máquina de desarrollo:
scp transcode-proxy/{app.py,Dockerfile,docker-compose.yml} \
    root@192.168.1.100:/data/.docker/transcode-proxy/
ssh root@192.168.1.100 'cd /data/.docker/transcode-proxy && docker compose up -d --build'
#                ⚠️ SIEMPRE --build: la imagen hace COPY app.py; sin --build
#                   sigues corriendo código viejo y culparás a Plex de tus bugs
```

Verificar:

```bash
curl http://192.168.1.100:8098/health     # ok, gpu.nvenc=true, sessions
docker logs --tail 50 transcode-proxy     # incluye stderr de cada ffmpeg
```

Prueba de humo end-to-end (peli HEVC conocida, «Sentido y sensibilidad»):

```bash
PT=$(grep plex_token_despacho /data/.docker/home-assistant/config/secrets.yaml | awk '{print $2}')
python3 -c "from urllib.parse import quote; print('http://192.168.1.100:8098/transcode?src='+quote('http://192.168.1.100:32400/library/parts/139054/1793988004/file.mkv?X-Plex-Token=$PT', safe='')+'&item=72856&audio=es&subs=es')" > /tmp/u
ffprobe -v error -show_entries stream=codec_type,codec_name,width,height -of csv "$(cat /tmp/u)"
# esperado: h264,1330,720 + aac
```

## Caché de subtítulos

`/data/.docker/transcode-proxy/subcache/<streamID>.srt`. Borrar es siempre
seguro (se regenera bajo demanda). Si un SRT sale mal (subtítulo equivocado,
vacío), bórralo y vuelve a pedir la peli.

Para pre-calentar (idea pendiente, ver roadmap): cron que pida `/transcode` de
las últimas añadidas con `subs=es` y descarte la salida.

## Hardware y límites

- **NVIDIA T400 4 GB** (Turing): NVENC h264 sin problema para varias sesiones
  720p; NVDEC decodifica AVC/HEVC 8-10bit/VP9; **AV1 no** → CPU (`dav1d`) con
  el Xeon E3-1230 v2, justo pero viable a 720p.
- RAID5 4×16 TB ~243 MB/s secuencial. Una extracción de subs (lectura completa
  del MKV, ~20 s por 4 GB) compite con Plex/HA por el disco — de ahí que sea
  background y no bloqueante.
- **16 GB de RAM: el punto flojo real.** Ver incidente abajo.

## Incidente 2026-11-17 — OOM thrashing de samael (para reconocer el patrón)

Síntomas: HA deja de responder (HTTP 000), SSH conecta TCP pero muere en
*banner exchange*, ping OK, load average **401** y subiendo, procesos en estado
D sobre `md127`/xfs, `kcompactd` al 90%.

Diagnóstico: `free` → RAM 14.5/15.8 GB, **swap 4 GB al 100%**, `Committed_AS`
~53 GB. No fue el proxy (17 MB + ~50 MB por ffmpeg): era presión de memoria
acumulada de 5.5 días de uptime con ~25 servicios — los mayores: **VM libvirt
`haos` (3.1 GB — cuestionable: hay un HA en contenedor además)**, Frigate
(2.1 GB), HA contenedor (~0.8 GB), immich (~1 GB), dispatcharr/dotnet (0.5 GB,
recién instalado), postgres, *arrs… La gota: transcode + extracción de subs
subiendo el disco mientras Plex consultaba su DB → timeouts en cadena.

Lecciones:
- Load 401 con ping OK = userspace asfixiado, no red ni (necesariamente) disco.
- `uptime` + `free` + `ps -eo pid,rss,comm --sort=-rss` nada más entrar.
- Recuperó solo al bajar los ffmpeg; no hizo falta reset.

Pendientes recomendados (con aprobación del usuario):
1. Decidir si la VM `haos` de libvirt sigue siendo necesaria (−3.1 GB gratis).
2. `mem_limit`/`deploy.resources.limits` en los composes grandes para que un
   OOM mate un contenedor y no la máquina (¡la caldera vive en HA!).
3. Ampliación de RAM (32 GB mínimo) cuando toque.

## Troubleshooting rápido

| Síntoma | Causa probable | Acción |
|---|---|---|
| Show `video_error = "Error opening input files: Operation timed out"` | proxy tardando >15 s (subs sin caché bloqueando — arreglado v1; o Plex saturado) | `docker logs transcode-proxy`; reintentar |
| `502 {"error":"...401..."}` del proxy | token Plex malo/URL con doble `?` | probar `/library/metadata/<rk>?includeDetails=1&X-Plex-Token=` a mano |
| `502 ... "fallo extrayendo subs"` | subtítulo corrupto o fichero no montado | comprobar `docker exec transcode-proxy ls <ruta file>` |
| Script HA 500 | template Jinja roto | `grep plex_a_despacho home-assistant.log` en el host |
| Script 400/404 tras deploy | HA aún calentando | esperar 15-20 s y reintentar |
| `X-Audio-Matched: 0` | la peli no tiene ese idioma | comportamiento esperado (cae a defecto) |
| Nada suena y no hay error | master switch de vídeo OFF | `switch.despacho_despacho_video` ON |
| Plex no aparece en Media browser de HA | la integración core no registra media_source; DLNA imposible (UDP 1900 de HA) | no es un bug, es el diseño — ver plex-api.md |

## Logs y estado

```bash
docker logs -f transcode-proxy                      # requests + stderr ffmpeg + errores
curl -s http://192.168.1.100:8098/health            # sesiones y GPU
# estado del Show (REST HA):
sensor.despacho_despacho_video_state|title|error, switch.despacho_despacho_video
# trazas del script: websocket trace/list|get (item_id="plex_a_despacho")
```
