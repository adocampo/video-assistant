# transcode-proxy

Módulo 1 del Video Assistant: HTTP → ffmpeg → H.264/AAC/720p con audio por
idioma y subtítulos quemados. Python stdlib + ffmpeg, sin dependencias.

- Diseño y decisiones: [`../docs/architecture.md`](../docs/architecture.md)
- Despliegue y troubleshooting: [`../docs/operations.md`](../docs/operations.md)
- Contexto Plex (por qué existe esto): [`../docs/plex-api.md`](../docs/plex-api.md)

```bash
docker compose up -d --build        # ⚠️ --build siempre tras tocar app.py
curl localhost:8098/health
```

Ficheros: `app.py` (todo el servicio), `Dockerfile` (python:3.12-slim + ffmpeg +
fonts), `docker-compose.yml` (plantilla para `samael:/data/.docker/transcode-proxy`,
con los mounts espejo de Plex y `./subcache` para la caché de subtítulos).
