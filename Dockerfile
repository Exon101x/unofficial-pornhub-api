FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /srv/app

# ffmpeg remuxes HLS playlists when the CDN rejects the progressive
# URL (see pornhubdl/hls.py); without it /api/stream can only pipe mp4.
# Note: base image tag and apt ffmpeg are not digest/version pinned;
# direct Python dependencies are exact-pinned in requirements.txt.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pornhubdl ./pornhubdl

RUN useradd --create-home appuser
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('PORT', '8000')}/health\", timeout=4)"

CMD ["python", "-m", "pornhubdl.cli", "serve"]
