FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates python3 python3-venv ffmpeg tesseract-ocr tesseract-ocr-por fonts-noto-color-emoji libgl1 libglib2.0-0t64 \
 && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /venv
ENV PATH=/venv/bin:$PATH
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# camada separada para o atualizar.sh conseguir renovar só o yt-dlp
ARG YTDLP_REFRESH=0
RUN echo "$YTDLP_REFRESH" && pip install --no-cache-dir --upgrade "yt-dlp>=2026.12.12"
COPY app app
COPY fonts fonts
RUN useradd --uid 10001 --create-home tf && mkdir /data && chown tf /data
USER tf
ENV TF_DATA=/data TMPDIR=/data/tmp PYTHONUNBUFFERED=1 OMP_THREAD_LIMIT=1
EXPOSE 8787
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787", "--no-server-header"]
