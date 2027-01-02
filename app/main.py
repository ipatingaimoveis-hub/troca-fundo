import io
import logging
import re
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile, File, Form, Body
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from . import store, auth, worker, media, render, download, fonts, ia
from .config import MAX_FILE_MB, MAX_PROJECT_MB, TMP

logging.basicConfig(level=logging.INFO)
register_heif_opener()
STATIC = Path(__file__).parent / "static"
COOKIE = "tf_sessao"
MB = 1024 * 1024


@asynccontextmanager
async def lifespan(app):
    worker.start()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def err(status, message):
    return JSONResponse({"erro": message}, status_code=status)


@app.middleware("http")
async def guard(request: Request, call_next):
    """Confere o login antes de receber qualquer envio."""
    path = request.url.path
    if path.startswith("/api/"):
        if request.method not in ("GET", "HEAD"):
            if request.headers.get("x-tf") != "1":
                return err(403, "Pedido recusado. Recarregue a página.")
            length = request.headers.get("content-length", "")
            if "transfer-encoding" in request.headers or (length and not length.isdigit()):
                return err(411, "Envio inválido.")
            limit = (MAX_FILE_MB + 2) * MB if path.endswith("/arquivo") and auth.valid(
                request.cookies.get(COOKIE, "")) else 2 * MB
            if int(length or 0) > limit:
                return err(413, f"Arquivo grande demais. O limite é {MAX_FILE_MB} MB por arquivo.")
        if path != "/api/entrar" and not auth.valid(request.cookies.get(COOKIE, "")):
            return err(401, "Faça login para continuar.")
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.post("/api/entrar")
def entrar(request: Request, response: Response, user: str = Body(...), password: str = Body(...)):
    ip = (request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
          or (request.client.host if request.client else "?"))
    if not auth.config():
        return err(409, "A senha ainda não foi criada. No servidor, rode: ./scripts/senha.sh")
    if auth.blocked(ip):
        return err(429, "Muitas tentativas erradas. Espere 15 minutos.")
    token = auth.login(ip, user[:100], password[:200])
    if not token:
        return err(401, "Usuário ou senha incorretos.")
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=secure)
    return {"ok": True}


@app.post("/api/sair")
def sair(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


def get(pid) -> dict:
    try:
        return store.load(pid)
    except KeyError:
        raise HTTPException(404, "Projeto não encontrado.")


def idle(pid) -> dict:
    project = get(pid)
    if project["status"] in store.BUSY:
        raise HTTPException(409, "Este projeto está sendo processado. Espere terminar.")
    return project


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return err(exc.status_code, exc.detail)


def public(p):
    folder = store.pdir(p["id"])
    p = dict(p)
    p["has_model"] = (folder / "model.mp4").exists()
    p["has_result"] = (folder / "resultado.mp4").exists()
    return p


@app.get("/api/config")
def config():
    return {"fontes": {k: v[0] for k, v in fonts.FONTS.items()}, "max_mb": MAX_FILE_MB, "ia": bool(ia.key())}


@app.post("/api/ia")
def set_ai(chave: str = Body("", embed=True)):
    """Guarda (ou apaga, se vier vazia) a chave da IA. Ela nunca é devolvida."""
    chave = chave.strip()
    if not chave:
        ia.remove_key()
        return {"ia": bool(ia.key())}
    if not re.fullmatch(r"sk-ant-[A-Za-z0-9_-]{20,300}", chave):
        raise HTTPException(400, "Essa chave não parece certa. Ela começa com sk-ant- . Copie de novo, inteira.")
    try:
        ia.save_key(chave)
    except ia.IAError as exc:
        raise HTTPException(400, str(exc))
    return {"ia": True}


@app.get("/api/projetos")
def list_projects():
    keys = ("id", "name", "status", "progress", "message", "created", "version")
    return [{k: p[k] for k in keys} for p in store.all_projects()]


@app.post("/api/projetos")
def new_project(url: str = Body("", embed=True), so_baixar: bool = Body(False, embed=True)):
    url = url.strip()[:500]
    if url and not url.startswith("http"):
        url = "https://" + url
    if url and not download.valid_url(url):
        raise HTTPException(400, "Esse link não parece ser de um Reel do Instagram. Copie o link de novo.")
    project = store.create(url)
    if so_baixar:
        project = store.update(project["id"], only_download=True)
    return public(project)


@app.get("/api/projetos/{pid}")
def show(pid: str):
    return public(get(pid))


def project_size(pid):
    return sum(f.stat().st_size for f in store.pdir(pid).iterdir() if f.is_file())


def save_upload(upload: UploadFile, dest: Path):
    total = 0
    with open(dest, "wb") as out:
        while chunk := upload.file.read(MB):
            total += len(chunk)
            if total > MAX_FILE_MB * MB:
                out.close()
                dest.unlink()
                raise HTTPException(413, f"Arquivo grande demais. O limite é {MAX_FILE_MB} MB.")
            out.write(chunk)
    if shutil.disk_usage(dest).free < 2000 * MB:
        dest.unlink()
        raise HTTPException(507, "O servidor está quase sem espaço. Exclua projetos antigos.")


@app.post("/api/projetos/{pid}/arquivo")
def upload_file(pid: str, tipo: str = Form(...), arquivo: UploadFile = File(...)):
    project = idle(pid)
    if project_size(pid) > MAX_PROJECT_MB * MB:
        raise HTTPException(413, "Este projeto já está cheio. Apague vídeos dele ou crie outro.")
    folder = store.pdir(pid)
    temp = TMP / f"envio-{uuid.uuid4().hex}"
    save_upload(arquivo, temp)
    name = uuid.uuid4().hex[:8]
    try:
        image = None
        try:
            with Image.open(temp) as img:
                image = ImageOps.exif_transpose(img).convert("RGBA")
        except Exception:
            pass
        if tipo == "logo":
            if image is None:
                raise HTTPException(400, "A logo precisa ser uma imagem (PNG ou JPG).")
            image.thumbnail((1000, 1000))
            image.save(folder / "logo.png")
            old = project["settings"].get("logo") or {"width": 220, "x": 1.0, "y": 0.0}
            project["settings"]["logo"] = {**old, "file": "logo.png"}
            return public(store.update(pid, settings=project["settings"]))
        if tipo == "fundo" and image is not None:
            image.thumbnail((3000, 3000))
            image.convert("RGB").save(folder / f"fundo-{name}.jpg", quality=92)
            item = {"id": name, "file": f"fundo-{name}.jpg", "kind": "foto"}
        else:
            try:
                info = media.probe(temp)
            except media.MediaError:
                raise HTTPException(400, "Não reconheci esse arquivo. Envie um vídeo MP4/MOV ou uma foto.")
            if tipo == "musica":
                if not info["audio"]:
                    raise HTTPException(400, "Esse arquivo não tem som.")
                media.run(["ffmpeg", "-v", "error", "-y", *media.SAFE, "-i", str(temp), "-vn", "-c:a", "aac",
                           "-b:a", "192k", str(folder / "musica.m4a")])
                project["settings"]["music"] = "musica.m4a"
                return public(store.update(pid, settings=project["settings"]))
            if not info["video"] or info["video_duration"] < 0.2:
                raise HTTPException(400, "Envie um vídeo ou uma foto.")
            if tipo == "modelo":
                try:
                    worker.set_model(pid, temp)
                except worker.Friendly as exc:
                    raise HTTPException(400, str(exc))
                (folder / "resultado.mp4").unlink(missing_ok=True)
                store.update(pid, analysis=None)
                return public(store.enqueue(pid))
            item = {"id": name, "file": f"fundo-{name}", "kind": "video"}
            shutil.move(str(temp), folder / item["file"])
        item.update(name=(arquivo.filename or "arquivo")[:80], zoom=1.0, x=0.5, y=0.5)
        project = store.update(pid, backgrounds=get(pid)["backgrounds"] + [item])
        return public(project)
    finally:
        temp.unlink(missing_ok=True)


@app.delete("/api/projetos/{pid}/fundo/{bid}")
def remove_background(pid: str, bid: str):
    project = idle(pid)
    for b in project["backgrounds"]:
        if b["id"] == bid:
            (store.pdir(pid) / b["file"]).unlink(missing_ok=True)
    return public(store.update(pid, backgrounds=[b for b in project["backgrounds"] if b["id"] != bid]))


@app.post("/api/projetos/{pid}/reler")
def read_again(pid: str):
    """Lê o modelo de novo (os ajustes feitos nos textos são perdidos)."""
    idle(pid)
    if not (store.pdir(pid) / "model.mp4").exists():
        raise HTTPException(409, "Este projeto ainda não tem o vídeo modelo.")
    for old in store.pdir(pid).glob("figura-*.png"):
        old.unlink()
    store.update(pid, analysis=None)
    return public(store.enqueue(pid))


@app.post("/api/projetos/{pid}/criar")
def create_video(pid: str):
    project = idle(pid)
    if not project["url"] and not (store.pdir(pid) / "model.mp4").exists():
        return public(store.update(pid, status="precisa_mp4", message="Envie o MP4 do Reel modelo."))
    return public(store.enqueue(pid))


def number(value, lo, hi, default):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return min(hi, max(lo, value)) if value == value else default


def color(value, default):
    return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else default


def clean_text(t: dict) -> dict:
    img = str(t.get("img", ""))
    figure = ({"type": "figura", "img": img}
              if t.get("type") == "figura" and re.fullmatch(r"figura-[0-9a-f]{8}\.png", img) else {})
    return {
        **figure,
        "id": str(t.get("id") or uuid.uuid4().hex[:8])[:16], "text": str(t.get("text", ""))[:400],
        "cx": number(t.get("cx"), 0, 1080, 540), "cy": number(t.get("cy"), 0, 1920, 960),
        "size": int(number(t.get("size"), 12, 250, 60)),
        "font": t.get("font") if t.get("font") in fonts.FONTS else fonts.DEFAULT_FONT,
        "color": color(t.get("color"), "#ffffff"), "stroke_color": color(t.get("stroke_color"), "#000000"),
        "stroke_w": int(number(t.get("stroke_w"), 0, 20, 0)), "box_color": color(t.get("box_color"), "#000000"),
        "box_alpha": number(t.get("box_alpha"), 0, 1, 0), "box_pad_x": int(number(t.get("box_pad_x"), 0, 100, 20)),
        "box_pad_y": int(number(t.get("box_pad_y"), 0, 100, 14)), "box_radius": int(number(t.get("box_radius"), 0, 80, 16)),
        "start": number(t.get("start"), 0, 600, 0), "end": number(t.get("end"), 0, 600, 3),
        "anim": t.get("anim") if t.get("anim") in ("nenhuma", "fade", "slide", "pop") else "nenhuma",
        "anim_dur": number(t.get("anim_dur"), 0, 3, 0.3), "dx": number(t.get("dx"), -600, 600, 0),
        "dy": number(t.get("dy"), -600, 600, 0), "ignored": bool(t.get("ignored")),
        "reason": str(t.get("reason", ""))[:80], "box_ext_l": int(number(t.get("box_ext_l"), 0, 500, 0)),
        "box_ext_r": int(number(t.get("box_ext_r"), 0, 500, 0)),
    }


def apply_edits(project: dict, data: dict) -> dict:
    """Valida o que veio da tela de ajustes antes de usar."""
    if project["analysis"] and isinstance(data.get("texts"), list):
        project["analysis"]["texts"] = [clean_text(t) for t in data["texts"][:200]]
    s = project["settings"]
    if isinstance(data.get("keep"), list):
        s["keep"] = [[int(number(r[0], 0, 1079, 0)), int(number(r[1], 0, 1919, 0)),
                      int(number(r[2], 1, 1080, 1)), int(number(r[3], 1, 1920, 1))] for r in data["keep"][:6]]
    if "contact" in data:
        c = data["contact"] or {}
        s["contact"] = {"text": str(c.get("text", ""))[:120], "y": number(c.get("y"), 150, 1780, 1680),
                        "size": int(number(c.get("size"), 20, 90, 44))}
    if "handle" in data:
        h = data["handle"] or {}
        s["handle"] = {"text": re.sub(r"[^A-Za-z0-9._]", "", str(h.get("text", "")))[:30], "show": bool(h.get("show")),
                       "y": number(h.get("y"), 150, 1780, 1560), "size": int(number(h.get("size"), 20, 90, 46))}
    if "logo" in data:
        lg = data["logo"]
        s["logo"] = None if not lg or not s.get("logo") else {
            "file": "logo.png", "width": int(number(lg.get("width"), 60, 800, 220)),
            "x": number(lg.get("x"), 0, 1, 1), "y": number(lg.get("y"), 0, 1, 0)}
    if "music" in data and not data["music"]:
        s["music"] = None
    if isinstance(data.get("backgrounds"), list):
        frames = {b.get("id"): b for b in data["backgrounds"] if isinstance(b, dict)}
        for b in project["backgrounds"]:
            f = frames.get(b["id"])
            if f:
                b.update(zoom=number(f.get("zoom"), 1, 3, 1), x=number(f.get("x"), 0, 1, .5),
                         y=number(f.get("y"), 0, 1, .5))
    if data.get("only_download") is False and project.get("only_download"):
        project["only_download"] = False      # agora quer trocar o fundo deste vídeo
        project.update(status="novo", message="")
    if str(data.get("name", "")).strip():
        project["name"] = str(data["name"]).strip()[:80]
    if "caption" in data:
        project["caption"] = str(data["caption"])[:5000]
    return project


@app.put("/api/projetos/{pid}")
def edit(pid: str, data: dict = Body(...)):
    project = apply_edits(idle(pid), data)
    store.save(project)
    return public(project)


def jpeg(image: Image.Image):
    buf = io.BytesIO()
    image.convert("RGB").resize((540, 960)).save(buf, "JPEG", quality=85)
    return Response(buf.getvalue(), media_type="image/jpeg")


@app.post("/api/projetos/{pid}/previa")
def preview(pid: str, data: dict = Body(...)):
    project = idle(pid)
    if not project["analysis"]:
        raise HTTPException(409, "O modelo ainda não foi lido.")
    project = apply_edits(project, data)
    try:
        return jpeg(render.preview_frame(store.pdir(pid), project, number(data.get("t"), 0, 600, 0)))
    except (media.MediaError, StopIteration):
        raise HTTPException(500, "Não consegui montar a prévia.")


@app.get("/api/projetos/{pid}/quadro-modelo")
def model_frame(pid: str, t: float = 0):
    get(pid)
    frame = next(media.model_frames(store.pdir(pid) / "model.mp4", number(t, 0, 600, 0), 1), None)
    if frame is None:
        raise HTTPException(404, "Sem imagem nesse momento.")
    return jpeg(Image.fromarray(frame))


@app.get("/api/projetos/{pid}/arquivo/{kind}")
def get_file(pid: str, kind: str, baixar: int = 0):
    get(pid)
    if kind == "miniatura" and (store.pdir(pid) / "resultado.mp4").exists():
        if not (store.pdir(pid) / "miniatura_resultado.jpg").exists():
            worker.result_thumbnail(store.pdir(pid))     # vídeos criados antes desta versão
        if (store.pdir(pid) / "miniatura_resultado.jpg").exists():
            return FileResponse(store.pdir(pid) / "miniatura_resultado.jpg")
    names = {"resultado": "resultado.mp4", "modelo": "model.mp4", "miniatura": "miniatura.jpg"}
    if kind not in names or not (store.pdir(pid) / names[kind]).exists():
        raise HTTPException(404, "Arquivo não encontrado.")
    return FileResponse(store.pdir(pid) / names[kind],
                        filename=f"troca-fundo-{pid[:6]}.mp4" if baixar else None)


@app.post("/api/projetos/{pid}/duplicar")
def duplicate(pid: str):
    idle(pid)
    return public(store.duplicate(pid))


@app.delete("/api/projetos/{pid}")
def delete(pid: str):
    if get(pid)["status"] == "processando":
        raise HTTPException(409, "Espere o processamento terminar para excluir.")
    store.delete(pid)
    return {"ok": True}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
