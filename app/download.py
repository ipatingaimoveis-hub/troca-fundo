"""Baixa o Reel com yt-dlp. Sem login, sem cookies e sem contornar bloqueios."""
from pathlib import Path
import re
import yt_dlp

from .config import MAX_FILE_MB

REEL = re.compile(r"^https://(www\.)?instagram\.com/([\w.]+/)?(reel|reels|p|tv)/[\w-]+/?(\?.*)?$")


def valid_url(url: str) -> bool:
    return bool(REEL.match(url))


def download(url: str, folder: Path) -> tuple[Path, str]:
    opts = {"outtmpl": str(folder / "baixado.%(ext)s"), "quiet": True, "no_warnings": True, "noplaylist": True,
            "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b", "merge_output_format": "mp4",
            "max_filesize": MAX_FILE_MB * 1024 * 1024, "socket_timeout": 30, "retries": 2}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    files = [f for f in folder.glob("baixado.*") if f.suffix != ".part"]
    if not files:
        raise RuntimeError("download vazio")
    return max(files, key=lambda f: f.stat().st_size), (info.get("description") or "")
