#!/usr/bin/env python3
"""Сборка музыкального XA-файла из оригинальных OGG DDLC.

  python tools/mkmusic.py music_xa.txt data/BGM/MUSIC.XA data/BGM/MUSIC.IDX

Формат music_xa.txt:
    # имя  файл  начало  конец  петля
    t1     bgm/1.ogg   0    0     22.073
    t3g    bgm/3.ogg   0    15.255  -1

  начало/конец — секунды, 0 = от начала / до конца.
  петля — секунда возврата, -1 = без петли, 0 = с начала.

Почему 8 дорожек. 37800 stereo XA занимает 18.75 сектора в секунду,
а привод на 2x читает 150 секторов в секунду. Значит в один поток
помещается ровно 8 дорожек. Мы кладём в свободные дорожки другие
мелодии, а не тишину — тогда место на диске не тратится зря:
звучит всегда только выбранная дорожка, остальные отсекает фильтр.

Формат MUSIC.IDX:
     0  "MIXA"
     4  u16 записей
     6  u16 дорожек в пачке (8)
     8  u16 резерв
    10  u16 резерв
    12  по 12 байт на запись:
          u32 сектор первой дорожки трека (от начала MUSIC.XA)
          u16 секторов в треке
          u16 петля (секторов от начала, 0xFFFF = нет)
          u8  дорожка
          u8  резерв
"""

import argparse
import os
import struct
import subprocess
import sys

SECTOR = 2336
LANES = 4
RATE = 37800
SECTORS_PER_SEC = RATE / 2016.0        # 18.75


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("команда упала:\n  %s\n%s" % (" ".join(cmd), r.stderr))
    return r.stdout


def probe_duration(ffmpeg, path):
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", path],
                       capture_output=True, text=True, errors="replace")
    import re
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
    if not m:
        raise SystemExit("не удалось узнать длительность " + path)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def encode(ffmpeg, psxavenc, src, dst, start, end, channel=0, tmpdir=None):
    """Кодирует отрезок [start, end] в XA 37800 stereo."""
    wav = dst + ".wav"
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if start > 0:
        cmd += ["-ss", "%.3f" % start]
    cmd += ["-i", src]
    if end > start:
        cmd += ["-t", "%.3f" % (end - start)]
    cmd += ["-ac", "2", "-ar", str(RATE), "-sample_fmt", "s16", wav]
    run(cmd)
    run([psxavenc, "-q", "-t", "xa", "-f", str(RATE), "-c", "2", "-b", "4",
         "-F", "1", "-C", str(channel), wav, dst])
    os.remove(wav)
    data = open(dst, "rb").read()
    os.remove(dst)
    if len(data) % SECTOR:
        raise SystemExit("psxavenc выдал не целое число секторов: " + src)
    return data


def set_channel(sector, channel):
    s = bytearray(sector)
    s[1] = channel & 31
    s[5] = channel & 31
    return bytes(s)


def main():
    ap = argparse.ArgumentParser(description="сборка оригинальной музыки в XA")
    ap.add_argument("manifest")
    ap.add_argument("out_xa")
    ap.add_argument("out_idx")
    ap.add_argument("--root", default=None,
                    help="корень проекта (по умолчанию — на уровень выше tools/)")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--psxavenc", default="psxavenc")
    ap.add_argument("--lanes", type=int, default=LANES)
    ap.add_argument("--solo", action="store_true",
                    help="в каждой пачке звучит только дорожка 0, остальные — тишина")
    args = ap.parse_args()

    root = args.root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    entries = []
    for line in open(os.path.join(root, args.manifest), encoding="utf-8"):
        line = line.split("#")[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 5:
            raise SystemExit("строка манифеста неполная: " + line)
        name, src = parts[0], parts[1]
        start = float(parts[2])
        end = float(parts[3])
        loop = float(parts[4])
        path = os.path.join(root, src)
        if not os.path.exists(path):
            raise SystemExit("нет файла " + src)
        entries.append(dict(name=name, src=path, start=start, end=end, loop=loop))

    if not entries:
        raise SystemExit("в манифесте нет музыки")

    # Один исходник может использоваться несколькими записями (t3/t3g/t3g2).
    # Кодируем самый широкий нужный отрезок один раз.
    by_src = {}
    for e in entries:
        by_src.setdefault(e["src"], []).append(e)

    sources = []
    tmpdir = os.path.join(root, "_music_tmp")
    os.makedirs(tmpdir, exist_ok=True)
    for src, group in by_src.items():
        full = probe_duration(args.ffmpeg, src)
        enc_start = min(e["start"] for e in group)
        ends = []
        for e in group:
            if e["end"] > 0:
                ends.append(e["end"])
            else:
                ends.append(full)
        enc_end = max(ends)
        if enc_end <= enc_start:
            raise SystemExit("пустой отрезок у " + src)
        print(f"  кодирую {os.path.basename(src)} "
              f"[{enc_start:.1f}..{enc_end:.1f}]")
        data = encode(args.ffmpeg, args.psxavenc, src,
                      os.path.join(tmpdir, "one.xa"),
                      enc_start, enc_end)
        n = len(data) // SECTOR
        sources.append(dict(src=src, start=enc_start, end=enc_end,
                            data=data, sectors=n, entries=group))

    # Раскладываем по пачкам: длинные вместе с длинными, чтобы короткие
    # не занимали место рядом с длинными.
    sources.sort(key=lambda s: s["sectors"], reverse=True)
    if args.solo:
        # Одна мелодия на пачку, остальные дорожки — тишина. Тогда любой
        # привод, даже игнорирующий XA-фильтр, playonly эту мелодию.
        groups = [[s] for s in sources]
    else:
        groups = [sources[i:i + args.lanes] for i in range(0, len(sources), args.lanes)]

    # Тишина для добивки коротких дорожек в пачке.
    silence_wav = os.path.join(tmpdir, "silence.wav")
    run([args.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "anullsrc=r=%d:cl=stereo" % RATE,
         "-t", "2", "-sample_fmt", "s16", silence_wav])
    silence = encode(args.ffmpeg, args.psxavenc, silence_wav,
                     os.path.join(tmpdir, "silence.xa"), 0, 2.0)
    os.remove(silence_wav)
    silence = silence[:SECTOR]

    out = bytearray()
    index = {}
    for group in groups:
        base = len(out) // SECTOR
        max_n = max(s["sectors"] for s in group)
        # тишина нужной длины (одна на пачку)
        sil = bytearray()
        for i in range(max_n):
            sil += silence
        for lane, s in enumerate(group):
            s["lane"] = lane
            s["base"] = base
            s["max_n"] = max_n
        for i in range(max_n):
            for lane in range(args.lanes):
                if lane < len(group) and i < group[lane]["sectors"]:
                    sec = group[lane]["data"][i * SECTOR:(i + 1) * SECTOR]
                    # Номер дорожки должен стоять в подзаголовке каждого
                    # сектора: иначе фильтр привода не выберет эту дорожку.
                    out += set_channel(sec, lane)
                else:
                    out += set_channel(silence, lane)

    # Указатель: запись на каждое логическое имя.
    records = []
    for s in sources:
        for e in s["entries"]:
            off = int(round((e["start"] - s["start"]) * SECTORS_PER_SEC))
            if e["end"] > 0:
                n = int(round((e["end"] - e["start"]) * SECTORS_PER_SEC))
            else:
                n = s["sectors"] - off
            if off < 0:
                off = 0
            if off + n > s["sectors"]:
                n = s["sectors"] - off
            if n <= 0:
                raise SystemExit("пустая запись " + e["name"])
            start_sector = s["base"] + s["lane"] + off * args.lanes
            if e["loop"] < 0:
                loop = 0xFFFF
            else:
                loop = int(round((e["loop"] - e["start"]) * SECTORS_PER_SEC))
                if loop < 0:
                    loop = 0
                if loop > n - 1:
                    loop = n - 1
            index[e["name"]] = dict(start=start_sector, sectors=n, loop=loop,
                                    lane=s["lane"])
            records.append((e["name"],))

    os.makedirs(os.path.dirname(args.out_xa), exist_ok=True)
    open(args.out_xa, "wb").write(out)

    hdr = b"MIXA" + struct.pack("<HHHH", len(index), args.lanes, 0, 0)
    body = bytearray()
    # Порядок записей = порядок строк манифеста: по нему build_data.py
    # присваивает номера командам bgm play.
    order = [e["name"] for e in entries]
    for name in order:
        e = index[name]
        body += struct.pack("<IHHBBH", e["start"], e["sectors"], e["loop"],
                            e["lane"], 0, 0)
    open(args.out_idx, "wb").write(hdr + body)

    print("  MUSIC.XA: %.1f МБ, %d секторов, %d треков в %d пачках"
          % (len(out) / (1024 * 1024), len(out) // SECTOR,
             len(index), len(groups)))
    print("  MUSIC.IDX: %d байт" % (len(hdr) + len(body)))
    for name in order:
        e = index[name]
        print("    %-12s дорожка %d, %6.1f с%s"
              % (name, e["lane"], e["sectors"] / SECTORS_PER_SEC,
                 "" if e["loop"] == 0xFFFF
                 else ", петля %.1f с" % (e["loop"] / SECTORS_PER_SEC)))


if __name__ == "__main__":
    main()
