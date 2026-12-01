FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core fontconfig \
 && rm -rf /var/lib/apt/lists/*
COPY app.py /app/app.py
ENV PORT=8098
EXPOSE 8098
CMD ["python3", "/app/app.py"]
