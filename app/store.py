"""Projetos salvos em disco (um diretório com projeto.json para cada um)."""
import json
import re
import shutil
import threading
import time
import uuid
from .config import PROJECTS

_lock = threading.RLock()
BUSY = ("na_fila", "processando")


def pdir(pid: str):
    if not re.fullmatch(r"[0-9a-f]{12}", pid):
        raise KeyError(pid)
    return PROJECTS / pid


def load(pid: str) -> dict:
    with _lock:
        path = pdir(pid) / "projeto.json"
        if not path.exists():
            raise KeyError(pid)
        return json.loads(path.read_text(encoding="utf-8"))


def save(project: dict) -> None:
    with _lock:
        path = pdir(project["id"]) / "projeto.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)


def update(pid: str, **fields) -> dict:
    with _lock:
        project = load(pid)
        project.update(fields)
        save(project)
        return project


def create(url: str = "", name: str = "") -> dict:
    pid = uuid.uuid4().hex[:12]
    pdir(pid).mkdir(parents=True)
    project = {"id": pid, "name": name or time.strftime("Projeto %d/%m %H:%M"), "created": time.time(),
               "url": url, "status": "novo", "message": "", "progress": 0, "queued_at": 0,
               "caption": "", "backgrounds": [], "analysis": None,
               "settings": {"keep": [], "logo": None, "contact": None, "music": None},
               "version": 0}
    save(project)
    return project


def all_projects() -> list:
    out = []
    for d in PROJECTS.iterdir():
        try:
            out.append(load(d.name))
        except (KeyError, ValueError):
            continue
    return sorted(out, key=lambda p: -p["created"])


def enqueue(pid: str) -> dict:
    return update(pid, status="na_fila", progress=0, message="Na fila", queued_at=time.time())


def duplicate(pid: str) -> dict:
    """Mesmo modelo (e textos ajustados), pronto para receber outro vídeo."""
    src = load(pid)
    new = create(src["url"], (src["name"] + " (cópia)")[:80])
    for name in ("model.mp4", "audio.m4a", "miniatura.jpg", src["settings"].get("music"),
                 (src["settings"].get("logo") or {}).get("file"),
                 *(f.name for f in pdir(pid).glob("figura-*.png"))):
        if name and (pdir(pid) / name).exists():
            shutil.copy(pdir(pid) / name, pdir(new["id"]) / name)
    status = "precisa_video" if src["analysis"] else "novo"
    return update(new["id"], caption=src["caption"], analysis=src["analysis"], settings=src["settings"],
                  status=status, message="Envie o vídeo novo" if src["analysis"] else "")


def delete(pid: str) -> None:
    with _lock:
        shutil.rmtree(pdir(pid))
