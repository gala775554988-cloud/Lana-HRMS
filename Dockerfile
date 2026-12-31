FROM python:3.12-alpine@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MADAR_HOST=0.0.0.0 MADAR_DB=/data/madar.db MADAR_SECURE_COOKIE=1 PORT=8080
WORKDIR /app
COPY requirements.txt .
RUN apk --no-cache upgrade && pip install --no-cache-dir -r requirements.txt && addgroup -g 10001 madar && adduser -u 10001 -G madar -D -H madar && mkdir /data && chown madar:madar /data
COPY *.py index.html ./
COPY static/ ./static/
COPY evidence/source-manifest.json ./evidence/source-manifest.json
COPY scripts/ ./scripts/
RUN chmod -R a+rX /app
USER madar
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python", "-c", "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/healthz',timeout=3)"]
CMD ["python", "server.py"]
