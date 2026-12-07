#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""import_ddlc.py — перенос DDLC с Ren'Py на движок.

  py tools/import_ddlc.py <game_dir> <out_project> <chain.txt>

chain.txt — порядок прохождения: по одному имени метки на строку, можно
с комментариями после #. Например:

  ch0_main
  ch1_main
  ch1_end
  ...

Импортер находит метки во всех главах, которые лежат рядом с chain.txt
(файлы script-*.rpy, credits.rpy), и собирает один сценарий движка:
из images.rpa достаёт фоны и слоистые спрайты, из .rpy — сцены, показы,
реплики, ветки, выборы, метки и прыжки. Возврат из главы ведёт к следующей
метке цепочки. Что упрощено — docs/ddlc.md.
"""

import os
import re
import sys
import ast
import zlib
import pickle
import struct

from PIL import Image, ImageDraw, ImageFont

SCREEN_W, SCREEN_H = 320, 240
SPRITE_W, SPRITE_H = 256, 256
SPRITE_Y = 247 - SPRITE_H          # низ кадра за нижним краем, как ypos 1.03

# Маркер имени игрока: 10 одинаковых байт. Столько же места занимает
# заполнитель при вёрстке, поэтому даже длинное имя не вылезет за окно.
PLAYER_MARK = "\x01" * 10

# xcenter трансформа -> центр фигуры на экране 320.
# xcenter из transforms.rpy (1280) -> центр на 320 после обрезки 16:9 до 4:3:
# (x - 160) / 3. Значения совпадают с оригиналом, а не приблизительно.
POS = {
    "center": 160, "truecenter": 160, "left": 27, "right": 293,
}
# t/i/f/h/l/s/d/hf — это разные анимации, но xcenter у них общий.
# Раньше в POS были только t/s/h, поэтому show ... at f33/f32/f31
# оставлял всех девушек в центре: они налезали друг на друга.
_POS_X = {
    "11": 160, "21": 80, "22": 240,
    "31": 27, "32": 160, "33": 293,
    "41": 13, "42": 111, "43": 209, "44": 307,
}
for _p in ("t", "i", "f", "h", "l", "s", "d", "hf"):
    for _k, _v in _POS_X.items():
        POS[_p + _k] = _v

SPEAKERS = {
    "s": "Sayori", "n": "Natsuki", "y": "Yuri", "m": "Monika",
    "ny": "Nat & Yuri",
    "mc": "", "": "",
}
# Короткая реплика-тег -> полное имя персонажа. Нужно, чтобы смена
# выражения на строке диалога (`s 5c "..."`) находила тот же спрайт,
# что и `show sayori 5c`.
TAG_NAME = {"s": "sayori", "n": "natsuki", "y": "yuri", "m": "monika"}

# Переменные маршрута Ren'Py -> флаги движка. Так выбор игрока
# (за кем помогать на фестивале, к кому идти в гости) реально работает,
# а не замирает на ветке, выбранной при сборке.
CH2_WIN_FLAG = 35          # 0 Sayori, 1 Natsuki, 2 Yuri (ставит мини-игра)
CH4_FLAG = 72              # ch4_scene: 1 natsuki, 2 yuri, 3 monika, 4 sayori
HELP_SAYORI_FLAG = 73
HELP_MONIKA_FLAG = 74
ROUTE_FLAGS = {"help_sayori": HELP_SAYORI_FLAG,
               "help_monika": HELP_MONIKA_FLAG,
               "sayori_confess": 200}
CH4_SCENE = {"natsuki": 1, "yuri": 2, "monika": 3, "sayori": 4}

# ---- Act 2: poem appeal -------------------------------------------------
# Флаги движка под массивы Ren'Py (см. S_POEM в src/vm.c).
WINNER_BASE = 210                 # poemwinner[0..2]
POEMAPPEAL_BASE = {"s": 213, "n": 216, "y": 219, "m": None}
APPEAL_FLAG = {"s": 222, "n": 223, "y": 224}
GIRL_CODE = {"sayori": 0, "s": 0, "natsuki": 1, "n": 1,
             "yuri": 2, "y": 2}
# Сырое poemappeal: -1 -> 255, 0 -> 0, 1 -> 1.
PAPPEAL_RAW2FLAG = {-1: 255, 0: 0, 1: 1}
PAPPEAL_FLAG2RAW = {255: -1, 0: 0, 1: 1}

# Интерполяция Ren'Py -> байт-маркер 0x02 <код>. gfx.c разворачивает его
# в имя уже на приставке, поэтому текст зависит от маршрута и языка.
TOKEN_MARK = "\x02"
TOKENS = {
    "[ch2_winner]": 1, "[ch2_winner_name]": 1,
    "[ch4_name]": 2, "[s_name]": 3,
    "[currentuser]": 4, "[currentname]": 4,
    "[basedir]": 5,
    "[gtext]": 6, "[ntext]": 7,
    "[unfairto]": 8,
}

SPEAKERS_RU = {
    "s": "Саёри", "n": "Нацуки", "y": "Юри", "m": "Моника",
    "ny": "Нацуки & Юри",
    "mc": "", "": "",
}
LANG = "EN"          # EN / RU, задаётся аргументом --lang


def speakers():
    return SPEAKERS_RU if LANG == "RU" else SPEAKERS


class RPA:
    def __init__(self, path, extra_dir=None):
        self.data = open(path, "rb").read()
        line = self.data[:self.data.index(b"\n")].decode("latin-1")
        m = re.match(r"RPA-3\.[0-9] ([0-9a-fA-F]+) ([0-9a-fA-F]+)", line)
        self.off = int(m.group(1), 16)
        self.key = int(m.group(2), 16)
        self.index = pickle.loads(zlib.decompress(self.data[self.off:]),
                                  encoding="latin-1")
        self.extra_dir = extra_dir

    def _extra(self, name):
        if not self.extra_dir:
            return None
        p = os.path.join(self.extra_dir, name.replace("/", os.sep))
        return p if os.path.exists(p) else None

    def read(self, name):
        extra = self._extra(name)
        if extra:
            return open(extra, "rb").read()
        item = self.index[name]
        if isinstance(item, (list, tuple)) and item and \
                isinstance(item[0], (list, tuple)):
            parts = item
        else:
            parts = [item]
        out = b""
        for ent in parts:
            if len(ent) == 2:
                off, ln = ent[0] ^ self.key, ent[1] ^ self.key
                out += self.data[off:off + ln]
            else:
                off, ln, prefix = ent
                n = (ln ^ self.key) - len(prefix)
                out += prefix.encode("latin-1") + \
                    self.data[(off ^ self.key):(off ^ self.key) + n]
        return out

    def has(self, name):
        return name in self.index or self._extra(name) is not None


def load_png(rpa, path):
    import io
    return Image.open(io.BytesIO(rpa.read(path))).convert("RGBA")


def parse_images(definitions):
    images = {}
    for line in definitions.split("\n"):
        m = re.match(r'\s*image\s+([a-z]+)\s+([0-9a-z]+)\s*=\s*im\.Composite\(.*?\)', line)
        if m:
            images[f"{m.group(1)} {m.group(2)}"] = [
                "images/" + p for p in re.findall(r'"([^"]+\.png)"', line)]
    return images


def parse_bgs(definitions):
    """Фоны: обычные строки и составные блоки (image bg X: ...).

    Составной DDLC-фон club_day2 — случайный выбор из club.png и
    club-skill.png; берём первый вариант, на 320x240 разница не видна.
    """
    bgs = {}
    lines = definitions.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r'\s*image\s+bg\s+([\w-]+)\s*=\s*"bg/([^"]+)"', line)
        if m:
            bgs[m.group(1)] = m.group(2)
            i += 1
            continue
        m = re.match(r'\s*image\s+bg\s+([\w-]+)\s*:\s*$', line)
        if m:
            name = m.group(1)
            i += 1
            while i < len(lines) and (not lines[i].strip() or
                                      len(lines[i]) - len(lines[i].lstrip(" ")) > 0):
                inner = lines[i].strip()
                f = re.match(r'^"bg/([^"]+)"$', inner)
                if not f:
                    # ATL-фоны Акта 2 ссылаются как "images/bg/..."
                    f = re.match(r'^"images/bg/([^"]+)"$', inner)
                if f and name not in bgs:
                    bgs[name] = f.group(1)
                f = re.match(r'^"bg\s+([\w-]+)"$', inner)
                if f and name not in bgs:
                    bgs[name] = f.group(1)      # ссылка на другой фон
                i += 1
            continue
        i += 1
    # ссылки на другие фоны разрешаем до файла
    for _ in range(3):
        for k, v in list(bgs.items()):
            if not v.lower().endswith((".png", ".jpg", ".jpeg")) and v in bgs:
                bgs[k] = bgs[v]
    return bgs


def load_poem_words(game_dir):
    """Слова мини-игры стихов из scripts.rpa (poemwords.txt)."""
    path = os.path.join(game_dir, "scripts.rpa")
    if not os.path.exists(path):
        return []
    rpa = RPA(path)
    if "poemwords.txt" not in rpa.index:
        return []
    text = rpa.read("poemwords.txt").decode("utf-8", "replace")
    words = []
    for line in text.split("\n"):
        line = line.split("#")[0].strip()
        if not line or "," not in line:
            continue
        w = line.split(",")[0].strip()
        if w and w not in words:
            words.append(w)
    return words


def emit_poem(conv, words, label, successor):
    """Мини-игра стихов: 10 слов на экране, 20 выборов, симпатии.

    Экран рисует движок (опкод poem), музыка гаснет на входе, как в
    оригинале (stop music fadeout 2.0).
    """
    if not words:
        conv.line("goto " + successor if successor else "end")
        return
    import random
    conv.poem_count = getattr(conv, "poem_count", 0) + 1
    conv.line(f'chapter "Poem {conv.poem_count}"')
    conv.line("@" + label)
    # Оригинал: stop music fadeout 2.0; play music t4. Мини-игра идёт под
    # «Okay, Everyone!», а не в тишине.
    conv.line("bgm play t4 loop")
    for i in range(4):
        conv.line(f"char {i} hide")
    if conv.bg("poem"):
        conv.line("bg poem")
        conv.line("fade in 0.4s")
    conv.line("poem")
    conv.line("goto " + successor if successor else "end")


def emit_share(conv, chapter, label, successor, act2=False):
    """Показ стиха: выбор девушки и сцена по уровню симпатии.

    Уровни уже посчитаны мини-игрой: флаги 36/37/38 (0 плохо, 1 средне,
    2 хорошо). Сцены берутся из poemresponses.rpy и встраиваются на месте,
    поэтому их return не завершает игру.
    """
    def scene(name):
        where = conv.labels.get(name)
        if not where:
            return False
        path, start, ind = where
        conv.call_depth += 1
        conv.convert(conv.files[path], start, ind)
        conv.call_depth -= 1
        return True

    conv.line(f'chapter "Poem share {chapter}"')
    conv.line("@" + label)
    if conv.bg("club_day"):
        conv.line("bg club_day")
        conv.line("fade in 0.4s")
    conv.line("name")
    conv.line(" Who should I show my poem to?")
    options = (("n", "Natsuki"), ("y", "Yuri"), ("m", "Monika")) if act2 \
        else (("s", "Sayori"), ("n", "Natsuki"), ("y", "Yuri"), ("m", "Monika"))
    conv.line("choice")
    for girl, title in options:
        conv.line(f'  "{title}" -> {label}_{girl}')
    conv.line("endchoice")

    girls = (("n", 37), ("y", 38)) if act2 else (("s", 36), ("n", 37), ("y", 38))
    for gi, (girl, flag) in enumerate(girls):
        seen = (63 if act2 else 51) + (chapter - (17 if act2 else 1)) * 4 + gi
        conv.line(f"@{label}_{girl}")
        conv.line(f"if {seen} 1 goto {label}_{girl}_seen")
        conv.line(f"set {seen} 1")
        # Свой микс «Okay, Everyone!» для каждой девушки, как в оригинале.
        conv.line(f"bgm play t5{girl} loop")
        conv.line(f"if {flag} 0 goto {label}_{girl}_bad")
        conv.line(f"if {flag} 2 goto {label}_{girl}_good")
        conv.line(f"goto {label}_{girl}_med")
        for key, scene_name in (("bad", "bad"), ("med", "med"), ("good", "good")):
            conv.line(f"@{label}_{girl}_{key}")
            scene(f"ch{chapter}_{girl}_{scene_name}")
            scene(f"ch{chapter}_{girl}_end")
            conv.line(f"goto {label}_after")
        conv.line(f"@{label}_{girl}_seen")
        conv.line("name")
        conv.line(" I already showed my poem to her.")
        conv.line(f"goto {label}")

    mon = (63 if act2 else 51) + (chapter - (17 if act2 else 1)) * 4 + 3
    conv.line(f"@{label}_m")
    conv.line(f"if {mon} 1 goto {label}_m_seen")
    conv.line(f"set {mon} 1")
    conv.line("bgm play t5m loop")
    if not scene(f"ch{chapter}_m_start"):
        scene(f"ch{chapter}_m_end")
    scene(f"ch{chapter}_m_end")
    conv.line(f"goto {label}_after")
    conv.line(f"@{label}_m_seen")
    conv.line("name")
    conv.line(" I already showed my poem to her.")
    conv.line(f"goto {label}")
    # Три показа за главу: счётчик на двух флагах (45/46, 47/48, 49/50).
    if act2:
        f1 = 78 + 2 * (chapter - 21)
        f2 = f1 + 1
    else:
        f1 = 45 + 2 * (chapter - 1)
        f2 = f1 + 1
    conv.line(f"@{label}_after")
    conv.line("bgm fadeout 120")
    conv.line(f"if {f2} 1 goto {label}_done")
    conv.line(f"if {f1} 1 goto {label}_round3")
    conv.line(f"set {f1} 1")
    conv.line("goto " + label)
    conv.line(f"@{label}_round3")
    conv.line(f"set {f2} 1")
    conv.line("goto " + label)
    conv.line(f"@{label}_done")
    conv.line("goto " + successor if successor else "end")


def build_ui_art(rpa, out_project):
    """Окно диалога и плашка имени под раскладку движка (272x68, 96x22)."""
    ui_dir = os.path.join(out_project, "ui")
    os.makedirs(ui_dir, exist_ok=True)
    box = load_png(rpa, "gui/textbox.png").resize((272, 68), Image.LANCZOS)
    box.save(os.path.join(ui_dir, "textbox.png"))
    # Плашка имени — заготовка для 9-slice: края по 12 px рисуются как есть,
    # середина повторяется, поэтому движок задаёт длину по тексту.
    base = load_png(rpa, "gui/namebox.png").resize((136, 22), Image.LANCZOS)
    cap = 12
    name = Image.new("RGBA", (300, 22), (0, 0, 0, 0))
    name.paste(base.crop((0, 0, cap, 22)), (0, 0))
    mid = base.crop((68, 0, 69, 22)).resize((300 - 2 * cap, 22), Image.NEAREST)
    name.paste(mid, (cap, 0))
    name.paste(base.crop((136 - cap, 0, 136, 22)), (300 - cap, 0))
    name.save(os.path.join(ui_dir, "namebox.png"))


def build_poem_stickers(rpa, out_project):
    """Тибл-стикеры девушек для мини-игры со стихами (s1/s2, n1/n2, y1/y2)."""
    d = os.path.join(out_project, "ui", "poem")
    os.makedirs(d, exist_ok=True)
    # Размеры подобраны под сетку поэмы 320x240.
    # Ширина 4bpp-картинки на PS1 должна делиться на 4.
    size = {"s": (48, 68), "n": (52, 60), "y": (44, 64)}
    for tag in ("s", "n", "y"):
        for i in (1, 2):
            src = f"gui/poemgame/{tag}_sticker_{i}.png"
            if rpa.has(src):
                im = load_png(rpa, src).resize(size[tag], Image.LANCZOS)
                im.save(os.path.join(d, f"{tag}{i}.png"))


def build_sprite(rpa, layers, out):
    canvas = Image.new("RGBA", (960, 960), (0, 0, 0, 0))
    for path in layers:
        canvas.alpha_composite(load_png(rpa, path))
    canvas = canvas.resize((SPRITE_W, SPRITE_H), Image.LANCZOS)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    canvas.save(out)


def _splash_font():
    """Шрифт для надписи TEAM SALVATO на экране 320x240."""
    for path in ("C:/Windows/Fonts/segoeui.ttf",
                 "C:/Windows/Fonts/calibri.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, 14)
        except Exception:
            pass
    return ImageFont.load_default()


def _tracked_text(draw, cx, y, text, font, tracking):
    """Текст с разрядкой, как в логотипе Team Salvato."""
    widths = [draw.textlength(ch, font=font) for ch in text]
    total = sum(widths) + tracking * (len(text) - 1)
    x = cx - total / 2
    for ch, w in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=(0, 0, 0))
        x += w + tracking


def _fix_splash_text(im):
    """В исходнике 1280x720 надпись после сжатия в 320x240 превращается
    в две чёрные полоски. Стираем её и рисуем заново нормальным шрифтом."""
    d = ImageDraw.Draw(im)
    d.rectangle([0, 158, SCREEN_W - 1, 205], fill=(255, 255, 255))
    f = _splash_font()
    _tracked_text(d, SCREEN_W // 2, 163, "TEAM", f, 8)
    _tracked_text(d, SCREEN_W // 2, 180, "SALVATO", f, 6)


def convert_bg(rpa, name, out):
    if name == "black":
        Image.new("RGB", (SCREEN_W, SCREEN_H), (0, 0, 0)).save(out)
        return True
    if name == "white":
        Image.new("RGB", (SCREEN_W, SCREEN_H), (255, 255, 255)).save(out)
        return True
    if not rpa.has(f"images/bg/{name}"):
        return False
    im = load_png(rpa, f"images/bg/{name}").convert("RGB")
    # Масштаб «заполнить кадр»: 16:9 обрезается по бокам, а фон 4:3
    # (блокнот стихов — 800x720) заполняет экран без чёрных полей.
    k = max(SCREEN_W / im.width, SCREEN_H / im.height)
    im = im.resize((max(SCREEN_W, int(im.width * k + 0.5)),
                    max(SCREEN_H, int(im.height * k + 0.5))), Image.LANCZOS)
    left = (im.width - SCREEN_W) // 2
    top = (im.height - SCREEN_H) // 2
    im = im.crop((left, top, left + SCREEN_W, top + SCREEN_H))
    if name == "splash.png":
        _fix_splash_text(im)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    im.save(out)
    return True


def cond_true(text):
    """Правда ли условие при всех флагах 0 (стихи не играются)."""
    t = text.strip()
    if t in ("True", "true"):
        return True
    if t in ("False", "false"):
        return False
    if t.startswith("persistent.") or "renpy." in t:
        return False
    m = re.match(r'^(?:not\s+)?(\w+)\s*(>=|<=|==|!=|>|<)\s*(-?\d+)$', t)
    if m:
        left, op, right = 0, m.group(2), int(m.group(3))
        return {">=": left >= right, "<=": left <= right,
                "==": left == right, "!=": left != right,
                ">": left > right, "<": left < right}[op]
    m = re.match(r'^(\w+)$', t)
    if m:                             # булев флаг
        return False
    return False


def cond_map(text):
    """Условие Ren'Py -> статика или проверка флага движка.

    Возвращает ("static", bool) либо ("flag", номер, значение).
    Неизвестные условия (persistent, random, поэзия) остаются статикой:
    при нулевых флагах они ложны.
    """
    t = text.strip()
    if t in ("True", "true"):
        return ("static", True)
    if t in ("False", "false"):
        return ("static", False)
    if t.startswith("persistent.") or "renpy." in t:
        return ("static", False)

    # булевы маршрутные флаги: help_sayori, not help_monika, X == None
    m = re.match(r'^not\s+(\w+)$', t)
    if m and m.group(1) in ROUTE_FLAGS:
        return ("flag", ROUTE_FLAGS[m.group(1)], 0)
    if t in ROUTE_FLAGS:
        return ("flag", ROUTE_FLAGS[t], 1)
    m = re.match(r'^(\w+)\s*==\s*None$', t)
    if m and m.group(1) in ROUTE_FLAGS:
        return ("flag", ROUTE_FLAGS[m.group(1)], 0)
    m = re.match(r'^(\w+)\s*!=\s*None$', t)
    if m and m.group(1) in ROUTE_FLAGS:
        return ("flag", ROUTE_FLAGS[m.group(1)], 1)

    # ch4_scene == "yuri"
    m = re.match(r'^ch4_scene\s*==\s*"(\w+)"$', t)
    if m and m.group(1) in CH4_SCENE:
        return ("flag", CH4_FLAG, CH4_SCENE[m.group(1)])

    # ch2_winner == "Natsuki" (Sayori в оригинале заменяется на Yuri,
    # но условие всё равно встречается — сравнение с нулём корректно).
    m = re.match(r'^ch2_winner\s*==\s*"(Natsuki|Yuri|Sayori)"$', t)
    if m:
        return ("flag", CH2_WIN_FLAG,
                {"Sayori": 0, "Natsuki": 1, "Yuri": 2}[m.group(1)])

    # числовые флаги оставляем как раньше (флаги считаются нулевыми)
    return ("static", cond_true(t))


# ---------------------------------------------------------------- #
#  Разбор условий Ren'Py в дерево для динамических веток.
#  Узлы: ("const", bool), ("cmp", флаг, op, значение),
#        ("and", [...]), ("or", [...]), ("not", узел).
#  op: eq / ne / ge / lt (gt и le приводятся к ним).
# ---------------------------------------------------------------- #

def _norm_atom(flag, op, value):
    if op == "gt":
        op, value = "ge", value + 1
    elif op == "le":
        op, value = "lt", value + 1
    return ("cmp", flag, op, value)


def _pappeal_atom(flag, op, raw):
    """Сравнение сырого poemappeal (-1/0/1) через закодированный флаг."""
    def ok(r):
        return {"eq": r == raw, "ne": r != raw, "gt": r > raw,
                "ge": r >= raw, "lt": r < raw, "le": r <= raw}[op]
    vals = [r for r in (-1, 0, 1) if ok(r)]
    fvals = sorted({PAPPEAL_RAW2FLAG[v] for v in vals})
    if len(fvals) == 3:
        return ("const", True)
    if not fvals:
        return ("const", False)
    if len(fvals) == 1:
        return ("cmp", flag, "eq", fvals[0])
    missing = [f for f in (255, 0, 1) if f not in fvals][0]
    return ("cmp", flag, "ne", missing)


def _const_cmp(a, b, op):
    return {"eq": a == b, "ne": a != b, "gt": a > b,
            "ge": a >= b, "lt": a < b, "le": a <= b}[op]


def _map_operand(node, chapter):
    if isinstance(node, ast.Name):
        n = node.id
        if n in ("s_appeal", "n_appeal", "y_appeal"):
            return ("num", APPEAL_FLAG[n[0]])
        if n == "m_appeal":
            return ("const", 0)
        if n == "chapter":
            return ("const", chapter if chapter is not None else 0)
        if n == "True":
            return ("const", True)
        if n == "False":
            return ("const", False)
        if n in ROUTE_FLAGS:
            return ("boolflag", ROUTE_FLAGS[n])
        return ("const", 0)
    if isinstance(node, ast.Constant):
        return ("const", node.value)
    if isinstance(node, ast.Subscript):
        idx = None
        sl = node.slice
        try:
            if isinstance(sl, ast.Constant):
                idx = sl.value
            elif isinstance(sl, ast.BinOp) and isinstance(sl.op, ast.Sub) \
                    and isinstance(sl.left, ast.Name) and sl.left.id == "chapter" \
                    and isinstance(sl.right, ast.Constant):
                idx = (chapter if chapter is not None else 0) - sl.right.value
        except Exception:
            idx = None
        if isinstance(node.value, ast.Name) and idx is not None:
            b = node.value.id
            if b == "poemwinner" and isinstance(idx, int):
                return ("winner", max(0, min(2, idx)))
            if b.endswith("_poemappeal"):
                g = b[0]
                if g == "m":
                    return ("const", 0)
                basef = POEMAPPEAL_BASE.get(g)
                if basef is not None and isinstance(idx, int):
                    # chapter в момент вставки метки может быть уже
                    # следующим (сборка идёт файлами), поэтому индекс
                    # массива зажимаем в реальные 0..2.
                    return ("pappeal", basef + max(0, min(2, idx)))
        return ("const", 0)
    if isinstance(node, (ast.Attribute, ast.Call)):
        return ("unknown",)
    return ("const", 0)


_COMP_OPS = {ast.Eq: "eq", ast.NotEq: "ne", ast.Gt: "gt",
             ast.GtE: "ge", ast.Lt: "lt", ast.LtE: "le",
             ast.Is: "eq", ast.IsNot: "ne"}
_SWAP_OP = {"eq": "eq", "ne": "ne", "gt": "lt", "lt": "gt",
            "ge": "le", "le": "ge"}


def _cmp_node(left, op, right, chapter):
    l = _map_operand(left, chapter)
    r = _map_operand(right, chapter)
    o = _COMP_OPS[type(op)]
    if l[0] == "unknown" or r[0] == "unknown":
        return ("const", False)
    if (l[0] == "const" and l[1] is None) or \
            (r[0] == "const" and r[1] is None):
        flag = l if l[0] == "boolflag" else (r if r[0] == "boolflag" else None)
        if flag:
            oo = o if r[0] == "const" else _SWAP_OP[o]
            return _norm_atom(flag[1], oo, 0)
        return ("const", False)
    if l[0] == "const" and r[0] == "const":
        try:
            return ("const", _const_cmp(l[1], r[1], o))
        except TypeError:
            return ("const", False)
    if l[0] == "const":
        l, r, o = r, l, _SWAP_OP[o]
    if l[0] == "winner":
        if r[0] == "const" and isinstance(r[1], str):
            return _norm_atom(WINNER_BASE + l[1], o,
                              GIRL_CODE.get(r[1], 0))
        return ("const", False)
    if l[0] == "pappeal":
        if r[0] == "const":
            return _pappeal_atom(l[1], o, int(r[1]))
        return ("const", False)
    if l[0] == "num":
        if r[0] == "const":
            return _norm_atom(l[1], o, int(r[1]))
        return ("const", False)
    if l[0] == "boolflag":
        if r[0] == "const":
            return _norm_atom(l[1], o, 1 if r[1] else 0)
        return ("const", False)
    return ("const", False)


def parse_cond(text, chapter=None):
    """Условие Ren'Py -> дерево. Неизвестное считается ложным."""
    t = (text or "").strip()
    if not t:
        return ("const", True)
    try:
        tree = ast.parse(t, mode="eval").body
    except SyntaxError:
        return ("const", cond_true(t))

    def walk(node):
        if isinstance(node, ast.BoolOp):
            parts = [walk(v) for v in node.values]
            kind = "and" if isinstance(node.op, ast.And) else "or"
            flat = []
            for p in parts:
                if p[0] == kind:
                    flat.extend(p[1])
                else:
                    flat.append(p)
            return (kind, flat)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return ("not", walk(node.operand))
        if isinstance(node, ast.Compare):
            if len(node.ops) == 1:
                return _cmp_node(node.left, node.ops[0],
                                 node.comparators[0], chapter)
            return ("const", False)
        if isinstance(node, ast.Name):
            n = node.id
            if n in ROUTE_FLAGS:
                return _norm_atom(ROUTE_FLAGS[n], "eq", 1)
            if n in ("s_appeal", "n_appeal", "y_appeal"):
                return _norm_atom(APPEAL_FLAG[n[0]], "ne", 0)
            if n == "chapter":
                return ("const", bool(chapter))
            return ("const", False)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool):
                return ("const", node.value)
            return ("const", bool(node.value))
        return ("const", False)

    return walk(tree)


def _negate(node):
    t = node[0]
    if t == "const":
        return ("const", not node[1])
    if t == "cmp":
        inv = {"eq": "ne", "ne": "eq", "ge": "lt", "lt": "ge"}
        return ("cmp", node[1], inv[node[2]], node[3])
    if t == "not":
        return node[1]
    if t in ("and", "or"):
        kind = "or" if t == "and" else "and"
        return (kind, [_negate(p) for p in node[1]])
    return ("const", False)


def _dnf(node):
    """ДНФ: список конъюнкций; пустая конъюнкция = всегда истина."""
    t = node[0]
    if t == "const":
        return [[]] if node[1] else []
    if t == "cmp":
        return [[(node[1], node[2], node[3])]]
    if t == "not":
        return _dnf(_negate(node[1]))
    if t == "and":
        res = [[]]
        for part in node[1]:
            pd = _dnf(part)
            res = [a + b for a in res for b in pd]
        return res
    if t == "or":
        res = []
        for part in node[1]:
            res += _dnf(part)
        return res
    return []



class Converter:
    def __init__(self, rpa, images, bgs, art_dir):
        self.rpa = rpa
        self.images = images
        self.bgs = bgs
        self.art_dir = art_dir
        self.out = []
        self.files = {}           # путь -> список строк
        self.image_defs = {}      # имя образа -> путь внутри images.rpa
        self.labels = {}          # имя -> (путь, индекс тела, отступ)
        self.slots = {}
        self.current = {}
        self.cur_label = ""
        self.music_track = None
        self.entry = ""
        self.successor = ""
        self.chain = []
        self.chain_set = set()
        self.successors = {}
        self.emitted_labels = set()
        self.label_id = 0
        self.call_depth = 0
        self.call_stack = []
        self.chapter = 0          # $ chapter = N (Ren'Py)
        self.poem_count = 0       # сколько мини-игр уже прошло
        self.nextscene = None     # последний $ nextscene = ...
        self.act2_reset = False   # сброс счётчиков стихов во втором прохождении
        self.stats = {"menu": 0, "if": 0, "call": 0, "skipped": set()}

    # ---- ресурсы ----
    def sprite(self, who, expr):
        path = os.path.join(self.art_dir, "char", who, expr + ".png")
        if os.path.exists(path):
            return True
        layers = self.images.get(f"{who} {expr}")
        if not layers:
            return False
        build_sprite(self.rpa, layers, path)
        return True

    def cg(self, name):
        """CG или иллюстрация из image-определения — как фон 320x240."""
        path = os.path.join(self.art_dir, "bg", name + ".png")
        if os.path.exists(path):
            return True
        src = self.image_defs.get(name)
        if not src:
            return False
        if not self.rpa.has(src):
            return False
        im = load_png(self.rpa, src).convert("RGB")
        k = max(SCREEN_W / im.width, SCREEN_H / im.height)
        im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))),
                       Image.LANCZOS)
        left = (im.width - SCREEN_W) // 2
        top = (im.height - SCREEN_H) // 2
        im = im.crop((left, top, left + SCREEN_W, top + SCREEN_H))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        im.save(path)
        return True

    def bg(self, name):
        path = os.path.join(self.art_dir, "bg", name + ".png")
        if os.path.exists(path):
            return True
        if name in ("black", "white"):
            return convert_bg(self.rpa, name, path)
        file = self.bgs.get(name)
        if not file:
            for ext in (".png", ".jpg", ".JPG", ".jpeg"):
                if self.rpa.has("images/bg/" + name + ext):
                    file = name + ext
                    break
        if not file:
            return False
        return convert_bg(self.rpa, file, path)

    def slot(self, who):
        if who not in self.slots:
            used = set(self.slots.values())
            for i in range(4):
                if i not in used:
                    self.slots[who] = i
                    break
            else:
                self.slots[who] = 0
        return self.slots[who]

    def new_label(self, tag):
        self.label_id += 1
        return f"{tag}_{self.label_id}"

    # ---- вывод ----
    def line(self, text):
        self.out.append(text)

    def speaker_line(self, tag):
        """Плашка имени: у главного героя — имя игрока, у рассказчика нет.

        В DDLC mc — это DynamicCharacter('player'), поэтому его реплики
        показывают имя, а обычные строки-размышления идут от рассказчика
        и плашки не имеют.
        """
        if tag == "mc":
            self.line("name " + PLAYER_MARK)
            return
        name = speakers().get(tag, "")
        # Парные имена вида «Нацуки&Юри» пишем с пробелами вокруг &.
        if name:
            name = re.sub(r"\s*&\s*", " & ", name)
        self.line("name" if not name else "name " + name)

    def text_line(self, msg):
        clean = re.sub(r"\{[^}]*\}", "", msg)
        clean = clean.replace('\\"', '"').replace("\\'", "'")
        clean = clean.replace("[player]", PLAYER_MARK)
        # Имена/пути, зависящие от маршрута: движок развернёт маркер на
        # приставке (иначе в тексте осталось бы «[ch4_name]»).
        for tok, code in TOKENS.items():
            clean = clean.replace(tok, TOKEN_MARK + chr(code))
        # В Ren'Py литеральный процент пишется как %%. Движок выводит
        # строку как есть, поэтому одиночный % уже ничего не ломает.
        clean = clean.replace("%%", "%")
        self.line(" " + clean)

    def music(self, name, loop=True):
        """Музыка Ren'Py -> имя трека в music_xa.txt.

        Имена совпадают с оригинальными файлами DDLC: t1..t10, t2g, m1,
        credits и т.д. Никаких синтезированных замен — играет оригинал.
        """
        n = name.strip().strip('"').lower()
        m = re.search(r"bgm/([a-z0-9_\-]+)\.ogg", n)
        if m:
            key = m.group(1)
            # Вторая половина титров — тот же файл с 50-й секунды.
            if key == "credits" and "<from" in n:
                key = "credits2"
        else:
            key = n.split()[0] if n.split() else ""
        # Прямые имена файлов (bgm/9.ogg) и служебные варианты Ren'Py.
        if key == "t5c":
            key = "t5"
        elif key == "6o":
            key = "t6o"
        elif re.fullmatch(r"\d+g?", key):
            key = "t" + key
        # В DDLC только t2g и t3g не зациклены: у них в определении
        # стоит <to ...> без loop. От этого зависит queue music — следующий
        # трек должен стартовать, когда этот доиграет.
        if key in ("t2g", "t3g"):
            loop = False
        elif "<to" in n and "loop" not in n:
            loop = False
        self.set_music(key or None, loop)

    def set_music(self, track, loop=True):
        # Варианты из русификатора: t6o_apg/t9_apg/t9g_apg — те же треки.
        if track and track.endswith("_apg"):
            track = track[:-4]
        if track == self.music_track:
            return
        self.music_track = track
        if track:
            self.line(f"bgm play {track} {'loop' if loop else 'once'}")
        else:
            self.line("bgm stop")

    def transition(self, name):
        """Переход Ren'Py -> эффект движка."""
        n = name.split("(")[0].strip().lower()
        if "punch" in n:
            self.line("shake 0.3s")
        elif "glitch" in n:
            # Глитч-переходы оригинала: тряска + полосы.
            self.line("shake 0.25s")
            self.line("glitch 45")
        elif n.startswith("flash"):
            self.line("flash 8")
        elif n.startswith("dissolve") or n.startswith("wipe") or n == "fade":
            self.line("fade in 0.4s")

    def do_show(self, who, expr, at):
        if expr is None:
            expr = self.current.get(who, ("1a", at))[0]
        cx = POS.get(at, self.current.get(who, ("", 160))[1])
        x = cx - SPRITE_W // 2
        self.current[who] = (expr, cx)
        if who in ("bg", "black", "white", "end"):
            return
        if self.sprite(who, expr):
            self.line(f"char {self.slot(who)} {who}/{expr} {x} {SPRITE_Y}")
            return
        if self.cg(who):
            self.line("bg " + who)
            self.line("fade in 0.4s")

    def next_with(self, lines, i):
        """Следующая строка `with ...` — отдельным оператором Ren'Py.

        DDLC почти всегда пишет `scene bg x` и `with dissolve` двумя
        строками. Без этого поглощения сцена получала два перехода:
        запасной fade и настоящий dissolve.
        """
        j = i
        while j < len(lines) and not lines[j].strip():
            j += 1
        if j < len(lines):
            s = lines[j].strip()
            if s.startswith("with ") and not s.endswith(":"):
                return s[5:].strip(), j + 1
        return None, i

    def assign(self, expr):
        """`$ var = ...` для переменных, которые есть во флагах движка."""
        expr = expr.strip()

        # Приращения: y_appeal += 1
        m = re.match(r'^(\w+)\s*\+=\s*(-?\d+)$', expr)
        if m:
            var, num = m.group(1), int(m.group(2))
            if var in ("s_appeal", "n_appeal", "y_appeal"):
                self.line(f"inc {APPEAL_FLAG[var[0]]} {num}")
            return

        m = re.match(r'^(\w+)\s*=\s*(.+)$', expr)
        if not m:
            return
        var, val = m.group(1), m.group(2).strip()

        if var == "chapter":
            try:
                self.chapter = int(val)
            except ValueError:
                pass
            return

        if var == "nextscene":
            self.nextscene = self.parse_nextscene(val)
            return

        if var in ("s_appeal", "n_appeal", "y_appeal"):
            try:
                num = int(val)
            except ValueError:
                return
            self.line(f"set {APPEAL_FLAG[var[0]]} {max(0, min(255, num))}")
            return

        # poemwinner[N] = "girl"
        m2 = re.match(r'^poemwinner\[(\d+)\]\s*=\s*"(\w+)"$', expr)
        if m2:
            idx, girl = int(m2.group(1)), m2.group(2)
            if idx <= 2 and girl in GIRL_CODE:
                self.line(f"set {WINNER_BASE + idx} {GIRL_CODE[girl]}")
            return

        # X_poemappeal[N] = -1 / 0 / 1
        m2 = re.match(r'^([sny])_poemappeal\[(\d+)\]\s*=\s*(-?\d+)$', expr)
        if m2:
            g, idx, raw = m2.group(1), int(m2.group(2)), int(m2.group(3))
            if idx <= 2 and raw in PAPPEAL_RAW2FLAG:
                self.line(f"set {POEMAPPEAL_BASE[g] + idx} "
                          f"{PAPPEAL_RAW2FLAG[raw]}")
            return

        if var == "ch4_scene":
            v = re.match(r'^"(\w+)"$', val)
            if v and v.group(1) in CH4_SCENE:
                self.line(f"set {CH4_FLAG} {CH4_SCENE[v.group(1)]}")
        elif var in ROUTE_FLAGS:
            if val in ("True", "true"):
                self.line(f"set {ROUTE_FLAGS[var]} 1")
            elif val in ("False", "false", "None"):
                self.line(f"set {ROUTE_FLAGS[var]} 0")

    def parse_nextscene(self, val):
        """Разбирает `$ nextscene = ...` для call expression nextscene."""
        v = val.strip()
        # poemwinner[i] + "_exclusive[N]_" + str(eval(poemwinner[i][0] + "_appeal"))
        m = re.match(
            r'^poemwinner\[(\d)\]\s*\+\s*"(_exclusive2?_)"\s*\+\s*'
            r'str\(eval\(poemwinner\[\d\]\[0\]\s*\+\s*"_appeal"\)\)$', v)
        if m:
            return ("winner", m.group(2), int(m.group(1)))
        # "yuri_exclusive2_" + str(eval("y_appeal")) + "_ch22"
        m = re.match(
            r'^"yuri_exclusive2_"\s*\+\s*str\(eval\("y_appeal"\)\)\s*'
            r'\+\s*"_ch22"$', v)
        if m:
            return ("yuriappeal",)
        return None

    def inline_label(self, name):
        """Вставляет тело метки на месте вызова (как call в Ren'Py)."""
        where = self.labels.get(name)
        if not where:
            return False
        path, start, ind = where
        self.call_depth += 1
        self.call_stack.append(name)
        self.convert(self.files[path], start, ind)
        self.call_stack.pop()
        self.call_depth -= 1
        return True

    def emit_nextscene(self):
        """call expression nextscene -> выбор сцены по poemwinner/appeal."""
        spec = self.nextscene
        self.nextscene = None
        if not spec:
            return
        after = self.new_label("ns_after")

        if spec[0] == "winner":
            prefix, idx = spec[1], spec[2]
            letters = {0: "s", 1: "n", 2: "y"}
            names = {0: "sayori", 1: "natsuki", 2: "yuri"}
            candidates = {}
            for code in (0, 1, 2):
                variants = []
                for v in (1, 2, 3):
                    name = f"{names[code]}{prefix}{v}"
                    if name in self.labels:
                        variants.append((v, name))
                if variants:
                    candidates[code] = variants
            if not candidates:
                return
            glabs = {c: self.new_label("ns_g") for c in candidates}
            for c in sorted(candidates):
                self.line(f"if {WINNER_BASE + idx} {c} goto {glabs[c]}")
            self.line(f"goto {after}")
            for c in sorted(candidates):
                self.line("@" + glabs[c])
                vlabs = []
                for v, name in candidates[c]:
                    lab = self.new_label("ns_v")
                    vlabs.append((v, lab, name))
                    self.successors[name] = after
                for v, lab, _ in reversed(vlabs[1:]):
                    self.line(f"ifge {APPEAL_FLAG[letters[c]]} {v} goto {lab}")
                self.line(f"goto {vlabs[0][1]}")
                for _, lab, name in vlabs:
                    self.line("@" + lab)
                    self.line(f"goto {name}")
            self.line("@" + after)
            return

        if spec[0] == "yuriappeal":
            n1, n2 = "yuri_exclusive2_1_ch22", "yuri_exclusive2_2_ch22"
            l1, l2 = self.new_label("ns_v"), self.new_label("ns_v")
            self.successors[n1] = after
            self.successors[n2] = after
            self.line(f"ifge {APPEAL_FLAG['y']} 2 goto {l2}")
            self.line(f"goto {l1}")
            self.line("@" + l1)
            self.line(f"goto {n1}")
            self.line("@" + l2)
            self.line(f"goto {n2}")
            self.line("@" + after)
            return

        return

    def emit_ch4_exclusive(self):
        """call expression "ch4_exclusive_" + ch4_scene."""
        after = self.new_label("ch4_after")
        l1, l2 = self.new_label("ch4_x"), self.new_label("ch4_x")
        self.successors["ch4_exclusive_natsuki"] = after
        self.successors["ch4_exclusive_yuri"] = after
        self.line(f"if {CH4_FLAG} 1 goto {l1}")
        self.line(f"if {CH4_FLAG} 2 goto {l2}")
        self.line(f"goto {after}")
        self.line("@" + l1)
        self.line("goto ch4_exclusive_natsuki")
        self.line("@" + l2)
        self.line("goto ch4_exclusive_yuri")
        self.line("@" + after)



    def do_hide(self, who):
        if who not in self.slots:
            return
        self.line(f"char {self.slots.pop(who)} hide")
        self.current.pop(who, None)

    def hide_all(self):
        """scene/новая глава очищают ВСЕ слои, а не только известные
        импортёру. Иначе спрайт, оставшийся от ветки или прошлой главы,
        висел в своём VRAM-слоте поверх новых персонажей."""
        for i in range(4):
            self.line(f"char {i} hide")
        self.slots.clear()
        self.current.clear()

    # ---- разбор ----
    def scan_block_end(self, lines, i, indent):
        """Индекс строки после блока с отступом >= indent."""
        while i < len(lines):
            raw = lines[i]
            if not raw.strip():
                i += 1
                continue
            if len(raw) - len(raw.lstrip(" ")) < indent:
                return i
            i += 1
        return i

    def handle_if(self, lines, i, cur, cond_text):
        """Выбирает ветку по нулевым флагам, разбирает только её."""
        branches = []          # (условие или None для else, начало тела, отступ)
        body = []
        while True:
            start = i
            end = self.scan_block_end(lines, i, cur + 4)
            body.append((start, end))
            nxt = end
            while nxt < len(lines) and not lines[nxt].strip():
                nxt += 1
            if nxt < len(lines):
                s = lines[nxt].strip()
                ind = len(lines[nxt]) - len(lines[nxt].lstrip(" "))
                if ind == cur and s.startswith("elif "):
                    branches.append((cond_text, start, cur + 4))
                    cond_text = s[5:].rstrip(":").strip()
                    i = nxt + 1
                    continue
                if ind == cur and s == "else:":
                    branches.append((cond_text, start, cur + 4))
                    branches.append((None, nxt + 1, cur + 4))
                    end_all = self.scan_block_end(lines, nxt + 1, cur + 4)
                    break
            branches.append((cond_text, start, cur + 4))
            end_all = end
            break

        # Разбираем ветки; часть условий можно проверить только на
        # приставке (маршрут: help_sayori, ch4_scene, appeal, ...).
        nodes = []
        for cond, start, indent in branches:
            if cond is None:
                nodes.append(("const", True))
            else:
                nodes.append(parse_cond(cond, self.chapter))

        has_dynamic = any(n[0] != "const" for n in nodes)
        self.stats["if"] += 1

        if not has_dynamic:
            chosen = None
            fallback = None
            for n, (node, (cond, start, indent)) in enumerate(zip(nodes, branches)):
                if node[1]:
                    if n == len(branches) - 1 and branches[-1][0] is None:
                        fallback = (start, indent)
                    elif chosen is None:
                        chosen = (start, indent)
                elif n == len(branches) - 1 and branches[-1][0] is None:
                    fallback = (start, indent)
            if chosen is None:
                chosen = fallback
            if chosen:
                self.convert(lines, chosen[0], chosen[1])
            return end_all

        # Динамическая ветка: диспетчер проверок (с and/or), потом тела.
        end_lab = self.new_label("ifend")
        body_labs = {}
        for n, node in enumerate(nodes):
            if node[0] == "const" and not node[1]:
                continue
            body_labs[n] = self.new_label("if")

        fallback_n = None
        for n, (cond, start, indent) in enumerate(branches):
            if cond is None:
                fallback_n = n

        stopped = False
        for n, node in enumerate(nodes):
            if n not in body_labs or stopped:
                continue
            if node[0] == "const":
                # всегда истинно: дальше проверять нечего
                self.line(f"goto {body_labs[n]}")
                stopped = True
                continue
            for conj in _dnf(node):
                if not conj:
                    self.line(f"goto {body_labs[n]}")
                    stopped = True
                    break
                fail = self.new_label("iffail")
                for flag, op, val in conj:
                    if op == "eq":
                        self.line(f"ifne {flag} {val} goto {fail}")
                    elif op == "ne":
                        self.line(f"if {flag} {val} goto {fail}")
                    elif op == "ge":
                        self.line(f"iflt {flag} {val} goto {fail}")
                    else:                       # lt
                        self.line(f"ifge {flag} {val} goto {fail}")
                self.line(f"goto {body_labs[n]}")
                self.line("@" + fail)
            if stopped:
                break
        if not stopped:
            self.line(f"goto {body_labs[fallback_n]}" if fallback_n is not None
                      else f"goto {end_lab}")

        for n, node in enumerate(nodes):
            if n not in body_labs:
                continue
            start, indent = branches[n][1], branches[n][2]
            self.line("@" + body_labs[n])
            self.convert(lines, start, indent)
            self.line(f"goto {end_lab}")
        self.line("@" + end_lab)
        return end_all

    def convert(self, lines, i, indent):
        while i < len(lines):
            raw = lines[i]
            stripped = raw.strip()
            cur = len(raw) - len(raw.lstrip(" "))

            if not stripped:
                i += 1
                continue
            if cur < indent:
                return i
            if stripped.startswith("#"):
                i += 1
                continue

            i += 1

            if stripped.startswith("label "):
                name = stripped[6:].rstrip(":").strip()
                self.cur_label = name
                if not self.call_depth:
                    self.line("@" + name)
                    self.emitted_labels.add(name)
                    if name == "ch20_main2" and not self.act2_reset:
                        # В оригинале Act 2 начинается как новая игра:
                        # poemwinner/appeal/poemappeal обнуляются.
                        self.act2_reset = True
                        for f in range(WINNER_BASE, 226):
                            self.line(f"set {f} 0")
                    if name in self.chain_set:
                        mc = re.match(r'ch(\d+)_main$', name)
                        if mc:
                            n = int(mc.group(1))
                            # В Act 2 счётчик chapter снова 0..3.
                            self.chapter = n - 20 if n >= 20 and n < 30 else n
                        self.line(f'chapter "{name}"')
                        self.hide_all()
                continue

            if stripped.startswith("scene "):
                m = re.match(r'scene\s+(?:bg\s+)?([\w-]+)', stripped)
                if m and self.bg(m.group(1)):
                    self.hide_all()
                    self.line("bg " + m.group(1))
                    wt = re.search(r'\bwith\s+([\w]+)', stripped)
                    if wt:
                        self.transition(wt.group(1))
                    else:
                        wn, ni = self.next_with(lines, i)
                        if wn:
                            self.transition(wn)
                            i = ni
                        else:
                            self.line("fade in 0.4s")
                continue

            if stripped.startswith("show "):
                m = re.match(r'show\s+(\w+)(?:\s+([0-9a-z]+))?', stripped)
                if m:
                    at = re.search(r'\bat\s+([\w]+)', stripped)
                    at = at.group(1) if at else "center"
                    self.do_show(m.group(1), m.group(2), at)
                    wt = re.search(r'\bwith\s+([\w]+)', stripped)
                    if wt:
                        self.transition(wt.group(1))
                    else:
                        wn, ni = self.next_with(lines, i)
                        if wn:
                            self.transition(wn)
                            i = ni
                continue

            if stripped.startswith("hide "):
                m = re.match(r'hide\s+(\w+)', stripped)
                if m:
                    self.do_hide(m.group(1))
                    wn, ni = self.next_with(lines, i)
                    if wn:
                        self.transition(wn)
                        i = ni
                continue

            if stripped.startswith("play music"):
                rest = stripped[len("play music"):].strip()
                loop = "noloop" not in rest
                m = re.search(r'bgm/([A-Za-z0-9_\-]+)\.ogg', rest)
                if m:
                    key = m.group(1)
                    if key == "credits" and "<from" in rest:
                        key = "credits2"
                else:
                    m = re.match(r'"([^"]+)"', rest) or re.match(r'(\S+)', rest)
                    key = m.group(1) if m else ""
                if key:
                    self.music(key, loop)
                continue

            if stripped.startswith("stop music"):
                m = re.search(r'fadeout\s+([\d.]+)', stripped)
                if m:
                    frames = max(1, int(float(m.group(1)) * 60))
                    self.line(f"bgm fadeout {frames}")
                    self.music_track = None
                else:
                    self.set_music(None)
                continue

            if stripped.startswith("play sound"):
                rest = stripped[len("play sound"):].strip()
                m = re.search(r'sfx/([A-Za-z0-9_\-]+)\.ogg', rest)
                if m:
                    cue = m.group(1)
                else:
                    q = re.match(r'"([^"]+)"|\'([^\']+)\'|(\S+)', rest)
                    cue = next((x for x in q.groups() if x), "") if q else ""
                    cue = cue.split()[0].strip('"\'')
                # Имена Ren'Py не всегда совпадают с файлами DDLC.
                cue = {"page_turn": "pageflip",
                       "closet_open": "closet-open",
                       "closet_close": "closet-close"}.get(cue, cue)
                if cue:
                    self.line("se " + cue)
                continue

            if stripped.startswith("stop sound"):
                self.line("se stop")
                continue

            if stripped.startswith("queue music"):
                rest = stripped[len("queue music"):].strip()
                m = re.search(r'bgm/([A-Za-z0-9_\-]+)\.ogg', rest)
                if m:
                    key = m.group(1)
                else:
                    key = rest.split()[0].strip('"\'') if rest.split() else ""
                    if re.fullmatch(r"\d+g?", key):
                        key = "t" + key
                if key:
                    self.line(f"bgm queue {key} loop")
                continue

            if stripped.startswith("with "):
                self.transition(stripped[5:].strip())
                continue

            if stripped.startswith("$"):
                self.assign(stripped[1:].strip())
                continue

            if stripped.startswith(("play ", "stop ", "queue ",
                                    "window", "nvl", "pause", "$",
                                    "define ", "default ", "init",
                                    "transform ", "style ", "image ")):
                # у image/init/transform бывает блок с отступом
                if stripped.endswith(":") or stripped.startswith(("init", "transform", "image")):
                    i = self.scan_block_end(lines, i, cur + 4)
                continue

            if stripped.startswith("python"):
                i = self.scan_block_end(lines, i, cur + 4)
                continue

            if stripped.startswith(("if ", "elif ", "else")) and stripped.endswith(":"):
                cond_text = stripped.split(" ", 1)[1].rstrip(":") if " " in stripped else "True"
                if stripped.startswith("elif ") or stripped.startswith("else"):
                    # сюда попадаем только если handle_if не обработал
                    i = self.scan_block_end(lines, i, cur + 4)
                    continue
                i = self.handle_if(lines, i, cur, cond_text)
                continue

            if stripped.startswith("menu"):
                self.stats["menu"] += 1
                i = self.menu(lines, i, cur)
                continue

            if stripped.startswith("call "):
                name = stripped[5:].strip()
                if name == "expression nextscene":
                    self.emit_nextscene()
                    continue
                if re.match(r'^expression\s+"ch4_exclusive_"\s*\+\s*ch4_scene$', name):
                    self.emit_ch4_exclusive()
                    continue
                if name.startswith(("expression ", "screen ")) or name.startswith("("):
                    self.stats["skipped"].add("call " + name[:24])
                    continue
                self.stats["call"] += 1
                where = self.labels.get(name)
                if where:
                    # Ветки выбора могут ссылаться друг на друга (Сайори ->
                    # Моника -> Сайори), хотя условие флага не даёт кругу
                    # замкнуться в игре. При сборке разворачиваем только
                    # первый заход, а повторный оставляем прыжком.
                    if name in self.call_stack:
                        self.line("goto " + name)
                        continue
                    path, start, ind = where
                    saved = self.cur_label
                    self.call_depth += 1
                    self.call_stack.append(name)
                    self.convert(self.files[path], start, ind)
                    self.call_stack.pop()
                    self.call_depth -= 1
                    self.cur_label = saved
                continue

            if stripped.startswith("jump "):
                self.line("goto " + stripped[5:].strip())
                continue

            if stripped.startswith("return") or stripped == "end":
                if self.call_depth:
                    continue
                succ = self.successors.get(self.cur_label)
                self.line("goto " + succ if succ else "end")
                continue

            m = re.match(r'^([a-z]{1,2})(?:\s+([0-9a-z]+))?\s+"(.*)"$', stripped)
            if m:
                tag, expr, msg = m.group(1), m.group(2), m.group(3)
                if expr and tag in TAG_NAME:
                    who = TAG_NAME[tag]
                    cx = self.current.get(who, ("", 160))[1]
                    self.current[who] = (expr, cx)
                    if self.sprite(who, expr):
                        self.line(f"char {self.slot(who)} {who}/{expr} "
                                  f"{cx - SPRITE_W // 2} {SPRITE_Y}")
                self.speaker_line(tag)
                self.text_line(msg)
                continue

            m = re.match(r'^"(.*)"$', stripped)
            if m:
                self.line("name")
                self.text_line(m.group(1))
                continue

            self.stats["skipped"].add(stripped[:40])

        return i

    def menu(self, lines, i, base):
        options = []
        captions = []
        while i < len(lines):
            raw = lines[i]
            cur = len(raw) - len(raw.lstrip(" "))
            s = raw.strip()
            if not s:
                i += 1
                continue
            if cur <= base:
                break
            m = re.match(r'^"([^"]*)"\s*(?:if\s+(.+?))?\s*(:?)$', s)
            if m and cur == base + 4 and not m.group(3):
                captions.append(("", m.group(1)))
                i += 1                    # заголовок меню
                continue
            mcap = re.match(r'^([a-z]{1,2})\s+"(.*)"$', s)
            if mcap and cur == base + 4:
                captions.append((mcap.group(1), mcap.group(2)))
                i += 1                    # реплика-заголовок меню
                continue
            if m and cur == base + 4:
                cond = cond_map(m.group(2)) if m.group(2) else ("static", True)
                i += 1
                start = i
                i = self.scan_block_end(lines, i, cur + 4)
                if cond[0] == "static" and not cond[1]:
                    continue              # вариант недоступен при сборке
                options.append((m.group(1), start, cond))
                continue
            i += 1

        if not options:
            return i

        # Ren'Py показывает заголовок меню как обычную реплику перед
        # вариантами (config.narrator_menu). Без этого пропадали строки
        # вроде «But of course, I'm going to go with--».
        for tag, msg in captions:
            self.speaker_line(tag)
            self.text_line(msg)

        after = self.new_label("menu_end")
        targets = [(title, self.new_label("menu"), start, cond)
                   for title, start, cond in options]

        self.line("choice")
        for title, lab, _, cond in targets:
            clean_title = title.replace(chr(34), "").replace("[player]", PLAYER_MARK)
            for tok, code in TOKENS.items():
                clean_title = clean_title.replace(tok, TOKEN_MARK + chr(code))
            suffix = f" | {cond[1]} {cond[2]}" if cond[0] == "flag" else ""
            self.line(f'  "{clean_title}" -> {lab}{suffix}')
        self.line("endchoice")

        for title, lab, start, cond in targets:
            self.line("@" + lab)
            self.convert(lines, start, base + 8)
            self.line(f"goto {after}")
        self.line("@" + after)
        return i


def emit_header(path, start):
    if LANG == "RU":
        warn1 = ("Эта игра не предназначена для детей, беременных женщин "
                 "и лиц с неустойчивой психикой.")
        warn2 = ("Страдающим от беспокойства и депрессии играть настоятельно "
                 "не рекомендуется. Все подробности на сайте "
                 "http://ddlc.moe/warning.html")
        warn3 = ("Играя в «Литературный клуб \"Тук-тук!\"», вы соглашаетесь "
                 "с тем, что вам больше 13 лет и вы готовы к просмотру "
                 "содержания, оказывающего сильное воздействие на психику.")
        agree = "Согласен."
        splash = ("Эта игра не предназначена для детей,\n"
                  "беременных женщин и лиц с неустойчивой психикой.")
        items = ("НОВАЯ ИГРА", "ЗАГРУЗИТЬ", "НАСТРОЙКИ", "ПОМОЩЬ", "ВЫХОД")
    else:
        warn1 = ("This game is not suitable for children\n"
                 "or those who are easily disturbed.")
        warn2 = ("Individuals suffering from anxiety or depression may not "
                 "have a safe experience playing this game. For content "
                 "warnings, please visit: http://ddlc.moe/warning.html")
        warn3 = ("By playing Doki Doki Literature Club, you agree that you "
                 "are at least 13 years of age, and you consent to your "
                 "exposure of highly disturbing content.")
        agree = "I agree."
        splash = ("This game is not suitable for children\n"
                  "or those who are easily disturbed.")
        items = ("NEW GAME", "LOAD", "SETTINGS", "HELP", "QUIT")

    header = f"""# DDLC: титульный экран и вход в игру.
# Сгенерировано tools/import_ddlc.py — правьте шаблон в импортере.
@boot
bg white
wait 0.5s
bg warning
fade in 1.0s
wait 1.0s
name
 {warn1.replace(chr(10), ' ')}
name
 {warn2}
name
 {warn3}
choice
  "{agree}" -> agree
endchoice

@agree
bg warning2
fade in 1.5s
wait 1.0s
bg white
bgm play t1 loop
bg splash
fade in 0.5s
wait 2.5s
bg white
fade in 0.5s
splash 3
{splash}
endsplash

@title
title
bg ddlc_title
fade in 0.5s
menu ""
  "{items[0]}" -> newgame
  "{items[1]}" -> load
  "{items[2]}" -> settings
  "{items[3]}" -> help
  "{items[4]}" -> quit
endmenu

@newgame
nameinput
if 43 1 goto ch0_kill
goto {start}

@quit
quit
"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(header)


def main():
    global LANG
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("game_dir")
    ap.add_argument("out_project")
    ap.add_argument("chain_file")
    ap.add_argument("--lang", default="EN", choices=("EN", "RU"))
    ap.add_argument("--extra-images", default=None,
                    help="каталог game/ из русификатора: там лежат *_ru.png")
    args = ap.parse_args()

    game_dir = args.game_dir
    out_project = args.out_project
    chain_file = args.chain_file
    LANG = args.lang.upper()
    script_dir = os.path.dirname(os.path.abspath(chain_file))

    chain = []
    poem_n = 0
    for line in open(chain_file, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if not line:
            continue
        if line == "poem":
            poem_n += 1
            line = f"poem{poem_n}"
        chain.append(line)

    rpa = RPA(os.path.join(game_dir, "images.rpa"),
              extra_dir=args.extra_images)
    definitions = open(os.path.join(script_dir, "definitions.rpy"),
                       encoding="utf-8").read()
    images = parse_images(definitions)
    bgs = parse_bgs(definitions)

    art_dir = os.path.join(out_project, "art")
    title_src = os.path.join(os.path.dirname(__file__), "..", "art", "bg",
                             "ddlc_title.png")
    title_dst = os.path.join(art_dir, "bg", "ddlc_title.png")
    if os.path.exists(title_src) and not os.path.exists(title_dst):
        os.makedirs(os.path.dirname(title_dst), exist_ok=True)
        import shutil
        shutil.copyfile(title_src, title_dst)

    # слова мини-игры — рядом с проектом, их читает build_data.
    # Для русифицированной сборки берём файл из её каталога скриптов.
    pw = os.path.join(script_dir, "poemwords.txt")
    if os.path.exists(pw):
        import shutil
        shutil.copyfile(pw, os.path.join(out_project, "poemwords.txt"))
    else:
        sp = os.path.join(game_dir, "scripts.rpa")
        if os.path.exists(sp):
            srpa = RPA(sp)
            if "poemwords.txt" in srpa.index:
                open(os.path.join(out_project, "poemwords.txt"), "wb").write(
                    srpa.read("poemwords.txt"))

    build_ui_art(rpa, out_project)
    build_poem_stickers(rpa, out_project)
    # фон экрана предупреждения
    try:
        ok = False
        for ext in (".png", ".jpg", ".JPG"):
            if rpa.has("images/bg/warning" + ext):
                convert_bg(rpa, "warning" + ext,
                           os.path.join(out_project, "art", "bg", "warning.png"))
                ok = True
                break
    except Exception:
        pass
    for _name in ("warning2", "splash"):
        try:
            for ext in (".png", ".jpg", ".JPG"):
                if rpa.has("images/bg/" + _name + ext):
                    convert_bg(rpa, _name + ext,
                               os.path.join(out_project, "art", "bg",
                                            _name + ".png"))
                    break
        except Exception:
            pass

    conv = Converter(rpa, images, bgs, art_dir)

    # все главы, которые лежат рядом с chain.txt
    sources = sorted(f for f in os.listdir(script_dir)
                     if f.endswith(".rpy") and
                     (f.startswith("script-") or f == "credits.rpy"))
    for name in sources:
        path = os.path.join(script_dir, name)
        lines = open(path, encoding="utf-8").read().split("\n")
        conv.files[path] = lines
        for n, raw in enumerate(lines):
            m = re.match(r'\s*image\s+([\w-]+)\s*=\s*"([^"]+\.(?:png|jpg|JPG))"', raw)
            if m:
                conv.image_defs[m.group(1)] = m.group(2)
            m = re.match(r'\s*image\s+([\w-]+)\s*:\s*$', raw)
            if m and m.group(1) not in conv.image_defs:
                for nxt in lines[n + 1:n + 4]:
                    f = re.match(r'\s*"([^"]+\.(?:png|jpg|JPG))"', nxt)
                    if f:
                        conv.image_defs[m.group(1)] = f.group(1)
                        break
        for n, raw in enumerate(lines):
            m = re.match(r'^(\s*)label\s+([\w.]+)\s*:', raw)
            if m:
                conv.labels[m.group(2)] = (path, n + 1, len(m.group(1)) + 4)

    VIRTUAL = {"endgame"}
    virtual = [c for c in chain if c.startswith(("poem", "share"))]
    missing = [c for c in chain if c not in conv.labels and c not in VIRTUAL
               and c not in virtual]
    if missing:
        raise SystemExit("нет таких меток: " + ", ".join(missing))

    conv.chain = chain
    conv.chain_set = set(chain)
    for n, label in enumerate(chain):
        if n + 1 < len(chain):
            conv.successors[label] = chain[n + 1]

    order = []
    for label in chain:
        if label not in conv.labels:
            continue
        path = conv.labels[label][0]
        if path not in order:
            order.append(path)
    # Общие концовки сцен стихов возвращаются в меню показа.
    for lab in conv.labels:
        m = re.match(r'ch([123])_', lab)
        if m and lab.endswith("_shared"):
            conv.successors[lab] = f"share{m.group(1)}_after"

    # Сценарий ссылается на метки из всех файлов глав: собираем их целиком,
    # иначе jump на метку из poemresponses/exclusives не найдёт адреса.
    for path in conv.files:
        if path not in order:
            order.append(path)

    for path in order:
        conv.cur_label = ""
        conv.convert(conv.files[path], 0, 0)

    # Вложенные метки (внутри невыбранных веток if) не попали в поток —
    # выпускаем их отдельными блоками, чтобы jump всегда находил адрес.
    for _ in range(3):
        missing = [n for n in conv.labels if n not in conv.emitted_labels]
        if not missing:
            break
        for name in missing:
            path, start, ind = conv.labels[name]
            conv.cur_label = name
            conv.line("@" + name)
            conv.emitted_labels.add(name)
            conv.convert(conv.files[path], start, ind)

    poem_words = load_poem_words(game_dir)
    for n, label in enumerate(chain):
        if label.startswith("share"):
            succ = chain[n + 1] if n + 1 < len(chain) else ""
            try:
                ch = int(label[5:])
            except ValueError:
                ch = 1
            if ch >= 4:
                emit_share(conv, ch + 17, label, succ, act2=True)
            else:
                emit_share(conv, ch, label, succ)
            continue
        if label.startswith("poem"):
            succ = chain[n + 1] if n + 1 < len(chain) else ""
            emit_poem(conv, poem_words, label, succ)

    if "endgame" in chain:
        n = chain.index("endgame")
        succ = conv.successors.get("endgame", "")
        conv.line('chapter "Конец первой части"')
        conv.line("@endgame")
        conv.line("bg black")
        conv.line("fade in 1.0s")
        conv.line("name")
        conv.line(" Конец первой части.")
        conv.line("goto " + succ if succ else "end")

    script_out = os.path.join(out_project, "script")
    os.makedirs(script_out, exist_ok=True)
    tmp = os.path.join(script_out, "main.vns")
    emit_header(tmp, chain[0])
    head = open(tmp, encoding="utf-8").read()
    body = "\n".join(conv.out)
    # Акт 3: если monika.chr удалён во время разговора, оригинал заканчивает
    # игру. Проверка в начале цикла ch30_loop даёт тот же эффект.
    if "@ch30_loop" in body and "@ch30_end" in body:
        body = body.replace("@ch30_loop\n", "@ch30_loop\nif 43 1 goto ch30_end\n", 1)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(head + "\n" + body + "\n")

    print("готово:", out_project)
    print("  меток:", len(chain), " реплик:",
          sum(1 for l in conv.out if l.startswith(" ")))
    print("  выборов:", conv.stats["menu"], " веток if:", conv.stats["if"],
          " call:", conv.stats["call"])
    if conv.stats["skipped"]:
        print("  пропущено (первые 12):")
        for s in sorted(conv.stats["skipped"])[:12]:
            print("   ", s)


if __name__ == "__main__":
    main()
