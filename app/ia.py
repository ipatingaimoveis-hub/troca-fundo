"""Leitura dos textos com IA (Claude): palavras certas, acentos, fonte mais parecida.

É opcional e paga por uso. Sem chave, o sistema usa só a leitura local. Os tempos,
posições, animações e emojis continuam sendo medidos no próprio servidor.
"""
import base64
import io
import json
import logging
import os

import anthropic
from PIL import Image, ImageDraw

from . import fonts
from .config import DATA, FPS
from .media import model_frames

log = logging.getLogger("troca-fundo")

MODEL = "claude-opus-5-6"
KEY_FILE = DATA / "ia.key"
SIZE = (720, 1280)          # quadros enviados (não são reduzidos de novo pela API)
SCALE = 1080 / SIZE[0]
MAX_FRAMES = 140            # teto por vídeo (custo)
PER_REQUEST = 20


class IAError(Exception):
    """Mensagem em linguagem simples, mostrada na tela."""


def key() -> str:
    try:
        return KEY_FILE.read_text().strip()
    except OSError:
        return os.environ.get("ANTHROPIC_API_KEY", "")


def client(api_key: str = ""):
    return anthropic.Anthropic(api_key=api_key or key(), timeout=600)


def explain(exc: Exception) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return "a chave da IA não foi aceita. Confira a chave na tela inicial"
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "a sua conta da IA não tem permissão para usar este modelo"
    if isinstance(exc, anthropic.RateLimitError):
        return "a IA está com o limite de uso atingido. Tente de novo em alguns minutos"
    if isinstance(exc, anthropic.APIStatusError) and "credit" in str(exc).lower():
        return "a sua conta da IA está sem créditos. Coloque créditos em platform.claude.com"
    if isinstance(exc, anthropic.APIConnectionError):
        return "não consegui falar com a IA. Verifique a internet do servidor"
    return "a IA não conseguiu responder agora"


def save_key(value: str) -> None:
    """Testa a chave (consulta gratuita) e guarda só no servidor."""
    try:
        client(value).models.retrieve(MODEL)
    except anthropic.AnthropicError as exc:
        raise IAError(f"Não salvei: {explain(exc)}.")
    KEY_FILE.touch(mode=0o600)
    KEY_FILE.chmod(0o600)
    KEY_FILE.write_text(value)


def remove_key() -> None:
    KEY_FILE.unlink(missing_ok=True)


def choose_frames(spans, total):
    """Quadros que mostram TODOS os textos (inclusive legenda palavra por palavra), mais alguns
    espalhados para achar o que o leitor local não viu."""
    chosen = []
    for first, last in sorted(spans, key=lambda s: s[1]):
        if not any(first <= f <= last for f in chosen):
            # perto do fim do intervalo (a animação já terminou), sem passar dele
            chosen.append(min(total - 1, first + int((last - first) * 0.7)))
    for f in range(min(total - 1, 15), total, 45):
        if all(abs(f - c) > 20 for c in chosen):
            chosen.append(f)
    return sorted(set(chosen))[:MAX_FRAMES]


def font_sheet() -> Image.Image:
    """Cartela com todas as fontes disponíveis, para a IA comparar o desenho das letras."""
    row = 92
    sheet = Image.new("RGB", (900, row * len(fonts.FONTS)), "white")
    draw = ImageDraw.Draw(sheet)
    for i, name in enumerate(fonts.FONTS):
        draw.text((12, i * row + 34), name, font=fonts.load("roboto", 22), fill=(200, 0, 0))
        draw.text((250, i * row + 16), "Ação Rg 123 QUADRA", font=fonts.load(name, 52), fill="black")
    return sheet


def picture(image: Image.Image, fmt="JPEG") -> dict:
    buf = io.BytesIO()
    image.save(buf, fmt, quality=90)
    return {"type": "image", "source": {"type": "base64", "media_type": f"image/{fmt.lower()}",
                                        "data": base64.standard_b64encode(buf.getvalue()).decode()}}


def obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def schema() -> dict:
    s, b, n = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
    font = {"type": "string", "enum": list(fonts.FONTS)}
    return obj(
        itens={"type": "array", "items": obj(numero=n, texto=s, e_texto_do_video=b, fonte=font)},
        faltando={"type": "array", "items": obj(texto=s, quadro=n, x0=n, y0=n, x1=n, y1=n, fonte=font,
                                                cor=s, cor_contorno=s, tem_contorno=b, cor_tarja=s, tem_tarja=b)})


PROMPT = """Os quadros acima são de um Reel em português do Brasil. Um editor colocou textos por cima do vídeo \
(títulos, preços, avisos, chamadas). Vamos redesenhar exatamente esses textos sobre outro vídeo, então cada letra, \
acento, número, sinal e maiúscula ou minúscula precisa ser igual ao original.

Abaixo está o que um leitor automático encontrou. Ele erra palavras com frequência. Cada item traz a posição da \
linha, em pixels do quadro de {w}x{h}, e os quadros em que aparece:
{items}

Em "itens", responda cada número da lista:
- texto: o que está escrito dentro daquela caixa, exatamente como aparece (uma linha). Copie também os emojis que \
fizerem parte da linha. Não corrija nem complete o que o autor escreveu.
- e_texto_do_video: true se é texto colocado pelo editor. false se faz parte do cenário filmado (placa, fachada, \
camiseta, embalagem), se é @ de perfil, nome de usuário ou marca-d'água de quem publicou, ou se não é texto.
- fonte: a fonte da cartela com o desenho mais parecido (peso, largura e formato das letras).

Em "faltando", liste cada linha de texto do editor que aparece nos quadros e não está na lista: o texto, o número do \
quadro onde aparece melhor, a caixa justa em volta das letras (x0, y0, x1, y1 em pixels do quadro), a fonte e as \
cores em #rrggbb. Nunca liste @ de perfil, nome de usuário nem marca-d'água. Muitos Reels têm legenda falada que \
muda palavra por palavra: leia cada caixa só nos quadros indicados para ela. Se não faltar nada, devolva a lista vazia."""


def ask(api, sheet, numbers, frames, items, which) -> dict:
    """Um pedido à IA: um grupo de quadros e os textos que aparecem neles."""
    content = [{"type": "text", "text": "Cartela das fontes disponíveis (nome em vermelho):"}, sheet]
    for n, idx in enumerate(numbers):
        content += [{"type": "text", "text": f"Quadro {n} (aos {idx / FPS:.1f} s):"}, picture(frames[idx])]
    lines = []
    for number in which:
        it = items[number]
        box = [round(v / SCALE) for v in it["_rect"]]
        seen = [n for n, idx in enumerate(numbers) if it["_first"] <= idx <= it["_last"]]
        lines.append(f'{number}. "{it["text"]}" caixa {box} quadros {seen}')
    content.append({"type": "text", "text": PROMPT.format(w=SIZE[0], h=SIZE[1], items="\n".join(lines) or "(nada)")})
    with api.beta.messages.stream(
        model=MODEL, max_tokens=32000, messages=[{"role": "user", "content": content}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema()}},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
    ) as stream:
        response = stream.get_final_message()
    if response.stop_reason != "end_turn":
        raise IAError("a IA não terminou a leitura")
    log.info("IA: %s tokens de entrada, %s de saída", response.usage.input_tokens, response.usage.output_tokens)
    return json.loads(next(b.text for b in reversed(response.content) if b.type == "text"))


def review(path, items, total, spans=()) -> dict:
    """items: dicts com text, _rect (1080x1920), _first e _last (quadros). spans: intervalos em que
    o detector viu algum texto, mesmo que não tenha conseguido ler. Devolve a resposta da IA."""
    numbers = choose_frames([(i["_first"], i["_last"]) for i in items] + list(spans), total)
    wanted = set(numbers)
    frames = {}
    for idx, frame in enumerate(model_frames(path)):
        if idx in wanted:
            frames[idx] = Image.fromarray(frame).resize(SIZE, Image.LANCZOS)
    numbers = sorted(frames)
    data = {"itens": [], "faltando": [], "frames": numbers}
    pending = set(range(len(items)))
    try:
        api, sheet = client(), picture(font_sheet(), "PNG")
        for start in range(0, len(numbers), PER_REQUEST):
            group = numbers[start:start + PER_REQUEST]
            which = sorted(n for n in pending
                           if any(items[n]["_first"] <= idx <= items[n]["_last"] for idx in group))
            pending -= set(which)
            part = ask(api, sheet, group, frames, items, which)
            data["itens"] += [a for a in part["itens"] if a["numero"] in which]
            data["faltando"] += [{**m, "quadro": start + m["quadro"]} for m in part["faltando"]
                                 if 0 <= m["quadro"] < len(group)]
    except anthropic.AnthropicError as exc:
        log.warning("IA falhou: %s", exc)
        raise IAError(explain(exc))
    except (ValueError, StopIteration) as exc:
        log.warning("IA respondeu algo inesperado: %s", exc)
        raise IAError("a IA respondeu de um jeito que não entendi")
    return data
