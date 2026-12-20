FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/root/.local/bin:$PATH"

RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg git curl ca-certificates nodejs libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv \
    && uv pip install --system --no-cache \
      torch torchaudio --index-url https://download.pytorch.org/whl/cpu \
    && uv pip install --system --no-cache \
      "git+https://github.com/CPJKU/beat_this" \
      librosa soundfile soxr numpy scipy shazamio mutagen yt-dlp bgutil-ytdlp-pot-provider

WORKDIR /app
COPY server/automix/automix /app/automix

EXPOSE 4534
CMD ["python", "-m", "automix.service"]
