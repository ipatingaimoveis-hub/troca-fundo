import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("TF_DATA", BASE / "data"))
FONTS_DIR = Path(os.environ.get("TF_FONTS", BASE / "fonts"))
PROJECTS = DATA / "projetos"
TMP = DATA / "tmp"

W, H, FPS = 1080, 1920, 30

MAX_FILE_MB = int(os.environ.get("TF_MAX_FILE_MB", "500"))
MAX_PROJECT_MB = int(os.environ.get("TF_MAX_PROJECT_MB", "1500"))
MAX_MODEL_SECONDS = int(os.environ.get("TF_MAX_MODEL_SECONDS", "180"))
TMP_DAYS = 7
EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"

# Margens seguras do Reels (em pixels no quadro 1080x1920)
SAFE_LEFT, SAFE_RIGHT, SAFE_TOP, SAFE_BOTTOM = 40, 1040, 110, 1800

for d in (PROJECTS, TMP):
    d.mkdir(parents=True, exist_ok=True)
