/* music_vag.c -- музыка потоком SPU-ADPCM (VAG-куски)

 * Идея: музыка целиком живёт в SPU RAM. CD-привод только заранее
 * подкладывает следующие 2-секундные куски; пока игра читает спрайты
 * или фон, уже загруженные куски продолжают играть. Поэтому чтение
 * сцены больше не может оборвать музыку.

 * Каждый кусок — 50 секторов (102400 байт): L 51200 + R 51200.
 * В SPU три таких буфера, поэтому в запасе всегда ~4 секунды.
 * Чтение идёт кусками по 8 секторов, DMA в SPU — по завершении чтения.
 */

#include <sys/types.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <psxcd.h>
#include <psxspu.h>
#include <psxgpu.h>
#include "vn.h"

#define MV_HDR          12
#define MV_ENTRY        8
#define MV_VERSION      2
#define MV_MAX          512
#define MV_IDX_MAX      (16 * 1024)

#define MV_SECT         50
#define MV_CHUNK_BYTES  (MV_SECT * 2048)       /* 102400 */
#define MV_HALF_BYTES   51200
#define MV_NBUF         3
#define MV_VOICES       6

#define MV_BUF0         0x34000
#define MV_BUF_STEP     0x19000

/* Кусковой буфер SPU — 50 секторов: L 25 + R 25. Читаем сразу по
   половине (25 секторов) одним CdRead. Мелкие чтения по 2 сектора
   оказались слишком медленными: на эмуляторе каждая команда привода
   стоила несколько кадров, и первый кусок музыки собирался 6-9 секунд.
   Две команды на кусок укладываются примерно в секунду. */
#define MV_HALF_SECT    25
#define MV_HALF_BYTES   (MV_HALF_SECT * 2048)   /* 51200 */

static CdlFILE  mv_file;
static int      mv_ready;
static int      mv_count;
static int      mv_chunks;
static int      mv_version;
static u_int    mv_base_lba;
static u_char   mv_idx[MV_IDX_MAX] __attribute__((aligned(4)));
static u_char   mv_stage[MV_HALF_BYTES] __attribute__((aligned(4)));

static volatile int mv_playing;
static volatile int mv_started;
static int      mv_first, mv_nchunks, mv_loop;
static int      mv_queue;


static int      mv_fill_buf;          /* -1 = ничего не заполняется */
static int      mv_fill_chunk;
static int      mv_fill_phase;        /* 0 = L, 1 = R */
static int      mv_cd_active;
static int      mv_cd_age;

static volatile int mv_ready_buf[MV_NBUF];
static volatile int mv_buf_chunk[MV_NBUF];
static volatile int mv_cur_buf;
static volatile int mv_cur_chunk;
static volatile int mv_waiting;
static volatile u_int mv_cur_blocks;
static volatile u_int mv_block_acc;

static int      mv_vol, mv_base;
static int      mv_fade_left, mv_fade_step, mv_fade_target;
static int      mv_stop_after;

/* Отладочные счётчики: читаются снаружи через память PS1. */
volatile int mvag_dbg[20];

static u_int mv_rd32(const u_char *p)
{
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((u_int)p[3] << 24);
}
static u_int mv_rd16(const u_char *p) { return p[0] | (p[1] << 8); }

static u_int mv_chunk_blocks(int chunk)
{
    const u_char *f = mv_idx + MV_HDR + mv_count * MV_ENTRY + chunk * 2;
    return mv_rd16(f);
}

static int mv_next_in(int first, int nchunks, int loop, int chunk)
{
    if (chunk + 1 < first + nchunks)
        return chunk + 1;
    if (loop != 0xFFFF)
        return loop;
    return -1;
}

static int mv_next_chunk(int chunk)
{
    return mv_next_in(mv_first, mv_nchunks, mv_loop, chunk);
}

static int mv_buf_base(int b) { return MV_BUF0 + b * MV_BUF_STEP; }

static void mv_apply_vol(void)
{
    int v = mv_vol * 0x3fff / 127;
    int b;

    for (b = 0; b < MV_NBUF; b++) {
        int vl = b * 2;
        SpuSetVoiceVolume(vl, v, 0);
        SpuSetVoiceVolume(vl + 1, 0, v);
    }
}

static void mv_voice_on(int b)
{
    int vl = b * 2;
    int addr = mv_buf_base(b);

    SpuSetVoiceStartAddr(vl, (u_int)addr);
    SpuSetVoiceStartAddr(vl + 1, (u_int)(addr + MV_HALF_BYTES));
    SPU_CH_LOOP_ADDR(vl) = getSPUAddr((u_int)addr);
    SPU_CH_LOOP_ADDR(vl + 1) = getSPUAddr((u_int)(addr + MV_HALF_BYTES));
    SpuSetVoicePitch(vl, 0x1000);
    SpuSetVoicePitch(vl + 1, 0x1000);
    SPU_CH_ADSR1(vl) = 0x00FF;
    SPU_CH_ADSR2(vl) = 0x0000;
    SPU_CH_ADSR1(vl + 1) = 0x00FF;
    SPU_CH_ADSR2(vl + 1) = 0x0000;
    mv_apply_vol();
    SpuSetKey(1, (1u << vl) | (1u << (vl + 1)));
}

static void mv_voices_off(int b)
{
    int vl = b * 2;
    SpuSetKey(0, (1u << vl) | (1u << (vl + 1)));
}

static void mv_all_off(void)
{
    SpuSetKey(0, 0x3F);                  /* голоса 0..5 */
}

/* Прочитанная половина (L или R) уже в mv_stage: заливаем её в SPU.
   DMA короткий, ждём его здесь же — так не бывает гонки «готово» раньше,
   чем данные реально легли в SPU. */
static void mv_piece_upload(void)
{
    u_int addr = (u_int)mv_buf_base(mv_fill_buf) +
                 (mv_fill_phase ? MV_HALF_BYTES : 0);

    SpuSetTransferMode(SPU_TRANSFER_BY_DMA);
    SpuSetTransferStartAddr(addr);
    SpuWrite((const uint32_t *)mv_stage, (size_t)MV_HALF_BYTES);
    SpuIsTransferCompleted(SPU_TRANSFER_WAIT);

    mv_cd_age = 0;
    if (mv_fill_phase) {
        mv_ready_buf[mv_fill_buf] = 1;
        mv_fill_buf = -1;
    } else {
        mv_fill_phase = 1;
    }
}

/* Дожидается текущего чтения половины куска, но не дольше max_spins
   кадров. Если привод не успел — честно ставим паузу и дочитываем
   состояние, иначе следующий CdRead может принять старое завершение
   за своё и вернуть мусор. */
static void mv_finish_cd_read(int max_spins)
{
    int spins = 0;

    while (mv_cd_active) {
        int r = CdReadSync(1, 0);

        if (r == 0) {
            mv_cd_active = 0;
            mvag_dbg[16]++;
            mv_piece_upload();
            return;
        }
        if (r < 0) {
            mv_cd_active = 0;
            return;
        }
        if (++spins > max_spins) {
            CdControlB(CdlPause, 0, 0);
            CdReadSync(1, 0);
            mv_cd_active = 0;
            mv_cd_age = 0;
            mvag_dbg[17]++;
            return;
        }
        VSync(0);
    }
}

static void mv_start_read(void)
{
    CdlLOC loc;
    int sect;

    if (mv_fill_buf < 0 || mv_cd_active)
        return;

    sect = mv_fill_phase ? MV_HALF_SECT : 0;
    CdIntToPos(mv_base_lba + (u_int)mv_fill_chunk * MV_SECT + sect, &loc);
    CdControl(CdlSetloc, (u_char *)&loc, 0);
    if (CdRead(MV_HALF_SECT, (u_long *)mv_stage, CdlModeSpeed) < 0) {
        mv_cd_active = 0;
        mvag_dbg[7]++;
        return;
    }
    mv_cd_active = 1;
    mv_cd_age = 0;
    mvag_dbg[15]++;
}

static void mv_fill_start(void)
{
    int b;

    if (mv_fill_buf >= 0 || mv_cd_active)
        return;
    if (mv_queue < 0)
        return;

    for (b = 0; b < MV_NBUF; b++) {
        if (!mv_ready_buf[b] && mv_buf_chunk[b] < 0) {
            mv_fill_buf = b;
            mv_fill_chunk = mv_queue;
            mv_buf_chunk[b] = mv_queue;
            mv_queue = mv_next_chunk(mv_queue);
            mv_fill_phase = 0;
            return;
        }
    }
}

static void mv_dbg_update(void)
{
    mvag_dbg[0] = mv_playing;
    mvag_dbg[1] = mv_started;
    mvag_dbg[2] = mv_cur_chunk;
    mvag_dbg[3] = mv_queue;
    mvag_dbg[4] = (mv_ready_buf[0] ? 1 : 0) |
                  (mv_ready_buf[1] ? 2 : 0) |
                  (mv_ready_buf[2] ? 4 : 0);
    mvag_dbg[5] = mv_fill_buf;
    mvag_dbg[9] = mv_cur_buf;
    mvag_dbg[10] = mv_buf_chunk[0];
    mvag_dbg[11] = mv_buf_chunk[1];
    mvag_dbg[12] = mv_buf_chunk[2];
    mvag_dbg[13] = mv_fill_chunk;
    mvag_dbg[14] = mv_cd_active;
    mvag_dbg[19] = mv_fill_phase;
}

static void mv_start_playback(int b)
{
    mv_cur_buf = b;
    mv_cur_chunk = mv_buf_chunk[b];
    mv_cur_blocks = mv_chunk_blocks(mv_cur_chunk);
    if (!mv_cur_blocks)
        mv_cur_blocks = 1;
    mv_block_acc = 0;
    mv_started = 1;
    mvag_dbg[8]++;
    mv_voice_on(b);
}

static void mv_vsync(void)
{
    int nb, old;

    if (!mv_ready || !mv_playing)
        return;

    if (!mv_started) {
        /* Стартуем сразу, как только готов первый кусок: ждать второй
           значило молчать почти четыре секунды после смены трека. */
        if (mv_ready_buf[0])
            mv_start_playback(0);
        return;
    }

    mv_block_acc += (1575u << 16) / 60;
    if (mv_block_acc < (mv_cur_blocks << 16))
        return;

    nb = (mv_cur_buf + 1) % MV_NBUF;
    if (mv_next_chunk(mv_cur_chunk) < 0) {
        mv_all_off();
        mv_playing = 0;
        mv_started = 0;
        return;
    }
    if (mv_ready_buf[nb]) {
        old = mv_cur_buf;
        mv_waiting = 0;
        mv_voices_off(old);
        mv_ready_buf[old] = 0;
        mv_buf_chunk[old] = -1;
        mv_start_playback(nb);
    } else {
        if (!mv_waiting) {
            mv_waiting = 1;
            mvag_dbg[6]++;
        }
        mv_block_acc = mv_cur_blocks << 16;
    }
}

int mvag_open(const char *vag, const char *idx)
{
    int len;

    mv_ready = 0;
    if (!CdSearchFile(&mv_file, (char *)vag)) {
        LOG("mvag: no %s\n", vag);
        return -1;
    }
    if (!cd_load_to(idx, mv_idx, sizeof(mv_idx), &len)) {
        LOG("mvag: no %s\n", idx);
        return -1;
    }
    if (len < MV_HDR || memcmp(mv_idx, "MVAG", 4) != 0) {
        LOG("mvag: %s is not MVAG\n", idx);
        return -1;
    }
    mv_count = mv_rd16(mv_idx + 4);
    mv_chunks = mv_rd16(mv_idx + 6);
    mv_version = (int)mv_rd32(mv_idx + 8);
    if (mv_version != MV_VERSION) {
        LOG("mvag: bad version %d\n", mv_version);
        return -1;
    }
    if (mv_count > MV_MAX ||
        MV_HDR + mv_count * MV_ENTRY + mv_chunks * 2 > len) {
        LOG("mvag: bad index %d/%d\n", mv_count, mv_chunks);
        return -1;
    }
    mv_base_lba = CdPosToInt(&mv_file.pos);
    mv_base = SEQ_VOL_NORMAL;
    mv_vol = mv_base;
    mv_ready = 1;
    VSyncCallback(mv_vsync);
    LOG("mvag: ok, %d tracks, %d chunks\n", mv_count, mv_chunks);
    return 0;
}

int mvag_playing(void) { return mv_playing; }

int mvag_play(int index, int loop)
{
    const u_char *e;

    if (!mv_ready || index < 0 || index >= mv_count)
        return -1;

    mvag_stop();

    e = mv_idx + MV_HDR + index * MV_ENTRY;
    mv_first = (int)mv_rd32(e);
    mv_nchunks = (int)mv_rd16(e + 4);
    mv_loop = (int)mv_rd16(e + 6);
    if (!mv_nchunks)
        return -1;

    mv_queue = mv_first;
    mv_ready_buf[0] = mv_ready_buf[1] = mv_ready_buf[2] = 0;
    mv_buf_chunk[0] = mv_buf_chunk[1] = mv_buf_chunk[2] = -1;
    mv_cur_buf = 0;
    mv_cur_chunk = mv_first;
    mv_cur_blocks = mv_chunk_blocks(mv_first);
    mv_block_acc = 0;
    mv_started = 0;
    mv_fill_buf = -1;
    mv_fill_phase = 0;
    mv_vol = mv_base;
    mv_fade_left = 0;
    mv_stop_after = 0;
    mv_playing = 1;
    mv_waiting = 0;
    mv_fill_start();
    mv_dbg_update();

    LOG("mvag: %d -> chunk %d, %d chunks%s\n",
        index, mv_first, mv_nchunks, loop ? ", loop" : "");
    return 0;
}

void mvag_stop(void)
{
    /* Ждём максимум пару кадров: половина куска читается двумя командами,
       так что смена трека не замирает на секунды. */
    mv_finish_cd_read(2);
    mv_all_off();
    mv_playing = 0;
    mv_started = 0;
    mv_fill_buf = -1;
    mv_fill_phase = 0;
    mv_ready_buf[0] = mv_ready_buf[1] = mv_ready_buf[2] = 0;
    mv_buf_chunk[0] = mv_buf_chunk[1] = mv_buf_chunk[2] = -1;
    mv_queue = -1;
    mv_dbg_update();
}

/* Чтение сцены вот-вот начнётся. Музыка уже в SPU, поэтому достаточно
   дождаться максимум одного кадра и уступить привод. */
void mvag_pause_load(void)
{
    if (!mv_ready)
        return;
    mvag_dbg[18]++;
    mv_finish_cd_read(1);
}

void mvag_resume_load(void)
{
    /* Ничего: следующий тик сам продолжит чтение. */
}

void mvag_set_volume(int v)
{
    if (v < 0) v = 0;
    if (v > 127) v = 127;
    mv_base = v;
    mv_vol = v;
    mv_fade_left = 0;
    mv_apply_vol();
}

void mvag_fade_to(int v, int frames)
{
    if (v < 0) v = 0;
    if (v > 127) v = 127;
    if (frames < 1) frames = 1;
    mv_fade_target = v;
    mv_fade_left = frames;
    mv_fade_step = v - mv_vol;
    if (mv_fade_step > 0)
        mv_fade_step = (mv_fade_step + frames - 1) / frames;
    else if (mv_fade_step < 0)
        mv_fade_step = (mv_fade_step - frames + 1) / frames;
}

void mvag_fade_out(int frames)
{
    mvag_fade_to(0, frames);
    mv_stop_after = 1;
}

void mvag_fade_in(int frames)
{
    mvag_fade_to(mv_base, frames);
    mv_stop_after = 0;
}

int mvag_base_volume(void) { return mv_base; }

void mvag_tick(void)
{
    int r;

    if (!mv_ready || !mv_playing)
        return;

    if (mv_cd_active) {
        r = CdReadSync(1, 0);
        if (r == 0) {
            mv_cd_active = 0;
            mv_cd_age = 0;
            mv_piece_upload();
        } else if (r < 0) {
            mv_cd_active = 0;
            mv_cd_age = 0;
        } else if (++mv_cd_age > 90) {
            /* Привод не отдаёт половину куска — честно останавливаем
               чтение и начнём заново со следующего тика. */
            CdControlB(CdlPause, 0, 0);
            CdReadSync(1, 0);
            mv_cd_active = 0;
            mv_cd_age = 0;
            mvag_dbg[17]++;
        }
    }

    mv_fill_start();
    if (mv_fill_buf >= 0 && !mv_cd_active)
        mv_start_read();

    mv_dbg_update();

    if (mv_fade_left > 0) {
        mv_fade_left--;
        mv_vol += mv_fade_step;
        if (mv_vol < 0) mv_vol = 0;
        if (mv_vol > 127) mv_vol = 127;
        if (mv_fade_left == 0) {
            mv_vol = mv_fade_target;
            if (mv_stop_after) {
                mv_vol = 0;
                mv_apply_vol();
                mvag_stop();
                return;
            }
        }
        mv_apply_vol();
    }
}
