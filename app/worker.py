"""Fila: um vídeo por vez, continua mesmo com o navegador fechado."""
import logging
import shutil
import threading
import time
import traceback

from . import store, media, analyze, render, download
from .config import TMP, TMP_DAYS, PROJECTS, MAX_MODEL_SECONDS

log = logging.getLogger("troca-fundo")


class Friendly(Exception):
    pass


def set_model(pid: str, source) -> None:
    """Prepara o vídeo modelo (baixado ou enviado) e extrai o áudio original."""
    folder = store.pdir(pid)
    info = media.probe(source)
    if not info["video"] or info["video_duration"] < 1:
        raise Friendly("Esse arquivo não é um vídeo válido. Envie o MP4 do Reel.")
    if info["video_duration"] > MAX_MODEL_SECONDS:
        raise Friendly(f"O modelo passa de {MAX_MODEL_SECONDS // 60} minutos. Use um Reel mais curto.")
    media.extract_audio(source, folder / "audio.m4a", info)
    shutil.move(str(source), folder / "model.mp4")
    media.run(["ffmpeg", "-v", "error", "-y", "-ss", "0.5", "-i", str(folder / "model.mp4"), "-frames:v", "1",
               "-vf", "scale=270:-2", str(folder / "miniatura.jpg")])


def result_thumbnail(folder) -> None:
    """Miniatura do vídeo pronto, para a lista da tela inicial."""
    try:
        media.run(["ffmpeg", "-v", "error", "-y", "-ss", "0.5", "-i", str(folder / "resultado.mp4"), "-frames:v", "1",
                   "-vf", "scale=270:-2", str(folder / "miniatura_resultado.jpg")])
    except media.MediaError:
        log.warning("não consegui criar a miniatura")


def process(pid: str) -> None:
    folder = store.pdir(pid)
    last = [0.0]

    def progress(lo, hi):
        def cb(pct, msg):
            if time.time() - last[0] > 0.7:
                last[0] = time.time()
                store.update(pid, progress=int(lo + (hi - lo) * pct / 100), message=msg)
        return cb

    project = store.update(pid, status="processando", progress=1, message="Começando")
    if not (folder / "model.mp4").exists():
        store.update(pid, message="Baixando o Reel", progress=3)
        work = TMP / pid
        work.mkdir(exist_ok=True)
        try:
            if not download.valid_url(project["url"]):
                raise ValueError("sem link")
            file, caption = download.download(project["url"], work)
            set_model(pid, file)
        except Exception as exc:
            log.warning("download falhou: %s", exc)
            store.update(pid, status="precisa_mp4", progress=0,
                         message="Não consegui baixar o Reel. Baixe pelo SnapInsta (ou pelo outro baixador) e envie o MP4 aqui.")
            return
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if caption and not project["caption"]:
            store.update(pid, caption=caption)

    project = store.load(pid)
    if project.get("only_download"):
        store.update(pid, status="baixado", progress=100, message="Vídeo baixado, sem trocar o fundo")
        return

    if not project["analysis"]:
        result = analyze.analyze(folder / "model.mp4", progress(5, 55))
        project = store.update(pid, analysis=result)

    if not project["backgrounds"]:
        store.update(pid, status="precisa_video", progress=0,
                     message="Modelo lido. Falta o vídeo novo: envie quando quiser.")
        return

    render.render(folder, project, progress(55, 99))
    result_thumbnail(folder)
    store.update(pid, status="pronto", progress=100, message="Vídeo pronto", version=project["version"] + 1)


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, Friendly):
        return str(exc)
    text = str(exc)
    if "No space left" in text:
        return "Acabou o espaço no servidor. Exclua projetos antigos e tente de novo."
    if isinstance(exc, MemoryError):
        return "Faltou memória no servidor. Tente um vídeo menor."
    if isinstance(exc, media.MediaError):
        return "Não consegui ler um dos arquivos. Envie o vídeo de novo (de preferência em MP4) e toque em Criar vídeo."
    return "Algo deu errado. Toque em Tentar de novo. Se repetir, me mande o nome do projeto."


def loop() -> None:
    last_clean = 0.0
    while True:
        try:
            if time.time() - last_clean > 6 * 3600:
                cleanup()
                last_clean = time.time()
            queue = sorted((p for p in store.all_projects() if p["status"] == "na_fila"), key=lambda p: p["queued_at"])
            if not queue:
                time.sleep(1.5)
                continue
            pid = queue[0]["id"]
            try:
                process(pid)
            except KeyError:
                pass    # projeto excluído durante o processamento
            except Exception as exc:
                log.error("erro no projeto %s\n%s", pid, traceback.format_exc())
                try:
                    store.update(pid, status="erro", progress=0, message=friendly_error(exc))
                except (KeyError, OSError):
                    pass
        except Exception:
            log.error(traceback.format_exc())
            time.sleep(5)


def cleanup() -> None:
    """Apaga temporários com mais de 7 dias. Os projetos ficam até serem excluídos."""
    limit = time.time() - TMP_DAYS * 86400
    stale = list(TMP.iterdir())
    for folder in PROJECTS.iterdir():
        stale += [*folder.glob("*.parte.mp4"), *folder.glob("*.log"), *folder.glob("*.tmp")]
    for path in stale:
        try:
            if path.stat().st_mtime < limit:
                shutil.rmtree(path) if path.is_dir() else path.unlink()
        except OSError:
            pass


def start() -> None:
    # Se o servidor reiniciou no meio de um vídeo, ele volta para a fila.
    for p in store.all_projects():
        if p["status"] == "processando":
            store.enqueue(p["id"])
    threading.Thread(target=loop, daemon=True, name="fila").start()
