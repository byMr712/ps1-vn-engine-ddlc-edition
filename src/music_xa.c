/* music_xa.c -- музыка из оригинальных треков через CD-XA
 *
 * Трек лежит в общем MUSIC.XA восемью дорожками: 37800 stereo занимает
 * 18.75 сектора в секунду, а привод на 2x читает 150 — ровно восемь
 * дорожек. Звучит только выбранная, остальные отсекает фильтр привода.
 *
 * Декодирует железо: процессор в воспроизведении не участвует, RAM тоже
 * не тратится — весь саундтрек живёт на диске.
 *
 * Загрузка картинок на время отнимает привод, поэтому cd.c зовёт
 * mx_pause_load()/mx_resume_load(): музыка встаёт на паузу и продолжает
 * с того же места, как в оригинале.
 */

#include <sys/types.h>
#include <stdio.h>
#include <string.h>
#include <psxcd.h>
#include <psxspu.h>
#include "vn.h"

#define MX_HDR      12
#define MX_ENTRY    12
#define MX_MAX      512
#define MX_LANES    8

static CdlFILE  mx_file;
static int      mx_ready;
static int      mx_count;
static int      mx_lanes;
static u_char   mx_idx[MX_HDR + MX_MAX * MX_ENTRY] __attribute__((aligned(4)));

static int      mx_active;
static int      mx_paused;
static int      mx_loop;          /* 1 = зациклено */
static u_int    mx_start;         /* сектор первой дорожки трека */
static u_int    mx_sectors;       /* длина трека в секторах дорожки */
static u_int    mx_loop_pos;      /* сектор возврата от начала трека */
static int      mx_lane;
static u_int    mx_pos;           /* сколько секторов дорожки уже прошло */
static u_int    mx_acc;           /* 150 секторов/с при 60 кадрах/с */

static int      mx_vol;           /* 0..127 */
static int      mx_base;          /* рабочая громкость */
static int      mx_fade_target;
static int      mx_fade_step;
static int      mx_fade_left;
static int      mx_stop_after_fade;

static u_int rd32(const u_char *p)
{
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((u_int)p[3] << 24);
}
static u_int rd16(const u_char *p) { return p[0] | (p[1] << 8); }

static void mx_apply_vol(void)
{
    int v = mx_vol * 0x7fff / 127;
    SpuSetCommonCDVolume(v, v);
}

static void mx_set_mode(void)
{
    u_char mode = CdlModeSpeed | CdlModeRT | CdlModeSF;
    CdControlB(CdlSetmode, &mode, 0);
}

static void mx_read_at(u_int sector)
{
    CdlLOC loc;
    CdlFILTER filter;

    mx_set_mode();
    filter.file = 1;
    filter.chan = (u_char)mx_lane;
    CdControlB(CdlSetfilter, (u_char *)&filter, 0);

    CdIntToPos(CdPosToInt(&mx_file.pos) + (int)sector, &loc);
    CdControlB(CdlReadS, (u_char *)&loc, 0);
}

int mx_open(const char *xa, const char *idx)
{
    int len;

    mx_ready = 0;
    if (!CdSearchFile(&mx_file, (char *)xa)) {
        LOG("mx: no %s\n", xa);
        return -1;
    }
    if (!cd_load_to(idx, mx_idx, sizeof(mx_idx), &len)) {
        LOG("mx: no %s\n", idx);
        return -1;
    }
    if (len < MX_HDR || memcmp(mx_idx, "MIXA", 4) != 0) {
        LOG("mx: %s is not MIXA\n", idx);
        return -1;
    }
    mx_count = (int)rd16(mx_idx + 4);
    mx_lanes = (int)rd16(mx_idx + 6);
    if (mx_lanes <= 0 || mx_lanes > 32) {
        LOG("mx: bad lanes %d\n", mx_lanes);
        return -1;
    }
    if (MX_HDR + mx_count * MX_ENTRY > len) {
        LOG("mx: index too big (%d)\n", mx_count);
        return -1;
    }
    mx_base = SEQ_VOL_NORMAL;
    mx_vol = mx_base;
    mx_ready = 1;
    LOG("mx: ok, %d tracks, %d lanes\n", mx_count, mx_lanes);
    return 0;
}

void mx_stop(void)
{
    if (mx_active) {
        CdControlB(CdlPause, 0, 0);
        mx_active = 0;
        mx_paused = 0;
    }
}

int mx_playing(void) { return mx_active; }

int mx_play(int index, int loop)
{
    const u_char *e;

    if (!mx_ready || index < 0 || index >= mx_count)
        return -1;

    mx_stop();
    e = mx_idx + MX_HDR + index * MX_ENTRY;
    mx_start   = rd32(e);
    mx_sectors = rd16(e + 4);
    mx_loop_pos = rd16(e + 6);
    mx_lane    = e[8];
    mx_loop    = (loop && mx_loop_pos != 0xFFFF);

    if (mx_lanes != MX_LANES)
        return -1;

    mx_pos = 0;
    mx_acc = 0;
    mx_vol = mx_base;
    mx_apply_vol();
    mx_read_at(mx_start);
    mx_active = 1;
    mx_paused = 0;
    mx_fade_left = 0;
    mx_stop_after_fade = 0;

    LOG("mx: %d -> sector %u lane %d, %u sectors%s\n",
        index, mx_start, mx_lane, mx_sectors, mx_loop ? ", loop" : "");
    return 0;
}

/* Продолжить с текущего места. Вызывается после загрузки с диска. */
static void mx_resume_at(void)
{
    u_int s = mx_start + mx_pos * (u_int)mx_lanes;
    mx_acc = 0;
    mx_read_at(s);
    mx_paused = 0;
}

void mx_pause_load(void)
{
    if (!mx_active || mx_paused)
        return;
    CdControlB(CdlPause, 0, 0);
    mx_paused = 1;
}

void mx_resume_load(void)
{
    if (!mx_active || !mx_paused)
        return;
    mx_resume_at();
}

void mx_set_volume(int v)
{
    if (v < 0) v = 0;
    if (v > 127) v = 127;
    mx_base = v;
    mx_vol = v;
    mx_fade_left = 0;
    mx_apply_vol();
}

void mx_fade_to(int v, int frames)
{
    if (v < 0) v = 0;
    if (v > 127) v = 127;
    if (frames < 1) frames = 1;
    mx_fade_target = v;
    mx_fade_left = frames;
    mx_fade_step = v - mx_vol;
    if (mx_fade_step > 0) mx_fade_step = (mx_fade_step + frames - 1) / frames;
    else if (mx_fade_step < 0) mx_fade_step = (mx_fade_step - frames + 1) / frames;
}

void mx_fade_out(int frames)
{
    mx_fade_to(0, frames);
    mx_stop_after_fade = 1;
}

void mx_fade_in(int frames)
{
    mx_fade_to(mx_base, frames);
    mx_stop_after_fade = 0;
}

int mx_base_volume(void) { return mx_base; }

void mx_tick(void)
{
    if (!mx_active)
        return;

    /* Секторов ДОРОЖКИ на кадр: 37800 stereo — 18.75 сектора в секунду,
       то есть 75/4 за кадр 60 Гц. Приводные 150 секторов/с относятся ко
       всем восьми дорожкам сразу и здесь не годятся. */
    if (!mx_paused) {
        mx_acc += 75;
        while (mx_acc >= 240) {
            mx_acc -= 240;
            mx_pos++;
        }

        /* Два сектора запаса: не дочитываем чужую дорожку из соседней
           пачки, если счётчик чуть отстал от звука. */
        if (mx_pos + 2 >= mx_sectors) {
            if (mx_loop) {
                mx_pos = mx_loop_pos;
                mx_acc = 0;
                mx_read_at(mx_start + mx_pos * (u_int)mx_lanes);
            } else {
                mx_stop();
            }
        }
    }

    if (mx_fade_left > 0) {
        mx_fade_left--;
        mx_vol += mx_fade_step;
        if (mx_vol < 0) mx_vol = 0;
        if (mx_vol > 127) mx_vol = 127;
        if (mx_fade_left == 0) {
            mx_vol = mx_fade_target;
            if (mx_stop_after_fade) {
                mx_vol = 0;
                mx_apply_vol();
                mx_stop();
                return;
            }
        }
        mx_apply_vol();
    }
}
