import json, shutil, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import analyze, media, render

src, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
shutil.copy(src / "modelo.mp4", out / "model.mp4")
shutil.copy(src / "novo.mp4", out / "bg.mp4")
info = media.probe(out / "model.mp4")
media.extract_audio(out / "model.mp4", out / "audio.m4a", info)
t = time.time()
res = analyze.analyze(out / "model.mp4")
print("analise", round(time.time() - t, 1), "s; cortes", res["cuts"])
for x in res["texts"]:
    print(json.dumps(x, ensure_ascii=False))
(out / "analise.json").write_text(json.dumps(res, ensure_ascii=False))
t = time.time()
render.render(out, {"backgrounds": [{"file": "bg.mp4", "kind": "video"}], "analysis": res, "settings": {}})
print("montagem", round(time.time() - t, 1), "s")
