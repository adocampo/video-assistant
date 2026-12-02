# --- frontend: SPA Vue → vass/static ---
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# --- servidor: FastAPI + ffmpeg (igual base que el transcode-proxy v0.1) ---
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core fontconfig \
    nfs-common cifs-utils \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml ./
COPY vass/ ./vass/
COPY --from=web /web/dist ./vass/static
RUN pip install --no-cache-dir .
ENV PORT=8098
EXPOSE 8098
CMD ["python", "-m", "vass"]
