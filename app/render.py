"""Monta o vídeo final: só o fundo novo, textos redesenhados e o áudio original."""
import math
import re
import subprocess
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import fonts
from .config import W, H, FPS, EMOJI_FONT, SAFE_LEFT, SAFE_RIGHT, SAFE_TOP, SAFE_BOTTOM
from .media import background_frames, model_frames, probe, MediaError

EMOJI = re.compile("([\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF][\uFE0F\u200D\U0001F000-\U0001FAFF\u2600-\u27BF]*)")


def rgb(hexcolor, alpha=255):
    h = hexcolor.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(alpha))


@lru_cache(maxsize=128)
def emoji_image(char, height):
    try:
        font = ImageFont.truetype(EMOJI_FONT, 109)
        img = Image.new("RGBA", (600, 140), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((0, 0), char, font=font, embedded_color=True)
        img = img.crop(img.getbbox())
        return img.resize((max(1, round(img.width * height / img.height)), height), Image.LANCZOS)
    except Exception:
        return None


def line_image(line, font, color, stroke, stroke_color):
    """Desenha uma linha (com emojis). Retorna imagem e a caixa das letras dentro dela."""
    ascent, descent = font.getmetrics()
    em_h = int(ascent * 0.95)
    parts, width = [], 0
    for i, part in enumerate(EMOJI.split(line)):
        if not part:
            continue
        if i % 2:
            em = emoji_image(part, em_h)
            if em:
                parts.append(("e", em, width))
                width += em.width + 4
        else:
            parts.append(("t", part, width))
            width += int(math.ceil(font.getlength(part)))
    m = stroke + font.size // 3 + 4
    img = Image.new("RGBA", (width + 2 * m, ascent + descent + 2 * m), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    for kind, content, x in parts:
        if kind == "e":
            img.alpha_composite(content, (m + x, m + ascent - content.height))
        else:
            draw.text((m + x, m), content, font=font, fill=color,
                      stroke_width=stroke, stroke_fill=stroke_color)
    ink = Image.new("L", img.size, 0)
    idraw = ImageDraw.Draw(ink)
    for kind, content, x in parts:
        if kind == "e":
            idraw.rectangle([m + x, m + ascent - content.height, m + x + content.width - 1, m + ascent - 1], fill=255)
        else:
            idraw.text((m + x, m), content, font=font, fill=255)
    return img, ink.getbbox() or (m, m, m + 1, m + 1)


class Layer:
    """Imagem pronta de um texto e onde ela vai na tela."""

    def __init__(self, img: Image.Image, cx: float, cy: float):
        a = np.asarray(img).astype(np.float32)
        self.rgb = a[:, :, :3]
        self.a = a[:, :, 3:] / 255.0
        self.cx, self.cy = cx, cy    # onde fica o centro da imagem

    def draw(self, frame, alpha=1.0, dx=0.0, dy=0.0, scale=1.0):
        c, a = self.rgb, self.a
        if abs(scale - 1) > 0.005:
            size = (max(1, int(c.shape[1] * scale)), max(1, int(c.shape[0] * scale)))
            c = cv2.resize(c, size)
            a = cv2.resize(a, size)[:, :, None]
        h, w = a.shape[:2]
        x = int(round(self.cx + dx - w / 2))
        y = int(round(self.cy + dy - h / 2))
        x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        a = a[y0 - y:y1 - y, x0 - x:x1 - x] * alpha
        c = c[y0 - y:y1 - y, x0 - x:x1 - x]
        roi = frame[y0:y1, x0:x1]
        frame[y0:y1, x0:x1] = (roi * (1 - a) + c * a + 0.5).astype(np.uint8)


def text_layer(t: dict) -> Layer | None:
    lines = [ln for ln in t.get("text", "").split("\n") if ln.strip()]
    if not lines:
        return None
    size = int(t.get("size", 60))
    stroke = int(t.get("stroke_w", 0))
    color, scolor = rgb(t.get("color", "#ffffff")), rgb(t.get("stroke_color", "#000000"))
    box_alpha = float(t.get("box_alpha", 0))
    pad_x, pad_y = int(t.get("box_pad_x", 0)), int(t.get("box_pad_y", 0))
    for _ in range(20):
        font = fonts.load(t.get("font", fonts.DEFAULT_FONT), size)
        rendered = [line_image(ln, font, color, stroke, scolor) for ln in lines]
        inks = [(b[2] - b[0], b[3] - b[1]) for _, b in rendered]
        extra = 2 * max(stroke, pad_x if box_alpha else 0)
        widest = max(w for w, _ in inks) + extra
        if widest <= SAFE_RIGHT - SAFE_LEFT or size <= 14:
            break
        size = int(size * (SAFE_RIGHT - SAFE_LEFT) / widest * 0.99)
    gap = int(size * 1.22)
    block_w = max(w for w, _ in inks)
    block_h = inks[0][1] + gap * (len(lines) - 1) if len(lines) > 1 else inks[0][1]
    ext_l, ext_r = int(t.get("box_ext_l", 0)), int(t.get("box_ext_r", 0))   # espaço do emoji na tarja
    margin = max(stroke, pad_x + max(ext_l, ext_r), pad_y) + size
    canvas = Image.new("RGBA", (block_w + 2 * margin, block_h + 2 * margin), (0, 0, 0, 0))
    mid = canvas.width / 2
    placed = []
    for i, ((img, ink), (w, h)) in enumerate(zip(rendered, inks)):
        x = int(round(mid - w / 2))
        y = margin + i * gap
        placed.append((img, x - ink[0], y - ink[1], (x, y, x + w, y + h)))
    if box_alpha > 0:
        plate = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(plate)
        for *_, (x0, y0, x1, y1) in placed:
            rect = [x0 - pad_x - ext_l, y0 - pad_y, x1 + pad_x + ext_r, y1 + pad_y]
            radius = min(int(t.get("box_radius", 0)), (rect[3] - rect[1]) // 2)
            d.rounded_rectangle(rect, radius=radius, fill=rgb(t.get("box_color", "#000000"), box_alpha * 255))
        canvas.alpha_composite(plate)
    for img, x, y, _ in placed:
        canvas.alpha_composite(img, dest=(max(0, x), max(0, y)), source=(max(0, -x), max(0, -y)))
    cx, cy = float(t["cx"]), float(t["cy"])
    half_w = block_w / 2 + (pad_x if box_alpha else stroke)
    half_h = block_h / 2 + (pad_y if box_alpha else stroke)
    cx = min(max(cx, SAFE_LEFT + half_w), SAFE_RIGHT - half_w)
    cy = min(max(cy, SAFE_TOP + half_h), SAFE_BOTTOM - half_h)
    return Layer(canvas, cx, cy)


def figure_layer(t: dict, folder: Path) -> Layer | None:
    """Emoji recortado do modelo."""
    path = folder / t["img"]
    if not path.exists():
        return None
    img = Image.open(path).convert("RGBA")
    height = max(16, int(t.get("size", img.height)))
    img = img.resize((max(1, round(img.width * height / img.height)), height), Image.LANCZOS)
    cx = min(max(float(t["cx"]), img.width / 2), W - img.width / 2)
    return Layer(img, cx, float(t["cy"]))


def animation(t, age):
    """Transparência, deslocamento e escala na entrada do texto."""
    kind, dur = t.get("anim", "nenhuma"), float(t.get("anim_dur", 0.3))
    if kind == "nenhuma" or dur <= 0 or age >= dur:
        return 1.0, 0.0, 0.0, 1.0
    p = (age + 1 / FPS) / (dur + 1 / FPS)
    ease = 1 - (1 - p) ** 2
    if kind == "fade":
        return p, 0.0, 0.0, 1.0
    if kind == "slide":
        return min(1.0, p * 2), t.get("dx", 0) * (1 - ease), t.get("dy", 0) * (1 - ease), 1.0
    return min(1.0, p * 2.5), 0.0, 0.0, 0.6 + 0.4 * ease + 0.12 * math.sin(math.pi * p)


def plan_background(sources, cuts, total):
    """Divide o tempo pelos cortes do modelo e distribui os vídeos/fotos novos."""
    marks = sorted({0, total, *[int(round(c * FPS)) for c in cuts if 0 < c * FPS < total]})
    segments = [(a, b) for a, b in zip(marks, marks[1:])]
    while len(segments) < len(sources):
        a, b = max(segments, key=lambda s: s[1] - s[0])
        if b - a < 30:
            break
        i = segments.index((a, b))
        segments[i:i + 1] = [(a, (a + b) // 2), ((a + b) // 2, b)]
    cursor = [0] * len(sources)
    plan, src = [], 0
    for a, b in segments:
        need = b - a
        while need > 0:
            s = sources[src % len(sources)]
            idx = src % len(sources)
            if s["kind"] == "foto":
                plan.append((idx, cursor[idx], need, b - a))
                cursor[idx] += need
                need = 0
            else:
                left = s["frames"] - cursor[idx]
                if left <= 0:
                    cursor[idx] = 0
                    left = s["frames"]
                take = min(need, left)
                plan.append((idx, cursor[idx], take, b - a))
                cursor[idx] += take
                need -= take
                if need > 0:
                    src += 1
        src += 1
    return plan


def photo_frames(path, start, count, total_len, zoom, px, py):
    """Foto com aproximação suave."""
    img = np.asarray(ImageOps.exif_transpose(Image.open(path)).convert("RGB"))
    ih, iw = img.shape[:2]
    cover = max(W / iw, H / ih)
    if cover < 1 / 1.5:
        img = cv2.resize(img, None, fx=cover * 1.5, fy=cover * 1.5, interpolation=cv2.INTER_AREA)
        ih, iw = img.shape[:2]
        cover = max(W / iw, H / ih)
    for n in range(start, start + count):
        s = cover * zoom * (1 + 0.08 * min(1.0, n / max(60, total_len)))
        tx = -(iw * s - W) * px
        ty = -(ih * s - H) * py
        yield cv2.warpAffine(img, np.float32([[s, 0, tx], [0, s, ty]]), (W, H),
                             flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def source_info(path: Path, meta: dict) -> dict:
    out = {"path": path, "kind": meta.get("kind", "video"),
           "zoom": float(meta.get("zoom", 1)), "x": float(meta.get("x", 0.5)), "y": float(meta.get("y", 0.5))}
    if out["kind"] == "video":
        out["frames"] = int(probe(path)["video_duration"] * FPS)
        if out["frames"] < 3:
            raise MediaError("Um dos vídeos enviados está vazio ou corrompido.")
    return out


def background_stream(sources, plan):
    for idx, start, count, seg_len in plan:
        s = sources[idx]
        if s["kind"] == "foto":
            yield from photo_frames(s["path"], start, count, seg_len, s["zoom"], s["x"], s["y"])
        else:
            yield from background_frames(s["path"], start / FPS, count, s["zoom"], s["x"], s["y"])


class Scene:
    """Tudo que vai por cima do fundo."""

    def __init__(self, project_dir: Path, settings: dict, texts: list):
        self.keep = [[int(v) for v in r] for r in settings.get("keep", [])]
        self.items = []
        for t in texts:
            if t.get("ignored") or any(x <= t["cx"] <= x + w and y <= t["cy"] <= y + h for x, y, w, h in self.keep):
                continue
            layer = figure_layer(t, project_dir) if t.get("type") == "figura" else text_layer(t)
            if layer:
                self.items.append((t, layer))
        self.items.sort(key=lambda pair: pair[0].get("type") == "figura")   # emojis por cima das tarjas
        self.fixed = []
        logo = settings.get("logo") or {}
        if logo.get("file") and (project_dir / logo["file"]).exists():
            img = Image.open(project_dir / logo["file"]).convert("RGBA")
            width = int(logo.get("width", 220))
            img = img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)
            cx = SAFE_LEFT + float(logo.get("x", 0.05)) * (SAFE_RIGHT - SAFE_LEFT - img.width) + img.width / 2
            cy = SAFE_TOP + float(logo.get("y", 0.05)) * (SAFE_BOTTOM - SAFE_TOP - img.height) + img.height / 2
            self.fixed.append(Layer(img, cx, cy))
        handle = settings.get("handle") or {}
        name = handle.get("text", "").strip().lstrip("@")
        if handle.get("show") and name:
            layer = text_layer({"text": "@" + name, "cx": W / 2, "cy": handle.get("y", 1560),
                                "size": handle.get("size", 46), "font": "montserrat-bold", "color": "#ffffff",
                                "stroke_color": "#000000", "stroke_w": 4})
            if layer:
                self.fixed.append(layer)
        contact = settings.get("contact") or {}
        if contact.get("text", "").strip():
            layer = text_layer({"text": contact["text"], "cx": W / 2, "cy": contact.get("y", 1680),
                                "size": contact.get("size", 44), "font": "montserrat-bold", "color": "#ffffff",
                                "box_alpha": 0.6, "box_color": "#000000", "box_pad_x": 24, "box_pad_y": 16,
                                "box_radius": 24})
            if layer:
                self.fixed.append(layer)

    def compose(self, frame, t, model_frame=None):
        if model_frame is not None:
            for x, y, w, h in self.keep:
                frame[y:y + h, x:x + w] = model_frame[y:y + h, x:x + w]
        for item, layer in self.items:
            if item["start"] - 1e-3 <= t < item["end"] - 1e-3:
                alpha, dx, dy, scale = animation(item, t - item["start"])
                layer.draw(frame, alpha, dx, dy, scale)
        for layer in self.fixed:
            layer.draw(frame)
        return frame


def load_sources(project_dir, project):
    return [source_info(project_dir / b["file"], b) for b in project["backgrounds"]]


def total_frames(project_dir):
    return max(1, int(round(probe(project_dir / "audio.m4a")["duration"] * FPS)))


def preview_frame(project_dir: Path, project: dict, t: float) -> Image.Image:
    total = total_frames(project_dir)
    idx = min(total - 1, max(0, int(t * FPS)))
    frame = np.zeros((H, W, 3), np.uint8)
    if project["backgrounds"]:
        sources = load_sources(project_dir, project)
        pos = 0
        for s, start, count, seg in plan_background(sources, project["analysis"]["cuts"], total):
            if pos + count > idx:
                frame = next(background_stream(sources, [(s, start + idx - pos, 1, seg)])).copy()
                break
            pos += count
    scene = Scene(project_dir, project["settings"], project["analysis"]["texts"])
    model = next(model_frames(project_dir / "model.mp4", idx / FPS, 1), None) if scene.keep else None
    return Image.fromarray(scene.compose(frame, idx / FPS, model))


def render(project_dir: Path, project: dict, progress=lambda pct, msg: None) -> Path:
    total = total_frames(project_dir)
    seconds = total / FPS
    sources = load_sources(project_dir, project)
    plan = plan_background(sources, project["analysis"]["cuts"], total)
    scene = Scene(project_dir, project["settings"], project["analysis"]["texts"])
    model = model_frames(project_dir / "model.mp4") if scene.keep else None

    music = project["settings"].get("music")
    audio = project_dir / music if music and (project_dir / music).exists() else None
    if audio:
        ain = ["-stream_loop", "-1", "-i", str(audio)]
        acodec = ["-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-t", f"{seconds:.3f}"]
    else:
        ain = ["-i", str(project_dir / "audio.m4a")]
        acodec = ["-c:a", "copy"]

    out, part = project_dir / "resultado.mp4", project_dir / "resultado.parte.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", *ain, "-map", "0:v:0", "-map", "1:a:0",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-maxrate", "10M", "-bufsize", "20M",
           "-profile:v", "high", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           *acodec, "-movflags", "+faststart", str(part)]
    with open(project_dir / "ffmpeg.log", "wb") as log:
        enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=log)
        stream = background_stream(sources, plan)
        last_model = None
        try:
            for n in range(total):
                frame = np.array(next(stream))
                if model is not None:
                    last_model = next(model, last_model)
                enc.stdin.write(scene.compose(frame, n / FPS, last_model).tobytes())
                if n % 30 == 0:
                    progress(100 * n // total, "Montando o vídeo")
            enc.stdin.close()
            if enc.wait() != 0:
                raise MediaError((project_dir / "ffmpeg.log").read_text(errors="replace")[-1500:])
        finally:
            if enc.poll() is None:
                enc.kill()
            stream.close()
            if model is not None:
                model.close()
    part.replace(out)
    return out
