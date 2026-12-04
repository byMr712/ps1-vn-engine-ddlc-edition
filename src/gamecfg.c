/* gamecfg.c — оформление интерфейса из DATA/SYS/GAME.CFG
 *
 * Раньше цвета меню, окна диалога и выборов были зашиты в vm.c под
 * конкретную игру. Теперь игра задаёт их в game.txt, сборка кладёт файл на
 * диск, а движок читает его при старте. Без файла работают прежние значения:
 * меню по центру, рамка на выбранном пункте, жёлтый маркер, серое окно
 * диалога, розовое имя, жёлтый выбор.
 *
 * Ключи перечислены в docs/gamecfg.md. Парсер табличный: новый ключ — одна
 * строка в таблице и одно поле, а не ещё одна ветка if.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "vn.h"

/* ---- титульное меню ---- */
int cfg_menu_align;      /* 0 — по центру, 1 — по левому краю */
int cfg_menu_x;
int cfg_menu_y = 124;
int cfg_menu_step = 26;
int cfg_menu_box = 1;
int cfg_menu_shadow;
int cfg_mark_r = 255, cfg_mark_g = 220, cfg_mark_b = 120;
int cfg_sel_r = 255, cfg_sel_g = 235, cfg_sel_b = 120;
int cfg_col_r = 150, cfg_col_g = 150, cfg_col_b = 150;

/* ---- окно диалога ---- */
int cfg_box_abr = 0;                     /* 0..3 — режим полупрозрачности, -1 — плотно */
int cfg_box_r = 24, cfg_box_g = 24, cfg_box_b = 30;
int cfg_namebox_r = 60, cfg_namebox_g = 60, cfg_namebox_b = 70;
int cfg_name_r = 255, cfg_name_g = 180, cfg_name_b = 210;
int cfg_text_r = 255, cfg_text_g = 255, cfg_text_b = 255;
int cfg_text_shadow;                     /* 1 — тень под репликами и именем */

/* ---- экран выборов ---- */
int cfg_sfx_select = -1;   /* индекс сэмпла «выбор» в BANK.VAB */
int cfg_sfx_hover = -1;    /* индекс сэмпла «наведение» */

int cfg_chbox_r = 0, cfg_chbox_g = 0, cfg_chbox_b = 40;
int cfg_chsel_r = 255, cfg_chsel_g = 230, cfg_chsel_b = 90;
int cfg_choff_r = 140, cfg_choff_g = 140, cfg_choff_b = 140;

static u_char cfg_buf[2048] __attribute__((aligned(4)));

typedef struct {
    const char *name;
    int *r, *g, *b;
} CFG_COLOR;

typedef struct {
    const char *name;
    int *p;
} CFG_INT;

static const CFG_COLOR cfg_colors[] = {
    { "menu_mark",        &cfg_mark_r,    &cfg_mark_g,    &cfg_mark_b    },
    { "menu_sel",         &cfg_sel_r,     &cfg_sel_g,     &cfg_sel_b     },
    { "menu_col",         &cfg_col_r,     &cfg_col_g,     &cfg_col_b     },
    { "box_color",        &cfg_box_r,     &cfg_box_g,     &cfg_box_b     },
    { "name_box_color",   &cfg_namebox_r, &cfg_namebox_g, &cfg_namebox_b },
    { "name_color",       &cfg_name_r,    &cfg_name_g,    &cfg_name_b    },
    { "text_color",       &cfg_text_r,    &cfg_text_g,    &cfg_text_b    },
    { "choice_box_color", &cfg_chbox_r,   &cfg_chbox_g,   &cfg_chbox_b   },
    { "choice_sel_color", &cfg_chsel_r,   &cfg_chsel_g,   &cfg_chsel_b   },
    { "choice_off_color", &cfg_choff_r,   &cfg_choff_g,   &cfg_choff_b   },
    { 0, 0, 0, 0 }
};

static const CFG_INT cfg_ints[] = {
    { "menu_align",   &cfg_menu_align  },
    { "menu_x",       &cfg_menu_x      },
    { "menu_y",       &cfg_menu_y      },
    { "menu_step",    &cfg_menu_step   },
    { "menu_box",     &cfg_menu_box    },
    { "menu_shadow",  &cfg_menu_shadow },
    { "box_alpha",    &cfg_box_abr     },
    { "text_shadow",  &cfg_text_shadow },
    { "sfx_select",   &cfg_sfx_select  },
    { "sfx_hover",    &cfg_sfx_hover   },
    { 0, 0 }
};

/* Разбор строки на ключ и числа. Ручной разбор без strtol и scanf:
 * на PS1 библиотечные функции разбора строк ведут себя непредсказуемо. */
static int take_int(char **pp, int *out)
{
    char *p = *pp;
    int neg = 0, val = 0;

    while (*p == ' ' || *p == '\t')
        p++;
    if (*p == '-') {
        neg = 1;
        p++;
    } else if (*p == '+') {
        p++;
    }
    if (*p < '0' || *p > '9') {
        *pp = p;
        return 0;
    }
    while (*p >= '0' && *p <= '9') {
        val = val * 10 + (*p - '0');
        p++;
    }
    *pp = p;
    *out = neg ? -val : val;
    return 1;
}

static int parse_line(char *line, char *key, int keylen, int *v, int maxv)
{
    char *p = line;
    int n = 0;

    while (*p == ' ' || *p == '\t')
        p++;
    keylen--;
    while (*p && *p != ' ' && *p != '\t' && keylen > 0) {
        *key++ = *p++;
        keylen--;
    }
    *key = 0;

    while (n < maxv && take_int(&p, &v[n]))
        n++;
    return n;
}

void gamecfg_load(void)
{
    int len, i;
    char *p, *end;

    if (!cd_load_to("\\DATA\\SYS\\GAME.CFG;1", cfg_buf, sizeof(cfg_buf), &len))
        return;

    cfg_buf[sizeof(cfg_buf) - 1] = 0;
    p = (char *)cfg_buf;
    end = p + len;

    while (p < end) {
        char *line = p;
        char key[24];
        int v[3], nv;

        while (p < end && *p != '\n' && *p != '\r')
            p++;
        if (p < end)
            *p++ = 0;
        while (p < end && (*p == '\n' || *p == '\r'))
            p++;

        if (line[0] == '#' || line[0] == 0)
            continue;

        v[0] = v[1] = v[2] = 0;
        nv = parse_line(line, key, sizeof(key), v, 3);
        if (nv < 1)
            continue;

        for (i = 0; cfg_ints[i].name; i++) {
            if (!strcmp(key, cfg_ints[i].name)) {
                *cfg_ints[i].p = v[0];
                break;
            }
        }
        if (cfg_ints[i].name)
            continue;

        for (i = 0; cfg_colors[i].name; i++) {
            if (!strcmp(key, cfg_colors[i].name)) {
                *cfg_colors[i].r = v[0];
                *cfg_colors[i].g = v[1];
                *cfg_colors[i].b = v[2];
                break;
            }
        }
    }

    /* -1 значит «рисовать плотно», остальное — режим смешивания 0..3 */
    if (cfg_box_abr < -1) cfg_box_abr = -1;
    if (cfg_box_abr > 3)  cfg_box_abr = 3;
}
