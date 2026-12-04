/* settings.c — экран настроек
 *
 * Настройки живут на карте памяти отдельным кадром того же файла, что и
 * сохранения: так у игры остаётся ровно одна запись в менеджере карты, а
 * настройки переживают перезапуск и смену слота. Кадр маленький (4 байта),
 * поэтому файл не переходит в следующий блок карты.
 *
 * Экран вызывается из титульного меню особым словом settings — так же, как
 * load и gallery. Пока экран открыт, он забирает ввод целиком.
 */

#include <stdio.h>
#include <psxpad.h>
#include "vn.h"

typedef struct {
    u_char magic;         /* 1 — запись заполнена */
    u_char text_speed;    /* 0 медленно, 1 обычно, 2 быстро */
    u_char music_vol;     /* 0..10 */
    u_char sfx_vol;       /* 0..10 */
    u_char fm_flags;      /* биты 40..43: удалённые .chr */
} VN_SETTINGS;

#define SET_MAGIC  1
#define SET_ROWS   4
#define SET_BACK   3

static VN_SETTINGS cfg;
static int on;
static int pick;
static void settings_store(void);

static const char *row_name[SET_ROWS] = {
    "TEXT SPEED", "MUSIC", "SOUND", "BACK"
};

/* Кегль не настраивается: у движка один шрифт, меняется только скорость
   его проявления. Значения подобраны так, чтобы «медленно» действительно
   читалось по буквам, а «быстро» не превращалось в мгновенный вывод. */
static const int text_q8[3] = { 48, 128, 320 };

static int music_raw(void) { return cfg.music_vol * 127 / 10; }
static int sfx_raw(void)   { return cfg.sfx_vol   * 127 / 10; }

static void apply_music(void) { seq_set_volume(music_raw()); }
static void apply_sfx(void)   { seq_set_se_volume(sfx_raw()); }

void settings_load(void)
{
    int i;

    cfg.magic = 0;
    cfg.text_speed = 1;
    cfg.music_vol = 8;
    cfg.sfx_vol = 8;

    if (card_load_meta(0, card_file_name(), &cfg, sizeof(cfg)) == 0 &&
        cfg.magic == SET_MAGIC) {
        if (cfg.text_speed > 2) cfg.text_speed = 1;
        if (cfg.music_vol > 10) cfg.music_vol = 8;
        if (cfg.sfx_vol > 10)   cfg.sfx_vol = 8;
    } else {
        cfg.magic = SET_MAGIC;
    }

    for (i = 0; i < 4; i++)
        vm_set_flag(40 + i, (cfg.fm_flags >> i) & 1);

    apply_music();
    apply_sfx();
}

void settings_save(void) { settings_store(); }

int settings_text_q8(void) { return text_q8[cfg.text_speed]; }
int settings_sfx_vol(void) { return sfx_raw(); }

void settings_open(void)
{
    /* Если карты нет, читать нечего: остаются значения по умолчанию. */
    if (!cfg.magic) {
        cfg.magic = SET_MAGIC;
        cfg.text_speed = 1;
        cfg.music_vol = 8;
        cfg.sfx_vol = 8;
        apply_music();
        apply_sfx();
    }
    pick = 0;
    on = 1;
}

int settings_active(void) { return on; }

static void settings_store(void)
{
    int i;
    cfg.fm_flags = 0;
    for (i = 0; i < 4; i++)
        if (vm_get_flag(40 + i)) cfg.fm_flags |= (u_char)(1 << i);
    cfg.magic = SET_MAGIC;
    card_save_meta(0, card_file_name(), &cfg, sizeof(cfg));
}

static void settings_adjust(int dir)
{
    switch (pick) {
    case 0:
        if (dir < 0 && cfg.text_speed > 0) cfg.text_speed--;
        if (dir > 0 && cfg.text_speed < 2) cfg.text_speed++;
        break;
    case 1:
        if (dir < 0 && cfg.music_vol > 0) cfg.music_vol--;
        if (dir > 0 && cfg.music_vol < 10) cfg.music_vol++;
        apply_music();
        break;
    case 2:
        if (dir < 0 && cfg.sfx_vol > 0) cfg.sfx_vol--;
        if (dir > 0 && cfg.sfx_vol < 10) cfg.sfx_vol++;
        apply_sfx();
        break;
    default:
        break;
    }
}

void settings_update(u_int pressed)
{
    if (pressed & PAD_UP)
        pick = (pick + SET_ROWS - 1) % SET_ROWS;
    if (pressed & PAD_DOWN)
        pick = (pick + 1) % SET_ROWS;

    if (pressed & PAD_LEFT)  settings_adjust(-1);
    if (pressed & PAD_RIGHT) settings_adjust(+1);

    if (pressed & (PAD_CANCEL | PAD_START)) {
        ui_se(0);
        settings_store();
        on = 0;
        return;
    }
    if ((pressed & PAD_CONFIRM) && pick == SET_BACK) {
        settings_store();
        on = 0;
    }
}

void settings_draw(void)
{
    char line[40];
    int i, y;

    /* Панель поверх титульного меню. Два прохода, как у окна текста:
       фон под панелью остаётся виден на четверть. */
    /* Панель непрозрачная: полупрозрачная просвечивала титульным меню
       и текст двух экранов сливался. */
    box_draw(0, 0, SCR_W, SCR_H, 24, 24, 30, -1, 1);

    font_draw("SETTINGS", -1, (SCR_W - font_strwidth("SETTINGS")) / 2,
              50, 0, 255, 150, 190);

    y = 84;
    for (i = 0; i < SET_ROWS; i++) {
        int sel = (i == pick);
        if (sel)
            box_draw(40, y - 3, SCR_W - 80, 22, 80, 30, 50, 0, 1);
        if (sel)
            font_draw(">", -1, 44, y, 0, 255, 150, 190);

        font_draw(row_name[i], -1, 58, y, 0,
                  sel ? 255 : 220, sel ? 200 : 220, sel ? 220 : 220);

        if (i == 0) {
            static const char *sp[3] = { "SLOW", "NORMAL", "FAST" };
            const char *v = sp[cfg.text_speed];
            font_draw(v, -1, SCR_W - 40 - font_strwidth(v), y, 0,
                      255, 190, 210);
        } else if (i == 1 || i == 2) {
            int v = (i == 1) ? cfg.music_vol : cfg.sfx_vol;
            sprintf(line, "%d", v);
            font_draw(line, -1, SCR_W - 44, y, 0, 255, 190, 210);
        }
        y += 26;
    }

    font_draw("LEFT/RIGHT - CHANGE   B - BACK", -1, 34, 184, 0, 200, 200, 200);
}
