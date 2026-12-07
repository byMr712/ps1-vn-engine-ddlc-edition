/* main.c — точка входа движка */

#include <sys/types.h>
#include <stdio.h>
#include <psxgpu.h>
#include <psxapi.h>
#include <psxetc.h>
#include <psxgte.h>
#include <psxspu.h>
#include "vn.h"

/* Главы режет сборщик по 60 КБ (tools/build_data.py --chunk-size), поэтому
   файл с запасом на выравнивание по секторам — 61 440 байт. Берём 64 КБ:
   половину прежних 96 КБ отдаём под второй буфер, в который заранее
   читается следующая глава. */
#define SCRIPT_MAX  (64 * 1024)
#define SCRIPT_NEXT SCRIPT_MAX

static u_char script_data[SCRIPT_MAX] __attribute__((aligned(4)));
static u_char script_next[SCRIPT_NEXT] __attribute__((aligned(4)));

/* Запас на рост шрифта: при ячейке 16x18 атлас занимает ~25 КБ, а CdRead
   пишет целыми секторами по 2048. Раньше тут было 24 КБ, и увеличение
   ячейки с 16 до 18 px молча упирало загрузку в чёрный экран. */
static u_char font_tim[40 * 1024]     __attribute__((aligned(4)));
static u_char font_widths[2048];
static u_char ui_box_tim[16 * 1024] __attribute__((aligned(4)));
static u_char ui_name_tim[8 * 1024] __attribute__((aligned(4)));
static u_char st_tim[6][8 * 1024] __attribute__((aligned(4)));   /* CD читает секторами, нужен запас */

/*
 * Фатальная ошибка. На консоли терминала нет, поэтому вместо молчаливого
 * зависания мигаем экраном: число вспышек в серии = код ошибки. Так на
 * живом железе видно, ЧТО именно не загрузилось, без последовательного
 * порта и без шрифта (которого может ещё не быть).
 *
 * Полная таблица кодов — в docs/platforms.md: 1–3 файл не найден,
 * 4–6 найден, но не прочитался, 7 не читается SYSTEM.CNF, 10–14 привод.
 */

static void die(const char *msg, int code)
{
    LOG("fatal: %s (code %d)\n", msg, code);

    while (1) {
        int i, f;
        for (i = 0; i < code; i++) {
            for (f = 0; f < 10; f++) {          /* вспышка */
                box_draw(0, 0, SCR_W, SCR_H, 220, 40, 40, -1, Z_DEBUG);
                gfx_flip();
            }
            for (f = 0; f < 10; f++) gfx_flip();  /* пауза между вспышками */
        }
        for (f = 0; f < 60; f++) gfx_flip();      /* пауза между сериями */
    }
}

int main(void)
{
    gfx_init();
    {
        /* Число вспышек = 10 + причина от разборщика файловой системы:
           10 — ФС в порядке, файла нет      11 — сбой позиционирования
           12 — не читается дескриптор тома  13 — диск не ISO9660
           14 — открыта крышка
           Коды начинаются с десяти, чтобы не пересекаться с 1..7 —
           ошибками загрузки файлов ниже: раньше пять вспышек могли
           означать и «открыта крышка», и «FONT.WID не прочитался». */
        int r = cd_init();
        if (r < 0)
            die("CD init", 9 - r);
    }
    pad_init();

    /* Нужны для STR-видео: InitGeom() поднимает GTE (его использует
       VLC-декодер MDEC), SpuInit() — звук. Безвредны, если видео нет. */
    InitGeom();

    SpuInit();


    /* Секвенсор должен идти и во время чтения с диска: иначе на каждой
       загрузке фона музыка замирает, а ноты виснут. В эмуляторе чтение почти
       мгновенное, поэтому на консоли это заметно, а на ПК нет. */
    cd_set_idle(seq_tick);

    /* Пробный файл в корне диска: его читал загрузчик, значит он заведомо
       есть и находится в корневом каталоге. Если не найдётся даже он —
       оглавление диска недоступно нашей библиотеке целиком, и дело не в
       наших подкаталогах. */
    if (!cd_load_to("\\SYSTEM.CNF;1", font_widths, sizeof(font_widths), NULL))
        die("SYSTEM.CNF", 7);

    /* Общий файл картинок: один поиск по каталогу здесь избавляет от
       поиска при каждой загрузке фона или спрайта. Если файла нет,
       движок просто продолжит читать отдельные TIM. */
    cd_pak_open("\\DATA\\ART.PAK;1");

    /* Озвучка не обязательна: без неё движок просто молчит. */
    voice_open("\\DATA\\VOICE.XAS;1", "\\DATA\\VOICE.IDX;1");

    /* Оригинальная музыка: весь саундтрек в одном XA. Если файла нет,
       остаются MIDI-аранжировки из BANK.VAB. */
    mx_open("\\DATA\\BGM\\MUSIC.XA;1", "\\DATA\\BGM\\MUSIC.IDX;1");

    /* Оригинальная музыка обычными CD-аудио дорожками: не зависит от
       XA-фильтра и от того, как ядро разбирает XA. */
    mcd_open("\\DATA\\BGM\\CDA.IDX;1");
    mvag_open("\\DATA\\BGM\\MUSIC.VAG;1", "\\DATA\\BGM\\MVAG.IDX;1");
    sfx_open("\\DATA\\BGM\\SFX.VAG;1", "\\DATA\\BGM\\SFX.IDX;1");

    /* Таблица глав нужна сохранениям. Без неё игра работает, но
       сохраняться будет некуда. */
    save_load_chapters("\\DATA\\SCR\\CHAPS.BIN;1");


    /* Карта памяти: заголовок с иконкой читается с диска, драйвер
       поднимется при первом обращении. Без карты игра просто не
       сохраняется. */
    card_init();
    card_load_header("\\DATA\\SYS\\SAVEHDR.BIN;1");

    /* Галерея читает признаки открытых сцен С КАРТЫ, поэтому идёт после
       заголовка: имя файла на карте берётся именно оттуда. Наоборот —
       и галерея всегда начиналась бы пустой. */
    gal_load_table("\\DATA\\SCR\\GAL.BIN;1");


    if (!cd_load_to("\\DATA\\SYS\\FONT.TIM;1", font_tim, sizeof(font_tim), NULL))
        die("FONT.TIM", cd_last_error() == CD_ERR_READ ? 4 : 1);
    if (!cd_load_to("\\DATA\\SYS\\FONT.WID;1", font_widths, sizeof(font_widths), NULL))
        die("FONT.WID", cd_last_error() == CD_ERR_READ ? 5 : 2);
    font_init((u_long *)font_tim, font_widths);

    /* Окно диалога и плашка имени — картинки игры. Если их нет, движок
       рисует прежние прямоугольники. */
    if (cd_load_to("\\DATA\\SYS\\UI0.TIM;1", ui_box_tim, sizeof(ui_box_tim), NULL) &&
        cd_load_to("\\DATA\\SYS\\UI1.TIM;1", ui_name_tim, sizeof(ui_name_tim), NULL))
        ui_init((u_long *)ui_box_tim, (u_long *)ui_name_tim);

    {
        const u_long *st[6];
        int i, ok = 1;
        for (i = 0; i < 6; i++) {
            char path[32];
            sprintf(path, "\\DATA\\SYS\\ST%d.TIM;1", i);
            if (!cd_load_to(path, st_tim[i], sizeof(st_tim[i]), NULL))
                ok = 0;
            st[i] = (const u_long *)st_tim[i];
        }
        if (ok)
            stickers_init(st);
    }

    /* Оформление меню: игра задаёт его в game.txt, сборка кладёт
       GAME.CFG на диск. Без файла остаются значения по умолчанию. */
    gamecfg_load();

    /* Банк сэмплов не обязателен: без него движок работает молча. */
    if (seq_load_bank("\\DATA\\BGM\\BANK.VAB;1") < 0)
        LOG("seq: no BANK.VAB, music disabled\n");

    /* Настройки читаются после банка: громкость музыки применяется к уже
       поднятому секвенсору. Без карты остаются значения по умолчанию. */
    settings_load();

    /* Сценарий нарезан на главы CH00.VNS, CH01.VNS, ... — VM подтягивает
       их сама по мере надобности, в памяти живёт ровно одна. */
    if (vm_start(script_data, SCRIPT_MAX) < 0)
        die("CH00.VNS", cd_last_error() == CD_ERR_READ ? 6 : 3);
    vm_set_next_buffer(script_next, SCRIPT_NEXT);

    while (1) {
        voice_tick();
        mx_tick();
        mcd_tick();
        mvag_tick();
        seq_tick();              /* 60 Гц — привязан к кадру */
        vm_update();
        if (vm_quit_requested())
            break;
        vm_render();

        if (vm_finished())
            font_draw("КОНЕЦ", -1, 130, 110, Z_TEXT, 255, 255, 255);

        gfx_flip();
    }
    return 0;
}
