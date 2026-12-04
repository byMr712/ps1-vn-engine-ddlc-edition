#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""import_ddlc.py — перенос DDLC с Ren'Py на движок.

  py tools/import_ddlc.py <game_dir> <out_project> <chapter.rpy> [...]

Из images.rpa достаются фоны и слоистые спрайты (тело + лицо), .rpy
переводится в сценарий движка: сцены, показ и скрытие персонажей,
реплики, переходы, ветки, выборы, метки, прыжки.

Что переносится один в один, а что упрощено — docs/ddlc.md.
"""

import os
import re
import sys
import zlib
import pickle

from PIL import Image

SCREEN_W, SCREEN_H = 320, 240
SPRITE_W, SPRITE_H = 192, 192
SPRITE_Y = 185 - SPRITE_H          # низ фигуры на 185, верх уходит за экран

# xcenter трансформа -> x левого края спрайта на экране 320.
POS = {
    "t11": 160, "t21": 100, "t22": 220,
    "t31": 60, "t32": 160, "t33": 260,
    "t41": 40, "t42": 120, "t43": 200, "t44": 280,
    "center": 160, "truecenter": 160, "left": 80, "right": 240,
    "s11": 160, "s21": 100, "s22": 220,
    "h11": 160, "h21": 100, "h22": 220,
}

PLAYER_NAME = "Игрок"       # ввод имени на PS1 пока не сделан

SPEAKERS = {
    "s": "Сайори", "n": "Нацуки", "y": "Юри", "m": "Моника",
    "mc": "", "": "",
}


class RPA:
    def __init__(self, path):
        self.data = open(path, "rb").read()
        line = self.data[:self.data.index(b"\n")].decode()
        m = re.match(r"RPA-3\.0 ([0-9a-fA-F]+) ([0-9a-fA-F]+)", line)
        self.off = int(m.group(1), 16)
        self.key = int(m.group(2), 16)
        self.index = pickle.loads(zlib.decompress(self.data[self.off:]))

    def read(self, name):
        item = self.index[name]
        parts = [item] if isinstance(item, tuple) else item
        out = b""
        for ent in parts:
            offset, length = ent[0] ^ self.key, ent[1] ^ self.key
            out += self.data[offset:offset + length]
        return out


def load_png(rpa, path):
    import io
    return Image.open(io.BytesIO(rpa.read(path))).convert("RGBA")


def parse_images(definitions):
    """Имя образа ('sayori 1a') -> список слоёв."""
    images = {}
    for line in definitions.split("\n"):
        m = re.match(r'\s*image\s+([a-z]+)\s+([0-9a-z]+)\s*=\s*im\.Composite\(.*?\)', line)
        if m:
            images[f"{m.group(1)} {m.group(2)}"] = [
                "images/" + p for p in re.findall(r'"([^"]+\.png)"', line)]
    return images


def parse_bgs(definitions):
    bgs = {}
    for line in definitions.split("\n"):
        m = re.match(r'\s*image\s+bg\s+(\w+)\s*=\s*"bg/([^"]+)"', line)
        if m:
            bgs[m.group(1)] = m.group(2)
    return bgs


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
        return
    if name == "white":
        Image.new("RGB", (SCREEN_W, SCREEN_H), (255, 255, 255)).save(out)
        return
    im = load_png(rpa, f"images/bg/{name}").convert("RGB")
    crop_w = round(im.height * SCREEN_W / SCREEN_H)
    left = (im.width - crop_w) // 2
    im = im.crop((left, 0, left + crop_w, im.height))
    im = im.resize((SCREEN_W, SCREEN_H), Image.LANCZOS)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    im.save(out)


class Converter:
    def __init__(self, rpa, images, bgs, art_dir, start_label):
        self.rpa = rpa
        self.images = images
        self.bgs = bgs
        self.art_dir = art_dir
        self.out = []
        self.slots = {}           # who -> слот движка
        self.current = {}         # who -> (expr, x)
        self.label_id = 0
        self.stats = {"menu": 0, "if": 0, "call": 0, "unknown": set()}
        self.start_label = start_label
        self.labels = {}          # имя -> (строка, отступ тела)
        self.call_depth = 0
        self.lines = []

    # ---- ресурсы ----
    def sprite(self, who, expr, x):
        path = os.path.join(self.art_dir, "char", who, expr + ".png")
        if not os.path.exists(path):
            layers = self.images.get(f"{who} {expr}")
            if not layers:
                return False
            build_sprite(self.rpa, layers, path)
        return True

    def bg(self, name):
        if os.path.exists(os.path.join(self.art_dir, "bg", name + ".png")):
            return True
        file = self.bgs.get(name)
        if not file:
            return False
        convert_bg(self.rpa, file, os.path.join(self.art_dir, "bg", name + ".png"))
        return True

    def slot(self, who):
        if who not in self.slots:
            used = set(self.slots.values())
            for i in range(4):
                if i not in used:
                    self.slots[who] = i
                    break
            else:
                self.slots = {w: s for w, s in self.slots.items() if s < 3}
                self.slots[who] = 3
        return self.slots[who]

    def new_label(self, tag):
        self.label_id += 1
        return f"{tag}_{self.label_id}"

    # ---- сценарий ----
    def line(self, text):
        self.out.append(text)

    def text_line(self, msg):
        clean = re.sub(r"\{[^}]*\}", "", msg)
        clean = clean.replace("[player]", PLAYER_NAME)
        clean = clean.replace("%", "%%")
        self.line(" " + clean)

    def do_show(self, who, expr, at, zorder):
        if expr is None:
            expr = self.current.get(who, ("1a", at))[0]
        cx = POS.get(at, self.current.get(who, ("", 160))[1])
        x = cx - SPRITE_W // 2          # POS — центр фигуры, движок ждёт левый край
        self.current[who] = (expr, cx)
        if who == "bg":
            return
        if self.sprite(who, expr, x):
            self.line(f"char {self.slot(who)} {who}/{expr} {x} {SPRITE_Y}")

    def do_hide(self, who):
        if who not in self.slots:
            return
        self.line(f"char {self.slots.pop(who)} hide")
        self.current.pop(who, None)

    def convert(self, lines, i, indent, stop_on_dedent=True):
        """Разбирает блок строк с отступом >= indent. Возвращает новый i."""
        while i < len(lines):
            raw = lines[i]
            stripped = raw.strip()
            cur = len(raw) - len(raw.lstrip(" "))

            if not stripped:
                i += 1
                continue
            if cur < indent and stop_on_dedent:
                return i
            if stripped.startswith("#"):
                i += 1
                continue

            i += 1

            if stripped.startswith("label "):
                name = stripped[6:].rstrip(":").strip()
                self.line("@" + name)
                continue

            if stripped.startswith("scene "):
                m = re.match(r'scene\s+bg\s+([\w-]+)', stripped)
                if m and self.bg(m.group(1)):
                    for who in list(self.slots):
                        self.do_hide(who)
                    self.line("bg " + m.group(1))
                    if " with " in stripped:
                        self.line("fade in 0.4s")
                elif not m:
                    self.stats["unknown"].add(stripped[:30])
                continue

            if stripped.startswith("show "):
                m = re.match(r'show\s+(\w+)(?:\s+([0-9a-z]+))?', stripped)
                if m:
                    at = re.search(r'\bat\s+([\w]+)', stripped)
                    if at:
                        at = at.group(1)
                    else:
                        zm = re.search(r'\bbg\b', stripped)
                        at = "center" if not zm else None
                    self.do_show(m.group(1), m.group(2), at, 0)
                continue

            if stripped.startswith("hide "):
                m = re.match(r'hide\s+(\w+)', stripped)
                if m:
                    self.do_hide(m.group(1))
                continue

            if stripped.startswith("play ") or stripped.startswith("stop "):
                continue

            if stripped.startswith("with ") or stripped.startswith("window") \
                    or stripped.startswith("nvl") or stripped.startswith("pause"):
                continue

            if stripped.startswith("$"):
                continue

            if stripped.startswith("python"):
                # пропускаем блок по отступу
                base = cur
                while i < len(lines):
                    nxt = lines[i]
                    if not nxt.strip():
                        i += 1
                        continue
                    if len(nxt) - len(nxt.lstrip(" ")) <= base:
                        break
                    i += 1
                continue

            if stripped.startswith(("if ", "elif ", "else")) and stripped.endswith(":"):
                self.stats["if"] += 1
                # линейный проход: берём ветку if, остальные только пропускаем
                i = self.convert(lines, i, cur + 4)
                while i < len(lines):
                    nxt = lines[i]
                    if not nxt.strip():
                        i += 1
                        continue
                    ncur = len(nxt) - len(nxt.lstrip(" "))
                    if ncur != cur or not nxt.strip().startswith(("elif ", "else")):
                        break
                    i = self.skip_block(lines, i + 1, cur + 4)
                continue

            if stripped.startswith("menu"):
                self.stats["menu"] += 1
                i = self.menu(lines, i, cur)
                continue

            if stripped.startswith("call "):
                self.stats["call"] += 1
                name = stripped[5:].strip()
                where = self.labels.get(name)
                if where:
                    self.call_depth += 1
                    self.convert(self.lines, where[0], where[1])
                    self.call_depth -= 1
                continue

            if stripped.startswith("jump "):
                self.line("goto " + stripped[5:].strip())
                continue

            if stripped.startswith("return"):
                if not self.call_depth:
                    self.line("end")
                continue
            if stripped == "end":
                self.line("end")
                continue

            m = re.match(r'^([a-z]{1,2})(?:\s+([0-9a-z]+))?\s+"(.*)"$', stripped)
            if m:
                tag, expr, msg = m.group(1), m.group(2), m.group(3)
                if expr and tag in ("s", "n", "y", "m"):
                    cx = self.current.get(tag, ("", 160))[1]
                    self.current[tag] = (expr, cx)
                    x = cx - SPRITE_W // 2
                    if self.sprite(tag, expr, x):
                        self.line(f"char {self.slot(tag)} {tag}/{expr} {x} {SPRITE_Y}")
                name = SPEAKERS.get(tag, "")
                self.line("name" if not name else "name " + name)
                self.text_line(msg)
                continue

            m = re.match(r'^"(.*)"$', stripped)
            if m:
                self.line("name")
                self.text_line(m.group(1))
                continue

            self.stats["unknown"].add(stripped[:36])

        return i

    def skip_block(self, lines, i, indent):
        """Пропускает блок строк с отступом >= indent, ничего не выводя."""
        while i < len(lines):
            raw = lines[i]
            if not raw.strip():
                i += 1
                continue
            cur = len(raw) - len(raw.lstrip(" "))
            if cur < indent:
                return i
            i += 1
        return i

    def menu(self, lines, i, base):
        """menu с вариантами: первая ветка становится выбором движка."""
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
                i += 1            # заголовок меню, не вариант
                continue
            if m and cur == base + 4:
                options.append((m.group(1), i + 1))
                i += 1
                # пропустить блок варианта
                while i < len(lines):
                    nxt = lines[i]
                    if not nxt.strip():
                        i += 1
                        continue
                    if len(nxt) - len(nxt.lstrip(" ")) <= cur:
                        break
                    i += 1
                continue
            i += 1

        if not options:
            return i

        after = self.new_label("menu_end")
        targets = []
        for n, (title, start) in enumerate(options):
            lab = self.new_label("menu")
            targets.append((title, lab, start))

        self.line('choice')
        for title, lab, _ in targets:
            self.line(f'  "{title.replace(chr(34), "")}" -> {lab}')
        self.line('endchoice')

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
splash 4
Эта игра не предназначена для детей
или людей с повышенной чувствительностью.
endsplash

@title
bg ddlc_title
menu ""
  "НОВАЯ ИГРА" -> newgame
  "ЗАГРУЗИТЬ" -> load
  "НАСТРОЙКИ" -> settings
  "ВЫХОД" -> quit
endmenu

@newgame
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
    game_dir, out_project = sys.argv[1], sys.argv[2]
    chapters = sys.argv[3:]

    rpa = RPA(os.path.join(game_dir, "images.rpa"))
    definitions = open(os.path.join(os.path.dirname(chapters[0]), "definitions.rpy"),
                       encoding="utf-8").read()
    images = parse_images(definitions)
    bgs = parse_bgs(definitions)

    art_dir = os.path.join(out_project, "art")
    # Титульный экран собран заранее (панель, логотип, четыре девушки):
    # из images.rpa его не взять, поэтому берём готовый файл движка.
    title_src = os.path.join(os.path.dirname(__file__), "..", "art", "bg",
                             "ddlc_title.png")
    title_dst = os.path.join(art_dir, "bg", "ddlc_title.png")
    if os.path.exists(title_src) and not os.path.exists(title_dst):
        os.makedirs(os.path.dirname(title_dst), exist_ok=True)
        import shutil
        shutil.copyfile(title_src, title_dst)

    conv = Converter(rpa, images, bgs, art_dir, "ch0_main")

    for path in chapters:
        text = open(path, encoding="utf-8").read()
        title = os.path.splitext(os.path.basename(path))[0]
        title = title.replace("script-", "").replace("_", " ")
        conv.line(f'chapter "{title}"')
        lines = text.split("\n")
        conv.lines = lines
        for n, raw in enumerate(lines):
            m = re.match(r'^(\s*)label\s+([\w.]+)\s*:', raw)
            if m:
                conv.labels[m.group(2)] = (n + 1, len(m.group(1)) + 4)
        conv.convert(lines, 0, 0)

    script_dir = os.path.join(out_project, "script")
    os.makedirs(script_dir, exist_ok=True)
    emit_header(os.path.join(script_dir, "main.vns.d"), conv.start_label)
    head = open(os.path.join(script_dir, "main.vns.d"), encoding="utf-8").read()
    os.remove(os.path.join(script_dir, "main.vns.d"))
    with open(os.path.join(script_dir, "main.vns"), "w", encoding="utf-8") as f:
        f.write(head + "\n" + "\n".join(conv.out) + "\n")

    print("готово:", out_project)
    print("  реплик:", sum(1 for l in conv.out if l.startswith(" ")))
    print("  выборов:", conv.stats["menu"], " веток if:", conv.stats["if"],
          " call (пропущено):", conv.stats["call"])
    if conv.stats["unknown"]:
        print("  не распознано:", len(conv.stats["unknown"]))
        for u in sorted(conv.stats["unknown"])[:10]:
            print("   ", u)


if __name__ == "__main__":
    main()
