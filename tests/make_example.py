"""Gera um 'Reel modelo' e um vídeo novo de exemplo, com textos, cortes e áudio."""
import subprocess, sys
from pathlib import Path
from PIL import Image, ImageDraw
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import fonts
from app.render import text_layer
import numpy as np

W, H, FPS, DUR = 1080, 1920, 30, 8
TEXTS = [
    {"text": "PROMOÇÃO DE VERÃO", "cx": 540, "cy": 360, "size": 90, "font": "anton", "color": "#ffffff",
     "stroke_color": "#000000", "stroke_w": 7, "start": 0.0, "end": 3.0},
    {"text": "Atenção: só até sábado!", "cx": 540, "cy": 1180, "size": 60, "font": "montserrat-bold",
     "color": "#111111", "box_color": "#ffd400", "box_alpha": 1, "box_pad_x": 30, "box_pad_y": 22,
     "box_radius": 20, "start": 1.0, "end": 5.0, "anim": "fade", "anim_dur": 0.4},
    {"text": "Lotes a partir de R$ 49 mil", "cx": 540, "cy": 760, "size": 66, "font": "poppins-extrabold",
     "color": "#ffffff", "stroke_color": "#000000", "stroke_w": 5, "start": 3.5, "end": 8.0,
     "anim": "slide", "dx": -120, "dy": 0, "anim_dur": 0.3},
    {"text": "🔥", "cx": 930, "cy": 360, "size": 100, "start": 0.0, "end": 3.0},
    {"text": "😍", "cx": 540, "cy": 960, "size": 130, "start": 3.5, "end": 6.5},
    {"text": "Chame no WhatsApp", "cx": 540, "cy": 1400, "size": 72, "font": "bebas", "color": "#ffe600",
     "stroke_color": "#000000", "stroke_w": 6, "start": 5.0, "end": 8.0},
]


def gradient(c1, c2, shift):
    y = np.linspace(0, 1, H)[:, None, None]
    x = np.linspace(0, 1, W)[None, :, None]
    base = np.array(c1) * (1 - y) + np.array(c2) * y
    img = base * (0.75 + 0.25 * np.sin((x * 6 + shift)))
    return np.clip(img, 0, 255).astype(np.uint8)


def encode(path, frames, audio=None, dur=DUR, size=(W, H)):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}",
           "-r", str(FPS), "-i", "-"]
    if audio:
        cmd += ["-f", "lavfi", "-i", audio, "-c:a", "aac", "-shortest"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", str(path)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for f in frames:
        p.stdin.write(f.tobytes())
    p.stdin.close()
    assert p.wait() == 0


def model_frames():
    layers = [(t, text_layer(t)) for t in TEXTS]
    from app.render import animation
    cams = [((40, 90, 160), (200, 120, 60)), ((30, 120, 60), (20, 40, 30)), ((150, 60, 120), (60, 30, 90))]
    for n in range(DUR * FPS):
        t = n / FPS
        cam = 0 if t < 2.5 else 1 if t < 5.5 else 2
        frame = gradient(*cams[cam], t * 1.5)
        # "placa" do cenário que se move com a câmera (deve ser ignorada)
        img = Image.fromarray(frame)
        d = ImageDraw.Draw(img)
        x = 80 + int(n * 2.2) % 500
        d.rectangle([x, 1640, x + 360, 1740], fill=(235, 235, 235))
        d.text((x + 30, 1662), "PADARIA LUZ", font=fonts.load("roboto-bold", 44), fill=(20, 20, 20))
        frame = np.array(img)
        for item, layer in layers:
            if item["start"] <= t < item["end"]:
                layer.draw(frame, *animation(item, t - item["start"]))
        yield frame


def new_frames(seconds=3):
    for n in range(seconds * FPS):
        img = Image.new("RGB", (1280, 720), (10, 90 + n, 200 - n))
        d = ImageDraw.Draw(img)
        for i in range(0, 1280, 160):
            d.ellipse([i + n * 3 % 160, 260, i + n * 3 % 160 + 100, 360], fill=(255, 140, 0))
        yield np.array(img)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    encode(out / "modelo.mp4", model_frames(), audio=f"sine=frequency=440:sample_rate=44100:duration={DUR}")
    encode(out / "novo.mp4", new_frames(), audio="sine=frequency=1000:duration=3", size=(1280, 720))
    print("ok")
