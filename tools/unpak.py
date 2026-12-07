#!/usr/bin/env python3
"""Распаковка ART.PAK — чтобы содержимое можно было проверить глазами.

  python3 tools/unpak.py data/ART.PAK            список записей
  python3 tools/unpak.py data/ART.PAK out/       выгрузить всё в каталог
"""
import os, struct, sys


def rle_decompress(src, raw_size):
    out = bytearray()
    i = 0
    n = len(src)
    while i < n and len(out) < raw_size:
        c = src[i]
        i += 1
        if c & 0x80:
            ln = (c & 0x7F) + 1
            out += src[i:i + ln]
            i += ln
        else:
            ln = c + 3
            out += bytes([src[i]]) * ln
            i += 1
    return bytes(out[:raw_size])


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    d = open(sys.argv[1], "rb").read()
    if d[:4] != b"APK3":
        raise SystemExit("это не APK3")
    n = struct.unpack("<H", d[4:6])[0]
    out = sys.argv[2] if len(sys.argv) > 2 else None
    if out:
        os.makedirs(out, exist_ok=True)
    print(f"записей: {n}, файл {len(d)/1024/1024:.2f} МБ")
    for i in range(n):
        sec, size, raw = struct.unpack("<III", d[8 + i * 12:20 + i * 12])
        blob = rle_decompress(d[sec * 2048:sec * 2048 + size], raw)
        tag = "TIM" if blob[:2] == b"\x10\x00" else "?"
        if out:
            open(os.path.join(out, f"A{i:04d}.TIM"), "wb").write(blob)
        else:
            print(f"  {i:4}: сектор {sec:6} {size:7} -> {raw:7} {tag}")
    if out:
        print(f"выгружено в {out}")


if __name__ == "__main__":
    main()
