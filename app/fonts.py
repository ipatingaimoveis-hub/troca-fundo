from functools import lru_cache
from PIL import ImageFont
from .config import FONTS_DIR

# chave: (nome exibido, arquivo, peso da fonte variável)
FONTS = {
    "montserrat-black": ("Montserrat Black", "Montserrat.ttf", "Black"),
    "montserrat-bold": ("Montserrat Bold", "Montserrat.ttf", "Bold"),
    "montserrat": ("Montserrat Médio", "Montserrat.ttf", "Medium"),
    "poppins-extrabold": ("Poppins ExtraBold", "Poppins-ExtraBold.ttf", None),
    "poppins-semibold": ("Poppins SemiBold", "Poppins-SemiBold.ttf", None),
    "poppins": ("Poppins", "Poppins-Regular.ttf", None),
    "inter-bold": ("Inter Bold", "Inter.ttf", "Bold"),
    "inter": ("Inter", "Inter.ttf", "Regular"),
    "roboto-bold": ("Roboto Bold", "Roboto.ttf", "Bold"),
    "roboto": ("Roboto", "Roboto.ttf", "Regular"),
    "anton": ("Anton", "Anton.ttf", None),
    "bebas": ("Bebas Neue", "BebasNeue.ttf", None),
    "oswald-bold": ("Oswald Bold", "Oswald.ttf", "Bold"),
    "archivo-black": ("Archivo Black", "ArchivoBlack.ttf", None),
    "league-spartan": ("League Spartan Bold", "LeagueSpartan.ttf", "Bold"),
    "playfair-bold": ("Playfair Bold", "Playfair.ttf", "Bold"),
    "lobster": ("Lobster", "Lobster.ttf", None),
    "courier-prime": ("Courier Bold", "CourierPrime.ttf", None),
}
DEFAULT_FONT = "montserrat-bold"


@lru_cache(maxsize=256)
def load(key: str, size: int) -> ImageFont.FreeTypeFont:
    _, filename, weight = FONTS.get(key, FONTS[DEFAULT_FONT])
    font = ImageFont.truetype(str(FONTS_DIR / filename), max(6, int(size)))
    if weight:
        font.set_variation_by_name(weight)
    return font
