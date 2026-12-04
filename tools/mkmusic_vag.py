#!/usr/bin/env python3
"""Сборка музыки в поток SPU-ADPCM (VAG-куски).

  python tools/mkmusic_vag.py music_xa.txt data/BGM/MUSIC.VAG data/BGM/MVAG.IDX

Музыка больше не читается с CD во время игры: куски по 2 секунды лежат
в файле, движок заранее подгружает следующие куски в SPU и переключает
голоса. Чтение спрайтов/фонов CD-приводом на музыку не влияет.

Формат куска: 50 секторов (102400 байт) = L-канал 51200 + R-канал 51200.
В каждом канале 50400 байт звука (2 с, 44.1 кГц) и 800 байт нулей.

Формат MVAG.IDX:
  0  "MVAG"
  4  u16 треков
  6  u16 всего кусков
  8  u32 версия (2)
  12 по 8 байт на трек:
       u32 первый кусок
       u16 кусков
       u16 кусок возврата (0xFFFF — без петли)
  далее u16 блоков SPU-ADPCM (28 сэмплов) для каждого куска.
"""

import argparse
import math
import os
import re
import struct
import subprocess

RATE = 44100
CHUNK_SEC = 2.0
BLOCKS_PER_CHUNK = int(round(CHUNK_SEC * RATE / 28))   # 3150
AUDIO_PER_CHUNK = BLOCKS_PER_CHUNK * 16                # 50400
HALF_CHUNK = 51200                                      # 25 секторов
CHUNK_BYTES = HALF_CHUNK * 2                            # 50 секторов
SECTOR = 2048
IDX_VERSION = 2


def probe_duration(ffmpeg, path):
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", path],
                       capture_output=True, text=True, errors="replace")
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
    if not m:
        raise SystemExit("не удалось узнать длительность " + path)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise SystemExit("команда упала:\n%s\n%s" % (" ".join(cmd), r.stderr))


def encode_channel(ffmpeg, psxavenc, src, start, dur, channel, tmpdir):
    wav = os.path.join(tmpdir, "ch%d.wav" % channel)
    spu = os.path.join(tmpdir, "ch%d.spu" % channel)
    run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-ss", "%.3f" % start, "-t", "%.3f" % dur, "-i", src,
         "-af", "pan=mono|c0=c%d" % channel,
         "-ar", str(RATE), "-sample_fmt", "s16", wav])
    run([psxavenc, "-q", "-t", "spu", "-f", str(RATE),
         "-D", "-a", "16", "-L", wav, spu])
    data = open(spu, "rb").read()
    # psxavenc иногда добавляет лишний блок; обрезаем по 16-байтным блокам.
    data = data[:len(data) // 16 * 16]
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest")
    ap.add_argument("out_vag")
    ap.add_argument("out_idx")
    ap.add_argument("--root", default=None)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--psxavenc", default="psxavenc")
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
        name, src, start, end, loop = (p[0], p[1], float(p[2]),
                                       float(p[3]), float(p[4]))
        path = os.path.join(root, src)
        if not os.path.exists(path):
            raise SystemExit("нет файла " + src)
        entries.append(dict(name=name, src=path, start=start,
                            end=end, loop=loop))

    tmpdir = os.path.join(root, "_vag_tmp")
    os.makedirs(tmpdir, exist_ok=True)
    os.makedirs(os.path.dirname(args.out_vag), exist_ok=True)
    os.makedirs(os.path.dirname(args.out_idx), exist_ok=True)
    out = open(args.out_vag, "wb")
    blocks = []
    tracks = []
    chunk_no = 0

    def emit_segment(src, start, end):
        """Кодирует [start;end) в куски и возвращает их число."""
        nonlocal chunk_no
        dur = end - start
        if dur <= 0.001:
            return 0
        first = chunk_no
        l = encode_channel(args.ffmpeg, args.psxavenc, src, start, dur, 0, tmpdir)
        r = encode_channel(args.ffmpeg, args.psxavenc, src, start, dur, 1, tmpdir)
        total = max(len(l), len(r))
        n = (total + AUDIO_PER_CHUNK - 1) // AUDIO_PER_CHUNK
        for i in range(n):
            lc = bytearray(l[i * AUDIO_PER_CHUNK:(i + 1) * AUDIO_PER_CHUNK])
            rc = bytearray(r[i * AUDIO_PER_CHUNK:(i + 1) * AUDIO_PER_CHUNK])
            audio = max(len(lc), len(rc))
            nb = max(1, int(round(audio / 16.0)))
            # Полный кусок должен заканчиваться флагом перехода на
            # следующий буфер SPU. У последнего куска сегмента флаг
            # уже стоит на реальном конце (psxavenc -L).
            if len(lc) >= 16:
                p2 = min(len(lc), AUDIO_PER_CHUNK) - 16 + 1
                lc[p2] = (lc[p2] & ~0x02) | 0x01
            if len(rc) >= 16:
                p2 = min(len(rc), AUDIO_PER_CHUNK) - 16 + 1
                rc[p2] = (rc[p2] & ~0x02) | 0x01
            out.write(lc.ljust(HALF_CHUNK, b"\0"))
            out.write(rc.ljust(HALF_CHUNK, b"\0"))
            blocks.append(nb)
            chunk_no += 1
        return n

    for e in entries:
        full = probe_duration(args.ffmpeg, e["src"])
        end = e["end"] if e["end"] > 0 else full
        start = e["start"]
        loop = e["loop"]
        first = chunk_no
        intro_chunks = 0
        loop_chunk = 0xFFFF

        if 0 <= loop < end and loop > start:
            intro_chunks = emit_segment(e["src"], start, loop)
            loop_chunk = chunk_no
            emit_segment(e["src"], loop, end)
        elif 0 <= loop < end:
            loop_chunk = chunk_no
            emit_segment(e["src"], start, end)
        else:
            emit_segment(e["src"], start, end)

        tracks.append(dict(name=e["name"], first=first,
                           chunks=chunk_no - first, loop=loop_chunk))
        print("  %-12s кусков %3d, петля %s" %
              (e["name"], chunk_no - first,
               "нет" if loop_chunk == 0xFFFF else str(loop_chunk - first)))

    out.close()

    hdr = b"MVAG" + struct.pack("<HHI", len(tracks), len(blocks), IDX_VERSION)
    body = bytearray()
    for t in tracks:
        body += struct.pack("<IHH", t["first"], t["chunks"], t["loop"])
    for b in blocks:
        body += struct.pack("<H", b)
    open(args.out_idx, "wb").write(hdr + bytes(body))

    print("  MUSIC.VAG: %.1f МБ, кусков %d" %
          (os.path.getsize(args.out_vag) / 1048576, len(blocks)))
    print("  MVAG.IDX: %d байт" % (len(hdr) + len(body)))


if __name__ == "__main__":
    main()
