# transcode-proxy

Module 1 of Video Assistant: HTTP → ffmpeg → H.264/AAC/720p with audio by
language and burned-in subtitles. Python stdlib + ffmpeg, no dependencies.

- Design and decisions: [`../docs/architecture.md`](../docs/architecture.md)
- Plex context (why this exists): [`../docs/plex-api.md`](../docs/plex-api.md)

```bash
docker compose up -d --build        # ⚠️ always --build after touching app.py
curl localhost:8098/health
```

Files: `app.py` (the whole service), `Dockerfile` (python:3.12-slim + ffmpeg +
fonts), `docker-compose.yml` (example with mirrored Plex mounts and
`./subcache` for the subtitle cache).
