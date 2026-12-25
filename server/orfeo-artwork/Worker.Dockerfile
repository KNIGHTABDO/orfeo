FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates chromium ffmpeg fonts-liberation rustc gcc libc6-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /engine/native
COPY native/ ./
COPY render/scene.html ../render/scene.html
RUN npm ci --no-audit --no-fund && npm run build && chown node:node .work
USER node
ENV CHROME=/usr/bin/chromium ORFEO_CODEC=cpu
ENTRYPOINT ["node","cli.mjs"]
