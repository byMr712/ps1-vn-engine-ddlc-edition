#!/usr/bin/env python3
"""Сборка отдельного банка звуковых эффектов SFX.VAG + SFX.IDX.

Звуки DDLC не помещаются в BANK.VAB: его тело уже занимает почти весь
свободный участок SPU RAM. Поэтому эффекты лежат отдельным файлом и
читаются с CD по одному прямо перед воспроизведением.

Формат SFX.IDX:
  0  "SFXI"
  4  u16 число звуков
  6  u16 резерв
  8  по 12 байт на звук:
       u32 смещение в SFX.VAG (выровнено на сектор)
       u32 длина ADPCM (без выравнивания)
       u16 частота дискретизации
       u16 резерв

Звук кодируется в SPU-ADPCM при 22050 Гц. Если он длинный и не влезает
в отведённые 64 КБ SPU, частота понижается до 16000 или 8000 Гц.
"""

import argparse
import os
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spuadpcm import encode                                    # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECTOR = 2048
SPU_MAX = 0x10000
RATES = (22050, 16000, 11025, 8000)


def read_manifest(path):
    items = []
    for line in open(path, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if not line:
            continue
        p = line.split()
        if len(p) < 2:
            raise SystemExit(f"sfx.txt: плохая строка: {line}")
        items.append((p[0], p[1]))
    return items


def decode(ffmpeg, src, rate):
    r = subprocess.run(
        [ffmpeg, "-v", "error", "-i", src, "-f", "s16le",
         "-ac", "1", "-ar", str(rate), "-"],
        capture_output=True)
    if r.returncode:
        raise SystemExit(f"{src}: ffmpeg:\n{r.stderr.decode(errors='replace')}")
    raw = r.stdout
    return list(struct.unpack(f"<{len(raw) // 2}h", raw))


def build(ffmpeg, manifest, out_vag, out_idx):
    items = read_manifest(manifest)
    body = bytearray()
    entries = []
    print(f"SFX: {len(items)} звуков")

    for name, sample in items:
        src = os.path.join(ROOT, "local", "sfx", sample + ".ogg")
        if not os.path.exists(src):
            raise SystemExit(f"нет {src} - звуки берутся из audio.rpa DDLC")

        adpcm = None
        rate = RATES[-1]
        for rate in RATES:
            pcm = decode(ffmpeg, src, rate)
            adpcm = encode(pcm, None)
            if len(adpcm) <= SPU_MAX:
                break
        if len(adpcm) > SPU_MAX:
            raise SystemExit(f"{name}: даже {RATES[-1]} Гц не влезает в SPU")

        off = len(body)
        body += adpcm
        body += bytes((-len(body)) % SECTOR)
        entries.append((off, len(adpcm), rate))
        print(f"  {name:14} {len(adpcm):6} байт  {rate} Гц")

    idx = bytearray(8 + len(entries) * 12)
    idx[0:4] = b"SFXI"
    struct.pack_into("<HH", idx, 4, len(entries), 0)
    for i, (off, size, rate) in enumerate(entries):
        struct.pack_into("<IIHH", idx, 8 + i * 12, off, size, rate, 0)

    os.makedirs(os.path.dirname(os.path.abspath(out_vag)), exist_ok=True)
    open(out_vag, "wb").write(body)
    open(out_idx, "wb").write(idx)
    print(f"{out_vag}: {len(body)} байт; {out_idx}: {len(idx)} байт")


def main():
    ap = argparse.ArgumentParser(description="банк звуковых эффектов DDLC")
    ap.add_argument("manifest")
    ap.add_argument("out_vag")
    ap.add_argument("out_idx")
    ap.add_argument("--ffmpeg", default=os.environ.get("VN_FFMPEG", "ffmpeg"))
    args = ap.parse_args()
    build(args.ffmpeg, args.manifest, args.out_vag, args.out_idx)


if __name__ == "__main__":
    main()
