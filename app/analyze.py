"""Lê o vídeo modelo: cortes de cena e textos da tela (posição, tempo, estilo e animação)."""
import difflib
import re
import uuid
from pathlib import Path
import cv2
import numpy as np
import pytesseract
from PIL import Image, ImageDraw
from rapidocr_onnxruntime import RapidOCR

from . import fonts, ia, stickers
from .config import W, H, FPS
from .media import model_frames

STEP = 6                 # amostra para detectar textos a cada 0,2 s
DET_SCALE = 2 / 3        # detecção em 720x1280
PAD = 18
HANDLE = re.compile(r"[@©®]\s?[\w.]{3,}|\b[A-Za-z0-9]+_[A-Za-z0-9_.]+")
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]+")

_engine = None


def detector():
    global _engine
    if _engine is None:
        _engine = RapidOCR()
    return _engine.text_detector


def detect(frame):
    small = cv2.resize(frame, None, fx=DET_SCALE, fy=DET_SCALE, interpolation=cv2.INTER_AREA)
    boxes, _ = detector()(cv2.cvtColor(small, cv2.COLOR_RGB2BGR))
    out = []
    for poly in (boxes if boxes is not None else []):
        p = np.array(poly) / DET_SCALE
        x0, y0 = p.min(axis=0)
        x1, y1 = p.max(axis=0)
        angle = np.degrees(np.arctan2(p[1][1] - p[0][1], p[1][0] - p[0][0]))
        if y1 - y0 >= 20 and x1 - x0 >= 20:
            box = (int(max(0, x0)), int(max(0, y0)), int(min(W, x1)), int(min(H, y1)))
            out.append((box, float(angle)))
    return out


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0


def crop(frame, box, pad=PAD):
    x0, y0, x1, y1 = box
    return frame[max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)]


def edges(img):
    return cv2.Canny(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY), 80, 180)


def persistence(prev_edges, frame, box):
    """Fração das bordas anteriores que continuam no mesmo lugar (texto fixo na tela)."""
    cur = edges(crop(frame, box))
    if cur.shape != prev_edges.shape:
        cur = cv2.resize(cur, prev_edges.shape[::-1])
    cur = cv2.dilate(cur, np.ones((5, 5), np.uint8))
    n = int((prev_edges > 0).sum())
    return float(((prev_edges > 0) & (cur > 0)).sum()) / n if n else 0.0


def same_content(prev, cur):
    """O desenho na tela continua o mesmo? (distingue a mesma palavra de uma palavra nova)"""
    gray = lambda x: cv2.GaussianBlur(cv2.cvtColor(x, cv2.COLOR_RGB2GRAY), (3, 3), 0).astype(np.int16)
    near = np.ones((3, 3), np.uint8)
    mask = (cv2.dilate(edges(prev), near) > 0) | (cv2.dilate(edges(cur), near) > 0)
    return float((np.abs(gray(prev) - gray(cur))[mask] < 45).mean()) if mask.any() else 1.0


def replaced(track, frame, box):
    """Outra palavra surgiu no mesmo lugar (legenda que troca palavra por palavra)."""
    old = track["seen"]
    # a altura da caixa varia com as letras (g, ç, Á), por isso a folga maior na vertical
    still = ((abs(box[0] + box[2] - old[0] - old[2]) <= 16 or abs(box[0] - old[0]) <= 6)
             and abs(box[1] + box[3] - old[1] - old[3]) <= 48)
    cur = crop(frame, track["ref_box"], 4)
    return still and same_content(track["ref"], cur) < 0.65


def detect_cuts(diffs, total):
    """diffs[i] = (diferença de histograma, diferença de pixels) entre os quadros i-1 e i."""
    cuts, last = [], 0
    for i in range(1, len(diffs)):
        hist, pix = diffs[i]
        lo, hi = max(1, i - 10), min(len(diffs), i + 11)
        around = [diffs[j][1] for j in range(lo, hi) if j != i]
        local = float(np.median(around)) if around else 0.0
        hard = (hist > 0.35 and pix > 18 and pix > 2.5 * local) or (pix > 45 and pix > 3.5 * local)
        if hard and i - last >= 9 and total - i >= 6:
            cuts.append(i)
            last = i
    return cuts


def build_tracks(path, progress):
    """1ª passagem: amostra quadros, acompanha caixas de texto e mede os cortes."""
    tracks, diffs, prev = [], [], None
    n = 0
    for n, frame in enumerate(model_frames(path), start=1):
        idx = n - 1
        small = cv2.resize(frame, (135, 240), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
        hist = cv2.calcHist([hsv], [0, 1, 2], None, [16, 4, 4], [0, 180, 0, 256, 0, 256])
        cv2.normalize(hist, hist, 1, 0, cv2.NORM_L1)
        if prev is None:
            diffs.append((0.0, 0.0))
        else:
            diffs.append((float(cv2.compareHist(hist, prev[0], cv2.HISTCMP_BHATTACHARYYA)),
                          float(np.abs(small.astype(np.int16) - prev[1]).mean())))
        prev = (hist, small.astype(np.int16))
        if idx % STEP:
            continue
        for box, angle in detect(frame):
            best, score = None, 0.0
            for t in tracks:
                if idx - t["last"] > STEP * 2 or idx == t["last"]:
                    continue
                o = iou(box, t["box"])
                if o < 0.3:
                    continue
                p = persistence(t["edges"], frame, t["box"])
                if p > 0.45 and o * p > score and abs((box[3] - box[1]) - (t["box"][3] - t["box"][1])) < 0.5 * (box[3] - box[1]):
                    if not replaced(t, frame, box):
                        best, score = t, o * p
            if best is None:
                best = {"box": box, "first": idx, "samples": []}
                tracks.append(best)
            elif (box[2] - box[0]) > 1.08 * (best["box"][2] - best["box"][0]):
                best["box"] = box
            best["last"] = idx
            best["edges"] = edges(crop(frame, best["box"]))
            best.update(seen=box, ref_box=best["box"], ref=crop(frame, best["box"], 4).copy())
            ok, jpg = cv2.imencode(".jpg", crop(frame, box, 90)[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 95])
            best["samples"].append({"idx": idx, "box": box, "angle": angle, "jpg": jpg})
        if idx % 30 == 0:
            progress(idx)
    for t in tracks:
        # caixa representativa: mediana depois da animação de entrada
        later = t["samples"][2:] or t["samples"]
        t["box"] = tuple(int(np.median([s["box"][i] for s in later])) for i in range(4))
    return tracks, detect_cuts(diffs, n), n


def sample_crops(track):
    """Recortes (com margem de 90 px) alinhados na caixa principal da trilha."""
    bx0, by0, bx1, by1 = track["box"]
    X0, Y0, X1, Y1 = max(0, bx0 - 90), max(0, by0 - 90), min(W, bx1 + 90), min(H, by1 + 90)
    samples = track["samples"]
    pick = samples[len(samples) // 8:] or samples
    pick = pick[::max(1, len(pick) // 9)][:9]
    out = []
    for s in pick:
        img = cv2.imdecode(s["jpg"], cv2.IMREAD_COLOR)[:, :, ::-1]
        sx0, sy0 = max(0, s["box"][0] - 90), max(0, s["box"][1] - 90)
        canvas = np.zeros((Y1 - Y0, X1 - X0, 3), np.uint8)
        dx, dy = sx0 - X0, sy0 - Y0
        xa, ya = max(0, dx), max(0, dy)
        xb, yb = min(X1 - X0, dx + img.shape[1]), min(Y1 - Y0, dy + img.shape[0])
        if xb > xa and yb > ya:
            canvas[ya:yb, xa:xb] = img[ya - dy:yb - dy, xa - dx:xb - dx]
        out.append(canvas)
    return out, (X0, Y0)


def hexcolor(rgb):
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb)


def color_dist(img, color):
    return np.sqrt(((img.astype(np.float32) - np.float32(color)) ** 2).sum(axis=-1))


def drop_outliers(mask, region, text_h):
    """Tira das pontas os pedaços de emoji que têm a mesma cor das letras.

    Eles se denunciam pelo entorno: colorido, diferente do entorno do resto do texto.
    """
    cols = np.nonzero(mask.any(axis=0))[0]
    if len(cols) < 2:
        return mask
    groups = np.split(cols, np.nonzero(np.diff(cols) > max(4, text_h * 0.15))[0] + 1)
    if len(groups) < 2:
        return mask

    def ring_color(part):
        m = part.astype(np.uint8)
        ring = (cv2.dilate(m, np.ones((11, 11), np.uint8)) > 0) & (cv2.dilate(m, np.ones((5, 5), np.uint8)) == 0)
        return np.median(region[ring], axis=0) if ring.any() else None

    parts = []
    for g in groups:
        part = np.zeros_like(mask)
        part[:, g[0]:g[-1] + 1] = mask[:, g[0]:g[-1] + 1]
        parts.append(part)
    main = max(parts, key=lambda p: p.sum())
    base = ring_color(main)
    for part in (parts[0], parts[-1]):
        if part is main or part.sum() > 0.25 * mask.sum():
            continue
        color = ring_color(part)
        if color is None or base is None:
            continue
        saturated = color.max() - color.min() > 100
        if saturated and np.linalg.norm(color - base) > 90:
            mask = mask & ~part
    return mask


def extract_style(track):
    """Separa o texto do fundo e mede cor, contorno e tarja."""
    crops, (X0, Y0) = sample_crops(track)
    stack = np.stack(crops).astype(np.float32)
    med = np.median(stack, axis=0).astype(np.uint8)
    std = stack.std(axis=0).mean(axis=-1)
    bx0, by0, bx1, by1 = track["box"]
    x0, y0, x1, y1 = bx0 - X0, by0 - Y0, bx1 - X0, by1 - Y0
    pad = 6
    xpad = max(pad, int((y1 - y0) * 0.35))
    rx0, ry0 = max(0, x0 - xpad), max(0, y0 - pad)
    region = med[ry0:y1 + pad, rx0:x1 + xpad]
    rstd = std[ry0:y1 + pad, rx0:x1 + xpad]
    lab = cv2.cvtColor(region, cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)
    cv2.setRNGSeed(7)
    k = 4
    _, labels, centers = cv2.kmeans(lab, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5),
                                    3, cv2.KMEANS_PP_CENTERS)
    labels = labels.reshape(region.shape[:2])
    border = np.zeros(labels.shape, bool)
    border[:5, :] = border[-5:, :] = border[:, :5] = border[:, -5:] = True
    cands = []
    for i in range(k):
        m = labels == i
        frac = m.mean()
        if frac < 0.03 or frac > 0.65:
            continue
        inside = 1 - (m & border).sum() / m.sum()
        stable = (rstd[m] < 28).mean()
        cands.append({"i": i, "frac": frac, "inside": inside, "stable": stable,
                      "rgb": np.median(region[m], axis=0),
                      "score": inside ** 3 * (0.3 + stable) * min(1.0, frac * 6)})
    if not cands:
        return None
    cands.sort(key=lambda c: -c["score"])
    fill = cands[0]
    # Com contorno há duas cores internas: o preenchimento é a que fica "por dentro".
    for other in cands[1:3]:
        if other["inside"] > 0.88 and color_dist(other["rgb"], fill["rgb"]) > 90:
            union = ((labels == fill["i"]) | (labels == other["i"])).astype(np.uint8)
            depth = cv2.distanceTransform(union, cv2.DIST_L2, 3)
            if depth[labels == other["i"]].mean() > 1.12 * depth[labels == fill["i"]].mean():
                fill = other
    color = fill["rgb"]
    similar = [c for c in cands if color_dist(c["rgb"], color) < 45]
    mask_small = np.isin(labels, [c["i"] for c in similar])
    mask_small &= color_dist(region, color) < 85
    # remove respingos
    num, comp, stats, _ = cv2.connectedComponentsWithStats(mask_small.astype(np.uint8), 8)
    text_h = y1 - y0
    for i in range(1, num):
        cx, cy, cw, ch, area = stats[i]
        touches = cx <= 0 or cy <= 0 or cx + cw >= comp.shape[1] or cy + ch >= comp.shape[0]
        if area < 12 or (touches and (ch > text_h * 0.9 or cw > comp.shape[1] * 0.5)):
            mask_small[comp == i] = False
    if mask_small.sum() < 60:
        return None
    mask_small = drop_outliers(mask_small, region, text_h)
    mask = np.zeros(med.shape[:2], bool)
    mask[ry0:ry0 + mask_small.shape[0], rx0:rx0 + mask_small.shape[1]] = mask_small
    stability = float((std[mask] < 30).mean())

    ys, xs = np.nonzero(mask)
    ink = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    style = {"color": hexcolor(color), "stroke_color": "#000000", "stroke_w": 0,
             "box_color": "#000000", "box_alpha": 0.0, "box_pad_x": 0, "box_pad_y": 0, "box_radius": 0}

    m8 = mask.astype(np.uint8)
    ink_h = ink[3] - ink[1]

    def ring(a, b):
        outer = cv2.dilate(m8, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * b + 1,) * 2))
        inner = cv2.dilate(m8, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * a + 1,) * 2))
        return (outer > 0) & (inner == 0)

    near = med[ring(1, 4)]
    near_color = np.median(near, axis=0)
    near_uniform = float((color_dist(near, near_color) < 38).mean())
    boxed = False
    if near_uniform > 0.6 and color_dist(near_color, color) > 70:
        # Tarja: a mesma cor se estende num retângulo ao redor do texto.
        like = ((color_dist(med, near_color) < 32) | (cv2.dilate(m8, np.ones((5, 5), np.uint8)) > 0))
        num, comp, stats, _ = cv2.connectedComponentsWithStats(like.astype(np.uint8), 4)
        ids, counts = np.unique(comp[mask], return_counts=True)
        cid = int(ids[np.argmax(counts)])
        if cid:
            cx, cy, cw, ch, _ = stats[cid]
            margin = max(10, int(ink_h * 0.22))
            touches = cx <= 0 or cy <= 0 or cx + cw >= med.shape[1] or cy + ch >= med.shape[0]
            rect_fill = float(like[cy:cy + ch, cx:cx + cw].mean())
            around = (ink[0] - cx, ink[1] - cy, cx + cw - ink[2], cy + ch - ink[3])
            if not touches and rect_fill > 0.88 and min(around[0], around[2]) >= margin * 0.6 and min(around[1], around[3]) >= 4:
                boxed = True
                corner = like[cy:cy + 6, cx:cx + 6].mean()
                moving = float(np.median(std[cy:cy + ch, cx:cx + cw][~mask[cy:cy + ch, cx:cx + cw]]))
                style.update(box_color=hexcolor(near_color), box_alpha=0.75 if moving > 9 else 1.0,
                             box_pad_x=int((around[0] + around[2]) / 2), box_pad_y=int((around[1] + around[3]) / 2),
                             box_radius=int(min(ch / 2, 24)) if corner < 0.7 else 0)
        if not boxed:
            width = 0
            for r in range(2, 16):      # o 1º pixel é a suavização da borda
                px = med[ring(r - 1, r)]
                if len(px) and (color_dist(px, near_color) < 55).mean() > 0.55:
                    width = r
                else:
                    break
            outside = med[ring(width + 4, width + 9)]
            differs = (color_dist(outside, near_color) > 50).mean() if len(outside) else 0
            if 2 <= width < 14 and differs > 0.35:
                style.update(stroke_color=hexcolor(near_color), stroke_w=width)

    return {"med": med, "mask": mask, "ink": ink, "origin": (X0, Y0), "color": color,
            "stability": stability, "style": style}


def read_text(info):
    """Reconhece o texto em português a partir da máscara das letras."""
    x0, y0, x1, y1 = info["ink"]
    m = info["mask"][y0:y1, x0:x1]
    results = []
    plain = np.where(m, 0, 255).astype(np.uint8)
    gray = cv2.cvtColor(info["med"][y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
    if gray[m].mean() > gray.mean():
        gray = 255 - gray
    for img in (plain, gray):
        scale = 64 / max(1, img.shape[0])
        big = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        big = cv2.copyMakeBorder(big, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=int(np.median(big[0])))
        data = pytesseract.image_to_data(big, lang="por", config="--psm 7 --oem 1", output_type=pytesseract.Output.DICT)
        words = [(w, float(c)) for w, c in zip(data["text"], data["conf"]) if w.strip() and float(c) >= 0]
        if words:
            text = " ".join(w for w, _ in words)
            conf = sum(c * len(w) for w, c in words) / sum(len(w) for w, _ in words)
            results.append((text, conf))
        if results and results[-1][1] > 88:
            break
    if not results:
        return "", 0.0
    text, conf = max(results, key=lambda r: r[1])
    text = text.replace("|", "I").replace("‘", "'").strip(" _~¬")
    return text, conf


def ink_render(text, key, size=160):
    font = fonts.load(key, size)
    box = font.getbbox(text)
    img = Image.new("L", (box[2] - box[0] + 8, box[3] - box[1] + 8), 0)
    ImageDraw.Draw(img).text((4 - box[0], 4 - box[1]), text, font=font, fill=255)
    a = np.array(img) > 127
    ys, xs = np.nonzero(a)
    if not len(xs):
        return None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def match_font(text, mask_ink):
    """Compara o desenho do texto em cada fonte com o do modelo."""
    h, w = mask_ink.shape
    scores = {}
    for key in fonts.FONTS:
        r = ink_render(text, key)
        if r is None:
            continue
        ratio = (r.shape[1] / r.shape[0]) / (w / h)
        ratio = min(ratio, 1 / ratio)
        rs = cv2.resize(r.astype(np.uint8) * 255, (w, h), interpolation=cv2.INTER_AREA) > 127
        union = (rs | mask_ink).sum()
        scores[key] = float((rs & mask_ink).sum() / union) * ratio ** 2 if union else 0
    return scores


def size_for(text, key, width, height):
    r = ink_render(text, key, 200)
    if r is None:
        return int(height)
    by_w = 200 * width / r.shape[1]
    by_h = 200 * height / r.shape[0]
    return int(round(by_w * 0.75 + by_h * 0.25 if len(text) > 2 else by_h))


def refine(path, items, total, progress):
    """2ª passagem: início e fim quadro a quadro e animação de entrada."""
    jobs = []
    for it in items:
        info = it["_info"]
        x0, y0, x1, y1 = info["ink"]
        X0, Y0 = info["origin"]
        m = info["mask"][y0:y1, x0:x1]
        m8 = np.pad(m.astype(np.uint8), 4)
        around = (cv2.dilate(m8, np.ones((7, 7), np.uint8)) > 0) & (m8 == 0)
        ax, ay = X0 + x0 - 4, Y0 + y0 - 4
        tmpl = info["med"][max(0, y0 - 4):y1 + 4, max(0, x0 - 4):x1 + 4]
        if tmpl.shape[:2] != m8.shape or ax < 0 or ay < 0 or ax + m8.shape[1] > W or ay + m8.shape[0] > H:
            tmpl = None
        jobs.append({"it": it, "mask": m8 > 0, "around": around, "tmpl": tmpl, "at": (ax, ay),
                     "lo": max(0, it["_first"] - 36, it["_lo"]), "hi": min(total - 1, it["_last"] + 18, it["_hi"]),
                     "present": {}, "anim": []})
    for idx, frame in enumerate(model_frames(path)):
        if idx % 60 == 0:
            progress(idx)
        for j in jobs:
            if not j["lo"] <= idx <= j["hi"] or j["tmpl"] is None:
                continue
            ax, ay = j["at"]
            h, w = j["mask"].shape
            cur = frame[ay:ay + h, ax:ax + w]
            d = color_dist(cur, j["it"]["_info"]["color"]) < 75
            p_in = float(d[j["mask"]].mean())
            p_out = float(d[j["around"]].mean()) if j["around"].any() else 0.0
            delta = np.abs(cur.astype(np.int16) - j["tmpl"]).mean(axis=-1)
            diff = float(delta[j["mask"] | j["around"]].mean())
            # onde uma palavra troca por outra da mesma cor, a cor sozinha precisa cobrir quase tudo
            need = 0.85 if j["it"]["_lo"] or j["it"]["_hi"] < total else 0.62
            j["present"][idx] = (p_in > need and p_in - p_out > 0.2) or diff < 26
            # guarda quadros próximos da entrada para analisar a animação
            if j["it"]["_first"] - 36 <= idx <= j["it"]["_first"] + 12:
                big = frame[max(0, ay - 140):ay + h + 140, max(0, ax - 140):ax + w + 140]
                j["anim"].append((idx, diff, big.copy(), (ax - max(0, ax - 140), ay - max(0, ay - 140))))
    for j in jobs:
        it = j["it"]
        first, last = it.pop("_first"), it.pop("_last")
        good = [i for i in range(first, last + 1) if j["present"].get(i)]
        if good:
            start, end = good[len(good) // 2], good[len(good) // 2]
            gap = 0
            for i in range(start - 1, j["lo"] - 1, -1):
                gap = 0 if j["present"].get(i) else gap + 1
                if gap == 0:
                    start = i
                elif gap > 3:
                    break
            gap = 0
            for i in range(end + 1, j["hi"] + 1):
                gap = 0 if j["present"].get(i) else gap + 1
                if gap == 0:
                    end = i
                elif gap > 3:
                    break
        else:
            start, end = first, last + STEP - 1
        # palavra que entrou no lugar de outra: o que havia antes era a outra, não uma animação
        anim = entry_animation(j, start) if j["tmpl"] is not None and not it["_lo"] else None
        if anim:
            start = anim.pop("start")
            it.update(anim)
        it["start"] = round(start / FPS, 3)
        it["end"] = round(min(total, end + 1) / FPS, 3)


def entry_animation(j, start):
    """Procura o texto antes de ele assentar: deslizando, crescendo ou surgindo."""
    if start <= 2:
        return None
    mask = cv2.dilate(j["mask"].astype(np.uint8), np.ones((5, 5), np.uint8))
    tg = cv2.cvtColor(j["tmpl"], cv2.COLOR_RGB2GRAY)
    frames = {a[0]: a for a in j["anim"]}
    found = []
    for idx in range(start - 1, max(j["lo"], start - 15) - 1, -1):
        if idx not in frames:
            break
        _, _, big, (ox, oy) = frames[idx]
        bg = cv2.cvtColor(big, cv2.COLOR_RGB2GRAY)
        best = (0.0, 0, 0, 1.0)
        for scale in (1.0, 0.92, 0.85, 0.78, 0.7, 0.62, 1.08, 1.15, 1.3):
            t = cv2.resize(tg, None, fx=scale, fy=scale)
            mk = cv2.resize(mask, (t.shape[1], t.shape[0]), interpolation=cv2.INTER_NEAREST)
            if t.shape[0] >= bg.shape[0] or t.shape[1] >= bg.shape[1] or mk.sum() < 40:
                continue
            res = cv2.matchTemplate(bg, t, cv2.TM_CCOEFF_NORMED, mask=mk)
            res[~np.isfinite(res)] = 0
            res[res > 1.001] = 0
            _, v, _, loc = cv2.minMaxLoc(res)
            if v > best[0]:
                best = (v, loc[0] + t.shape[1] / 2 - (ox + tg.shape[1] / 2),
                        loc[1] + t.shape[0] / 2 - (oy + tg.shape[0] / 2), scale)
        if best[0] < 0.45:
            break
        found.append((idx, best))
    if len(found) < 2:
        return None
    first_idx, (_, dx, dy, scale) = found[-1]
    dur = round((start - first_idx) / FPS, 3)
    if abs(dx) > 14 or abs(dy) > 14:
        return {"anim": "slide", "dx": int(dx), "dy": int(dy), "anim_dur": dur, "start": first_idx}
    if scale != 1.0:
        return {"anim": "pop", "anim_dur": dur, "start": first_idx}
    return {"anim": "fade", "anim_dur": dur, "start": first_idx}


def new_item(t, info, text, conf, reason):
    x0, y0, x1, y1 = info["ink"]
    X0, Y0 = info["origin"]
    return {
        "id": uuid.uuid4().hex[:8], "text": text,
        "cx": round(X0 + (x0 + x1) / 2), "cy": round(Y0 + (y0 + y1) / 2),
        "anim": "nenhuma", "anim_dur": 0.3, "dx": 0, "dy": 0,
        "ignored": bool(reason), "reason": reason, **info["style"],
        "_w": x1 - x0, "_h": y1 - y0, "_info": info, "_conf": conf,
        "_first": t["first"], "_last": t["last"], "_n": len(t["samples"]),
        "_lo": 0, "_hi": 10 ** 9,
        "_rect": (X0 + x0, Y0 + y0, X0 + x1, Y0 + y1),
    }


def strip_emoji(text):
    return EMOJI.sub("", text).strip() or text


def follow(path, box, ref, total):
    """Trilha de um texto que só a IA viu: os quadros em que ele continua no mesmo lugar."""
    seen, reference, picture = {}, None, None
    left, top = min(90, box[0]), min(90, box[1])          # margem que sobra no recorte salvo
    inner = lambda img: img[max(0, top - PAD):top + box[3] - box[1] + PAD, max(0, left - PAD):left + box[2] - box[0] + PAD]
    for idx, frame in enumerate(model_frames(path)):
        if idx == ref:
            reference = edges(crop(frame, box))
            picture = inner(crop(frame, box, 90)).copy()
        if idx % STEP == 0 or idx == ref:
            ok, jpg = cv2.imencode(".jpg", crop(frame, box, 90)[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 95])
            seen[idx] = (edges(crop(frame, box)), jpg)
    if reference is None:
        return None
    near = np.ones((5, 5), np.uint8)
    base = reference > 0
    def present(idx):
        if not base.any() or float((base & (cv2.dilate(seen[idx][0], near) > 0)).sum()) / base.sum() <= 0.5:
            return False
        cur = cv2.imdecode(seen[idx][1], cv2.IMREAD_COLOR)[:, :, ::-1]
        return same_content(picture, inner(cur)) >= 0.65
    keys = sorted(seen)
    lo = hi = keys.index(ref)
    while lo > 0 and present(keys[lo - 1]):
        lo -= 1
    while hi < len(keys) - 1 and present(keys[hi + 1]):
        hi += 1
    samples = [{"idx": i, "box": box, "angle": 0.0, "jpg": seen[i][1]} for i in keys[lo:hi + 1]]
    return {"box": box, "first": keys[lo], "last": keys[hi], "samples": samples}


def apply_ai(path, items, answer, total):
    """Aplica o que a IA leu: palavras, fonte, o que é cenário e o que tinha ficado de fora."""
    frames = answer["frames"]
    for it in items:       # o que a IA não confirmar não entra: a leitura local erra palavras
        if not it["ignored"]:
            it.update(ignored=True, reason="a IA não confirmou este texto")
    for a in answer["itens"]:
        if not 0 <= a["numero"] < len(items):
            continue
        it = items[a["numero"]]
        text = a["texto"].strip()
        if a["e_texto_do_video"] and text:
            it.update(text=text, ignored=False, reason="", _font=a["fonte"], _ia=True, _conf=100)
        else:
            it.update(ignored=True, reason="a IA viu que não é texto do vídeo")
    for m in answer["faltando"][:150]:
        box = (max(0, round(m["x0"] * ia.SCALE)), max(0, round(m["y0"] * ia.SCALE)),
               min(W, round(m["x1"] * ia.SCALE)), min(H, round(m["y1"] * ia.SCALE)))
        text = m["texto"].strip()
        if not text or not 0 <= m["quadro"] < len(frames) or box[2] - box[0] < 20 or box[3] - box[1] < 18:
            continue
        if any(not i["ignored"] and iou(i["_rect"], box) > 0.3
               and i["_first"] <= frames[m["quadro"]] <= i["_last"] for i in items):
            continue                       # já estava na lista
        track = follow(path, box, frames[m["quadro"]], total)
        info = extract_style(track) if track else None
        if info is None:
            continue
        item = new_item(track, info, text, 100, "")
        item.update(_font=m["fonte"], _ia=True)
        x0, y0, x1, y1 = info["ink"]
        if x1 - x0 > 1.3 * (box[2] - box[0]) or y1 - y0 > 1.5 * (box[3] - box[1]):
            # o recorte automático pegou fundo junto: vale a caixa e as cores que a IA viu
            item.update(cx=(box[0] + box[2]) // 2, cy=(box[1] + box[3]) // 2,
                        _w=box[2] - box[0], _h=box[3] - box[1], _rect=box)
        hex_ok = lambda c: bool(re.fullmatch(r"#[0-9a-fA-F]{6}", c))
        if item["_rect"] == box:
            item.update(color=m["cor"] if hex_ok(m["cor"]) else "#ffffff",
                        stroke_w=5 if m["tem_contorno"] else 0, box_alpha=1.0 if m["tem_tarja"] else 0.0,
                        box_pad_x=20, box_pad_y=14, box_radius=16)
            for field, value in (("stroke_color", m["cor_contorno"]), ("box_color", m["cor_tarja"])):
                if hex_ok(value):
                    item[field] = value
        items.append(item)
    good = merge_duplicates([i for i in items if not i["ignored"]])
    return good + [i for i in items if i["ignored"]]


def drop_handles(items):
    """@ de perfil e marca-d'água de outra pessoa não vão para o vídeo novo."""
    for it in items:
        if not it["ignored"] and HANDLE.search(it["text"]):
            it.update(ignored=True, reason="é o @ ou a marca de outra pessoa")


def similar_text(a, b):
    norm = lambda s: re.sub(r"\W", "", s.lower())
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def merge_duplicates(items):
    """Junta leituras repetidas do mesmo texto."""
    items.sort(key=lambda i: (i["_first"], i["cy"]))
    out = []
    for it in items:
        for o in out:
            if (it["_first"] - o["_last"] <= STEP * 3 and abs(it["cx"] - o["cx"]) < 40
                    and abs(it["cy"] - o["cy"]) < 30 and similar_text(it["text"], o["text"]) > 0.7):
                # a leitura vista em mais quadros vale mais que a de um quadro durante a animação
                if it["_n"] > 2 * o["_n"] or (it["_conf"] > o["_conf"] and 2 * it["_n"] >= o["_n"]):
                    first = o["_first"]
                    last = max(o["_last"], it["_last"])
                    o.update(it)
                    o["_first"], o["_last"] = first, last
                else:
                    o["_last"] = max(o["_last"], it["_last"])
                break
        else:
            out.append(it)
    return out


def drop_ghosts(items):
    """Remove leituras de um quadro só feitas enquanto outro texto ainda surgia."""
    def smear(it, o):      # um quadro só, logo antes do texto firme: é ele ainda animando
        a, b = it["_rect"], o["_rect"]
        inter = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
        small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
        return (it["_n"] == 1 and o["_n"] >= 6 and 0 < o["_first"] - it["_first"] <= STEP * 3
                and inter > 0.6 * small)

    out = []
    for it in items:
        ghost = any(o is not it and smear(it, o) for o in items) or it["_n"] <= 2 and any(
            o is not it and o["_n"] > it["_n"] + 2 and iou(it["_rect"], o["_rect"]) > 0.45
            and it["_first"] >= o["_first"] - STEP * 3 and it["_first"] <= o["_last"] + STEP
            for o in items)
        if not ghost:
            out.append(it)
    return out


def fit_plate(it, spans):
    """Mede a tarja inteira: com emoji dentro dela, o texto não fica no meio."""
    info = it["_info"]
    X0, Y0 = info["origin"]
    x0, y0, x1, _ = info["ink"]
    row = color_dist(info["med"][max(0, y0 - 5)], [int(it["box_color"][i:i + 2], 16) for i in (1, 3, 5)]) < 40
    for a, b in spans:          # o emoji em cima da tarja não interrompe a medida
        row[a:b] = True
    mid = (x0 + x1) // 2
    if not row[mid]:
        return
    left = right = mid
    while left > 0 and row[left - 1]:
        left -= 1
    while right < len(row) - 1 and row[right + 1]:
        right += 1
    gap_l, gap_r = x0 - left, right + 1 - x1
    pad = max(4, min(gap_l, gap_r))
    if left > 0 and right < len(row) - 1:
        it.update(box_pad_x=int(pad), box_ext_l=int(max(0, gap_l - pad)), box_ext_r=int(max(0, gap_r - pad)))


def remove_figures_from_texts(items, figures):
    """Onde há um emoji ao lado do texto, lê o texto de novo sem os restos dele."""
    for it in items:
        info = it["_info"]
        X0, Y0 = info["origin"]
        mask, changed, beside, spans = info["mask"].copy(), False, False, []
        for f in figures:
            if f["end"] <= it["start"] or f["start"] >= it["end"] or abs(f["cy"] - it["cy"]) > it["_h"]:
                continue
            if abs(f["cx"] - it["cx"]) > it["_w"] / 2 + f["_w"] + it["_h"]:
                continue
            beside = True
            x0, x1 = max(0, f["cx"] - f["_w"] // 2 - 8 - X0), max(0, f["cx"] + f["_w"] // 2 + 8 - X0)
            changed |= bool(mask[:, x0:x1].any())
            mask[:, x0:x1] = False
            spans.append((x0, x1))
        if changed and mask.sum() > 60:
            ys, xs = np.nonzero(mask)
            info["mask"], info["ink"] = mask, [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
            x0, y0, x1, y1 = info["ink"]
            text = it["text"] if it.get("_ia") else read_text(info)[0]
            if text:
                it.update(text=text, _w=x1 - x0, _h=y1 - y0,
                          cx=round(X0 + (x0 + x1) / 2), cy=round(Y0 + (y0 + y1) / 2))
        if beside and it["box_alpha"]:
            fit_plate(it, spans)
        if beside and not it.get("_ia"):    # sinais soltos que sobraram na ponta
            it["text"] = re.sub(r"^[^0-9A-Za-zÀ-ÿ(\"'#@$]{1,3}\s+|\s+[^0-9A-Za-zÀ-ÿ)!?.\"'%…:$]{1,3}$", "", it["text"])


def same_place(a, b):
    return (abs(a["cy"] - b["cy"]) < 0.6 * min(a["_h"], b["_h"])
            and abs(a["cx"] - b["cx"]) < (a["_w"] + b["_w"]) / 3)


def bound_replaced(items):
    """Um texto que entra no lugar de outro: nenhum dos dois passa do momento da troca."""
    for a in items:
        for b in items:
            if 0 < b["_first"] - a["_last"] <= STEP * 2 and same_place(a, b) and similar_text(a["text"], b["text"]) < 0.6:
                a["_hi"] = min(a["_hi"], b["_first"] - 1)
                b["_lo"] = max(b["_lo"], a["_last"] + 1)


def no_overlap(items):
    """Dois textos não ocupam o mesmo lugar ao mesmo tempo: o primeiro sai quando o outro entra."""
    shown = sorted((i for i in items if not i["ignored"]), key=lambda i: i["start"])
    for n, a in enumerate(shown):
        for b in shown[n + 1:]:
            if a["start"] < b["start"] < a["end"] and same_place(a, b):
                a["end"] = b["start"]


def unify_blocks(items):
    """Linhas do mesmo bloco usam a mesma fonte, tamanho e tempos."""
    blocks = []
    for it in sorted((i for i in items if not i["ignored"]), key=lambda i: i["cy"]):
        for b in blocks:
            p = b[-1]
            if (abs(p["start"] - it["start"]) < 0.3 and abs(p["end"] - it["end"]) < 0.35
                    and 0.6 * min(p["_h"], it["_h"]) < it["cy"] - p["cy"] < 2.0 * max(p["_h"], it["_h"])
                    and 0.75 < it["_h"] / p["_h"] < 1.33):
                b.append(it)
                break
        else:
            blocks.append([it])
    for b in blocks:
        votes = {}
        for it in b:
            for k, v in it["_scores"].items():
                votes[k] = votes.get(k, 0) + v * len(it["text"])
        key = max(votes, key=votes.get) if votes else fonts.DEFAULT_FONT
        sizes = [size_for(strip_emoji(i["text"]), key, i["_w"], i["_h"]) for i in b]
        size = int(np.median(sizes))
        for it, s in zip(b, sizes):
            it["font"] = key
            it["size"] = size if abs(s - size) < 0.15 * size else s
        if len(b) > 1:
            start, end = min(i["start"] for i in b), max(i["end"] for i in b)
            for it in b:
                it["start"], it["end"] = start, end


def analyze(path, progress=lambda pct, msg: None) -> dict:
    total_est = [1]
    from .media import probe
    total_est[0] = max(1, int(probe(path)["video_duration"] * FPS))
    progress(2, "Lendo os textos do modelo")
    tracks, cuts, total = build_tracks(path, lambda i: progress(2 + 45 * i // total_est[0], "Lendo os textos do modelo"))
    items = []
    for n, t in enumerate(tracks):
        progress(48 + 27 * n // max(1, len(tracks)), "Reconhecendo as palavras")
        info = extract_style(t)
        if info is None:
            continue
        text, conf = read_text(info)
        letters = len(re.findall(r"[0-9A-Za-zÀ-ÿ]", text))
        if not letters:
            continue
        x0, y0, x1, y1 = info["ink"]
        X0, Y0 = info["origin"]
        centers = np.array([[(s["box"][0] + s["box"][2]) / 2, (s["box"][1] + s["box"][3]) / 2] for s in t["samples"]])
        moving = len(centers) > 3 and float(np.median(np.abs(centers - np.median(centers, axis=0)), axis=0).max()) > 9
        angle = float(np.median([s["angle"] for s in t["samples"]]))
        styled = info["style"]["stroke_w"] > 0 or info["style"]["box_alpha"] > 0
        reason = ""
        if moving:
            reason = "se move junto com a cena"
        elif abs(angle) > 7:
            reason = "está inclinado, parece parte do cenário"
        elif info["stability"] < 0.55:
            reason = "não fica fixo na tela"
        elif y1 - y0 < 18:
            reason = "muito pequeno"
        elif conf < (35 if styled else 55):
            reason = "leitura incerta"
        elif letters < 2:
            reason = "é só um caractere solto"
        elif len(t["samples"]) < 2 and conf < 70:
            reason = "apareceu rápido demais"
        items.append(new_item(t, info, text, conf, reason))
    items = drop_ghosts(merge_duplicates(items))
    notice, used_ai = "", False
    if ia.key():
        progress(72, "A IA está lendo os textos")
        try:
            items = apply_ai(path, items, ia.review(path, items, total, [(t["first"], t["last"]) for t in tracks]), total)
            used_ai = True
        except ia.IAError as exc:
            notice = f"Usei a leitura simples porque {exc}."
    drop_handles(items)
    for n, it in enumerate(items):
        progress(75 + 8 * n // max(1, len(items)), "Escolhendo as fontes")
        x0, y0, x1, y1 = it["_info"]["ink"]
        plain = strip_emoji(it["text"])
        it["_scores"] = ({it["_font"]: 1.0} if it.get("_font")     # a escolha da IA vale
                         else match_font(plain, it["_info"]["mask"][y0:y1, x0:x1]))
        it["font"] = max(it["_scores"], key=it["_scores"].get) if it["_scores"] else fonts.DEFAULT_FONT
        it["size"] = size_for(plain, it["font"], it["_w"], it["_h"])
    bound_replaced(items)
    refine(path, items, total, lambda i: progress(83 + 15 * i // total_est[0], "Acertando os tempos"))
    no_overlap(items)
    unify_blocks(items)
    progress(98, "Procurando emojis")
    figures = stickers.find(path, items, Path(path).parent, total)
    remove_figures_from_texts([i for i in items if not i["ignored"]], figures)
    unify_blocks(items)      # tamanhos e fontes com a leitura corrigida
    for it in items:
        # o emoji copiado como imagem sai do texto; o que não foi copiado continua escrito
        if any(f["start"] < it["end"] and f["end"] > it["start"] and abs(f["cy"] - it["cy"]) < it["_h"]
               and abs(f["cx"] - it["cx"]) < it["_w"] / 2 + f["_w"] + it["_h"] for f in figures):
            it["text"] = strip_emoji(it["text"])
    for f in figures:
        del f["_w"]
    for it in items:
        for k in [k for k in it if k.startswith("_")]:
            del it[k]
    items = sorted(items + figures, key=lambda i: (i["start"], i["cy"]))
    return {"texts": items, "cuts": [round(c / FPS, 3) for c in cuts], "frames": total,
            "ia": used_ai, "aviso": notice}
