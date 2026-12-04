/* music_cd.c -- музыка обычными CD-аудио дорожками
 *
 * CD-DA не использует XA-фильтр и не зависит от того, как ядро эмулятора
 * разбирает XA. Играет тот же тракт, что и музыка в обычных играх.
 *
 * Указатель CDA.IDX: "CDA1", u16 записей, u16 резерв, далее по 16 байт:
 *   u32 смещение в секторах от начала дорожки
 *   u32 длина в секторах
 *   u32 петля в секторах от начала (0xFFFFFFFF — без петли)
 *   u8  номер дорожки (2..N)
 *   u8  резерв
 *   u16 резерв
 *
 * Начало дорожки берётся из TOC привода: CdGetToc().
 */

#include <sys/types.h>
#include <stdio.h>
#include <string.h>
#include <psxcd.h>
#include <psxspu.h>
#include "vn.h"

#define CD_HDR    8
#define CD_ENTRY  16
#define CD_MAX    512

static int      cd_ready;
int             cd_calls, cd_last, cd_reason;
static int      cd_count;
static u_char   cd_idx[CD_HDR + CD_MAX * CD_ENTRY] __attribute__((aligned(4)));

static int      cd_active;
static int      cd_paused;
static int      cd_loop;
static int      cd_track;
static u_int    cd_start_lba;
static u_int    cd_sectors;
static u_int    cd_loop_lba;
static u_int    cd_pos;
static u_int    cd_acc;

static int      cd_vol;
static int      cd_base;
static int      cd_fade_target;
static int      cd_fade_step;
static int      cd_fade_left;
static int      cd_stop_after_fade;

static u_int rd32(const u_char *p)
{
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((u_int)p[3] << 24);
}
static u_int rd16(const u_char *p) { return p[0] | (p[1] << 8); }

static void cd_apply_vol(void)
{
    int v = cd_vol * 0x7fff / 127;
    SpuSetCommonCDVolume(v, v);
}

static void cd_play_track(int track)
{
    u_char mode = CdlModeDA;
    u_char t = (u_char)track;

    CdControlB(CdlSetmode, &mode, 0);
    CdControlB(CdlDemute, 0, 0);
    CdControlB(CdlPlay, &t, 0);
}

static void cd_play_at(u_int lba)
{
    CdlLOC loc;
    u_char mode = CdlModeDA;
    u_char zero = 0;

    CdControlB(CdlSetmode, &mode, 0);
    CdControlB(CdlDemute, 0, 0);
    CdIntToPos(lba, &loc);
    CdControlB(CdlSetloc, (u_char *)&loc, 0);
    /* Setloc только задаёт цель; без SeekL головка остаётся на месте,
       и CdlPlay(0) играет не тот сектор. */
    CdControlB(CdlSeekL, 0, 0);
    CdControlB(CdlPlay, &zero, 0);
}

int mcd_open(const char *idx)
{
    int len;

    cd_ready = 0;
    if (!cd_load_to(idx, cd_idx, sizeof(cd_idx), &len)) {
        LOG("cdda: no %s\n", idx);
        return -1;
    }
    if (len < CD_HDR || memcmp(cd_idx, "CDA1", 4) != 0) {
        LOG("cdda: %s is not CDA1\n", idx);
        return -1;
    }
    cd_count = (int)rd16(cd_idx + 4);
    if (CD_HDR + cd_count * CD_ENTRY > len) {
        LOG("cdda: index too big (%d)\n", cd_count);
        return -1;
    }
    cd_base = SEQ_VOL_NORMAL;
    cd_vol = cd_base;
    cd_ready = 1;
    LOG("cdda: ok, %d records\n", cd_count);
    return 0;
}

void mcd_stop(void)
{
    if (cd_active) {
        CdControlB(CdlPause, 0, 0);
        cd_active = 0;
        cd_paused = 0;
    }
}

int mcd_playing(void) { return cd_active; }

int mcd_play(int index, int loop)
{
    const u_char *e;
    u_int off, n, lp;
    int track;

    cd_calls++;
    cd_last = index;
    cd_reason = 0;
    if (!cd_ready) { cd_reason = 1; return -1; }
    if (index < 0 || index >= cd_count) { cd_reason = 2; return -1; }

    mcd_stop();
    e = cd_idx + CD_HDR + index * CD_ENTRY;
    off = rd32(e);
    n = rd32(e + 4);
    lp = rd32(e + 8);
    track = e[14];

    if (!off || !n) { cd_reason = 3; return -1; }

    cd_track = track;
    cd_start_lba = off;
    cd_sectors = n;
    cd_loop = (loop && lp != 0xFFFFFFFFu);
    cd_loop_lba = lp;
    cd_pos = 0;
    cd_acc = 0;
    cd_vol = cd_base;
    cd_apply_vol();
    /* Смещение 0 — играем дорожку по номеру: так работает везде.
       Для вариантов со смещением — SeekL + Play(0). */
    if (!(rd16(e + 12)))
        cd_play_track(track);
    else
        cd_play_at(cd_start_lba);
    cd_active = 1;
    cd_paused = 0;
    cd_fade_left = 0;
    cd_stop_after_fade = 0;

    LOG("cdda: %d -> track %d +%u, %u sectors%s\n",
        index, track, off, n, cd_loop ? ", loop" : "");
    return 0;
}

void mcd_pause_load(void)
{
    if (!cd_active || cd_paused)
        return;
    CdControlB(CdlPause, 0, 0);
    cd_paused = 1;
}

void mcd_resume_load(void)
{
    if (!cd_active || !cd_paused)
        return;
    cd_play_at(cd_start_lba + cd_pos);
    cd_acc = 0;
    cd_paused = 0;
}

void mcd_set_volume(int v)
{
    if (v < 0) v = 0;
    if (v > 127) v = 127;
    cd_base = v;
    cd_vol = v;
    cd_fade_left = 0;
    cd_apply_vol();
}

void mcd_fade_to(int v, int frames)
{
    if (v < 0) v = 0;
    if (v > 127) v = 127;
    if (frames < 1) frames = 1;
    cd_fade_target = v;
    cd_fade_left = frames;
    cd_fade_step = v - cd_vol;
    if (cd_fade_step > 0)
        cd_fade_step = (cd_fade_step + frames - 1) / frames;
    else if (cd_fade_step < 0)
        cd_fade_step = (cd_fade_step - frames + 1) / frames;
}

void mcd_fade_out(int frames)
{
    mcd_fade_to(0, frames);
    cd_stop_after_fade = 1;
}

void mcd_fade_in(int frames)
{
    mcd_fade_to(cd_base, frames);
    cd_stop_after_fade = 0;
}

int mcd_base_volume(void) { return cd_base; }

void mcd_tick(void)
{
    if (!cd_active)
        return;

    if (!cd_paused) {
        /* CD-DA на 1x: 75 секторов в секунду, 60 кадров -> 1.25. */
        cd_acc += 75;
        while (cd_acc >= 60) {
            cd_acc -= 60;
            cd_pos++;
        }

        /* Запас в два сектора: не доигрываем до служебной зоны дорожки. */
        if (cd_pos + 2 >= cd_sectors) {
            if (cd_loop) {
                cd_pos = cd_loop_lba - cd_start_lba;
                cd_acc = 0;
                cd_play_at(cd_loop_lba);
            } else {
                mcd_stop();
            }
        }
    }

    if (cd_fade_left > 0) {
        cd_fade_left--;
        cd_vol += cd_fade_step;
        if (cd_vol < 0) cd_vol = 0;
        if (cd_vol > 127) cd_vol = 127;
        if (cd_fade_left == 0) {
            cd_vol = cd_fade_target;
            if (cd_stop_after_fade) {
                cd_vol = 0;
                cd_apply_vol();
                mcd_stop();
                return;
            }
        }
        cd_apply_vol();
    }
}
