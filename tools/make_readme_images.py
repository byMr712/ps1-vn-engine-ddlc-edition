#!/usr/bin/env python3
"""Собирает картинки для README из ассетов самого порта.

Ничего не запускает и не трогает сборку: только читает art/, ui/ и
instruments-шрифт и складывает готовые PNG в images/.
"""

import os
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "images")

FONT = os.environ.get("VN_FONT", "")
if not FONT or not os.path.exists(FONT):
    for p in (r"C:\Windows\Fonts\DejaVuSans.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if os.path.exists(p):
            FONT = p
            break
if not FONT or not os.path.exists(FONT):
    raise SystemExit("нет DejaVuSans.ttf — задайте VN_FONT")

FONT_BOLD = os.path.join(os.path.dirname(FONT), "DejaVuSans-Bold.ttf")
if not os.path.exists(FONT_BOLD):
    FONT_BOLD = FONT

os.makedirs(OUT, exist_ok=True)


def load(path):
    return Image.open(os.path.join(ROOT, path)).convert("RGBA")


def text(d, xy, s, font, fill, shadow=True, anchor=None):
    if shadow:
        d.text((xy[0] + 1, xy[1] + 1), s, font=font, fill=(20, 8, 16, 220),
               anchor=anchor)
    d.text(xy, s, font=font, fill=fill, anchor=anchor)


def nameplate(canvas, x, y, name, font):
    """Плашка имени 9-slice, как в движке: края 12 px, середина тянется."""
    src = load("ui/namebox.png")
    w = int(font.getlength(name)) + 24
    if w < 36:
        w = 36
    cap = 12
    plate = Image.new("RGBA", (w, 22), (0, 0, 0, 0))
    plate.paste(src.crop((0, 0, cap, 22)), (0, 0))
    mid = src.crop((12, 0, 13, 22)).resize((w - 2 * cap, 22), Image.NEAREST)
    plate.paste(mid, (cap, 0))
    plate.paste(src.crop((src.width - cap, 0, src.width, 22)), (w - cap, 0))
    canvas.alpha_composite(plate, (x, y))
    d = ImageDraw.Draw(canvas)
    tw = int(font.getlength(name))
    tx = x + (w - tw) // 2
    text(d, (tx, y + 3), name, font, (255, 255, 255, 255), shadow=True)


def wrap(d, s, font, maxw):
    words = s.split()
    lines, cur = [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if cur and d.textlength(test, font=font) > maxw:
            lines.append(cur)
            cur = w
        else:
            cur = test
    if cur:
        lines.append(cur)
    return lines


def tile_title(lang):
    im = load("art/bg/ddlc_title.png")
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(FONT, 14)
    items = (["NEW GAME", "LOAD", "SETTINGS", "HELP", "QUIT"] if lang == "en"
             else ["НОВАЯ ИГРА", "ЗАГРУЗИТЬ", "НАСТРОЙКИ", "ПОМОЩЬ", "ВЫХОД"])
    y = 112
    for i, s in enumerate(items):
        sel = (i == 0)
        text(d, (9, y), s, font,
             (255, 200, 220, 255) if sel else (250, 250, 250, 255))
        y += 22
    return im


def tile_dialogue(lang):
    im = load("art/bg/club_day.png")
    ch = load("art/char/sayori/4r.png")
    im.alpha_composite(ch, (32, -9))
    d = ImageDraw.Draw(im)

    box = load("ui/textbox.png")
    im.alpha_composite(box, (24, 170))

    font = ImageFont.truetype(FONT, 14)
    name = "Sayori" if lang == "en" else "Саёри"
    nameplate(im, 24, 152, name, font)
    d = ImageDraw.Draw(im)

    if lang == "en":
        line = ("Heeeeeeyyy!! I was waiting for you, "
                "you know? Let's walk to school together!")
    else:
        line = ("Привеееет!! Я тебя ждала, "
                "ты же знаешь? Пойдём вместе в школу!")
    lines = wrap(d, line, font, 250)[:3]
    for i, s in enumerate(lines):
        text(d, (36, 178 + i * 18), s, font, (255, 255, 255, 255))
    return im


def tile_poem(lang):
    im = load("art/bg/poem.png")
    # Девушки-стикеры внизу, как их рисует poem_draw()/stickers_draw().
    for i, tag in enumerate(("s", "n", "y")):
        p = os.path.join(ROOT, "ui", "poem", f"{tag}1.png")
        if os.path.exists(p):
            im.alpha_composite(Image.open(p).convert("RGBA"), (24 + i * 50, 166))
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(FONT, 14)
    words = (["happiness", "sadness", "death", "tragedy", "alone",
              "love", "pain", "joy", "hope", "fear"] if lang == "en"
             else ["счастье", "грусть", "смерть", "трагедия", "одиночество",
                   "любовь", "боль", "радость", "надежда", "страх"])
    for i, w in enumerate(words):
        x = 22 + (i % 2) * 150
        y = 24 + (i // 2) * 24
        d.rounded_rectangle((x - 8, y - 4, x + 134, y + 18),
                            radius=3, fill=(255, 168, 210, 235))
        text(d, (x, y), w, font, (35, 25, 30, 255), shadow=False)
    text(d, (260, 6), "1/10", font, (40, 25, 35, 255), shadow=False)
    return im


def tile_pause(lang):
    im = load("art/bg/club_day.png")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 320, 240), fill=(18, 6, 14, 150))
    d.rounded_rectangle((18, 28, 302, 218), radius=6, fill=(255, 189, 225, 255))
    d.rounded_rectangle((22, 32, 298, 214), radius=5, fill=(255, 244, 250, 255))
    font = ImageFont.truetype(FONT, 14)
    title = "PAUSED" if lang == "en" else "ПАУЗА"
    text(d, (34, 40), title, font, (214, 51, 132, 255), shadow=False)
    items = (["RESUME", "SAVE", "LOAD", "SETTINGS", "HELP",
              "MAIN MENU", "QUIT"] if lang == "en"
             else ["ПРОДОЛЖИТЬ", "СОХРАНИТЬ", "ЗАГРУЗИТЬ", "НАСТРОЙКИ",
                   "ПОМОЩЬ", "ГЛАВНОЕ МЕНЮ", "ВЫХОД"])
    for i, s in enumerate(items):
        y = 72 + i * 20
        if i == 2:
            d.rounded_rectangle((30, y - 3, 290, y + 16), radius=3,
                                fill=(255, 189, 225, 255))
        text(d, (40, y), s, font,
             (90, 20, 60, 255) if i == 2 else (60, 30, 45, 255), shadow=False)
    return im


def rounded(im, radius):
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, im.width - 1, im.height - 1), radius=radius, fill=255)
    out = Image.new("RGBA", im.size, (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    return out


def collage(lang):
    tiles = [tile_title(lang), tile_dialogue(lang),
             tile_poem(lang), tile_pause(lang)]

    tw, th = 640, 480
    pad, gap = 28, 22
    W = pad * 2 + tw * 2 + gap
    H = pad * 2 + th * 2 + gap
    out = Image.new("RGB", (W, H), (247, 238, 244))
    for i, t in enumerate(tiles):
        tile = t.resize((tw, th), Image.NEAREST).convert("RGB")
        x = pad + (i % 2) * (tw + gap)
        y = pad + (i // 2) * (th + gap)

        shadow = Image.new("RGBA", (tw + 8, th + 8), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            (4, 4, tw + 3, th + 3), radius=22, fill=(0, 0, 0, 35))
        out.paste(shadow, (x - 4, y - 4), shadow)

        rounded_tile = rounded(tile, 22)
        out.paste(rounded_tile, (x, y), rounded_tile)

    path = os.path.join(OUT, "screenshots-en.png" if lang == "en"
                              else "screenshots.png")
    out.save(path)
    print(path)


def logo():
    base = load("art/bg/credits_logo.png").crop((24, 24, 296, 218))
    canvas = Image.new("RGBA", (1000, 260), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle((2, 2, 997, 257), radius=24,
                        fill=(255, 228, 240, 255),
                        outline=(255, 150, 190, 255), width=4)
    h = 190
    w = int(base.width * h / base.height)
    base = base.resize((w, h), Image.LANCZOS)
    canvas.alpha_composite(base, (40, 35))
    fb = ImageFont.truetype(FONT_BOLD, 44)
    fs = ImageFont.truetype(FONT, 24)
    text(d, (350, 62), "PLAYSTATION 1 EDITION", fb,
         (200, 30, 110, 255), shadow=False)
    text(d, (352, 122), "Doki Doki Literature Club", fs,
         (70, 35, 55, 255), shadow=False)
    text(d, (352, 158), "English / Русский", fs,
         (120, 60, 95, 255), shadow=False)
    path = os.path.join(OUT, "ddlc-ps1-logo.png")
    canvas.save(path)
    print(path)


if __name__ == "__main__":
    logo()
    collage("ru")
    collage("en")
