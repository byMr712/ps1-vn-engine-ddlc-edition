#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""import_ddlc.py — перенос DDLC с Ren'Py на движок.

  py tools/import_ddlc.py <ddlc_game_dir> <chapter.rpy> <out_project>

Пример:
  py tools/import_ddlc.py "E:/SteamLibrary/.../Doki Doki Literature Club/game" \
     script-ch0.rpy out/ddlc
"""

import os
import re
import sys
import zlib
import pickle

from PIL import Image

SCREEN_W, SCREEN_H = 320, 240
SPRITE_SCALE = 0.20          # 960 * 0.8 (zoom) * 0.25 (экран)
SPRITE_Y = 185 - 192         # низ спрайта на 185, верх чуть выше экрана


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


def parse_bgs(definitions):
    bgs = {}
    for line in definitions.split("\n"):
        m = re.match(r'\s*image\s+bg\s+(\w+)\s*=\s*"bg/([^"]+)"', line)
        if m:
            bgs[m.group(1)] = m.group(2)
    return bgs


def parse_images(definitions):
    """Возвращает dict: 'sayori 1a' -> [пути слоёв]."""
    images = {}
    for line in definitions.split("\n"):
        m = re.match(r'\s*image\s+([a-z]+)\s+([0-9a-z]+)\s*=\s*im\.Composite\(.*?\)', line)
        if not m:
            continue
        who, expr = m.group(1), m.group(2)
        layers = re.findall(r'"([^"]+\.png)"', line)
        images[f"{who} {expr}"] = ["images/" + p for p in layers]
    return images


def build_sprite(rpa, layers, out):
    canvas = Image.new("RGBA", (960, 960), (0, 0, 0, 0))
    for path in layers:
        canvas.alpha_composite(load_png(rpa, path))
    canvas = canvas.resize((192, 192), Image.LANCZOS)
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
    # 1280x720 -> 4:3: обрезаем бока и масштабируем
    crop_w = round(im.height * SCREEN_W / SCREEN_H)
    left = (im.width - crop_w) // 2
    im = im.crop((left, 0, left + crop_w, im.height))
    im = im.resize((SCREEN_W, SCREEN_H), Image.LANCZOS)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    im.save(out)


POS = {"t11": 160, "t21": 100, "t22": 220, "t31": 60, "t32": 160, "t33": 260,
       "t41": 50, "t42": 123, "t43": 196, "t44": 270,
       "s11": 160, "s21": 100, "s22": 220, "h11": 160, "h21": 100, "h22": 220}


def convert_script(text, images, bgs, rpa, art_dir, script_dir):
    lines = text.split("\n")
    out = []
    speaker = None
    current = {}          # who -> expr
    i = 0

    def ensure_sprite(who, expr, x, y):
        path = os.path.join(art_dir, "char", who, expr + ".png")
        if not os.path.exists(path):
            layers = images.get(f"{who} {expr}")
            if not layers:
                return False
            build_sprite(rpa, layers, path)
        return True

    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line or line.startswith("#"):
            continue
        if line.endswith(":") and line.startswith("label "):
            out.append("@" + line[6:-1].strip())
            continue
        if line.startswith("scene "):
            m = re.match(r"scene\s+bg\s+(\w+)", line)
            if m:
                name = m.group(1)
                file = bgs.get(name, name + ".png")
                convert_bg(rpa, file, os.path.join(art_dir, "bg", name + ".png"))
                out.append("char 0 hide")
                current.clear()
                out.append("bg " + name)
                out.append("fade in 0.4s")
            continue
        if line.startswith("show "):
            m = re.match(r"show\s+(\w+)(?:\s+([0-9a-z]+))?", line)
            if m:
                who, expr = m.group(1), m.group(2)
                if who in ("bg",):
                    continue
                if expr is None:
                    expr = current.get(who, ("1a", 160))[0]
                pos = re.search(r"\bat\s+(\w+)", line)
                x = POS.get(pos.group(1), current.get(who, ("", 160))[1]) if pos else current.get(who, ("", 160))[1]
                current[who] = (expr, x)
                if ensure_sprite(who, expr, x, SPRITE_Y):
                    out.append(f"char 0 {who}/{expr} {x} {SPRITE_Y}")
            continue
        if line.startswith("hide "):
            m = re.match(r"hide\s+(\w+)", line)
            if m:
                current.pop(m.group(1), None)
                out.append("char 0 hide")
            continue
        if line.startswith("play music") or line.startswith("stop music"):
            continue
        if line.startswith("play sound"):
            m = re.search(r'play sound\s+"?([\w ]+)"?', line)
            continue
        if line.startswith("$"):
            continue
        if line.startswith("python"):
            base = len(raw) - len(raw.lstrip())
            while i < len(lines):
                nxt = lines[i]
                if not nxt.strip():
                    i += 1
                    continue
                ind = len(nxt) - len(nxt.lstrip())
                if ind <= base:
                    break
                i += 1
            continue
        if line.startswith("pause") or line.startswith("window") or line.startswith("with "):
            continue
        if line.startswith("jump "):
            out.append("goto " + line[5:].strip())
            continue
        m = re.match(r'^([a-z]{1,2})(?:\s+([0-9a-z]+))?\s+"(.*)"$', line)
        if m:
            tag, expr, msg = m.group(1), m.group(2), m.group(3)
            if expr and tag in ("s", "n", "y", "m"):
                x = current.get(tag, ("", 160))[1]
                current[tag] = (expr, x)
                if ensure_sprite(tag, expr, x, SPRITE_Y):
                    out.append(f"char 0 {tag}/{expr} {x} {SPRITE_Y}")
            if tag == "mc":
                out.append("name")
            else:
                names = {"s": "Сайори", "n": "Нацуки", "y": "Юри", "m": "Моника"}
                out.append("name " + names.get(tag, tag))
            out.append(" " + msg.replace("{", "").replace("}", ""))
            continue
        m = re.match(r'^"(.*)"$', line)
        if m:
            out.append("name")
            out.append(" " + m.group(1))
            continue
        if line.startswith("return") or line.startswith("end"):
            out.append("end")
            continue

    os.makedirs(script_dir, exist_ok=True)
    with open(os.path.join(script_dir, "main.vns"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def main():
    game_dir, chapter, out_project = sys.argv[1], sys.argv[2], sys.argv[3]
    rpa = RPA(os.path.join(game_dir, "images.rpa"))
    definitions = open(os.path.join(os.path.dirname(chapter), "definitions.rpy"), encoding="utf-8").read()
    images = parse_images(definitions)
    bgs = parse_bgs(definitions)
    script = open(chapter, encoding="utf-8").read()
    art_dir = os.path.join(out_project, "art")
    script_dir = os.path.join(out_project, "script")
    convert_script(script, images, bgs, rpa, art_dir, script_dir)
    print("готово:", out_project)


if __name__ == "__main__":
    main()
