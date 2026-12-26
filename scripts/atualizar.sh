#!/usr/bin/env bash
# Atualiza o yt-dlp (o Instagram muda com frequência). Os projetos são mantidos.
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose build --build-arg YTDLP_REFRESH="$(date +%s)" trocafundo
docker compose up -d
