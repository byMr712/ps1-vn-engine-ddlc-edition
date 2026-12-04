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
import zlib
import pickle
import struct

from PIL import Image

SCREEN_W, SCREEN_H = 320, 240
SPRITE_W, SPRITE_H = 256, 256
SPRITE_Y = 247 - SPRITE_H          # низ кадра за нижним краем, как ypos 1.03

PLAYER_NAME = "Player"             # ввод имени на PS1 пока не сделан

# xcenter трансформа -> центр фигуры на экране 320.
# xcenter из transforms.rpy (1280) -> центр на 320 после обрезки 16:9 до 4:3:
# (x - 160) / 3. Значения совпадают с оригиналом, а не приблизительно.
POS = {
    "t11": 160, "t21": 80, "t22": 240,
    "t31": 27, "t32": 160, "t33": 293,
    "t41": 13, "t42": 111, "t43": 209, "t44": 307,
    "center": 160, "truecenter": 160, "left": 27, "right": 293,
    "s11": 160, "s21": 80, "s22": 240,
    "h11": 160, "h21": 80, "h22": 240,
}

SPEAKERS = {
    "s": "Sayori", "n": "Natsuki", "y": "Yuri", "m": "Monika",
    "mc": "", "": "",
}


class RPA:
    def __init__(self, path):
        self.data = open(path, "rb").read()
        line = self.data[:self.data.index(b"\n")].decode("latin-1")
        m = re.match(r"RPA-3\.[0-9] ([0-9a-fA-F]+) ([0-9a-fA-F]+)", line)
        self.off = int(m.group(1), 16)
        self.key = int(m.group(2), 16)
        self.index = pickle.loads(zlib.decompress(self.data[self.off:]),
                                  encoding="latin-1")

    def read(self, name):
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
        return name in self.index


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
    conv.line("bgm fadeout 120")      # stop music fadeout 2.0, как в оригинале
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
    name = load_png(rpa, "gui/namebox.png").resize((96, 22), Image.LANCZOS)
    name.save(os.path.join(ui_dir, "namebox.png"))


def build_sprite(rpa, layers, out):
    canvas = Image.new("RGBA", (960, 960), (0, 0, 0, 0))
    for path in layers:
        canvas.alpha_composite(load_png(rpa, path))
    canvas = canvas.resize((SPRITE_W, SPRITE_H), Image.LANCZOS)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    canvas.save(out)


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

    def text_line(self, msg):
        clean = re.sub(r"\{[^}]*\}", "", msg)
        clean = clean.replace('\\"', '"').replace("\\'", "'")
        clean = clean.replace("[player]", PLAYER_NAME)
        clean = clean.replace("%", "%%")
        self.line(" " + clean)

    def music(self, name):
        """Музыка Ren'Py -> один из треков, собранных в SEQ."""
        n = name.strip().strip('"').lower()
        if n.startswith("t8"):
            self.set_music(None)          # Sayo-nara: без музыки
        elif n.startswith(("t10", "m", "g1", "g2", "hb", "ghost", "monika")):
            self.set_music("ddlc_your_reality")
        elif n.startswith("t4"):
            self.set_music("ddlc_natsuki")
        elif n.startswith("t3"):
            self.set_music("ddlc_dreams")
        elif n.startswith("t2") or n.startswith(("t5", "t6")):
            self.set_music("ddlc_sayori")
        elif n.startswith(("t1", "t7", "t9", "td")):
            self.set_music("ddlc_main" if n.startswith("t1") else "ddlc_dreams")
        else:
            self.set_music("ddlc_dreams")

    def set_music(self, track):
        if track == self.music_track:
            return
        self.music_track = track
        if track:
            self.line(f"bgm play {track} loop")
        else:
            self.line("bgm stop")

    def transition(self, name):
        """Переход Ren'Py -> эффект движка."""
        n = name.split("(")[0].strip().lower()
        if "punch" in n:
            self.line("shake 0.3s")
        elif "glitch" in n:
            # Глитч-переходы оригинала: тряска + короткая вспышка.
            self.line("shake 0.25s")
            self.line("flash 6")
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

    def do_hide(self, who):
        if who not in self.slots:
            return
        self.line(f"char {self.slots.pop(who)} hide")
        self.current.pop(who, None)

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

        chosen = None
        fallback = None
        for cond, start, indent in branches:
            if cond is None:
                fallback = (start, indent)
            elif chosen is None and cond_true(cond):
                chosen = (start, indent)
        if chosen is None:
            chosen = fallback
        self.stats["if"] += 1
        if chosen:
            self.convert(lines, chosen[0], chosen[1])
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
                    if name in self.chain_set:
                        self.line(f'chapter "{name}"')
                continue

            if stripped.startswith("scene "):
                m = re.match(r'scene\s+(?:bg\s+)?([\w-]+)', stripped)
                if m and self.bg(m.group(1)):
                    for who in list(self.slots):
                        self.do_hide(who)
                    self.line("bg " + m.group(1))
                    wt = re.search(r'\bwith\s+([\w]+)', stripped)
                    if wt:
                        self.transition(wt.group(1))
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
                continue

            if stripped.startswith("hide "):
                m = re.match(r'hide\s+(\w+)', stripped)
                if m:
                    self.do_hide(m.group(1))
                continue

            if stripped.startswith("play music"):
                m = re.search(r'play music\s+"?([^"\s]+)"?', stripped)
                if m:
                    self.music(m.group(1))
                continue

            if stripped.startswith("stop music"):
                self.set_music(None)
                continue

            if stripped.startswith("with "):
                self.transition(stripped[5:].strip())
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
                if name.startswith(("expression ", "screen ")) or name.startswith("("):
                    self.stats["skipped"].add("call " + name[:24])
                    continue
                self.stats["call"] += 1
                where = self.labels.get(name)
                if where:
                    path, start, ind = where
                    saved = self.cur_label
                    self.call_depth += 1
                    self.convert(self.files[path], start, ind)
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
                if expr and tag in ("s", "n", "y", "m"):
                    cx = self.current.get(tag, ("", 160))[1]
                    self.current[tag] = (expr, cx)
                    if self.sprite(tag, expr):
                        self.line(f"char {self.slot(tag)} {tag}/{expr} "
                                  f"{cx - SPRITE_W // 2} {SPRITE_Y}")
                name = SPEAKERS.get(tag, "")
                self.line("name" if not name else "name " + name)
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
        while i < len(lines):
            raw = lines[i]
            cur = len(raw) - len(raw.lstrip(" "))
            s = raw.strip()
            if not s:
                i += 1
                continue
            if cur <= base and not s.startswith('"'):
                break
            m = re.match(r'^"([^"]*)"\s*(:?)\s*$', s)
            if m and cur == base + 4 and not m.group(2):
                i += 1                    # заголовок меню
                continue
            if m and cur == base + 4:
                options.append((m.group(1), i + 1))
                i += 1
                i = self.scan_block_end(lines, i, cur + 4)
                continue
            i += 1

        if not options:
            return i

        after = self.new_label("menu_end")
        targets = [(title, self.new_label("menu"), start)
                   for title, start in options]

        self.line("choice")
        for title, lab, _ in targets:
            self.line(f'  "{title.replace(chr(34), "")}" -> {lab}')
        self.line("endchoice")

        for title, lab, start in targets:
            self.line("@" + lab)
            self.convert(lines, start, base + 8)
            self.line(f"goto {after}")
        self.line("@" + after)
        return i


def emit_header(path, start):
    header = f"""# DDLC: титульный экран и вход в игру.
# Сгенерировано tools/import_ddlc.py — правьте шаблон в импортере.
@boot
bg warning
fade in 0.5s
splash 4
This game is not suitable for children
or those easily disturbed.
endsplash

@title
bgm play ddlc_main loop
bg ddlc_title
menu ""
  "NEW GAME" -> newgame
  "LOAD" -> load
  "SETTINGS" -> settings
  "QUIT" -> quit
endmenu

@newgame
if 43 1 goto ch0_kill
goto {start}

@quit
end
"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(header)


def main():
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    game_dir, out_project, chain_file = sys.argv[1], sys.argv[2], sys.argv[3]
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

    rpa = RPA(os.path.join(game_dir, "images.rpa"))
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

    # слова мини-игры — рядом с проектом, их читает build_data
    sp = os.path.join(game_dir, "scripts.rpa")
    if os.path.exists(sp):
        srpa = RPA(sp)
        if "poemwords.txt" in srpa.index:
            open(os.path.join(out_project, "poemwords.txt"), "wb").write(
                srpa.read("poemwords.txt"))

    build_ui_art(rpa, out_project)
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
