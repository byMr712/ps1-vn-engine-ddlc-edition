/* sfx.c -- звуковые эффекты DDLC из отдельного банка SFX.VAG

   BANK.VAB с инструментами занимает почти весь свободный участок SPU,
   поэтому эффекты (pageflip, slap, stab, ...) лежат отдельным файлом.
   Перед воспроизведением нужный звук читается с CD в 64-КБ участок SPU
   между телом VAB и буферами потоковой музыки.

   Банк описан в SFX.IDX (см. tools/mksfx.py). */

#include <sys/types.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <psxspu.h>
#include "vn.h"

/* 0x24000..0x34000: тело BANK.VAB заканчивается около 0x23400,
   потоковая музыка начинается с 0x34000. */
#define SFX_SPU_ADDR 0x24000
#define SFX_SPU_SIZE 0x10000
#define SFX_FIRST    128        /* номера se >= 128 - внешний банк */
#define SFX_ENTRY    12

static u_char  sfx_idx[512] __attribute__((aligned(4)));
static int     sfx_count;
static int     sfx_ready;
static int     sfx_next;
static int     sfx_loaded = -1;   /* какой звук сейчас лежит в SPU */
static u_char *sfx_buf;

static u_int sfx_rd32(const u_char *p)
{
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((u_int)p[3] << 24);
}

static u_int sfx_rd16(const u_char *p)
{
    return p[0] | (p[1] << 8);
}

int sfx_open(const char *vag, const char *idx)
{
    int len;

    sfx_ready = 0;
    sfx_count = 0;
    if (cd_file_open(vag) < 0) {
        LOG("sfx: no %s\n", vag);
        return -1;
    }
    if (!cd_load_to(idx, sfx_idx, sizeof(sfx_idx), &len)) {
        LOG("sfx: no %s\n", idx);
        return -1;
    }
    if (len < 8 || memcmp(sfx_idx, "SFXI", 4) != 0)
        return -1;

    sfx_count = (int)sfx_rd16(sfx_idx + 4);
    sfx_buf = (u_char *)cd_scratch();
    sfx_loaded = -1;
    sfx_ready = 1;
    LOG("sfx: %d effects\n", sfx_count);
    return 0;
}

void sfx_stop(void)
{
    /* Голоса 20..23 делят эффекты и служебные щелчки UI — в DDLC
       stop sound глушит именно канал звуковых эффектов. */
    SpuSetKey(0, 0x00F00000u);
}

void sfx_play(int id, int vol)
{
    const u_char *e;
    u_int off, size, rate;
    int n, v, addr, l, r;

    n = id - SFX_FIRST;
    if (!sfx_ready || n < 0 || n >= sfx_count)
        return;

    e = sfx_idx + 8 + n * SFX_ENTRY;
    off  = sfx_rd32(e);
    size = sfx_rd32(e + 4);
    rate = sfx_rd16(e + 8);
    if (size == 0 || size > SFX_SPU_SIZE)
        return;

    /* Повторный тот же звук не читаем с CD заново: при пропуске
       s_kill_glitch1 и pageflip идут сериями, и каждое чтение
       останавливало музыку и подвешивало CD. */
    if (n != sfx_loaded) {
        if (!cd_file_read((int)off, sfx_buf, (int)size))
            return;
        SpuSetTransferMode(SPU_TRANSFER_BY_DMA);
        SpuSetTransferStartAddr(SFX_SPU_ADDR);
        SpuWrite((const uint32_t *)sfx_buf, size);
        SpuIsTransferCompleted(SPU_TRANSFER_WAIT);
        sfx_loaded = n;
    }

    v = 20 + sfx_next;
    sfx_next = (sfx_next + 1) % 4;
    addr = SFX_SPU_ADDR;

    if (vol < 0) vol = 100;
    if (vol > 127) vol = 127;
    l = r = vol * 0x3000 / 127;

    SpuSetKey(0, 1u << v);
    SpuSetVoiceVolume(v, (short)l, (short)r);
    SpuSetVoiceStartAddr(v, (u_int)addr);
    SpuSetVoicePitch(v, getSPUSampleRate((int)rate));

    SPU_CH_ADSR1(v) = 0x80FF;
    SPU_CH_ADSR2(v) = 0x09CE;
    SpuSetKey(1, 1u << v);
}
