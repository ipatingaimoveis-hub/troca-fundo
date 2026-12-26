"""Funções de vídeo e áudio baseadas em FFmpeg."""
import json
import subprocess
from pathlib import Path
import numpy as np
from .config import W, H, FPS

# Somente arquivos locais: nenhum arquivo enviado pode mandar o FFmpeg buscar algo na rede.
SAFE = ["-protocol_whitelist", "file,pipe"]


class MediaError(Exception):
    pass


def run(cmd):
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise MediaError(p.stderr.decode(errors="replace")[-1500:])
    return p.stdout


def probe(path) -> dict:
    out = run(["ffprobe", "-v", "error", *SAFE, "-print_format", "json",
               "-show_format", "-show_streams", str(path)])
    info = json.loads(out)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return 0.0

    duration = num(info.get("format", {}).get("duration"))
    return {
        "video": video, "audio": audio, "duration": duration,
        "video_duration": num(video.get("duration")) or duration if video else 0,
        "audio_duration": num(audio.get("duration")) or duration if audio else 0,
    }


def extract_audio(src: Path, dst: Path, info: dict) -> None:
    """Extrai o áudio sem recodificar quando ele já é AAC."""
    if not info["audio"]:
        run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
             "-t", f"{info['duration']:.3f}", "-c:a", "aac", str(dst)])
        return
    codec = ["-c:a", "copy"] if info["audio"]["codec_name"] == "aac" else ["-c:a", "aac", "-b:a", "192k"]
    run(["ffmpeg", "-v", "error", "-y", *SAFE, "-i", str(src), "-map", "0:a:0", "-vn", *codec, str(dst)])


def _tonemap(info) -> str:
    """Converte vídeo HDR de celular para as cores normais."""
    transfer = (info["video"] or {}).get("color_transfer", "")
    if transfer in ("smpte2084", "arib-std-b67"):
        return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")
    return ""


MODEL_VF = (f"scale=iw*sar:ih,fps={FPS},scale={W}:{H}:force_original_aspect_ratio=decrease,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1")


def read_frames(path, vf: str, start: float = 0.0, count: int | None = None, width=W, height=H):
    """Gera quadros RGB (numpy) de um vídeo."""
    cmd = ["ffmpeg", "-v", "error", *SAFE]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(path), "-an", "-sn", "-vf", vf]
    if count:
        cmd += ["-frames:v", str(count)]
    cmd += ["-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    size = width * height * 3
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=size)
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, np.uint8).reshape(height, width, 3)
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


def model_frames(path, start=0.0, count=None):
    return read_frames(path, _tonemap(probe(path)) + MODEL_VF, start, count)


def background_frames(path, start: float, count: int, zoom=1.0, px=0.5, py=0.5):
    """Preenche a tela 9:16 sem distorcer (corta as sobras)."""
    zw, zh = int(round(W * zoom / 2)) * 2, int(round(H * zoom / 2)) * 2
    vf = (_tonemap(probe(path)) +
          f"scale=iw*sar:ih,fps={FPS},scale={zw}:{zh}:force_original_aspect_ratio=increase,"
          f"crop={W}:{H}:(iw-{W})*{px:.4f}:(ih-{H})*{py:.4f},setsar=1")
    last, n = None, 0
    for frame in read_frames(path, vf, start, count):
        last, n = frame, n + 1
        yield frame
    if last is None:
        if start > 0:
            yield from background_frames(path, 0.0, count, zoom, px, py)
            return
        raise MediaError("não foi possível ler o vídeo de fundo")
    for _ in range(count - n):
        yield last
