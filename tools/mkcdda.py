#!/usr/bin/env python3
"""Сборка CD-аудио дорожек из оригинальных OGG DDLC.

  python tools/mkcdda.py music_xa.txt data/BGM

Пишет:
  data/BGM/CDA.RAW  — PCM 44100 stereo 16-bit, дорожки подряд по 2352 байта
  data/BGM/CDA.TRK  — «номер дорожки  секторов» для сборщика образа
  data/BGM/CDA.IDX  — указатель для движка (имя -> дорожка/смещение/петля)

CD-DA не использует XA-фильтр и одинаково играет на всех ядрах.
"""

import argparse
import os
import struct
import subprocess
import sys

SECTOR = 2352
RATE = 44100
SECTORS_PER_SEC = 75.0


def probe_duration(ffmpeg, path):
    import re
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", path],
                       capture_output=True, text=True, errors="replace")
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
    if not m:
        raise SystemExit("не удалось узнать длительность " + path)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def decode(ffmpeg, src, start, end):
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if start > 0:
        cmd += ["-ss", "%.3f" % start]
    cmd += ["-i", src]
    if end > start:
        cmd += ["-t", "%.3f" % (end - start)]
    cmd += ["-ac", "2", "-ar", str(RATE), "-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        raise SystemExit("ffmpeg упал на %s:\n%s" %
                         (src, r.stderr.decode("utf-8", "replace")))
    return r.stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest")
    ap.add_argument("outdir")
    ap.add_argument("--root", default=None)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args()

    root = args.root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    entries = []
    for line in open(os.path.join(root, args.manifest), encoding="utf-8"):
        line = line.split("#")[0].strip()
        if not line:
            continue
        p = line.split()
        if len(p) < 5:
            raise SystemExit("строка манифеста неполная: " + line)
        name, src = p[0], p[1]
        start, end, loop = float(p[2]), float(p[3]), float(p[4])
        path = os.path.join(root, src)
        if not os.path.exists(path):
            raise SystemExit("нет файла " + src)
        entries.append(dict(name=name, src=path, start=start, end=end, loop=loop))

    # Один исходник — одна CD-дорожка. Варианты (t3/t3g/t3g2) ссылаются
    # на неё со смещением, поэтому не дублируются.
    by_src = {}
    order = []
    for e in entries:
        if e["src"] not in by_src:
            by_src[e["src"]] = []
            order.append(e["src"])
        by_src[e["src"]].append(e)

    tracks = []
    for ti, src in enumerate(order, start=2):
        group = by_src[src]
        full = probe_duration(args.ffmpeg, src)
        start = min(e["start"] for e in group)
        ends = [e["end"] if e["end"] > 0 else full for e in group]
        end = max(ends)
        if end <= start:
            raise SystemExit("пустой отрезок у " + src)
        print("  дорожка %2d: %s [%.1f..%.1f]" %
              (ti, os.path.basename(src), start, end))
        raw = decode(args.ffmpeg, src, start, end)
        n = (len(raw) + SECTOR - 1) // SECTOR
        raw += b"\0" * (n * SECTOR - len(raw))
        tracks.append(dict(num=ti, src=src, start=start, end=end,
                           raw=raw, sectors=n, entries=group))

    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "CDA.RAW"), "wb") as f:
        for t in tracks:
            f.write(t["raw"])
    with open(os.path.join(args.outdir, "CDA.TRK"), "w", encoding="utf-8") as f:
        for t in tracks:
            f.write("%d %d\n" % (t["num"], t["sectors"]))

    index = {}
    for t in tracks:
        for e in t["entries"]:
            off = int(round((e["start"] - t["start"]) * SECTORS_PER_SEC))
            if e["end"] > 0:
                n = int(round((e["end"] - e["start"]) * SECTORS_PER_SEC))
            else:
                n = t["sectors"] - off
            off = max(0, min(off, t["sectors"] - 1))
            n = max(1, min(n, t["sectors"] - off))
            if e["loop"] < 0:
                loop = 0xFFFFFFFF
            else:
                loop = int(round((e["loop"] - e["start"]) * SECTORS_PER_SEC))
                loop = max(0, min(loop, n - 1))
            index[e["name"]] = (t["num"], off, n, loop)

    hdr = b"CDA1" + struct.pack("<HH", len(entries), 0)
    body = bytearray()
    # Порядок записей = порядок строк манифеста, по нему компилятор
    # присваивает номера командам bgm play. Абсолютные LBA подставит
    # mkcdimage.py, когда станет известен размер дорожки данных.
    for e in entries:
        track, off, n, loop = index[e["name"]]
        body += struct.pack("<IIIHBB", 0, n, loop, off, track, 0)
    open(os.path.join(args.outdir, "CDA.IDX"), "wb").write(hdr + body)

    print("  CD-DA: %d дорожек, %.1f МБ, %d записей" %
          (len(tracks), sum(len(t["raw"]) for t in tracks) / (1024 * 1024),
           len(index)))


if __name__ == "__main__":
    main()
