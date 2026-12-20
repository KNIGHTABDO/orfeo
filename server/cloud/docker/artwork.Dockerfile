FROM node:22-slim

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg python3 python3-pil ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY server/orfeo-artwork /app

EXPOSE 4535
CMD ["node", "/app/bin/orfeo-artwork.mjs"]
