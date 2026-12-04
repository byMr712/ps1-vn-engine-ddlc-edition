/* gamecfg.c — оформление меню из DATA/SYS/GAME.CFG
 *
 * Раньше расположение и цвета титульного меню были зашиты в vm.c под
 * конкретную игру. Теперь игра задаёт их в game.txt, сборка кладёт файл на
 * диск, а движок читает его при старте. Без файла работают прежние значения:
 * меню по центру, рамка на выбранном пункте, жёлтый маркер.
 */

#include <stdio.h>
#include <string.h>
#include "vn.h"

int cfg_menu_align;      /* 0 — по центру, 1 — по левому краю */
int cfg_menu_x;
int cfg_menu_y = 124;
int cfg_menu_step = 26;
int cfg_menu_box = 1;
int cfg_menu_shadow;
int cfg_mark_r = 255, cfg_mark_g = 220, cfg_mark_b = 120;
int cfg_sel_r = 255, cfg_sel_g = 235, cfg_sel_b = 120;
int cfg_col_r = 150, cfg_col_g = 150, cfg_col_b = 150;

static u_char cfg_buf[2048] __attribute__((aligned(4)));

static int parse_rgb(const char *s, int *r, int *g, int *b)
{
    return sscanf(s, "%d %d %d", r, g, b) == 3;
}

void gamecfg_load(void)
{
    int len;
    char *p, *end;

    if (!cd_load_to("\\DATA\\SYS\\GAME.CFG;1", cfg_buf, sizeof(cfg_buf), &len))
        return;

    cfg_buf[sizeof(cfg_buf) - 1] = 0;
    p = (char *)cfg_buf;
    end = p + len;

    while (p < end) {
        char *line = p;
        char key[24];
        int v1, v2, v3;

        while (p < end && *p != '\n' && *p != '\r')
            p++;
        if (p < end)
            *p++ = 0;
        while (p < end && (*p == '\n' || *p == '\r'))
            p++;

        if (line[0] == '#' || line[0] == 0)
            continue;

        if (sscanf(line, "%23s %d %d %d", key, &v1, &v2, &v3) < 2)
            continue;

        if (!strcmp(key, "menu_align")) {
            cfg_menu_align = (v1 == 1);
        } else if (!strcmp(key, "menu_x")) {
            cfg_menu_x = v1;
        } else if (!strcmp(key, "menu_y")) {
            cfg_menu_y = v1;
        } else if (!strcmp(key, "menu_step")) {
            cfg_menu_step = v1;
        } else if (!strcmp(key, "menu_box")) {
            cfg_menu_box = v1;
        } else if (!strcmp(key, "menu_shadow")) {
            cfg_menu_shadow = v1;
        } else if (!strcmp(key, "menu_mark")) {
            cfg_mark_r = v1; cfg_mark_g = v2; cfg_mark_b = v3;
        } else if (!strcmp(key, "menu_sel")) {
            cfg_sel_r = v1; cfg_sel_g = v2; cfg_sel_b = v3;
        } else if (!strcmp(key, "menu_col")) {
            cfg_col_r = v1; cfg_col_g = v2; cfg_col_b = v3;
        }
    }
}
