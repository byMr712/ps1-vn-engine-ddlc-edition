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
    u_char lang;          /* 0 — EN, 1 — RU */
    char   player[24];    /* имя игрока, UTF-8, до 10 символов */
} VN_SETTINGS;

#define SET_MAGIC  1
#define SET_ROWS   5
#define SET_BACK   4

static VN_SETTINGS cfg;
static int on;
static int pick;
static int lang_dirty;
static void settings_store(void);

static const char *row_name[SET_ROWS][2] = {
    { "LANGUAGE",   "ЯЗЫК" },
    { "TEXT SPEED", "СКОРОСТЬ ТЕКСТА" },
    { "MUSIC",      "МУЗЫКА" },
    { "SOUND",      "ЗВУК" },
    { "BACK",       "НАЗАД" },
};

/* Кегль не настраивается: у движка один шрифт, меняется только скорость
   его проявления. Значения подобраны так, чтобы «медленно» действительно
   читалось по буквам, а «быстро» не превращалось в мгновенный вывод. */
static const int text_q8[3] = { 48, 128, 320 };

static int music_raw(void) { return cfg.music_vol * 127 / 10; }
static int sfx_raw(void)   { return cfg.sfx_vol   * 127 / 10; }

static void apply_music(void) { seq_set_volume(music_raw()); mx_set_volume(music_raw()); mcd_set_volume(music_raw()); mvag_set_volume(music_raw()); }
static void apply_sfx(void)   { seq_set_se_volume(sfx_raw()); }

void settings_load(void)
{
    int i;

    cfg.magic = 0;
    cfg.text_speed = 1;
    cfg.music_vol = 8;
    cfg.sfx_vol = 8;
    cfg.lang = 0;
    cfg.player[0] = 0;

    if (card_load_meta(0, card_file_name(), &cfg, sizeof(cfg)) == 0 &&
        cfg.magic == SET_MAGIC) {
        if (cfg.text_speed > 2) cfg.text_speed = 1;
        if (cfg.music_vol > 10) cfg.music_vol = 8;
        if (cfg.sfx_vol > 10)   cfg.sfx_vol = 8;
        if (cfg.lang > 1)       cfg.lang = 0;
        cfg.player[sizeof(cfg.player) - 1] = 0;
    } else {
        cfg.magic = SET_MAGIC;
    }

    vm_set_language(cfg.lang);

    for (i = 0; i < 4; i++)
        vm_set_flag(40 + i, (cfg.fm_flags >> i) & 1);

    apply_music();
    apply_sfx();
}

void settings_save(void) { settings_store(); }

int settings_text_q8(void) { return text_q8[cfg.text_speed]; }
int settings_sfx_vol(void) { return sfx_raw(); }
int settings_lang(void) { return cfg.lang; }
const char *settings_player_name(void) { return cfg.player; }

void settings_set_player_name(const char *name)
{
    int i = 0;
    if (!name) name = "";
    while (name[i] && i < (int)sizeof(cfg.player) - 1) {
        cfg.player[i] = name[i];
        i++;
    }
    cfg.player[i] = 0;
    /* На карту не пишем сразу: подтверждение имени не должно ждать
       медленный протокол карты. Имя уйдёт при следующем сохранении
       настроек/выходе из них. */
}

int settings_take_lang_change(void)
{
    int r = lang_dirty;
    lang_dirty = 0;
    return r;
}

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
    lang_dirty = 0;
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
        if (dir < 0 && cfg.lang > 0) cfg.lang--;
        if (dir > 0 && cfg.lang < 1) cfg.lang++;
        vm_set_language(cfg.lang);
        lang_dirty = 1;
        break;
    case 1:
        if (dir < 0 && cfg.text_speed > 0) cfg.text_speed--;
        if (dir > 0 && cfg.text_speed < 2) cfg.text_speed++;
        break;
    case 2:
        if (dir < 0 && cfg.music_vol > 0) cfg.music_vol--;
        if (dir > 0 && cfg.music_vol < 10) cfg.music_vol++;
        apply_music();
        break;
    case 3:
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
    if (pressed & PAD_UP) {
        pick = (pick + SET_ROWS - 1) % SET_ROWS;
        ui_se(0);
    }
    if (pressed & PAD_DOWN) {
        pick = (pick + 1) % SET_ROWS;
        ui_se(0);
    }

    if (pressed & PAD_LEFT)  settings_adjust(-1);
    if (pressed & PAD_RIGHT) settings_adjust(+1);

    if (pressed & (PAD_CANCEL | PAD_START)) {
        ui_se(0);
        settings_store();
        on = 0;
        return;
    }
    if ((pressed & PAD_CONFIRM) && pick == SET_BACK) {
        ui_se(1);
        settings_store();
        on = 0;
    }
}

void settings_draw(void)
{
    int i, y;

    /* Полноэкранный экран в стиле оригинального меню DDLC: затемнённая
       сцена, вишнёвая панель и розовые акценты. Пункты титульника под
       ним не рисуются (см. vm_render), поэтому ничего не просвечивает. */
    for (i = 0; i < SET_ROWS; i++) {
        y = 50 + i * 28;
        if (i == pick)
            box_draw(26, y - 3, 268, 22, 142, 38, 76, -1, Z_BOX);
    }
    box_draw(18, 8, 284, 2, 236, 120, 158, -1, Z_BOX);
    box_draw(18, 230, 284, 2, 236, 120, 158, -1, Z_BOX);
    box_draw(18, 8, 2, 224, 236, 120, 158, -1, Z_BOX);
    box_draw(300, 8, 2, 224, 236, 120, 158, -1, Z_BOX);
    box_draw(20, 10, 280, 220, 28, 10, 22, -1, Z_BOX);
    box_draw(0, 0, SCR_W, SCR_H, 18, 6, 14, 0, Z_BOX);
    box_draw(0, 0, SCR_W, SCR_H, 18, 6, 14, 0, Z_BOX);

    font_draw(cfg.lang ? "НАСТРОЙКИ" : "SETTINGS",
              -1, 34, 22, Z_TEXT, 255, 158, 190);
    font_draw(cfg.lang ? "< > ИЗМЕНИТЬ  B НАЗАД"
                       : "< > CHANGE   B BACK",
              -1, 34, 204, Z_TEXT, 206, 160, 176);

    y = 50;
    for (i = 0; i < SET_ROWS; i++) {
        int sel = (i == pick);

        font_draw(row_name[i][cfg.lang], -1, 36, y, Z_TEXT,
                  sel ? 255 : 225, sel ? 255 : 205, sel ? 255 : 215);

        if (i == 0) {
            const char *v = cfg.lang ? "RU" : "EN";
            font_draw(v, -1, 250 - font_strwidth(v), y, Z_TEXT,
                      255, 190, 210);
        } else if (i == 1) {
            static const char *sp_en[3] = { "SLOW", "NORMAL", "FAST" };
            static const char *sp_ru[3] = { "МЕДЛЕННО", "ОБЫЧНО", "БЫСТРО" };
            const char *v = cfg.lang ? sp_ru[cfg.text_speed]
                                     : sp_en[cfg.text_speed];
            font_draw(v, -1, 246 - font_strwidth(v), y, Z_TEXT,
                      255, 190, 210);
        } else if (i == 2 || i == 3) {
            int v = (i == 2) ? cfg.music_vol : cfg.sfx_vol;
            int k;
            /* Десять розовых делений вместо голого числа — как полоска
               громкости в меню игры. */
            for (k = 0; k < 10; k++)
                box_draw(196 + k * 9, y + 4, 7, 10,
                         k < v ? 255 : 92,
                         k < v ? 160 : 52,
                         k < v ? 196 : 74, -1, Z_TEXT);
        } else {
            const char *v = cfg.lang ? "B - НАЗАД" : "B - BACK";
            font_draw(v, -1, 236 - font_strwidth(v), y, Z_TEXT,
                      255, 190, 210);
        }
        y += 28;
    }
}
