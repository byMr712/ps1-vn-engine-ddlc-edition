/* vm.c — интерпретатор байткода новеллы + отрисовка сцены */

#include <sys/types.h>
#include <stdio.h>
#include <string.h>
#include <psxpad.h>
#include "vn.h"

/* ---- опкоды (должны совпадать с tools/build_data.py) ---- */
enum {
    OP_END = 0, OP_BG, OP_CHAR, OP_NAME, OP_TEXT, OP_CLEARBOX,
    OP_WAIT, OP_FADE, OP_BGM, OP_SE, OP_CHOICE, OP_JUMP,
    OP_SET, OP_IFJMP, OP_BOX, OP_STR, OP_SPLASH, OP_MENU, OP_SCENE,
    OP_VOICE, OP_CHAPTER, OP_FX, OP_GALLERY, OP_POEM, OP_PRELOAD,
    OP_SPLASH_BLACK, OP_QUIT, OP_NAMEINPUT, OP_TITLE,
    OP_IFGE, OP_IFLT, OP_IFNE, OP_INC
};

enum { S_RUN, S_TEXT, S_WAIT, S_FADE, S_CHOICE, S_END, S_SPLASH, S_MENU,
       S_POEM, S_NAME };

/* Раскладка текстового окна */
#define BOX_X   24
#define BOX_Y  170
#define BOX_W  272
#define BOX_H   68
#define TXT_X   36
#define TXT_Y  178
#define NAME_Y  153
#define NAME_IMG_X BOX_X
#define NAME_IMG_Y 152
/* Скорость печати в 1/256 символа за кадр: целыми символами медленнее
   одного за кадр (60 симв/с) не сделать, а в новеллах читают заметно
   спокойнее. 128 = полсимвола за кадр = ~30 симв/с. */
/* Скорость печати теперь настраивается: значение в Q8 берётся
   из экрана настроек (settings.c). */

static const u_char *code;
static const char   *strs;
static u_int  code_len;
static u_int  pc;
static u_int  op_pc;          /* начало текущего опкода (для сохранений) */
static int    cur_chunk = -1;
static int    state;
static int    dbg_bg_id = -1;
static int    dbg_ch_id[CHAR_SLOTS];
static int    dbg_scene_id = -1;

/* 0 — английский, 1 — русский. От этого зависит каталог глав. */
static int    lang;
static u_int  title_pc;        /* адрес опкода title для возврата в меню */
static int    lang_restart;    /* настройки попросили перезагрузить язык */

static VN_IMG bg_img;

/* Анимированная сцена: кадры лежат в отдельных слотах VRAM и крутятся
   без обращения к диску. */
static VN_IMG scene_img[SCENE_FRAMES];
static int    scene_frames;    /* 0 = сцена не активна */
static int    scene_cur, scene_timer, scene_delay;
static VN_IMG ch_img[CHAR_SLOTS];
static short  ch_x[CHAR_SLOTS], ch_y[CHAR_SLOTS];
static u_char ch_on[CHAR_SLOTS];

static const char *cur_name;
static const char *cur_text;
static int    text_total, text_shown;
static int    text_accum;      /* накопитель в 1/256 символа */
static int    box_visible = 1;

static int    wait_left;
static int    fade_level, fade_target, fade_step;

/* Управление как в PSP-порте: Triangle — пауза, Circle — авто,
   Square — пропуск, Start — скрыть текстовое окно. */
static int    pause_on, pause_pick;
static int    help_on;
static int    auto_on, skip_on;
static int    auto_wait, skip_wait;
static int    textbox_hidden;
static int    quit_requested;

/* Отложенный трек: queue music в DDLC запускает его, когда текущий
   нелинейный трек доиграет. Для зацикленных треков он не наступит —
   так же, как в оригинале. */
static int    bgm_queue = -1;
static int    bgm_queue_loop;
static int    cur_bgm_id = -1;
static int    cur_bgm_loop;

static const char *ch_str[MAX_CHOICES];
static u_int  ch_target[MAX_CHOICES];
static int    ch_count, ch_sel;

static u_char flags[MAX_FLAGS];

static void poem_start(void);
static void name_start(void);

/* ---- экранные эффекты ----
   Ни один из них не занимает видеопамять: тряска двигает область показа,
   вспышка и тонирование рисуют один прямоугольник, сдвиг смещает фон. */
static int shake_left, shake_power;   /* тряска: сколько кадров и на сколько */
static int flash_left, flash_max;     /* вспышка: затухает сама */
static u_char flash_r, flash_g, flash_b;
static int tint_on;
static u_char tint_r, tint_g, tint_b;
static int slide_left, slide_total, slide_dir;
static int bg_off_x, bg_off_y;        /* смещение фона при сдвиге */

/* Прерванный сдвиг (ожидание пропущено кнопкой) не должен утащить за
   собой следующий фон. */
static void slide_cancel(void)
{
    slide_left = 0;
    bg_off_x = bg_off_y = 0;
}

/* Сбрасывает все экранные эффекты: нужен при загрузке сохранения, иначе
   тонирование, тряска или скрытое окно текста перетекали бы из той
   сцены, где игрок нажал «загрузить». */
static void fx_reset(void)
{
    shake_left = 0;
    gfx_shake(0, 0);
    flash_left = 0;
    tint_on = 0;
    slide_cancel();
    box_visible = 1;
}

/* Простой генератор для тряски: настоящая случайность тут не нужна,
   важнее чтобы дрожание не выглядело периодичным. */
static u_int shake_seed = 12345;
static int shake_rand(int amp)
{
    shake_seed = shake_seed * 1103515245u + 12345u;
    return (int)((shake_seed >> 16) % (u_int)(amp * 2 + 1)) - amp;
}


/* Где мы в сценарии с точки зрения сохранений. */
static u_int  cur_chapter;
static u_int  playtime;        /* кадров развёртки с начала главы */

/* Отладочные сохранение и загрузка: L1 пишет, R1 читает. Настоящий экран
   сохранений появится позже — сейчас нужно убедиться, что карта отвечает
   на живой консоли, а прыжок к главе работает. */
static char   save_msg[96];
static int    save_msg_left;

static void save_note(const char *m)
{
    strncpy(save_msg, m, sizeof(save_msg) - 1);
    save_msg[sizeof(save_msg) - 1] = 0;
    save_msg_left = 180;          /* три секунды на экране */
}

/* Короткий выбор строки интерфейса по текущему языку. */
static const char *tr(const char *en, const char *ru)
{
    return settings_lang() ? ru : en;
}

/* ---------------------------------------------------------------- */
/* Экран сохранения и загрузки                                        */

/* Имя вынесено в vn.h: файл общий с галереей. */
#define SAVE_FILE card_file_name()

static int  menu_on;          /* 0 нет, 1 сохранение, 2 загрузка */
static int  menu_pick;
#define MENU_SLOTS 6          /* ровно столько слотов на карте памяти */
static SaveSlot menu_slots[MENU_SLOTS];
static u_char   menu_used[MENU_SLOTS];

/* Перечитывает слоты с карты. Делается при открытии экрана, а не каждый
   кадр: обращение к карте не бесплатное. */
/* Слоты держим в памяти: экран загрузки не должен каждый раз читать карту. */
static int menu_cache;

static void menu_refresh(void)
{
    int i, n = card_slot_count();
    if (n > MENU_SLOTS) n = MENU_SLOTS;

    for (i = 0; i < MENU_SLOTS; i++) {
        menu_used[i] = 0;
        /* Данные с карты недоверенные: повреждённая запись без нуля в
           конце названия увела бы sprintf далеко за буфер строки. */
        menu_slots[i].title[SAVE_TITLE - 1] = 0;
    }

    /* Один card_fetch на весь список: открытие экрана загрузки больше
       не ждёт шесть отдельных обращений к карте памяти. */
    menu_cache = (card_load_slots(0, SAVE_FILE, menu_slots,
                                  sizeof(SaveSlot), n, menu_used) == 0);
    for (i = 0; i < MENU_SLOTS; i++)
        menu_slots[i].title[SAVE_TITLE - 1] = 0;
}

static void menu_open(int mode)
{
    /* Сохраняться можно только на реплике, ждущей нажатия: все прочие
       состояния переходные, и восстанавливать их незачем. */
    if (mode == 1 && !vm_can_save()) {
        save_note(tr("here you cannot save", "здесь нельзя сохраниться"));
        return;
    }
    menu_on = mode;
    menu_pick = 0;
    /* Список уже прочитан при старте; повторно идём на карту только
       если её не было или после сохранения. */
    if (!menu_cache)
        menu_refresh();
}

static void menu_confirm(void)
{
    SaveSlot slot;
    int err, i;

    if (menu_on == 1) {
        if (!save_make(&slot, cur_chapter, flags, MAX_FLAGS, playtime)) {
            save_note(tr("cannot build record", "не удалось создать запись"));
            return;
        }
        /* v3: запоминаем не только главу, но и точную инструкцию.
           В состояниях ожидания pc уже сдвинут за опкод, поэтому берём
           его начало, чтобы после загрузки показать ту же реплику/выбор. */
        slot.chunk = (u_short)cur_chunk;
        slot.pc = (state == S_TEXT || state == S_CHOICE ||
                   state == S_WAIT || state == S_FADE) ? op_pc : pc;
        slot.bg_id = dbg_bg_id >= 0 ? (u_short)dbg_bg_id : 0xFFFF;
        slot.scene_frames = (u_char)(dbg_scene_id >= 0 ? scene_frames : 0);
        for (i = 0; i < CHAR_SLOTS; i++) {
            slot.ch_id[i] = dbg_ch_id[i] >= 0 ? (u_short)dbg_ch_id[i] : 0xFFFF;
            slot.ch_x[i] = ch_x[i];
            slot.ch_y[i] = ch_y[i];
        }
        slot.bgm_id = cur_bgm_id >= 0 ? (u_short)cur_bgm_id : 0xFFFF;
        slot.bgm_loop = (u_char)(cur_bgm_loop ? 1 : 0);
        slot.box_visible = (u_char)(box_visible ? 1 : 0);
        if (card_save_slot(0, SAVE_FILE, menu_pick, &slot, sizeof(slot)) < 0) {
            /* Порядок обязан совпадать с CARD_ERR_* в vn.h */
            static const char *why_en[] = {
                "?", "no icon file", "no card or card full",
                "card read failed", "card write failed",
                "record too big", "write did not land"
            };
            static const char *why_ru[] = {
                "?", "нет файла иконки", "нет карты или она полна",
                "ошибка чтения карты", "ошибка записи на карту",
                "запись слишком велика", "запись не легла"
            };
            int e = card_last_error();
            if (e > CARD_ERR_VERIFY) e = 0;
            save_note(settings_lang() ? why_ru[e] : why_en[e]);
            return;
        }
        settings_save();      /* заодно имя игрока и язык */
        menu_slots[menu_pick] = slot;
        menu_used[menu_pick] = 1;
        save_note(tr("saved", "сохранено"));
        menu_on = 0;
        return;
    }

    if (!menu_used[menu_pick]) {
        save_note(tr("slot is empty", "слот пуст"));
        return;
    }

    err = save_check(&menu_slots[menu_pick]);
    if (err != SAVE_OK) {
        static const char *why_en[] = {"", "bad format", "old version",
                                       "other build", "no such chapter"};
        static const char *why_ru[] = {"", "плохой формат", "старая версия",
                                       "другая сборка", "нет такой главы"};
        int e = err <= SAVE_ERR_CHAPTER ? err : 1;
        save_note(settings_lang() ? why_ru[e] : why_en[e]);
        return;
    }

    if (vm_load_save(&menu_slots[menu_pick]) < 0)
        save_note(tr("jump failed", "переход не удался"));
    else
        save_note(tr("loaded", "загружено"));
    menu_on = 0;
}

static void asset_load(VN_IMG *dst, int id, int slot);

/* ---- экран галереи ----
   Показывает открытые сцены по одной во весь экран. Миниатюр нет
   намеренно: на 320x240 полноразмерный кадр и так размером с миниатюру,
   а отдельные уменьшенные копии съели бы место и видеопамять. */
static int  gal_on;
static int  gal_pick;
static int  gal_shown = -1;      /* какая картинка сейчас загружена */

static void gal_show(void)
{
    int n, i;

    if (gal_pick == gal_shown) return;      /* уже показана */

    n = gal_frame_count(gal_pick);
    if (n <= 0) return;

    if (n == 1 && gal_delay(gal_pick) == 0) {
        /* Обычный фон. */
        asset_load(&bg_img, gal_frame(gal_pick, 0), SLOT_BG);
        scene_frames = 0;
    } else {
        /* Анимированная сцена: пользуемся той же машинерией, что и в
           игре, — кадры в своих слотах видеопамяти и общий счётчик. */
        for (i = 0; i < n; i++)
            asset_load(&scene_img[i], gal_frame(gal_pick, i),
                       SLOT_SCENE0 + i);
        scene_frames = n;
        scene_delay  = gal_delay(gal_pick);
        if (scene_delay < 1) scene_delay = 8;
        scene_cur = scene_timer = 0;
        bg_img.loaded = 0;
    }
    gal_shown = gal_pick;
}

/* Переходит к следующей ОТКРЫТОЙ сцене в заданную сторону. */
static void gal_step(int dir)
{
    int n = gal_count_total(), i, k;

    for (i = 1; i <= n; i++) {
        k = (gal_pick + dir * i + n * (i + 1)) % n;
        if (gal_is_open(k)) {
            gal_pick = k;
            gal_show();
            return;
        }
    }
}

static void gal_open(void)
{
    int n = gal_count_total(), i;

    if (gal_count_open() == 0) {
        save_note(tr("gallery is empty", "галерея пуста"));
        return;
    }
    for (i = 0; i < n; i++)
        if (gal_is_open(i)) { gal_pick = i; break; }

    gal_on = 1;
    gal_shown = -1;
    gal_show();
}

static void gal_update(u_int pressed)
{
    if (pressed & PAD_LEFT)  gal_step(-1);
    if (pressed & PAD_RIGHT) gal_step(1);
    if (pressed & (PAD_CANCEL | PAD_SELECT)) {
        gal_on = 0;
        bg_img.loaded = 0;       /* картинку галереи с экрана убираем */
        scene_frames = 0;        /* и анимацию тоже */
        gal_shown = -1;
    }
}

static void gal_draw(void)
{
    /* Название до 39 байт плюс «256/256  » — в 48 не помещалось. */
    char line[64];

    /* Подпись снизу, чтобы не закрывать саму сцену. */
    box_draw(0, SCR_H - 24, SCR_W, 24, 8, 10, 34, 0, Z_BOX);
    box_draw(0, SCR_H - 24, SCR_W, 24, 8, 10, 34, 0, Z_BOX);

    sprintf(line, "%d/%d  %s", gal_pick + 1, gal_count_total(),
            gal_title(gal_pick));
    font_draw(line, -1, 8, SCR_H - 20, Z_TEXT, 240, 230, 190);
}

static void menu_update(u_int pressed)
{
    int n = card_slot_count();
    if (n > MENU_SLOTS) n = MENU_SLOTS;
    if (n < 1) n = 1;

    if (pressed & PAD_UP)   { menu_pick = (menu_pick + n - 1) % n; ui_se(0); }
    if (pressed & PAD_DOWN) { menu_pick = (menu_pick + 1) % n; ui_se(0); }
    if (pressed & PAD_CONFIRM) { ui_se(1); menu_confirm(); }
    if (pressed & (PAD_CANCEL | PAD_SELECT)) { ui_se(0); menu_on = 0; }
}

/* ---------------- пауза (Triangle), как в PSP-порте ---------------- */

#define PAUSE_ITEMS 7

static void pause_update(u_int pressed)
{
    if (pressed & PAD_UP) {
        pause_pick = (pause_pick + PAUSE_ITEMS - 1) % PAUSE_ITEMS;
        ui_se(0);
    }
    if (pressed & PAD_DOWN) {
        pause_pick = (pause_pick + 1) % PAUSE_ITEMS;
        ui_se(0);
    }
    if (pressed & (PAD_CANCEL | PAD_TRIANGLE)) {
        ui_se(0);
        pause_on = 0;
        return;
    }
    if (pressed & PAD_CONFIRM) {
        ui_se(1);
        switch (pause_pick) {
        case 0: pause_on = 0; break;                  /* продолжить */
        case 1: pause_on = 0; menu_open(1); break;    /* сохранить */
        case 2: pause_on = 0; menu_open(2); break;    /* загрузить */
        case 3: pause_on = 0; settings_open(); break; /* настройки */
        case 4: pause_on = 0; help_on = 1; break;     /* помощь */
        case 5: pause_on = 0; vm_restart_title(); break;
        case 6: pause_on = 0; quit_requested = 1; state = S_END; break;
        }
    }
}

static void pause_draw(void)
{
    static const char *en[PAUSE_ITEMS] = {
        "RESUME", "SAVE", "LOAD", "SETTINGS", "HELP", "MAIN MENU", "QUIT"
    };
    static const char *ru[PAUSE_ITEMS] = {
        "ПРОДОЛЖИТЬ", "СОХРАНИТЬ", "ЗАГРУЗИТЬ", "НАСТРОЙКИ",
        "ПОМОЩЬ", "ГЛАВНОЕ МЕНЮ", "ВЫХОД"
    };
    const char **items = settings_lang() ? ru : en;
    int i;

    for (i = 0; i < PAUSE_ITEMS; i++)
        if (i == pause_pick)
            box_draw(30, 69 + i * 20, 260, 19, 255, 189, 225, -1, Z_BOX);

    box_draw(22, 32, 276, 182, 255, 244, 250, -1, Z_BOX);
    box_draw(18, 28, 284, 190, 255, 189, 225, -1, Z_BOX);
    box_draw(0, 0, SCR_W, SCR_H, 18, 6, 14, 0, Z_BOX);
    box_draw(0, 0, SCR_W, SCR_H, 18, 6, 14, 0, Z_BOX);

    font_draw(settings_lang() ? "ПАУЗА" : "PAUSED",
              -1, 34, 40, Z_TEXT, 214, 51, 132);
    for (i = 0; i < PAUSE_ITEMS; i++) {
        int y = 72 + i * 20;
        font_draw(items[i], -1, 40, y, Z_TEXT,
                  i == pause_pick ? 90 : 60,
                  i == pause_pick ? 20 : 30,
                  i == pause_pick ? 60 : 45);
    }
}

/* ---------------- помощь по управлению ---------------- */

static void help_update(u_int pressed)
{
    if (pressed & (PAD_CANCEL | PAD_CONFIRM | PAD_TRIANGLE | PAD_START))
        help_on = 0;
}

static void help_draw(void)
{
    static const char *en[] = {
        "CONTROLS",
        "Cross    - confirm / next",
        "Circle   - back / auto",
        "Square   - skip text",
        "Triangle - pause menu",
        "Start/R1 - hide textbox",
        "Left/Right - page in menus",
        "Circle / Cross - close help",
    };
    static const char *ru[] = {
        "УПРАВЛЕНИЕ",
        "Крест      - подтвердить / далее",
        "Круг       - назад / авто",
        "Квадрат    - пропуск текста",
        "Треугольник - меню паузы",
        "Start/R1   - скрыть текст",
        "Влево/Вправо - страницы меню",
        "Круг / Крест - закрыть помощь",
    };
    const char **lines = settings_lang() ? ru : en;
    int i, n = 8;

    box_draw(16, 24, 288, 198, 255, 244, 250, -1, Z_BOX);
    box_draw(12, 20, 296, 206, 255, 189, 225, -1, Z_BOX);
    box_draw(0, 0, SCR_W, SCR_H, 18, 6, 14, 0, Z_BOX);
    box_draw(0, 0, SCR_W, SCR_H, 18, 6, 14, 0, Z_BOX);

    for (i = 0; i < n; i++)
        font_draw(lines[i], -1, 26, 34 + i * 22, Z_TEXT,
                  i == 0 ? 214 : 45, i == 0 ? 51 : 30, i == 0 ? 132 : 50);
}

/* Полноэкранный экран сохранения/загрузки в духе оригинального меню:
   затемнённая сцена, тёмно-вишнёвая панель, розовый заголовок и шесть
   строк. Раньше это было маленькое окно поверх титульного меню, поэтому
   пункты NEW GAME/LOAD/SETTINGS просвечивали и налезали на «4. EMPTY». */
static void menu_draw(void)
{
    char line[64];
    int i, y = 50, n = card_slot_count();
    if (n > MENU_SLOTS) n = MENU_SLOTS;

    /* Подсветка выбранной строки добавляется раньше панели: в этом
       движке добавленное позже рисуется ниже. */
    for (i = 0; i < n; i++) {
        if (i == menu_pick)
            box_draw(26, y - 3 + i * 25, 268, 21, 255, 189, 225, -1, Z_BOX);
    }

    /* Светлая панель как в оригинальном меню DDLC. Порядок важен:
       добавленное позже рисуется ниже, поэтому панель идёт после строк. */
    box_draw(18, 8, 284, 2, 226, 120, 158, -1, Z_BOX);
    box_draw(18, 230, 284, 2, 226, 120, 158, -1, Z_BOX);
    box_draw(18, 8, 2, 224, 226, 120, 158, -1, Z_BOX);
    box_draw(300, 8, 2, 224, 226, 120, 158, -1, Z_BOX);
    box_draw(0, 0, SCR_W, SCR_H, 252, 244, 250, -1, Z_BOX);

    font_draw(menu_on == 1 ? tr("SAVE", "СОХРАНИТЬ")
                           : tr("LOAD", "ЗАГРУЗИТЬ"),
              -1, 34, 20, Z_TEXT, 214, 51, 132);
    font_draw(tr("X SELECT   O BACK", "X ВЫБРАТЬ   O НАЗАД"),
              -1, 34, 202, Z_TEXT, 172, 112, 142);

    for (i = 0; i < n; i++) {
        int sel = (i == menu_pick);
        int ry = y + i * 25;

        sprintf(line, "%d.", i + 1);
        font_draw(line, -1, 34, ry, Z_TEXT,
                  sel ? 150 : 120, sel ? 20 : 70, sel ? 90 : 110);
        if (menu_used[i]) {
            u_int sec = menu_slots[i].playtime / 60;
            font_draw(menu_slots[i].title, -1, 64, ry, Z_TEXT,
                      sel ? 90 : 45, sel ? 10 : 25, sel ? 60 : 40);
            sprintf(line, "%d:%02d", (int)(sec / 60), (int)(sec % 60));
            font_draw(line, -1, 236, ry, Z_TEXT, 180, 40, 100);
        } else {
            font_draw(tr("EMPTY", "ПУСТО"), -1, 64, ry, Z_TEXT,
                      150, 150, 150);
        }
    }
}

/* ---------------------------------------------------------------- */
/* Ввод имени игрока: экранная клавиатура PS1                          */

#define NAME_MAX_CHARS 10

static char name_buf[40];
static int  name_chars;
static int  name_row, name_col;
static int  name_layout;          /* 0 — EN, 1 — RU */

static const char * const kb_en[48] = {
    "A","B","C","D","E","F","G","H",
    "I","J","K","L","M","N","O","P",
    "Q","R","S","T","U","V","W","X",
    "Y","Z","0","1","2","3","4","5",
    "6","7","8","9","-","_","SP","DEL",
    "OK","","","","","","","",
};

static const char * const kb_ru[48] = {
    "А","Б","В","Г","Д","Е","Ё","Ж",
    "З","И","Й","К","Л","М","Н","О",
    "П","Р","С","Т","У","Ф","Х","Ц",
    "Ч","Ш","Щ","Ъ","Ы","Ь","Э","Ю",
    "Я","0","1","2","3","4","5","6",
    "7","8","9","-","_","SP","DEL","OK",
};

static const char *name_cell(int r, int c)
{
    const char * const *k = name_layout ? kb_ru : kb_en;
    return k[r * 8 + c];
}

static int u8_count(const char *s)
{
    int n = 0;
    while (*s) {
        if (((unsigned char)*s & 0xC0) != 0x80) n++;
        s++;
    }
    return n;
}

static void name_backspace(void)
{
    char *p = name_buf + strlen(name_buf);
    if (p == name_buf) return;
    p--;
    while (p > name_buf && ((unsigned char)*p & 0xC0) == 0x80)
        p--;
    *p = 0;
    name_chars = u8_count(name_buf);
}

static void name_put(const char *s)
{
    int n = strlen(s);
    if (name_chars >= NAME_MAX_CHARS) return;
    if (strlen(name_buf) + n >= sizeof(name_buf)) return;
    strcat(name_buf, s);
    name_chars++;
}

static void name_confirm(void)
{
    if (!name_buf[0])
        strcpy(name_buf, settings_lang() ? "Игрок" : "Player");
    settings_set_player_name(name_buf);
    state = S_RUN;
}

static void name_start(void)
{
    const char *p = settings_player_name();
    strncpy(name_buf, p ? p : "", sizeof(name_buf) - 1);
    name_buf[sizeof(name_buf) - 1] = 0;
    name_chars = u8_count(name_buf);
    name_row = name_col = 0;
    name_layout = settings_lang();
    state = S_NAME;
}

static void name_draw(void)
{
    int r, c, x, y;
    const char *prompt = settings_lang() ? "ВВЕДИТЕ ИМЯ" : "ENTER YOUR NAME";

    /* Подсветка выбранной клавиши — до панели, иначе она окажется под ней. */
    box_draw(30 + name_col * 32, 72 + name_row * 21,
             30, 19, 150, 42, 82, -1, Z_BOX);

    /* Затемнение сцены и панель в том же стиле, что настройки. */
    box_draw(0, 0, SCR_W, SCR_H, 18, 6, 14, 0, Z_BOX);
    box_draw(0, 0, SCR_W, SCR_H, 18, 6, 14, 0, Z_BOX);
    box_draw(18, 8, 284, 2, 236, 120, 158, -1, Z_BOX);
    box_draw(18, 218, 284, 2, 236, 120, 158, -1, Z_BOX);
    box_draw(18, 8, 2, 212, 236, 120, 158, -1, Z_BOX);
    box_draw(300, 8, 2, 212, 236, 120, 158, -1, Z_BOX);
    box_draw(20, 10, 280, 206, 30, 12, 24, -1, Z_BOX);

    font_draw(prompt, -1, (SCR_W - font_strwidth(prompt)) / 2, 18,
              Z_TEXT, 255, 158, 190);

    /* Поле имени с мигающим курсором. */
    {
        char field[48];
        int w;
        strcpy(field, name_buf);
        if (((playtime >> 5) & 1) == 0)
            strcat(field, "_");
        w = font_strwidth(field);
        x = (SCR_W - w) / 2;
        box_draw(x - 6, 41, w + 12, 22, 12, 5, 10, -1, Z_BOX);
        font_draw(field, -1, x, 44, Z_TEXT, 255, 255, 255);
    }

    for (r = 0; r < 6; r++) {
        y = 74 + r * 21;
        for (c = 0; c < 8; c++) {
            const char *ch = name_cell(r, c);
            int w, sel = (r == name_row && c == name_col);
            x = 32 + c * 32;

            if (!*ch) continue;

            w = font_strwidth(ch);
            font_draw(ch, -1, x + (28 - w) / 2, y, Z_TEXT,
                      sel ? 255 : 225, sel ? 255 : 205, sel ? 255 : 215);
        }
    }

    font_draw(settings_lang() ? "TRIANGLE - РАСКЛАДКА   START - ГОТОВО"
                              : "TRIANGLE - LAYOUT   START - OK",
              -1, 24, 206, Z_TEXT, 206, 160, 176);
}

/* --- отладочный оверлей (Select) --- */
/* Имена нужны только оверлею. Держим потолок ниже общего лимита ассетов:
   1024 имени стоят 24 КБ памяти, дальше номера показываются как есть. */
#define DBG_NAMES_MAX 1024
#define DBG_NAME_LEN  24
#if !VN_RELEASE
/* В релизе оверлея нет, а значит не нужны ни таблица имён (24 КБ памяти),
   ни её чтение с диска при старте. */
static int    dbg_on;
static u_char dbg_names[DBG_NAMES_MAX * DBG_NAME_LEN];
static int    dbg_have_names;

static const char *dbg_name(int id)
{
    if (!dbg_have_names || id < 0 || id >= DBG_NAMES_MAX) return "?";
    return (const char *)(dbg_names + id * DBG_NAME_LEN);
}
#endif

/* --- сплэш-экран (юр. текст, титры) --- */
static const char *splash_text;
static int    splash_black;
static int    splash_left;         /* кадров до авто-перехода */
static int    splash_fade;         /* плавное появление/уход, 0..255 */
static int    splash_phase;        /* 0 = появляется, 1 = держится, 2 = уходит */

/* --- титульное меню --- */
#define MENU_MAX 8
static const char *menu_item[MENU_MAX];
static u_int  menu_target[MENU_MAX];
static int    menu_count, menu_sel;
static const char *menu_title;     /* строка-заголовок игры */

/* Читаем побайтово: MIPS не умеет невыровненный доступ к слову */
static u_int rd8 (u_int o) { return code[o]; }
static u_int rd16(u_int o) { return code[o] | (code[o+1] << 8); }
static u_int rd32(u_int o) {
    return code[o] | (code[o+1] << 8) | (code[o+2] << 16) | ((u_int)code[o+3] << 24);
}

static u_int str_len;           /* размер пула строк текущей главы */

/* Смещение за пределами пула даёт пустую строку, а не чтение чужой памяти. */
static const char *str_at(u_int off)
{
    return off < str_len ? strs + off : "";
}

/* Кэш картинок: и спрайты, и фоны. Смена выражения или возврат в ту же
   комнату не должна дёргать привод и останавливать музыку. Четыре записи
   — это одновременно три девушки плюс фон; больше в 2 МБ не влезает.
   Размер записи — с запасом на самый большой TIM (фон 320x240 8bpp). */
#define ART_CACHE_N 4
#define ART_CACHE_SZ (80 * 1024)
static u_char art_cache[ART_CACHE_N][ART_CACHE_SZ] __attribute__((aligned(4)));
static int  art_cache_id[ART_CACHE_N];
static u_int art_cache_use[ART_CACHE_N];
static u_int art_cache_clock;
static int  art_cache_ready;

static u_long *art_cache_get(int id)
{
    int i, victim;
    u_int oldest;

    if (!art_cache_ready) {
        for (i = 0; i < ART_CACHE_N; i++) {
            art_cache_id[i] = -1;
            art_cache_use[i] = 0;
        }
        art_cache_clock = 0;
        art_cache_ready = 1;
    }
    for (i = 0; i < ART_CACHE_N; i++) {
        if (art_cache_id[i] == id) {
            art_cache_use[i] = ++art_cache_clock;
            return (u_long *)art_cache[i];
        }
    }

    /* Вытесняем самую давнюю запись: кольцевой порядок выбрасывал фон
       ровно перед тем, как он снова понадобится. */
    victim = 0;
    oldest = art_cache_use[0];
    for (i = 1; i < ART_CACHE_N; i++) {
        if (art_cache_use[i] < oldest) {
            oldest = art_cache_use[i];
            victim = i;
        }
    }
    i = victim;
    if (!cd_pak_load(id, art_cache[i], ART_CACHE_SZ, NULL)) {
        art_cache_id[i] = -1;
        art_cache_use[i] = 0;
        return NULL;
    }
    art_cache_id[i] = id;
    art_cache_use[i] = ++art_cache_clock;
    return (u_long *)art_cache[i];
}

/* ---- предзагрузка следующей сцены ----
   Компилятор кладёт перед репликой список картинок, которые понадобятся
   после неё. Пока игрок читает, движок по одной подтягивает их в кэш:
   к смене сцены они уже в памяти, и экран не замирает. */
#define PF_MAX 6
static u_short pf_ids[PF_MAX];
static int     pf_n, pf_i;

static void pf_tick(void)
{
    if (pf_i >= pf_n)
        return;
    if (!cd_pak_ready()) {
        pf_i = pf_n;
        return;
    }
    (void)art_cache_get((int)pf_ids[pf_i++]);
}

static void asset_load(VN_IMG *dst, int id, int slot)
{
    char path[24];
    u_long *tim;

    /* Любая картинка идёт через общий кэш: и спрайт, и фон. Поэтому
       повторный показ той же комнаты или выражения лица не читает диск.
       В кэше лежит распакованный TIM — на экран он попадает сразу. */
    if (cd_pak_ready()) {
        tim = art_cache_get(id);
        if (tim) {
            img_load_to(dst, tim, slot);
            return;
        }
        LOG("vm: pak entry %d failed, trying file\n", id);
    }

    sprintf(path, "\\DATA\\ART\\A%04d.TIM;1", id);
    tim = cd_load(path, NULL);
    if (tim) img_load_to(dst, tim, slot);
}

/* ---------------------------------------------------------------- */

/*
 * Сценарий разрезан на главы CH00.VNS, CH01.VNS, ... — целиком он в 2 МБ
 * не помещается. В памяти живёт ровно одна глава; адрес перехода несёт
 * номер главы в старшем байте: (глава << 24) | смещение.
 */
static u_char *sbuf;            /* буфер под главу, даёт main.c */
static int     scap;
static u_char *sbuf2;           /* второй буфер: следующая глава */
static int     scap2;
static int     pf_chunk = -1;   /* номер главы, уже лежащей в sbuf2 */
static int     pf_len;          /* её длина на диске */
static int     chunk_count;

static u_int hdr32(const u_char *p)
{
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((u_int)p[3] << 24);
}

/* Пул строк лежит на диске «зашумлённым» потоком от xorshift32. Это не
   шифрование — снимается за пару минут, — но текст перестаёт вываливаться
   в strings и читаться случайным просмотром файла. Значение обязано
   совпадать со SCRAMBLE_SEED в tools/build_data.py. */
#define SCRAMBLE_SEED 0x5CA1AB1Eu

static void descramble(u_char *p, int n, u_int seed)
{
    u_int x = seed ? seed : 1;          /* ноль вырождает генератор */
    int i = 0;

    while (i < n) {
        u_int k;
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        k = x;
        p[i++] ^= (u_char)k;              if (i >= n) break;
        p[i++] ^= (u_char)(k >> 8);       if (i >= n) break;
        p[i++] ^= (u_char)(k >> 16);      if (i >= n) break;
        p[i++] ^= (u_char)(k >> 24);
    }
}

/*
 * Проверка заголовка главы и снятие шума с пула строк. Выполняется сразу
 * после чтения: и при обычной загрузке, и при предзагрузке в соседний
 * буфер. Второй раз расшифровывать нельзя — текст превратится в мусор.
 */
static int chunk_header(u_char *buf, int len, int n)
{
    u_int code_off, code_sz, str_off, str_sz;

    if (len < 24 || memcmp(buf, "VNS3", 4) != 0)
        return -1;
    code_off = hdr32(buf + 4);
    code_sz  = hdr32(buf + 8);
    str_off  = hdr32(buf + 12);
    str_sz   = hdr32(buf + 16);
    if (code_off > (u_int)len || code_sz > (u_int)len - code_off ||
        str_off > (u_int)len || str_sz > (u_int)len - str_off)
        return -1;
    descramble(buf + str_off, (int)str_sz, SCRAMBLE_SEED ^ (u_int)n);
    return 0;
}

/* Делает прочитанную главу текущей. */
static void chunk_use(u_char *buf, int n)
{
    int i;

    code_len    = hdr32(buf + 8);
    str_len     = hdr32(buf + 16);
    chunk_count = buf[22] | (buf[23] << 8);
    code        = buf + hdr32(buf + 4);
    strs        = (const char *)(buf + hdr32(buf + 12));
    cur_chunk   = n;
    pf_n = pf_i = 0;          /* очередь предзагрузки прошлой главы не нужна */

    /* Новая глава обязана начаться с пустой сцены. Спрайты прошлой главы
       иначе оставались в своих VRAM-слотах и могли висеть поверх новых
       персонажей — например, две Моники в одной сцене. */
    for (i = 0; i < CHAR_SLOTS; i++) {
        ch_on[i] = 0;
        ch_img[i].loaded = 0;
    }

    /* Все указатели вели в пул прошлой главы — он только что затёрт. */
    cur_text = NULL;
    cur_name = NULL;
    splash_text = NULL;
    quit_requested = 0;
    menu_title = NULL;
    menu_count = 0;
    ch_count = 0;
}

static int load_chunk(int n)
{
    char path[24];
    int  len;

    sprintf(path, "\\DATA\\SCR\\%s%02d.VNS;1", lang ? "RU" : "CH", n);
    if (!cd_load_to(path, sbuf, scap, &len)) {
        LOG("vm: chapter %d load failed\n", n);
        return -1;
    }
    if (chunk_header(sbuf, len, n) < 0) {
        LOG("vm: chapter %d header is broken\n", n);
        return -1;
    }
    chunk_use(sbuf, n);
    return 0;
}

/* Читает следующую главу во второй буфер, пока игрок читает реплику. */
static void prefetch_chunk(int n)
{
    char path[24];
    int  len;

    if (!sbuf2 || n < 0 || n >= chunk_count)
        return;
    sprintf(path, "\\DATA\\SCR\\%s%02d.VNS;1", lang ? "RU" : "CH", n);
    if (!cd_load_to(path, sbuf2, scap2, &len) ||
        chunk_header(sbuf2, len, n) < 0) {
        pf_chunk = -1;
        return;
    }
    pf_len = len;
    pf_chunk = n;
}

/* Меняет буферы местами: глава уже в памяти, диск не нужен. */
static int use_prefetched(int n)
{
    u_char *t;
    int     tc;

    if (pf_chunk != n)
        return 0;
    /* Страховка: буфер мог остаться от неудачного чтения. Если заголовок
       не тот, читаем главу обычным путём. */
    if (pf_len < 24 || memcmp(sbuf2, "VNS3", 4) != 0) {
        pf_chunk = -1;
        return 0;
    }
    t = sbuf;  sbuf = sbuf2;  sbuf2 = t;
    tc = scap; scap = scap2;  scap2 = tc;
    pf_chunk = -1;
    chunk_use(sbuf, n);
    return 1;
}

/*
 * Момент предзагрузки: код текущей главы подходит к концу, а игрок ещё
 * читает реплику. 12 КБ — это несколько экранов текста, времени хватает
 * даже на медленном приводе.
 */
static void chunk_prefetch_tick(void)
{
    if (!sbuf2 || cur_chunk < 0 || cur_chunk + 1 >= chunk_count)
        return;
    if (pf_i < pf_n)          /* сначала картинки текущей сцены */
        return;
    if (pf_chunk == cur_chunk + 1)
        return;
    if (pc < code_len && code_len - pc > 12000)
        return;
    prefetch_chunk(cur_chunk + 1);
}

void vm_set_language(int l)
{
    l = l ? 1 : 0;
    if (l != lang) {
        lang = l;
        cur_chunk = -1;        /* следующий load_chunk возьмёт другой каталог */
        pf_chunk = -1;         /* и предзагрузка на другом языке не годится */
    }
}

int vm_language(void) { return lang; }

/* Переход по адресу (глава << 24) | смещение */
static void vm_goto(u_int target)
{
    int   ch  = (int)(target >> 24);
    u_int off = target & 0xFFFFFFu;

    if (ch != cur_chunk &&
        (!use_prefetched(ch) && load_chunk(ch) < 0)) {
        state = S_END;
        return;
    }
    pc = off;
}

void vm_set_next_buffer(u_char *buf, int cap)
{
    sbuf2 = buf;
    scap2 = cap;
    pf_chunk = -1;
}

int vm_start(u_char *buf, int cap)
{
    int i;

    sbuf = buf;
    scap = cap;
    cur_chunk = -1;
    pf_chunk = -1;

    if (load_chunk(0) < 0)
        return -1;

    /* Таблица имён нужна только оверлею: нет файла — покажем номера. */
#if !VN_RELEASE
    dbg_have_names = cd_load_to("\\DATA\\SYS\\NAMES.DBG;1", dbg_names,
                                sizeof(dbg_names), NULL) ? 1 : 0;
#endif
    for (i = 0; i < CHAR_SLOTS; i++) dbg_ch_id[i] = -1;

    pc = 0;
    state = S_RUN;
    title_pc = 0;
    lang_restart = 0;

    bg_img.loaded = 0;
    scene_frames = 0;
    for (i = 0; i < CHAR_SLOTS; i++) { ch_img[i].loaded = 0; ch_on[i] = 0; }
    memset(flags, 0, sizeof(flags));
    cur_chapter = 0;
    playtime = 0;

    /* Слоты читаем один раз при старте. Дальше экран загрузки
       открывается мгновенно, без обращения к карте. */
    pause_on = help_on = 0;
    auto_on = skip_on = 0;
    auto_wait = skip_wait = 0;
    textbox_hidden = 0;
    cur_bgm_id = -1;
    cur_bgm_loop = 0;
    menu_refresh();
    return 0;
}

int vm_quit_requested(void) { return quit_requested; }

int vm_finished(void) { return state == S_END; }

/* Выполняем опкоды, пока не упрёмся в ожидание ввода/таймера */
static void vm_step(void)
{
    while (state == S_RUN) {
        int op;

        /* Код главы кончился — переходим к следующей. Обычно она уже
           прочитана в соседний буфер, тогда переключение мгновенное. */
        if (pc >= code_len) {
            if (cur_chunk + 1 < chunk_count &&
                (use_prefetched(cur_chunk + 1) ||
                 load_chunk(cur_chunk + 1) == 0)) {
                pc = 0;
                continue;
            }
            state = S_END;
            return;
        }

        op_pc = pc;
        op = rd8(pc);
        switch (op) {

        case OP_POEM:
            pc += 1;
            poem_start();
            break;

    case OP_END:
            state = S_END;
            return;

        case OP_PRELOAD: {
            /* Список не грузим сразу: это заморозило бы реплику. Просто
               запоминаем, а pf_tick подтянет картинки, пока игрок читает. */
            int n = rd8(pc + 1);
            pc += 2;
            pf_n = pf_i = 0;
            while (n-- > 0) {
                int id = (int)rd16(pc);
                pc += 2;
                if (pf_n < PF_MAX)
                    pf_ids[pf_n++] = (u_short)id;
            }
            break;
        }

        case OP_BG: {
            int bgid = (int)rd16(pc + 1);
            slide_cancel();            /* новый фон встаёт на место */
            dbg_scene_id = -1;
            /* Тот же фон уже на экране — не гоняем его в VRAM заново. */
            if (!bg_img.loaded || dbg_bg_id != bgid)
                asset_load(&bg_img, bgid, SLOT_BG);
            dbg_bg_id = bgid;
            scene_frames = 0;          /* обычный фон гасит анимацию сцены */
            /* Смена локации без затемнения — реплика прошлой сцены тоже
               не должна её пережить. */
            cur_text = NULL;
            cur_name = NULL;
            pc += 3;
            break;
        }

        case OP_SCENE: {
            /* scene: n кадров, задержка, затем n номеров ассетов.
               Все кадры грузятся заранее в свои слоты VRAM и потом
               крутятся без обращения к диску. */
            int n = rd8(pc + 1), i;
            slide_cancel();
            scene_delay = rd8(pc + 2);
            if (n > SCENE_FRAMES) n = SCENE_FRAMES;
            for (i = 0; i < n; i++)
                asset_load(&scene_img[i], (int)rd16(pc + 3 + i * 2),
                           SLOT_SCENE0 + i);
            dbg_scene_id = (int)rd16(pc + 3);
            dbg_bg_id = -1;
            scene_frames = n;
            scene_cur = 0;
            scene_timer = 0;
            cur_text = NULL;           /* как и обычный фон, сцена меняет план */
            cur_name = NULL;
            bg_img.loaded = 0;         /* сцена заменяет статический фон */
            pc += 3 + rd8(pc + 1) * 2;
            break;
        }

        case OP_CHAR: {
            /* Раскладка: слот(1) номер(2) x(2) y(2) = 8 байт.
               Признак «убрать» — 0xFFFF. */
            int slot = rd8(pc + 1);
            int id   = (int)rd16(pc + 2);
            if (slot < CHAR_SLOTS) {
                if (id == 0xFFFF) {
                    ch_on[slot] = 0;
                    dbg_ch_id[slot] = -1;
                } else {
                    /* То же выражение уже стоит в этом слоте: в VRAM оно
                       не менялось, повторная отправка ни к чему. */
                    if (!ch_on[slot] || dbg_ch_id[slot] != id)
                        asset_load(&ch_img[slot], id,
                                   char_vram_slot[slot]);
                    dbg_ch_id[slot] = id;
                    ch_x[slot] = (short)rd16(pc + 4);
                    ch_y[slot] = (short)rd16(pc + 6);
                    ch_on[slot] = 1;
                }
            }
            pc += 8;
            break;
        }

        case OP_NAME:
            cur_name = str_at(rd32(pc + 1));
            if (!*cur_name) cur_name = NULL;
            pc += 5;
            break;

        case OP_TEXT:
            cur_text   = str_at(rd32(pc + 1));
            text_total = font_count(cur_text);
            text_shown = 0;
            text_accum = 0;
            box_visible = 1;
            pc += 5;
            state = S_TEXT;
            return;

        case OP_CLEARBOX:
            cur_text = NULL; cur_name = NULL;
            pc += 1;
            break;

        case OP_WAIT:
            wait_left = rd16(pc + 1);
            pc += 3;
            state = S_WAIT;
            return;

        case OP_FADE: {
            int dir = rd8(pc + 1), sp = rd8(pc + 2);
            fade_target = (dir & 1) ? 255 : 0;
            fade_step   = sp ? sp : 8;

            /* Бит 1 — вести громкость музыки вместе с картинкой. Число
               кадров берём то же, что у затемнения, чтобы звук и
               изображение шли синхронно. */
            if (dir & 2) {
                int frames = 255 / fade_step;
                if (frames < 1) frames = 1;
                seq_fade_to((dir & 1) ? 0 : seq_base_volume(), frames);
            }

            pc += 3;
            state = S_FADE;
            return;
        }

        case OP_BGM: {
            int sub = rd8(pc + 1);
            if (sub == 0) {
                /* play <id> [loop|once] */
                int id = rd8(pc + 2);
                int loop = rd8(pc + 3);
                char path[24];
                sprintf(path, "\\DATA\\BGM\\M%03d.SEQ;1", id);
                /* Сначала SPU-поток, затем CD-аудио, XA, MIDI. */
                bgm_queue = -1;
                seq_stop();
                cur_bgm_id = id;
                cur_bgm_loop = loop;
                if (mvag_play(id, loop) >= 0) {
                    /* VAG пошёл, SEQ уже остановлен */
                } else if (mcd_play(id, loop) >= 0) {
                    seq_stop();
                } else if (mx_play(id, loop) < 0) {
                    seq_play(path, loop);
                } else {
                    seq_stop();
                }
                pc += 4;
            } else if (sub == 1) {
                bgm_queue = -1;
                cur_bgm_id = -1;
                mvag_stop();
                mcd_stop();
                mx_stop();
                seq_stop();
                pc += 2;
            } else if (sub == 2) {
                mvag_fade_out((int)rd16(pc + 2));
                mcd_fade_out((int)rd16(pc + 2));
                mx_fade_out((int)rd16(pc + 2));
                seq_fade_out((int)rd16(pc + 2));
                pc += 4;
            } else if (sub == 3) {
                mvag_fade_in((int)rd16(pc + 2));
                mcd_fade_in((int)rd16(pc + 2));
                mx_fade_in((int)rd16(pc + 2));
                seq_fade_in((int)rd16(pc + 2));
                pc += 4;
            } else if (sub == 4) {
                mvag_set_volume((int)rd8(pc + 2));
                mcd_set_volume((int)rd8(pc + 2));
                mx_set_volume((int)rd8(pc + 2));
                seq_set_volume((int)rd8(pc + 2));
                pc += 3;
            } else if (sub == 5) {
                /* queue <id> [loop|once] - старт после текущего трека. */
                bgm_queue = (int)rd8(pc + 2);
                bgm_queue_loop = (int)rd8(pc + 3);
                pc += 4;
            } else {
                LOG("vm: bad BGM subcommand %d\n", sub);
                pc += 2;
            }
            break;
        }

        case OP_CHAPTER:
            /* Отметка главы: движок запоминает, где находится, и это
               значение уходит в сохранение. На картинку не влияет. */
            cur_chapter = rd32(pc + 1);
            playtime = 0;
            pc += 5;
            break;

        case OP_GALLERY:
            /* Отмечаем сцену открытой. Запись на карту произойдёт только
               если это впервые — иначе пауза возникала бы на каждом
               повторном прохождении. */
            gal_unlock((int)rd16(pc + 1));
            pc += 3;
            break;

        case OP_FX: {
            int sub = rd8(pc + 1);

            if (sub == 0) {                    /* тряска */
                shake_power = rd8(pc + 2);
                shake_left  = rd8(pc + 3);
            } else if (sub == 1) {             /* вспышка */
                flash_r = rd8(pc + 2);
                flash_g = rd8(pc + 3);
                flash_b = rd8(pc + 4);
                flash_left = flash_max = rd8(pc + 5);
            } else if (sub == 2) {             /* тонирование */
                tint_r = rd8(pc + 2);
                tint_g = rd8(pc + 3);
                tint_b = rd8(pc + 4);
                tint_on = rd8(pc + 5);
            } else {                           /* сдвиг фона через чёрное */
                slide_dir   = rd8(pc + 2);
                slide_total = slide_left = rd8(pc + 3);
                /* Сдвиг ждёт своего конца, как fade out, который он
                   заменяет. Раньше сценарий шёл дальше сразу, и следующий
                   за ним bg успевал загрузиться и уехать вместо старого. */
                wait_left = slide_total;
                pc += 6;
                state = S_WAIT;
                return;
            }
            pc += 6;
            break;
        }

        case OP_VOICE:
            /* Реплика играет фоном: сценарий не ждёт её конца, иначе текст
               застыл бы. Следующая загрузка с диска оборвёт её сама. */
            voice_play((int)rd16(pc + 1));
            pc += 3;
            break;

        case OP_SE: {
            /* 0..127 - сэмплы BANK.VAB, 128.. - отдельный банк SFX.VAG.
               Звук играет на голосах, свободных от музыки. */
            int id = rd8(pc + 1);
            if (id == 0xFF)
                sfx_stop();
            else if (id >= 128)
                sfx_play(id, settings_sfx_vol());
            else
                seq_play_se(id, settings_sfx_vol());
            pc += 2;
            break;
        }

        case OP_CHOICE: {
            int n = rd8(pc + 1), i, k = 0;
            u_int p = pc + 2;
            /* Лишние/недоступные варианты пропускаем, но pc сдвигаем на
               ВСЕ: иначе он попал бы в середину таблицы. У варианта после
               цели идут байты условия: 0xFF — показывать всегда. */
            for (i = 0; i < n; i++) {
                int f = rd8(p + 8), v = rd8(p + 9);
                if (f == 0xFF || f >= MAX_FLAGS || flags[f] == v) {
                    if (k < MAX_CHOICES) {
                        ch_str[k]    = str_at(rd32(p));
                        ch_target[k] = rd32(p + 4);
                        k++;
                    }
                }
                p += 10;
            }
            ch_count = k;
            pc = p;
            if (!k) {                      /* нет доступных: идём дальше */
                break;
            }
            ch_sel   = 0;
            state = S_CHOICE;
            return;
        }

        case OP_JUMP:
            vm_goto(rd32(pc + 1));
            break;

        case OP_SET:
            if (rd8(pc + 1) < MAX_FLAGS) flags[rd8(pc + 1)] = rd8(pc + 2);
            pc += 3;
            break;

        case OP_IFJMP: {
            int f = rd8(pc + 1), v = rd8(pc + 2);
            u_int tgt = rd32(pc + 3);
            pc += 7;
            if (f < MAX_FLAGS && flags[f] == v) vm_goto(tgt);
            break;
        }

        case OP_IFGE:
        case OP_IFLT:
        case OP_IFNE: {
            int f = rd8(pc + 1), v = rd8(pc + 2);
            u_int tgt = rd32(pc + 3);
            int op = rd8(pc);
            int take = 0;
            if (f < MAX_FLAGS) {
                if (op == OP_IFGE)      take = flags[f] >= v;
                else if (op == OP_IFLT) take = flags[f] <  v;
                else                    take = flags[f] != v;
            }
            pc += 7;
            if (take) vm_goto(tgt);
            break;
        }

        case OP_INC: {
            int f = rd8(pc + 1);
            int d = (signed char)rd8(pc + 2);
            if (f < MAX_FLAGS) {
                int nv = (int)flags[f] + d;
                flags[f] = (u_char)(nv < 0 ? 0 : (nv > 255 ? 255 : nv));
            }
            pc += 3;
            break;
        }

        case OP_STR: {
            char path[24];
            int  id      = rd8(pc + 1);
            int  ticks   = rd8(pc + 2);
            int  nframes = rd16(pc + 3);
            int  skip    = rd8(pc + 5);
            pc += 6;

            /* Ролик проигрывается синхронно: для новеллы это нормально,
               параллельно всё равно ничего не происходит. */
            sprintf(path, "\\DATA\\STR\\V%03d.STR;1", id);
            str_play(path, nframes, ticks, skip);
#if !VN_RELEASE
            /* Отчёт ролика — сразу на экран, на десять секунд: если видео
               не пошло на железе, его можно просто сфотографировать. */
            save_note(str_last_report());
            save_msg_left = 600;
#endif

            /* Видео затёрло кадровые буферы, а текстуры фона и персонажей
               лежат выше по VRAM и уцелели — сцена восстановится сама
               на ближайшей перерисовке. Экран пока чёрный. */
            fade_level = 255;
            fade_target = 255;
            break;
        }

        case OP_BOX:
            box_visible = rd8(pc + 1);
            pc += 2;
            break;

        case OP_SPLASH_BLACK:
        case OP_SPLASH:
            splash_black = (op == OP_SPLASH_BLACK);
            /* splash <строка> <кадров держать>. Появление/уход — по 16 кадров. */
            splash_text = str_at(rd32(pc + 1));
            splash_left = rd16(pc + 5);
            pc += 7;
            splash_fade  = 255;        /* стартуем с чёрного */
            splash_phase = 0;
            state = S_SPLASH;
            return;

        case OP_MENU: {
            /* menu <заголовок> <N> { <строка> <метка> } */
            int n, i;
            u_int p;
            menu_title = str_at(rd32(pc + 1));
            if (!*menu_title) menu_title = NULL;
            n = rd8(pc + 5);
            p = pc + 6;
            menu_count = 0;
            for (i = 0; i < n; i++) {          /* лишние пропускаем, см. CHOICE */
                if (menu_count < MENU_MAX) {
                    menu_item[menu_count]   = str_at(rd32(p));
                    menu_target[menu_count] = rd32(p + 4);
                    menu_count++;
                }
                p += 8;
            }
            if (!menu_count) {
                pc = p;
                break;
            }
            menu_sel   = 0;
            pc = p;
            state = S_MENU;
            return;
        }

        case OP_TITLE:
            /* Запоминаем адрес титульного меню: на него возвращаемся
               после смены языка, чтобы перечитать главу из другого
               каталога. */
            title_pc = ((u_int)cur_chunk << 24) | pc;
            pc += 5;               /* опкод + магия TITL */
            break;

        case OP_NAMEINPUT:
            pc += 1;
            name_start();
            return;

        case OP_QUIT:
            quit_requested = 1;
            state = S_END;
            break;

        default:
            LOG("vm: bad opcode %d at %d\n", op, (int)pc);
            state = S_END;
            return;
        }
    }
}

/* Продвигает экранные эффекты. Вызывается каждый кадр независимо от
   состояния сценария: иначе тряска замирала бы на время реплики. */
static void fx_tick(void)
{
    if (shake_left > 0) {
        shake_left--;
        gfx_shake(shake_rand(shake_power), shake_rand(shake_power));
        if (shake_left == 0) gfx_shake(0, 0);   /* вернуть на место */
    }
    if (flash_left > 0) flash_left--;

    if (slide_left > 0) {
        int t = slide_total - slide_left;    /* сколько прошло */
        int d = SCR_W * t / slide_total;

        slide_left--;
        switch (slide_dir) {
        case 0: bg_off_x = -d; break;        /* уезжает влево */
        case 1: bg_off_x =  d; break;
        case 2: bg_off_y = -SCR_H * t / slide_total; break;
        default: bg_off_y = SCR_H * t / slide_total; break;
        }
        if (slide_left == 0) {
            /* Доехали: фон целиком за краем. Убираем его совсем и только
               потом сбрасываем смещение — иначе старый фон на миг
               возвращался на место до загрузки нового. */
            bg_img.loaded = 0;
            scene_frames = 0;
            bg_off_x = bg_off_y = 0;
        }
    }
}

/* Звук интерфейса: 1 — выбор, 0 — наведение. */
int  vm_get_flag(int i) { return (i >= 0 && i < MAX_FLAGS) ? flags[i] : 0; }
void vm_set_flag(int i, int v) { if (i >= 0 && i < MAX_FLAGS) flags[i] = (u_char)v; }

void ui_se(int select)
{
    int idx = select ? cfg_sfx_select : cfg_sfx_hover;
    if (idx >= 0)
        seq_play_se(idx, settings_sfx_vol());
}

/* ---------------- файловый менеджер (L1+R1) ---------------- */

#define FM_FILES 4
#define FM_FLAG_BASE 40

static int fm_on, fm_sel;
static const char *fm_name[FM_FILES] = {
    "sayori.chr", "natsuki.chr", "yuri.chr", "monika.chr"
};

static int fm_mode;      /* 0 — список, 1 — подтверждение */
static int fm_yes;       /* выбран ответ в подтверждении */
static u_int fm_msg_t;   /* когда показано последнее сообщение */
static char fm_msg[32];

static void fm_update(u_int pressed)
{
    if (fm_mode == 1) {
        if (pressed & (PAD_LEFT | PAD_RIGHT)) {
            fm_yes = !fm_yes;
            ui_se(0);
        }
        if (pressed & PAD_CONFIRM) {
            ui_se(1);
            if (fm_yes) {
                flags[FM_FLAG_BASE + fm_sel] = 1;
                sprintf(fm_msg, tr("%s deleted.", "%s удалён."),
                        fm_name[fm_sel]);
                fm_msg_t = playtime;
                settings_save();
            }
            fm_mode = 0;
        }
        if (pressed & (PAD_CANCEL | PAD_SELECT))
            fm_mode = 0;
        return;
    }

    if (pressed & PAD_UP) {
        fm_sel = (fm_sel + FM_FILES - 1) % FM_FILES;
        ui_se(0);
    }
    if (pressed & PAD_DOWN) {
        fm_sel = (fm_sel + 1) % FM_FILES;
        ui_se(0);
    }

    if (pressed & PAD_CONFIRM) {
        ui_se(1);
        if (flags[FM_FLAG_BASE + fm_sel]) {
            strcpy(fm_msg, tr("File already deleted.", "Файл уже удалён."));
            fm_msg_t = playtime;
        } else {
            fm_mode = 1;
            fm_yes = 0;               /* по умолчанию «нет» */
        }
    }
    if (pressed & (PAD_CANCEL | PAD_SELECT | PAD_START))
        fm_on = 0;
}

static void fm_draw(void)
{
    int i, y = 62;

    /* своё окно: тёмный фон и заголовок */
    box_draw(0, 0, SCR_W, SCR_H, 18, 14, 24, -1, Z_BG);
    box_draw(0, 0, SCR_W, 26, 62, 32, 54, -1, Z_BG - 1);
    {
        const char *hdr = tr("CHARACTER FILES", "ФАЙЛЫ ПЕРСОНАЖЕЙ");
        font_draw(hdr, -1, (SCR_W - font_strwidth(hdr)) / 2, 6,
                  Z_TEXT, 255, 205, 225);
    }

    if (fm_mode == 1) {
        char line[64];
        const char *del_hdr = tr("DELETE FILE", "УДАЛИТЬ ФАЙЛ");
        box_draw(24, 70, 272, 100, 40, 30, 52, -1, Z_BG - 1);
        font_draw(del_hdr, -1,
                  (SCR_W - font_strwidth(del_hdr)) / 2, 82,
                  Z_TEXT, 255, 205, 225);
        sprintf(line, tr("Delete %s?", "Удалить %s?"), fm_name[fm_sel]);
        font_draw(line, -1, (SCR_W - font_strwidth(line)) / 2, 108,
                  Z_TEXT, 245, 245, 245);

        /* кнопки NO / YES */
        box_draw(60, 134, 70, 24, fm_yes ? 40 : 200,
                 fm_yes ? 30 : 70, fm_yes ? 50 : 110, -1, Z_BOX);
        box_draw(190, 134, 70, 24, fm_yes ? 200 : 40,
                 fm_yes ? 70 : 30, fm_yes ? 110 : 50, -1, Z_BOX);
        font_draw(tr("NO", "НЕТ"),
                  -1, 60 + (70 - font_strwidth(tr("NO", "НЕТ"))) / 2, 140,
                  Z_TEXT, 245, 245, 245);
        font_draw(tr("YES", "ДА"),
                  -1, 190 + (70 - font_strwidth(tr("YES", "ДА"))) / 2, 140,
                  Z_TEXT, 245, 245, 245);
        {
            const char *h1 = tr("LEFT/RIGHT - CHOOSE", "ВЛЕВО/ВПРАВО - ВЫБОР");
            const char *h2 = tr("A - CONFIRM   B - CANCEL", "A - ДА   B - ОТМЕНА");
            font_draw(h1, -1, (SCR_W - font_strwidth(h1)) / 2, 184,
                      Z_TEXT, 185, 185, 205);
            font_draw(h2, -1, (SCR_W - font_strwidth(h2)) / 2, 202,
                      Z_TEXT, 185, 185, 205);
        }
        return;
    }

    for (i = 0; i < FM_FILES; i++) {
        int del = flags[FM_FLAG_BASE + i] != 0;
        if (i == fm_sel) {
            box_draw(18, y - 4, 284, 24, 70, 40, 80, -1, Z_BOX);
            font_draw(">", -1, 24, y, Z_TEXT, 255, 220, 120);
        }
        font_draw(fm_name[i], -1, 40, y, Z_TEXT,
                  del ? 120 : 245, del ? 120 : 245, del ? 120 : 245);
        {
            const char *st = del ? tr("DELETED", "УДАЛЁН")
                                 : tr("OK", "ЕСТЬ");
            font_draw(st, -1, 294 - font_strwidth(st), y, Z_TEXT,
                      del ? 255 : 150, del ? 120 : 255, del ? 120 : 150);
        }
        y += 26;
    }

    if (fm_msg[0] && playtime - fm_msg_t < 120)
        font_draw(fm_msg, -1, 24, 172, Z_TEXT, 255, 220, 160);

    font_draw("A - DELETE   B - CLOSE", -1,
              (SCR_W - font_strwidth("X - DELETE   TRIANGLE - CLOSE")) / 2,
              206, Z_TEXT, 185, 185, 205);
}

/* ---------------- мини-игра стихов ---------------- */
/* ---------------- мини-игра стихов ---------------- */

#define POEM_SLOTS 10
#define POEM_PICKS 20
#define POEM_MAX   160

static u_char poem_buf[8192] __attribute__((aligned(4)));
static int    poem_count = -1;
static int    poem_slot[POEM_SLOTS];
static u_char poem_used[POEM_MAX];
static int    poem_cur, poem_picks, poem_s, poem_n, poem_y;
static u_int  poem_rng;

static u_int poem_rand(void)
{
    poem_rng ^= poem_rng << 13;
    poem_rng ^= poem_rng >> 17;
    poem_rng ^= poem_rng << 5;
    return poem_rng;
}

static const char *poem_word(int i)
{
    return (const char *)(poem_buf + 2 + i * 27);
}

static int poem_appeal(int i, int k)
{
    return poem_buf[2 + i * 27 + 24 + k];
}

static int poem_load(void)
{
    int len;

    if (poem_count >= 0)
        return poem_count > 0;
    poem_count = 0;
    if (!cd_load_to(settings_lang() ? "\\DATA\\SYS\\POEM_RU.BIN;1"
                                    : "\\DATA\\SYS\\POEM.BIN;1",
                    poem_buf, sizeof(poem_buf), &len))
        return 0;
    if (len < 2)
        return 0;
    poem_count = poem_buf[0] | (poem_buf[1] << 8);
    if (poem_count > POEM_MAX)
        poem_count = POEM_MAX;
    if (2 + poem_count * 27 > len)
        poem_count = (len - 2) / 27;
    return poem_count > 0;
}

static int poem_new_word(void)
{
    int i, guard = 0;

    do {
        i = (int)(poem_rand() % (u_int)poem_count);
    } while (poem_used[i] && ++guard < 500);
    poem_used[i] = 1;
    return i;
}

static void poem_start(void)
{
    int i;

    if (!poem_load()) {
        LOG("poem: нет POEM.BIN\n");
        return;
    }
    for (i = 0; i < poem_count; i++)
        poem_used[i] = 0;
    poem_cur = poem_picks = poem_s = poem_n = poem_y = 0;
    poem_rng = 0x9E3779B9u ^ (u_int)playtime;
    for (i = 0; i < POEM_SLOTS; i++)
        poem_slot[i] = poem_new_word();
    cur_text = NULL;
    cur_name = NULL;
    state = S_POEM;
}

static void poem_draw(void)
{
    char line[32];
    int i, x, y;

    sprintf(line, "%d/%d", poem_picks, POEM_PICKS);
    font_draw(line, -1, SCR_W - 12 - font_strwidth(line), 10, Z_TEXT,
              40, 30, 35);

    stickers_draw((u_int)playtime);

    for (i = 0; i < POEM_SLOTS; i++) {
        x = 22 + (i % 2) * 150;
        y = 24 + (i / 2) * 24;
        if (i == poem_cur)
            box_draw(x - 8, y - 4, 142, 22, 255, 168, 210, -1, Z_BOX);
        font_draw(poem_word(poem_slot[i]), -1, x, y, Z_TEXT, 35, 25, 30);
    }
}

/* Запускает отложенный трек, когда музыка доиграла. */
static void bgm_queue_tick(void)
{
    if (bgm_queue < 0)
        return;
    if (mvag_playing() || mcd_playing() || mx_playing() || seq_playing())
        return;
    {
        int id = bgm_queue, loop = bgm_queue_loop;
        bgm_queue = -1;
        cur_bgm_id = id;
        cur_bgm_loop = loop;
        mvag_play(id, loop);
    }
}

void vm_update(void)
{
    playtime++;
    fx_tick();
    bgm_queue_tick();
    u_int pressed = pad_pressed();
    int   confirm = pressed & PAD_CONFIRM;

    if (save_msg_left > 0) save_msg_left--;

    if (help_on) {
        help_update(pressed);
        return;
    }
    if (pause_on) {
        pause_update(pressed);
        return;
    }

    /* Пока открыт экран сохранений, он забирает ввод целиком: иначе
       крестик пролистывал бы реплики за спиной у меню. */
    /* Галерея забирает ввод целиком, как и экран сохранений. */
    if (gal_on) {
        gal_update(pressed);
        return;
    }

    /* Экран настроек забирает ввод так же, как галерея и сохранения. */
    if (settings_active()) {
        settings_update(pressed);
        if (!settings_active() && settings_take_lang_change())
            vm_restart_title();
        return;
    }

    if (menu_on) {
        menu_update(pressed);
        return;
    }

    /* L1+R1 — файловый менеджер персонажей. */
    if ((pressed & (PAD_L1 | PAD_R1)) == (PAD_L1 | PAD_R1)) {
        fm_on = !fm_on;
        return;
    }
    if (fm_on) {
        fm_update(pressed);
        return;
    }

#if !VN_RELEASE
    if (pressed & PAD_SELECT) dbg_on = !dbg_on;
#endif   /* Select — оверлей */

    /* PSP-раскладка: Triangle — пауза, Circle — авто, Square — пропуск,
       Start — скрыть/показать текстовое окно. */
    if (state == S_TEXT || state == S_RUN || state == S_CHOICE ||
        state == S_WAIT) {
        if (pressed & PAD_TRIANGLE) {
            ui_se(0);
            pause_on = 1;
            pause_pick = 0;
            auto_on = skip_on = 0;
            auto_wait = skip_wait = 0;
            return;
        }
        if (pressed & PAD_CANCEL) {
            ui_se(0);
            auto_on = !auto_on;
            skip_on = 0;
            auto_wait = skip_wait = 0;
            return;
        }
        if (pressed & PAD_SQUARE) {
            ui_se(0);
            skip_on = !skip_on;
            auto_on = 0;
            auto_wait = skip_wait = 0;
            return;
        }
        if (pressed & (PAD_START | PAD_R1)) {
            ui_se(0);
            textbox_hidden = !textbox_hidden;
            return;
        }
    }

    switch (state) {

    case S_NAME: {
        const char *cell;
        if (pressed & PAD_START) { ui_se(1); name_confirm(); return; }
        if (pressed & PAD_UP)    { name_row = (name_row + 5) % 6; ui_se(0); }
        if (pressed & PAD_DOWN)  { name_row = (name_row + 1) % 6; ui_se(0); }
        if (pressed & PAD_LEFT)  { name_col = (name_col + 7) % 8; ui_se(0); }
        if (pressed & PAD_RIGHT) { name_col = (name_col + 1) % 8; ui_se(0); }
        if (pressed & (PAD_L1 | PAD_R1 | PAD_TRIANGLE)) {
            name_layout ^= 1;
            name_row = name_col = 0;
            ui_se(0);
        }
        cell = name_cell(name_row, name_col);
        if (confirm) {
            if (!strcmp(cell, "OK")) {
                ui_se(1);
                name_confirm();
            } else if (!strcmp(cell, "DEL")) {
                name_backspace();
                ui_se(1);
            } else if (!strcmp(cell, "SP")) {
                name_put(" ");
                ui_se(1);
            } else if (*cell) {
                name_put(cell);
                ui_se(1);
            }
        } else if (pressed & PAD_CANCEL) {
            if (name_buf[0]) {
                name_backspace();
                ui_se(0);
            } else {
                vm_restart_title();
            }
        }
        return;
    }

    case S_RUN:
        break;

    case S_TEXT:
        if (skip_on) {
            text_shown = text_total;
            if (++skip_wait >= 8) {
                skip_wait = 0;
                state = S_RUN;
            }
            break;
        }
        if (text_shown < text_total) {
            text_accum += settings_text_q8();
            text_shown += text_accum >> 8;      /* целые символы наружу */
            text_accum &= 0xFF;                 /* дробный остаток копится */
            if (text_shown > text_total) text_shown = text_total;
            if (confirm) { text_shown = text_total; auto_wait = 0; }
        } else if (confirm) {
            auto_wait = 0;
            state = S_RUN;
        } else if (auto_on) {
            if (++auto_wait >= 90) {
                auto_wait = 0;
                state = S_RUN;
            }
        }
        break;

    case S_WAIT:
        if (skip_on) wait_left = 1;
        if (--wait_left <= 0 || confirm) state = S_RUN;
        break;

    case S_FADE:
        if (skip_on) fade_level = fade_target;
        if (fade_level < fade_target) {
            fade_level += fade_step;
            if (fade_level >= fade_target) { fade_level = fade_target; state = S_RUN; }
        } else if (fade_level > fade_target) {
            fade_level -= fade_step;
            if (fade_level <= fade_target) { fade_level = fade_target; state = S_RUN; }
        } else {
            state = S_RUN;
        }
        /* Экран стал полностью чёрным — гасим реплику вместе с картинкой.
           Иначе старый текст переживает затемнение и потом проявляется уже
           поверх НОВОГО фона: зритель видит прошлую реплику в новой сцене.
           Момент выбран так, что смена невидима — экран и так чёрный. */
        if (state == S_RUN && fade_level >= 255) {
            cur_text = NULL;
            cur_name = NULL;
        }
        break;

    case S_CHOICE:
        /* Авточтение и пропуск не должны «застревать» на выборе. */
        auto_on = skip_on = 0;
        auto_wait = skip_wait = 0;
        if (pressed & PAD_UP)   { ch_sel = (ch_sel + ch_count - 1) % ch_count; ui_se(0); }
        if (pressed & PAD_DOWN) { ch_sel = (ch_sel + 1) % ch_count; ui_se(0); }
        if (confirm) { ui_se(1); state = S_RUN; vm_goto(ch_target[ch_sel]); }
        break;

    case S_SPLASH:
        /* фаза 0: проявляемся; 1: держимся splash_left кадров; 2: гаснем.
           Крестик/Start перескакивает сразу к затуханию. */
        if (splash_phase == 0) {
            splash_fade -= 16;
            if (splash_fade <= 0) { splash_fade = 0; splash_phase = 1; }
            if (confirm) splash_phase = 2;
        } else if (splash_phase == 1) {
            if (--splash_left <= 0 || confirm) splash_phase = 2;
        } else {
            splash_fade += 16;
            if (splash_fade >= 255) { splash_fade = 255; state = S_RUN; }
        }
        break;

    case S_MENU:
        auto_on = skip_on = 0;
        auto_wait = skip_wait = 0;
        if (menu_count > 1) {
            if (pressed & PAD_UP)   { menu_sel = (menu_sel + menu_count - 1) % menu_count; ui_se(0); }
            if (pressed & PAD_DOWN) { menu_sel = (menu_sel + 1) % menu_count; ui_se(0); }
        }
        if (confirm) {
            ui_se(1);
            /* Особая цель: пункт «Загрузить» открывает экран сохранений,
               а не прыгает по метке. Титульное меню при этом остаётся на
               экране — если игрок передумает, он вернётся к нему. */
            if (menu_target[menu_sel] == 0xFFFFFFFFu) {
                menu_open(2);
            } else if (menu_target[menu_sel] == 0xFFFFFFFEu) {
                gal_open();
            } else if (menu_target[menu_sel] == 0xFFFFFFFDu) {
                settings_open();
            } else if (menu_target[menu_sel] == 0xFFFFFFFCu) {
                help_on = 1;
            } else {
                state = S_RUN;
                vm_goto(menu_target[menu_sel]);
            }
        }
        break;

    case S_POEM:
        auto_on = skip_on = 0;
        auto_wait = skip_wait = 0;
        /* Игрок выбирает слова — самое время подтянуть картинки того,
           что ждёт после мини-игры (обычно начало следующей главы). */
        if (!pressed) {
            pf_tick();
            chunk_prefetch_tick();
        }
        if (pressed & PAD_LEFT && (poem_cur & 1)) { poem_cur--; ui_se(0); }
        if (pressed & PAD_RIGHT && !(poem_cur & 1) && poem_cur + 1 < POEM_SLOTS) { poem_cur++; ui_se(0); }
        if (pressed & PAD_UP && poem_cur >= 2) { poem_cur -= 2; ui_se(0); }
        if (pressed & PAD_DOWN && poem_cur + 2 < POEM_SLOTS) { poem_cur += 2; ui_se(0); }
        if (confirm) {
            ui_se(1);
            int w = poem_slot[poem_cur];
            poem_s += poem_appeal(w, 0);
            poem_n += poem_appeal(w, 1);
            poem_y += poem_appeal(w, 2);
            if (poem_appeal(w, 0) >= 3) stickers_hop(0, (u_int)playtime);
            if (poem_appeal(w, 1) >= 3) stickers_hop(1, (u_int)playtime);
            if (poem_appeal(w, 2) >= 3) stickers_hop(2, (u_int)playtime);
            poem_picks++;
            if (poem_picks >= POEM_PICKS) {
                flags[32] = poem_s > 255 ? 255 : (u_char)poem_s;
                flags[33] = poem_n > 255 ? 255 : (u_char)poem_n;
                flags[34] = poem_y > 255 ? 255 : (u_char)poem_y;
                flags[35] = (poem_s >= poem_n && poem_s >= poem_y) ? 0 :
                            (poem_n >= poem_y ? 1 : 2);
                /* Уровни для сцен обсуждения: 0 плохо, 1 средне, 2 хорошо.
                   Пороги как POEM_DISLIKE_THRESHOLD=29 / LIKE=45. */
                flags[36] = poem_s < 29 ? 0 : (poem_s > 45 ? 2 : 1);
                flags[37] = poem_n < 29 ? 0 : (poem_n > 45 ? 2 : 1);
                flags[38] = poem_y < 29 ? 0 : (poem_y > 45 ? 2 : 1);

                /* ---- Act 2: учёт по номеру стиха (порт poemwinner[],
                   X_poemappeal[] и X_appeal). Флаги:
                     210..212  poemwinner[0..2] (0 sayori, 1 natsuki, 2 yuri)
                     213..221  s/n/y_poemappeal[0..2]; 0 = ровно,
                               1 = понравилось, 255 = не понравилось
                                (сырое значение хранится как 255/0/1, чтобы
                                 неинициализированный флаг 0 значил «ровно»)
                     222..224  s/n/y_appeal (сколько стихов понравилось)
                     225       текущий слот стиха 0..2                    */
                {
                    int slot = flags[225];
                    int g;
                    if (slot > 2) slot = 0;
                    flags[210 + slot] = flags[35];

                    if (flags[222 + flags[35]] < 255)
                        flags[222 + flags[35]]++;

                    for (g = 0; g < 3; g++) {
                        int total = g == 0 ? poem_s : (g == 1 ? poem_n : poem_y);
                        int f = 213 + g * 3 + slot;
                        if (total < 29)       flags[f] = 255;  /* -1 */
                        else if (total > 45)  flags[f] = 1;    /* +1 */
                        /* иначе оставляем как есть: 0 = ровно */
                    }
                    /* Победитель всегда получает +1 в poemappeal[slot]. */
                    flags[213 + flags[35] * 3 + slot] = 1;
                    flags[225] = (slot + 1) % 3;
                }
                state = S_RUN;
            } else {
                poem_slot[poem_cur] = poem_new_word();
            }
        }
        return;

    case S_END:
        return;
    }

    /* Пока реплика дочитана и игрок думает (или идёт затемнение),
       подтягиваем картинки следующей сцены и следующую главу.
       В авто пауза между репликами тоже достаточная; пропуск — нет. */
    if (state == S_FADE ||
        (state == S_TEXT && text_shown >= text_total && !skip_on)) {
        pf_tick();
        chunk_prefetch_tick();
    }

    vm_step();
}

/* ---------------------------------------------------------------- */

/* Вспышка и тонирование — по одному прямоугольнику поверх картинки.
   Рисуются под текстом, чтобы реплику не заливало цветом. */
static int   glitch_left;
static u_int glitch_seed;

static void fx_draw(void)
{
    if (glitch_left > 0) {
        int k;
        glitch_left--;
        for (k = 0; k < 4; k++) {
            int y, h;
            glitch_seed ^= glitch_seed << 13;
            glitch_seed ^= glitch_seed >> 17;
            glitch_seed ^= glitch_seed << 5;
            y = (int)(glitch_seed % (u_int)SCR_H);
            h = 1 + (int)((glitch_seed >> 8) % 3);
            box_draw(0, y, SCR_W, h,
                     (k & 1) ? 255 : 20, (k & 1) ? 80 : 20,
                     (k & 1) ? 140 : 40, 0, Z_BOX + 1);
        }
    }

    if (tint_on)
        box_draw(0, 0, SCR_W, SCR_H, tint_r, tint_g, tint_b, 0, Z_BOX + 1);

    if (flash_left > 0) {
        /* Гаснет к концу: чем меньше осталось, тем прозрачнее. Двойной
           проход в начале даёт плотную вспышку. */
        int n = (flash_left * 2 > flash_max) ? 2 : 1;
        int k;
        for (k = 0; k < n; k++)
            box_draw(0, 0, SCR_W, SCR_H, flash_r, flash_g, flash_b,
                     0, Z_BOX + 1);
    }
}

static int blink;

/* Отладочный оверлей: что сейчас загружено и где мы в сценарии.
   Рисуется на слое Z_DEBUG, то есть поверх затемнения тоже. */
#if !VN_RELEASE
static void dbg_draw(void)
{
    static const char *st_name[] = {
        "RUN", "TEXT", "WAIT", "FADE", "CHOICE", "END", "SPLASH", "MENU"
    };
    char line[64];
    int i, y = 4;

    if (dbg_scene_id >= 0)
        sprintf(line, "SCENE %s x%d k%d", dbg_name(dbg_scene_id),
                scene_frames, scene_cur);
    else
        sprintf(line, "BG %s", dbg_bg_id >= 0 ? dbg_name(dbg_bg_id) : "-");
    font_draw(line, -1, 4, y, Z_DEBUG, 120, 255, 140);
    y += 18;

    for (i = 0; i < CHAR_SLOTS; i++) {
        if (dbg_ch_id[i] < 0) continue;
        sprintf(line, "C%d %s %s%d,%d", i, dbg_name(dbg_ch_id[i]),
                ch_on[i] ? "" : "(off) ", ch_x[i], ch_y[i]);
        font_draw(line, -1, 4, y, Z_DEBUG, 255, 220, 120);
        y += 18;
    }

    sprintf(line, "gl%d pc%d %s%s", cur_chunk, (int)pc,
            st_name[state < 8 ? state : 0], seq_playing() ? " mus" : "");
    font_draw(line, -1, 4, y, Z_DEBUG, 160, 200, 255);
    y += 18;


    /* Сообщение сохранения: на консоли терминала нет, а знать результат
       надо сразу. Держится три секунды. */
    if (save_msg_left > 0) {
        font_draw(save_msg, -1, 4, y, Z_DEBUG, 255, 255, 140);
        y += 18;
    }

    /* Итог последнего ролика прямо на экране: TTY доступен не везде,
       а оверлей видно и в эмуляторе, и на живой консоли. */
    if (str_last_report()[0])
        font_draw(str_last_report(), -1, 4, y, Z_DEBUG, 255, 170, 170);

    /* Подложка добавляется ПОСЛЕДНЕЙ, хотя лежит снизу: в одном слое
       ordering table примитивы обрабатываются в обратном порядке
       добавления. Раньше она шла первой и потому рисовалась поверх
       текста, гася его наполовину. Два прохода — чтобы текст читался
       и на светлом фоне. */
    box_draw(0, 0, SCR_W, y + 22, 0, 0, 0, 0, Z_DEBUG);
    box_draw(0, 0, SCR_W, y + 22, 0, 0, 0, 0, Z_DEBUG);
}
#endif

/* Короткое сообщение (сохранение, загрузка, галерея, отчёт ролика).
   Раньше оно рисовалось только внутри отладочного оверлея: без Select
   игрок не видел ни «saved», ни «slot is empty», а в релизе — вообще
   ничего. Теперь показывается всегда; при включённом оверлее — в нём. */
static void note_draw(void)
{
    int h;

    if (save_msg_left <= 0) return;
#if !VN_RELEASE
    if (dbg_on) return;
#endif
    h = font_lines(save_msg) * 20 + 8;
    font_draw(save_msg, -1, 8, 8, Z_DEBUG, 255, 255, 140);
    /* Подложка добавляется после текста: в слое OT она окажется ниже. */
    box_draw(0, 4, SCR_W, h, 0, 0, 0, 0, Z_DEBUG);
    box_draw(0, 4, SCR_W, h, 0, 0, 0, 0, Z_DEBUG);
}

static char glitch_buf[512];

static const char *glitch_text(const char *s)
{
    int i, n = 0;
    while (s[n] && n < (int)sizeof(glitch_buf) - 1) n++;
    memcpy(glitch_buf, s, n);
    glitch_buf[n] = 0;
    for (i = 0; i < n; i++) {
        glitch_seed ^= glitch_seed << 13;
        glitch_seed ^= glitch_seed >> 17;
        glitch_seed ^= glitch_seed << 5;
        if ((glitch_seed & 7) == 0 && glitch_buf[i] != ' ' && glitch_buf[i] != '\n')
            glitch_buf[i] = "#@%&*?!"[(glitch_seed >> 8) % 7];
    }
    return glitch_buf;
}

void vm_render(void)
{
    int i;

    if (fm_on) {
        fm_draw();
        return;
    }

    /* Сплэш-экран: чёрный фон, текст по центру, плавное появление/уход.
       Рисуем отдельно от сцены — ни фона, ни персонажей тут нет. */
    if (state == S_SPLASH) {
        int lines = font_lines(splash_text);
        /* Фон предупреждения (обложка предупреждения DDLC), если задан. */
        if (bg_img.loaded)
            img_draw(&bg_img, bg_off_x, bg_off_y, Z_BG);
        int w = font_strwidth(splash_text);
        int x = (SCR_W - w) / 2;
        int y = (SCR_H - lines * 20) / 2;    /* 20 = LINE_STEP из gfx.c */
        if (x < 0) x = 0;
        if (splash_black)
            font_draw(splash_text, -1, x, y, Z_TEXT, 0, 0, 0);
        else
            font_draw(splash_text, -1, x, y, Z_TEXT,
                      bg_img.loaded ? 60 : 230,
                      bg_img.loaded ? 50 : 230,
                      bg_img.loaded ? 55 : 230);
        fade_draw(splash_fade);
#if !VN_RELEASE
    if (dbg_on) dbg_draw();
#endif
        return;
    }

    if (state == S_NAME) {
        if (bg_img.loaded)
            img_draw(&bg_img, bg_off_x, bg_off_y, Z_BG);
        name_draw();
#if !VN_RELEASE
        if (dbg_on) dbg_draw();
#endif
        return;
    }

    if (scene_frames > 0) {
        if (++scene_timer >= scene_delay) {      /* пора менять кадр */
            scene_timer = 0;
            if (++scene_cur >= scene_frames) scene_cur = 0;
        }
        if (scene_img[scene_cur].loaded)
            img_draw(&scene_img[scene_cur], bg_off_x, bg_off_y, Z_BG);
    } else if (bg_img.loaded) {
        img_draw(&bg_img, bg_off_x, bg_off_y, Z_BG);
    }

    for (i = 0; i < CHAR_SLOTS; i++)
        if (ch_on[i]) img_draw(&ch_img[i], ch_x[i], ch_y[i], Z_CHAR);

    /* Титульное меню поверх фона-титульника (его ставит опкод bg до menu).
       Когда открыт загрузчик/настройки/галерея, пункты титульника не
       рисуем: они просвечивали сквозь панель и налезали на слоты. */
    if (state == S_MENU) {
        /* Нижний пункт всегда на одной высоте: при трёх пунктах список
           начинается со 150, четвёртый поднимает его, а не уводит за
           нижний край экрана. */
        int y = cfg_menu_y;
        if (!menu_on && !settings_active() && !gal_on && !help_on) {
            if (menu_title) {
                int tw = font_strwidth(menu_title);
                font_draw(menu_title, -1, (SCR_W - tw) / 2, 60, Z_TEXT, 255, 220, 140);
            }
            for (i = 0; i < menu_count; i++) {
                const char *it = menu_item[i];
                int iw = font_strwidth(it);
                int ix = cfg_menu_align ? cfg_menu_x : (SCR_W - iw) / 2;
                int sel = (i == menu_sel);
                if (sel && cfg_menu_box)
                    box_draw(ix - 14, y - 3, iw + 28, 22, 40, 50, 90, 0, Z_BOX);
                else if (sel)
                    box_draw(cfg_menu_x - 6, y + 5, 8, 8,
                             cfg_mark_r, cfg_mark_g, cfg_mark_b, 0, Z_BOX);
                if (cfg_menu_shadow)
                    font_draw(it, -1, ix + 1, y + 1, Z_TEXT, 40, 20, 30);
                font_draw(it, -1, ix, y, Z_TEXT,
                          sel ? cfg_sel_r : cfg_col_r,
                          sel ? cfg_sel_g : cfg_col_g,
                          sel ? cfg_sel_b : cfg_col_b);
                y += cfg_menu_step;
            }
        }
        fade_draw(fade_level);
        if (gal_on) gal_draw();
        if (settings_active()) settings_draw();
        if (menu_on) menu_draw();      /* загрузка с титульного экрана */
        if (help_on) help_draw();
        note_draw();                   /* «gallery is empty» и т.п. */
#if !VN_RELEASE
        if (dbg_on) dbg_draw();
#endif
        return;
    }

    if (menu_on || settings_active() || gal_on || pause_on || help_on) {
        /* Поверх сцены открыт полноэкранный оверлей: реплику и варианты
           выбора под ним не рисуем, иначе они просвечивают сквозь панель. */
    } else if (state == S_CHOICE) {
        int y = 70;
        for (i = 0; i < ch_count; i++) {
            box_draw(40, y - 4, 240, 24,
                     cfg_chbox_r, cfg_chbox_g, cfg_chbox_b, 0, Z_BOX);
            if (i == ch_sel)
                font_draw(">", -1, 26, y, Z_TEXT, 255, 200, 80);
            if (cfg_text_shadow)
                font_draw(ch_str[i], -1, 51, y + 1, Z_TEXT, 30, 10, 20);
            font_draw(ch_str[i], -1, 50, y, Z_TEXT,
                      (i == ch_sel) ? cfg_chsel_r : cfg_choff_r,
                      (i == ch_sel) ? cfg_chsel_g : cfg_choff_g,
                      (i == ch_sel) ? cfg_chsel_b : cfg_choff_b);
            y += 30;
        }
    } else if (box_visible && !textbox_hidden && cur_text) {
        /* Окно рисуем двумя проходами: каждый смешивает 50/50, поэтому фон
           остаётся на четверть вместо половины. Игра может задать другой
           режим и цвет в game.txt (box_alpha, box_color). */
        if (ui_ready()) {
            ui_draw_box(BOX_X, BOX_Y);
        } else {
            box_draw(BOX_X, BOX_Y, BOX_W, BOX_H,
                     cfg_box_r, cfg_box_g, cfg_box_b, cfg_box_abr, Z_BOX);
            if (cfg_box_abr >= 0)
                box_draw(BOX_X, BOX_Y, BOX_W, BOX_H,
                         cfg_box_r, cfg_box_g, cfg_box_b, cfg_box_abr, Z_BOX);
        }

        if (cur_name) {
            /* Плашка прижата к левому краю текстового окна, имя в ней
               центрируется. Для слишком длинного имени плашка растягивается
               кодом, чтобы текст не вылезал за её край. */
            int tw = font_strwidth(cur_name);
            int nw = tw + 24;           /* поля по 12 px с каждой стороны */
            int plate_x = NAME_IMG_X;
            int plate_w, text_x;

            if (nw < 36) nw = 36;
            if (nw > BOX_W - 8) nw = BOX_W - 8;

            if (ui_ready()) {
                ui_draw_name_w(plate_x, NAME_IMG_Y, nw);
            } else {
                box_draw(plate_x, NAME_Y - 4, nw, 24,
                         cfg_namebox_r, cfg_namebox_g, cfg_namebox_b, cfg_box_abr, Z_BOX);
                if (cfg_box_abr >= 0)
                    box_draw(plate_x, NAME_Y - 4, nw, 24,
                             cfg_namebox_r, cfg_namebox_g, cfg_namebox_b, cfg_box_abr, Z_BOX);
            }
            plate_w = nw;

            text_x = plate_x + (plate_w - tw) / 2;
            if (text_x < plate_x + 4) text_x = plate_x + 4;

            /* Обводка: сначала имя, затем чёрные копии — в этом движке
               добавленные позже примитивы рисуются дальше, поэтому копии
               уходят за буквы и видны только их края. */
            if (cfg_text_shadow)
                font_draw(cur_name, -1, text_x + 1, NAME_Y + 1, Z_TEXT, 30, 10, 20);
            font_draw(cur_name, -1, text_x, NAME_Y, Z_TEXT,
                      cfg_name_r, cfg_name_g, cfg_name_b);
            font_draw(cur_name, -1, text_x - 1, NAME_Y, Z_TEXT, 15, 10, 15);
            font_draw(cur_name, -1, text_x + 1, NAME_Y, Z_TEXT, 15, 10, 15);
            font_draw(cur_name, -1, text_x, NAME_Y - 1, Z_TEXT, 15, 10, 15);
            font_draw(cur_name, -1, text_x, NAME_Y + 1, Z_TEXT, 15, 10, 15);
        }

        {
            const char *shown = cur_text;
            if (glitch_left > 0) shown = glitch_text(cur_text);
            if (cfg_text_shadow)
                font_draw(shown, text_shown, TXT_X + 1, TXT_Y + 1, Z_TEXT, 30, 10, 20);
            font_draw(shown, text_shown, TXT_X, TXT_Y, Z_TEXT,
                      cfg_text_r, cfg_text_g, cfg_text_b);
        }

        /* Маркер «жду нажатия»: значок кнопки вместо квадрата.
           Сдвиг на 5 вместо 4 — смена каждые 32 кадра, ~0.9 Гц: спокойное
           мигание, которое не дёргает глаз при чтении. */
        blink++;
        if (state == S_TEXT && text_shown >= text_total && ((blink >> 5) & 1))
            font_draw_glyph(ICON_CROSS,
                            BOX_X + BOX_W - 22, BOX_Y + BOX_H - 22,
                            Z_TEXT, 230, 230, 245);
    }

    if (state == S_POEM && !menu_on && !settings_active() && !gal_on)
        poem_draw();

    if (!menu_on && !settings_active() && !gal_on && !pause_on && !help_on) {
        if (auto_on)
            font_draw("AUTO", -1, 6, 6, Z_TEXT, 255, 170, 210);
        if (skip_on)
            font_draw("SKIP", -1, 6, 24, Z_TEXT, 255, 170, 210);
    }

    /* Эффекты идут ДО затемнения: иначе fade out гасил бы картинку, а
       вспышка и тонирование продолжали светиться поверх черноты. */
    fx_draw();

    if (gal_on) gal_draw();

    if (fm_on) fm_draw();

    fade_draw(fade_level);
    if (menu_on) menu_draw();
    if (pause_on) pause_draw();
    if (help_on) help_draw();
    note_draw();
#if !VN_RELEASE
    if (dbg_on) dbg_draw();
#endif
}

/* ---- сохранения ---- */

u_int vm_chapter(void)   { return cur_chapter; }
u_int vm_playtime(void)  { return playtime; }
const u_char *vm_flags(void) { return flags; }

/* Можно ли сохраняться прямо сейчас: только на реплике, ждущей нажатия.
   Все прочие состояния — печать текста, затемнение, выбор — переходные,
   и восстанавливать их незачем. */
int vm_can_save(void)
{
    return cur_chapter != 0 && state == S_TEXT &&
           text_shown >= text_total;
}

/*
 * Применяет сохранение: прыгает на начало главы и восстанавливает флаги.
 * Состояние экрана НЕ восстанавливается — глава выстроит его сама.
 */
static u_int find_title(void)
{
    u_int i;
    for (i = 0; i + 4 < code_len; i++) {
        if (code[i] == OP_TITLE && code[i + 1] == 'T' &&
            code[i + 2] == 'I' && code[i + 3] == 'T' && code[i + 4] == 'L')
            return i;
    }
    return 0;
}

void vm_restart_title(void)
{
    cur_chunk = -1;                 /* перечитать главу из нового каталога */
    if (load_chunk(0) < 0) {
        state = S_END;
        return;
    }
    menu_on = 0;
    gal_on = 0;
    fm_on = 0;
    poem_count = -1;                 /* слова стихов тоже на другом языке */
    cur_text = NULL;
    cur_name = NULL;
    pause_on = help_on = 0;
    auto_on = skip_on = 0;
    auto_wait = skip_wait = 0;
    textbox_hidden = 0;
    cur_bgm_id = -1;
    cur_bgm_loop = 0;
    fade_level = 255;
    fade_target = 255;
    pc = find_title();
    title_pc = pc;
    state = S_RUN;
}

int vm_load_save(const SaveSlot *s)
{
    int chunk = save_chapter_chunk(s->chapter, lang);
    int i;

    if (chunk < 0) return -1;

    bgm_queue = -1;
    seq_stop();
    mvag_stop();
    mcd_stop();
    mx_stop();
    voice_stop();

    for (i = 0; i < MAX_FLAGS && i < SAVE_FLAGS; i++)
        flags[i] = s->flags[i];

    /* Чистим сцену: иначе на новую главу перетекут спрайты и фон от
       прошлой, а она рассчитывает начать с пустого экрана. */
    bg_img.loaded = 0;
    scene_frames = 0;
    for (i = 0; i < CHAR_SLOTS; i++) ch_on[i] = 0;
    cur_text = NULL;
    cur_name = NULL;
    fade_level = 255;
    fade_target = 255;
    fx_reset();
    ch_count = 0;
    gal_on = 0;
    pause_on = help_on = 0;
    auto_on = skip_on = 0;
    auto_wait = skip_wait = 0;
    textbox_hidden = 0;

    cur_chapter = s->chapter;
    playtime = s->playtime;

    /* v4: если сборка та же, возвращаемся ровно к сохранённой инструкции
       и восстанавливаем фон, спрайты и музыку. Сложные анимированные
       сцены (scene_frames) безопаснее переиграть с начала главы. */
    if (s->version >= 4 && s->build == save_build_stamp() &&
        s->chunk < chunk_count && s->scene_frames == 0) {
        int k;
        if (load_chunk(s->chunk) < 0)
            return -1;

        bg_img.loaded = 0;
        scene_frames = 0;
        dbg_scene_id = -1;
        if (s->bg_id != 0xFFFF)
            asset_load(&bg_img, (int)s->bg_id, SLOT_BG);
        dbg_bg_id = (s->bg_id != 0xFFFF) ? (int)s->bg_id : -1;

        for (k = 0; k < CHAR_SLOTS; k++) {
            if (s->ch_id[k] != 0xFFFF) {
                asset_load(&ch_img[k], (int)s->ch_id[k],
                           char_vram_slot[k]);
                ch_x[k] = s->ch_x[k];
                ch_y[k] = s->ch_y[k];
                ch_on[k] = 1;
                dbg_ch_id[k] = (int)s->ch_id[k];
            } else {
                ch_img[k].loaded = 0;
                ch_on[k] = 0;
                dbg_ch_id[k] = -1;
            }
        }

        box_visible = s->box_visible ? 1 : 0;
        cur_bgm_id = (s->bgm_id != 0xFFFF) ? (int)s->bgm_id : -1;
        cur_bgm_loop = s->bgm_loop ? 1 : 0;
        if (cur_bgm_id >= 0)
            mvag_play(cur_bgm_id, cur_bgm_loop);
        else
            mvag_stop();

        pc = (s->pc < code_len) ? s->pc : 0;
    } else {
        vm_goto(((u_int)chunk << 24));
    }
    state = S_RUN;
    return 0;
}
