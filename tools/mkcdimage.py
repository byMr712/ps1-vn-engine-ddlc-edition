#!/usr/bin/env python3
"""Собирает финальный CD-образ: дорожка данных + CD-аудио дорожки.

  python tools/mkcdimage.py build/vn.bin data/BGM build/ddlc

Сначала подставляет в CDA.IDX абсолютные LBA дорожек (они зависят от
размера дорожки данных), пересобирает ISO и только потом добавляет аудио.
Движку не нужен TOC привода — он играет по абсолютному адресу.
"""

import argparse
import os
import struct
import subprocess
import sys

SECTOR = 2352
PREGAP = 150


def msf(sec):
    return "%02d:%02d:%02d" % (sec // 4500, (sec // 75) % 60, sec % 75)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data_bin")
    ap.add_argument("bgm_dir")
    ap.add_argument("out_prefix")
    ap.add_argument("--build-dir", default="build")
    args = ap.parse_args()

    trk_path = os.path.join(args.bgm_dir, "CDA.TRK")
    raw_path = os.path.join(args.bgm_dir, "CDA.RAW")
    idx_path = os.path.join(args.bgm_dir, "CDA.IDX")
    for p in (trk_path, raw_path, idx_path):
        if not os.path.exists(p):
            raise SystemExit("нет %s — сначала build_data.py" % p)

    tracks = []
    for line in open(trk_path, encoding="utf-8"):
        p = line.split()
        if len(p) == 2:
            tracks.append((int(p[0]), int(p[1])))
    if not tracks:
        raise SystemExit("CDA.TRK пуст")

    data_size = os.path.getsize(args.data_bin)
    data_sec = data_size // SECTOR
    print("  data: %d секторов (%.1f МБ)" % (data_sec, data_size / 1048576))

    # Абсолютные LBA дорожек: data, затем каждая аудио с 2-секундным pregap.
    starts = {}
    cur = data_sec
    for num, sectors in tracks:
        starts[num] = cur + PREGAP
        cur = starts[num] + sectors

    b = open(idx_path, "rb").read()
    if len(b) < 8 or b[:4] != b"CDA1":
        raise SystemExit("CDA.IDX не CDA1")
    count = struct.unpack_from("<H", b, 4)[0]
    body = bytearray()
    for i in range(count):
        start, n, loop, off, track, res = struct.unpack_from("<IIIHBB", b, 8 + i * 16)
        if track not in starts:
            raise SystemExit("CDA.IDX: нет дорожки %d" % track)
        abs_start = starts[track] + off
        abs_loop = 0xFFFFFFFF if loop == 0xFFFFFFFF else abs_start + loop
        body += struct.pack("<IIIHBB", abs_start, n, abs_loop, off, track, res)
    open(idx_path, "wb").write(b[:8] + body)
    print("  CDA.IDX: абсолютные LBA подставлены")

    # Пересобираем дорожку данных с новым указателем.
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(["cmake", "--build", args.build_dir],
                       cwd=root, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("пересборка ISO упала:\n" + r.stdout + r.stderr)
    new_size = os.path.getsize(args.data_bin)
    if new_size != data_size:
        raise SystemExit("размер ISO изменился: %d -> %d" % (data_size, new_size))
    print("  ISO пересобран, размер тот же")

    out_bin = args.out_prefix + ".bin"
    out_cue = args.out_prefix + ".cue"
    audio_raw = open(raw_path, "rb")
    audio_left = os.path.getsize(raw_path)

    with open(args.data_bin, "rb") as f, open(out_bin, "wb") as out:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)

        cue = ['FILE "%s" BINARY' % os.path.basename(out_bin),
               "  TRACK 01 MODE2/2352",
               "    INDEX 01 00:00:00"]
        cur = data_sec
        silence = b"\0" * (PREGAP * SECTOR)

        for num, sectors in tracks:
            cue.append("  TRACK %02d AUDIO" % num)
            cue.append("    INDEX 00 %s" % msf(cur))
            out.write(silence)
            cur += PREGAP
            cue.append("    INDEX 01 %s" % msf(cur))

            want = sectors * SECTOR
            got = 0
            while got < want:
                chunk = audio_raw.read(min(1024 * 1024, want - got))
                if not chunk:
                    raise SystemExit("CDA.RAW кончился на дорожке %d" % num)
                out.write(chunk)
                got += len(chunk)
            audio_left -= want
            cur += sectors

    audio_raw.close()
    if audio_left:
        print("  ! в CDA.RAW осталось %d байт" % audio_left)

    open(out_cue, "w", newline="\n").write("\n".join(cue) + "\n")
    total = os.path.getsize(out_bin)
    print("  готово: %s, %.1f МБ, %.1f мин"
          % (out_bin, total / 1048576, cur / 75 / 60))


if __name__ == "__main__":
    main()
