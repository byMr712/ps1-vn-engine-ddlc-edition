#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Минимальный headless-фронтенд libretro для тестов без окна.

  py lrrun.py <core.dll> <game.cue> <out_dir>

Запускает ядро, кормит кнопки по расписанию и сохраняет кадры в PNG.
Никаких окон: только framebuffer ядра.
"""

import ctypes as C
import os
import sys

from PIL import Image

core_path = sys.argv[1]
game_path = sys.argv[2]
out_dir = sys.argv[3]
os.makedirs(out_dir, exist_ok=True)

lib = C.CDLL(core_path)

RETRO_DEVICE_JOYPAD = 1
ID_B, ID_Y, ID_SELECT, ID_START = 0, 1, 2, 3
ID_UP, ID_DOWN, ID_LEFT, ID_RIGHT = 4, 5, 6, 7
ID_A, ID_X, ID_L, ID_R = 8, 9, 10, 11

class GameInfo(C.Structure):
    _fields_ = [("path", C.c_char_p), ("data", C.c_void_p),
                ("size", C.c_size_t), ("meta", C.c_char_p)]

ENV = C.CFUNCTYPE(C.c_bool, C.c_uint, C.c_void_p)
VIDEO = C.CFUNCTYPE(None, C.c_void_p, C.c_uint, C.c_uint, C.c_size_t)
AUDIO = C.CFUNCTYPE(None, C.c_int16, C.c_int16)
AUDIO_BATCH = C.CFUNCTYPE(C.c_size_t, C.POINTER(C.c_int16), C.c_size_t)
POLL = C.CFUNCTYPE(None)
STATE = C.CFUNCTYPE(C.c_int16, C.c_uint, C.c_uint, C.c_uint, C.c_uint)

buttons = set()
pixel_format = 2
frame_w = frame_h = 0
frame_buf = b""

system_dir = os.path.join(out_dir, "sys")
save_dir = os.path.join(out_dir, "save")
os.makedirs(system_dir, exist_ok=True)
os.makedirs(save_dir, exist_ok=True)


def env(cmd, data):
    global pixel_format
    if cmd == 3:      # SET_CAN_DUPE
        C.cast(data, C.POINTER(C.c_bool)).contents.value = True
        return True
    if cmd == 9:      # GET_SYSTEM_DIRECTORY
        C.cast(data, C.POINTER(C.c_char_p)).contents.value = system_dir.encode()
        return True
    if cmd == 10:     # SET_PIXEL_FORMAT
        pixel_format = C.cast(data, C.POINTER(C.c_int)).contents.value
        return True
    if cmd == 31:     # GET_SAVE_DIRECTORY
        C.cast(data, C.POINTER(C.c_char_p)).contents.value = save_dir.encode()
        return True
    if cmd == 17:     # GET_VARIABLE_UPDATE
        C.cast(data, C.POINTER(C.c_bool)).contents.value = False
        return True
    return False


def video_refresh(data, width, height, pitch):
    global frame_w, frame_h, frame_buf
    if not data:
        return
    frame_w, frame_h = width, height
    frame_buf = C.string_at(data, pitch * height)
    pending_pitch = pitch
    video_refresh.pitch = pitch


def input_poll():
    pass


def input_state(port, device, index, ident):
    if port == 0 and device == RETRO_DEVICE_JOYPAD:
        return 1 if ident in buttons else 0
    return 0


def save_frame(path):
    if not frame_buf:
        return False
    w, h = frame_w, frame_h
    pitch = getattr(video_refresh, "pitch", w * 2)
    data = frame_buf
    if pixel_format == 2:          # RGB565
        img = Image.frombytes("RGB", (w, h), data, "raw", "BGR;16", pitch)
    elif pixel_format == 0:        # 0RGB1555
        img = Image.frombytes("RGB", (w, h), data, "raw", "BGR;15", pitch)
    else:                          # XRGB8888
        img = Image.frombytes("RGB", (w, h), data, "raw", "BGRA", pitch)
    img.save(path)
    return True


cb_env = ENV(env)
cb_video = VIDEO(video_refresh)
cb_audio = AUDIO(lambda l, r: None)
cb_audio_batch = AUDIO_BATCH(lambda d, n: n)
cb_poll = POLL(input_poll)
cb_state = STATE(input_state)

lib.retro_set_environment.argtypes = [ENV]
lib.retro_set_video_refresh.argtypes = [VIDEO]
lib.retro_set_audio_sample.argtypes = [AUDIO]
lib.retro_set_audio_sample_batch.argtypes = [AUDIO_BATCH]
lib.retro_set_input_poll.argtypes = [POLL]
lib.retro_set_input_state.argtypes = [STATE]
lib.retro_load_game.argtypes = [C.POINTER(GameInfo)]
lib.retro_load_game.restype = C.c_bool
lib.retro_run.restype = None
lib.retro_init.restype = None

lib.retro_set_environment(cb_env)
lib.retro_set_video_refresh(cb_video)
lib.retro_set_audio_sample(cb_audio)
lib.retro_set_audio_sample_batch(cb_audio_batch)
lib.retro_set_input_poll(cb_poll)
lib.retro_set_input_state(cb_state)
lib.retro_init()

info = GameInfo(game_path.encode(), None, 0, None)
if not lib.retro_load_game(C.byref(info)):
    print("не удалось загрузить игру")
    sys.exit(1)
lib.retro_set_controller_port_device(0, RETRO_DEVICE_JOYPAD)

shots = {900: "010_boot", 1200: "020_boot", 1500: "030_boot", 1800: "040_boot",
         2100: "050_boot", 2400: "060_title", 3000: "070_title"}
TOTAL = 3100

for frame in range(1, TOTAL + 1):
    lib.retro_run()

    if frame == 2500:
        buttons.add(ID_DOWN)
    if frame == 2504:
        buttons.discard(ID_DOWN)
    if frame == 2520:
        buttons.add(ID_DOWN)
    if frame == 2524:
        buttons.discard(ID_DOWN)
    if frame == 2540:
        buttons.add(ID_A)
    if frame == 2544:
        buttons.discard(ID_A)

    if frame == 2700:
        buttons.add(ID_RIGHT)
    if frame == 2704:
        buttons.discard(ID_RIGHT)
    if frame == 2720:
        buttons.add(ID_RIGHT)
    if frame == 2724:
        buttons.discard(ID_RIGHT)

    if frame in shots:
        save_frame(os.path.join(out_dir, shots[frame] + ".png"))

# ещё кадры после настроек
for extra in (2750, 2800):
    for _ in range(10):
        lib.retro_run()
    save_frame(os.path.join(out_dir, "080_settings_%d.png" % extra))

lib.retro_unload_game()
lib.retro_deinit()
print("готово")
