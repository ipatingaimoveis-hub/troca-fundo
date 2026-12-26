"""Acha emojis e figurinhas parados sobre o modelo e recorta só eles (sem o fundo)."""
import uuid
from collections import deque
import cv2
import numpy as np

from .config import W, H, FPS
from .media import model_frames

STEP, WINDOW, HOP = 6, 6, 3      # amostra a cada 0,2 s; janela de 1,2 s
MAX_FIGURES = 16


def rgb(hexcolor):
    return np.float32([int(hexcolor[i:i + 2], 16) for i in (1, 3, 5)])


def near(img, color, limit):
    return np.sqrt(((img.astype(np.float32) - color) ** 2).sum(axis=-1)) < limit


def exclude_texts(stack_med, texts, t0, t1):
    """Marca os pixels que já são letra, contorno ou tarja de algum texto."""
    out = np.zeros(stack_med.shape[:2], bool)
    boxes = np.zeros_like(out)
    for t in texts:
        if t["ignored"] or t["end"] < t0 or t["start"] > t1:
            continue
        w, h = t["_w"], t["_h"]
        m = t["stroke_w"] + 4
        x0, x1 = max(0, int(t["cx"] - w / 2 - m)), min(W, int(t["cx"] + w / 2 + m))
        y0, y1 = max(0, int(t["cy"] - h / 2 - m)), min(H, int(t["cy"] + h / 2 + m))
        roi = stack_med[y0:y1, x0:x1]
        letters = near(roi, rgb(t["color"]), 110)
        if t["stroke_w"]:
            letters |= near(roi, rgb(t["stroke_color"]), 90)
        out[y0:y1, x0:x1] |= cv2.dilate(letters.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        if t["box_alpha"]:
            px, py = t["box_pad_x"] + int(h * 2), t["box_pad_y"] + 6
            bx0, bx1 = max(0, x0 - px), min(W, x1 + px)
            by0, by1 = max(0, y0 - py), min(H, y1 + py)
            plate = near(stack_med[by0:by1, bx0:bx1], rgb(t["box_color"]), 48)
            out[by0:by1, bx0:bx1] |= plate
            boxes[by0:by1, bx0:bx1] |= plate
    return out, boxes


def grow(seed, solid):
    """Junta as partes sem cor forte do emoji (cinza, branco, contorno) encostadas nele."""
    solid = cv2.morphologyEx(solid.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    grown = seed.copy()
    for _ in range(int(max(cv2.boundingRect(seed)[2:]) * 0.6)):
        grown = grown | (cv2.dilate(grown, np.ones((3, 3), np.uint8)) & solid)
    if grown.sum() > 2.6 * seed.sum():
        return seed
    contours, _ = cv2.findContours(grown, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(grown, contours, -1, 1, -1)
    return grown


def candidates(frames, texts, t0, t1):
    stack = np.stack(frames)
    stable = (stack.max(axis=0).astype(np.int16) - stack.min(axis=0)).max(axis=-1) < 26
    med = stack[len(stack) // 2]
    taken, plates = exclude_texts(med, texts, t0, t1)
    hsv = cv2.cvtColor(med, cv2.COLOR_RGB2HSV)
    colorful = (hsv[:, :, 1] > 90) & (hsv[:, :, 2] > 90)
    seed = (stable & colorful & ~taken).astype(np.uint8)
    seed = cv2.morphologyEx(seed, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    seed = cv2.morphologyEx(seed, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    contours, _ = cv2.findContours(seed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if not (30 <= h <= 260 and 30 <= w <= 300 and 0.45 < w / h < 2.2):
            continue
        pad = int(max(w, h) * 0.7) + 16
        X0, Y0, X1, Y1 = max(0, x - pad), max(0, y - pad), min(W, x + w + pad), min(H, y + h + pad)
        fill = np.zeros((Y1 - Y0, X1 - X0), np.uint8)
        cv2.drawContours(fill, [c], -1, 1, -1, offset=(-X0, -Y0))
        fill = grow(fill, (stable & ~taken)[Y0:Y1, X0:X1])
        x, y, w, h = cv2.boundingRect(fill)
        x, y = x + X0, y + Y0
        area = int(fill.sum())
        if area < 0.45 * w * h or colorful[Y0:Y1, X0:X1][fill > 0].mean() < 0.4:
            continue
        kernel = lambda n: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n))
        outline = (cv2.dilate(fill, kernel(3)) > 0) & (cv2.erode(fill, kernel(3)) == 0)
        fixed = None
        for f in stack:
            gray = f[Y0:Y1, X0:X1].astype(np.float32)
            grad = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1))
            strong = cv2.dilate((grad.max(axis=-1) > 90).astype(np.uint8), kernel(7)) > 0
            fixed = strong if fixed is None else fixed & strong
        if fixed[outline].mean() < 0.7:
            continue
        ring = (cv2.dilate(fill, kernel(25)) > 0) & (cv2.dilate(fill, kernel(11)) == 0)
        if not ring.any():
            continue
        # o entorno precisa mudar (fundo em movimento) ou ser a tarja de um texto
        moving = float((~stable[Y0:Y1, X0:X1])[ring].mean())
        on_plate = float(plates[Y0:Y1, X0:X1][ring].mean())
        if max(moving, on_plate) < 0.45:
            continue
        piece = med[Y0:Y1, X0:X1]
        yield {"box": (X0, Y0, X1, Y1), "tight": (x, y, x + w, y + h), "color": piece[fill > 0].mean(axis=0),
               "mask": fill, "rgb": piece.copy(),
               "quality": max(moving, on_plate)}


def same(a, b):
    """É o mesmo emoji? Compara só o desenho dele, sem o fundo em volta."""
    ax0, ay0, ax1, ay1 = a["tight"]
    bx0, by0, bx1, by1 = b["tight"]
    ix, iy = max(0, min(ax1, bx1) - max(ax0, bx0)), max(0, min(ay1, by1) - max(ay0, by0))
    inter = ix * iy
    if inter < 0.6 * ((ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter):
        return False
    return float(np.abs(a["color"] - b["color"]).mean()) < 30


def find(path, texts, folder, total):
    """Retorna os itens do tipo figura e salva cada recorte como PNG na pasta do projeto."""
    window, found, sample = deque(maxlen=WINDOW), [], 0
    for idx, frame in enumerate(model_frames(path)):
        if idx % STEP:
            continue
        window.append((idx, frame.copy()))
        sample += 1
        if len(window) < WINDOW or (sample - WINDOW) % HOP:
            continue
        first, last = window[0][0], window[-1][0]
        for cand in candidates([f for _, f in window], texts, first / FPS, last / FPS):
            for item in found:
                if first <= item["last"] + STEP * 2 and same(item, cand):
                    item["last"], item["hits"] = last, item["hits"] + 1
                    if cand["quality"] > item["quality"]:
                        item.update(cand)
                    break
            else:
                found.append({**cand, "first": first, "last": last, "hits": 1})
    found = sorted((f for f in found if f["hits"] >= 2), key=lambda f: (-f["hits"], f["first"]))[:MAX_FIGURES]
    if not found:
        return []

    # início e fim quadro a quadro
    for f in found:
        f["present"] = set()
    for idx, frame in enumerate(model_frames(path)):
        for f in found:
            if f["first"] - 45 <= idx <= f["last"] + 45:
                x0, y0, x1, y1 = f["box"]
                diff = np.abs(frame[y0:y1, x0:x1].astype(np.int16) - f["rgb"]).mean(axis=-1)[f["mask"] > 0]
                if float((diff < 30).mean()) > 0.8:
                    f["present"].add(idx)
    out = []
    for f in found:
        inside = [i for i in range(f["first"], f["last"] + 1) if i in f["present"]]
        if not inside:
            continue
        start, end = inside[len(inside) // 2], inside[len(inside) // 2]
        while start - 1 in f["present"] or start - 2 in f["present"]:
            start -= 1
        while end + 1 in f["present"] or end + 2 in f["present"]:
            end += 1
        ys, xs = np.nonzero(f["mask"])
        alpha = cv2.GaussianBlur(cv2.erode(f["mask"] * 255, np.ones((2, 2), np.uint8)), (3, 3), 0)
        rgba = np.dstack([f["rgb"], alpha])[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        name = f"figura-{uuid.uuid4().hex[:8]}.png"
        cv2.imwrite(str(folder / name), cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
        x0, y0 = f["box"][:2]
        out.append({"id": uuid.uuid4().hex[:8], "type": "figura", "img": name, "text": "",
                    "cx": int(x0 + (xs.min() + xs.max() + 1) / 2), "cy": int(y0 + (ys.min() + ys.max() + 1) / 2),
                    "size": int(ys.max() - ys.min() + 1), "_w": int(xs.max() - xs.min() + 1), "start": round(start / FPS, 3),
                    "end": round(min(total, end + 1) / FPS, 3), "anim": "nenhuma", "anim_dur": 0.3,
                    "dx": 0, "dy": 0, "ignored": False, "reason": ""})
    return out
