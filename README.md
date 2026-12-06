> **Язык:** Русский | [English](README.en.md)

<p align="center">
  <img src="images/ddlc-ps1-logo.png" alt="Doki Doki Literature Club — PlayStation 1 Edition" width="820">
</p>

# Doki Doki Literature Club — PS1 Edition

Неофициальный порт *Doki Doki Literature Club* на первую PlayStation. Полный сценарий,
оригинальная музыка и звуки, стихи, сохранения и меню — на реальном железе PS1 и в
эмуляторах. Экран 320×240, 4:3; в SwanStation образ можно запускать без BIOS-заставки,
и игра стартует так же, как оригинал.

Порт написан на C под [PSn00bSDK](https://github.com/Lameguy64/PSn00bSDK). Сценарий
импортируется из Ren'Py-файлов DDLC, русский текст берётся из патча 3.2, а музыка
упаковывается в поток SPU-ADPCM и читается с CD по мере игры. Готовый образ — обычный
PS1 ISO/PBP; он запускается на CD-R (с модчипом/ODE или при наличии `licensea.dat`),
в DuckStation, PCSX-Redux, SwanStation и на PS2 через POPS.

> **Это фанатский порт.** Проект не связан с Team Salvato и не одобрен ею.
> *Doki Doki Literature Club*, персонажи, музыка, графика и текст принадлежат
> Team Salvato. Репозиторий не содержит ROM/ISO и готовых сборок; для сборки нужны
> файлы игры, которые у вас уже есть.

## Скриншоты

<p align="center">
  <img src="images/screenshots.png" width="900" alt="Титульный экран, диалог с Саёри, мини-игра со стихами и меню паузы">
</p>

*Титульный экран, диалог, стихи и меню паузы. Интерфейс — русская версия порта.*

## Что уже работает

- **Полный сценарий DDLC** — пролог, акт 1, акт 2, акт 3 и титры. Реплики, спрайты,
  фоны, переходы, глитч-эффекты, выборы и вызовы сцен идут из оригинальных скриптов.
- **Оригинальная музыка** — треки DDLC конвертированы в SPU-ADPCM и играют потоком:
  двадцать секунд вперёд всегда лежат в SPU, CD-привод только подкладывает следующие
  куски. Загрузка спрайтов и фонов больше не обрывает музыку. `queue music` работает:
  трек запускается, когда предыдущий доиграл.
- **Звуковые эффекты** — отдельный банк `SFX.VAG`; нужный эффект читается с CD перед
  проигрыванием и не занимает место в банке инструментов. Поддержаны все `play sound`
  и `stop sound` из сценария.
- **Мини-игра со стихами** — 10 слов, подсчёт очков Саёри/Нацуки/Юри, выбор победителя,
  стикеры и эксклюзивные сцены. Слова и очки соответствуют оригиналу.
- **Интерфейс** — титульный экран, предупреждения, ввод имени, диалоги, плашка имени,
  выборы, меню паузы, настройки, загрузка/сохранение и галерея.
- **Шесть слотов сохранения** на карте памяти PS1. Список слотов читается с карты один
  раз при старте и обновляется после сохранения, поэтому экран загрузки открывается
  сразу.
- **Настройки** — язык (English / Русский), скорость текста, громкость музыки и звуков.
  Настройки и имя игрока хранятся на карте памяти.
- **Галерея** — открытые сцены, просмотр и перелистывание.
- **Файловый менеджер** — скрытое меню `L1+R1`: файлы `sayori.chr`, `natsuki.chr`,
  `yuri.chr`, `monika.chr`. Удаление Моники запускает ветку `ch0_kill`.
- **Русский язык** — текст, стихи, меню и имена из русской версии; «Саёри», а не «Сайори».
- **Управление как в PSP-порте** — Cross подтверждает, Circle возвращает и включает
  авточтение, Square пропускает текст, Triangle открывает паузу, Start/R1 скрывает
  текстовое окно.

## Управление

| Кнопка | В игре | В меню |
|---|---|---|
| **Cross (X)** | подтвердить / следующая реплика | выбрать пункт |
| **Circle (O)** | назад; авточтение вкл/выкл | назад |
| **Square** | пропуск текста вкл/выкл | — |
| **Triangle** | меню паузы | — |
| **Start / R1** | скрыть или показать текстовое окно | — |
| **L1 + R1** | файловый менеджер персонажей | — |
| **D-pad** | выбор реплики / варианта | навигация |
| **Select** | отладочный оверлей (только в debug-сборке) | — |

Ввод имени: D-pad выбирает букву, **Cross** добавляет символ, **Circle** стирает,
**Triangle** переключает раскладку EN/RU, **Start** подтверждает имя.

## Платформы

| Платформа | Статус |
|---|---|
| PlayStation / PSone, CD-R | работает (модчип/ODE или `licensea.dat`) |
| PlayStation с ODE (PicoStation и аналоги) | работает |
| DuckStation, PCSX-Redux, SwanStation | работает |
| PS2 через POPS | работает частично |
| Anbernic BrickPro (SwanStation) | используется для тестов |

Подробнее о платформах и настройках эмуляторов — в [docs/platforms.md](docs/platforms.md).

## Быстрый старт

1. Соберите образ (см. ниже) или возьмите готовый `build/vn.bin` + `build/vn.cue`.
2. Запишите образ на CD-R либо положите в ODE/эмулятор.
3. Для PBP упакуйте `build/vn.cue` через `psxpackager` — получится один файл для
   PS3/PSP/эмуляторов.
4. Сохранения пишутся на обычную карту памяти PS1; имена файлов и иконка задаются
   в `game.txt` и `save_icon.png`.

## Сборка

Нужны [PSn00bSDK](https://github.com/Lameguy64/PSn00bSDK) 0.24, CMake, Ninja или Make,
Python 3 с Pillow, `ffmpeg`, `psxavenc` и шрифт DejaVu Sans. Точные версии и
подводные камни — в [docs/building.md](docs/building.md).

### Windows

```powershell
$env:VN_FFMPEG  = "C:\tools\ffmpeg.exe"
$env:VN_PSXAVENC = "C:\tools\psxavenc.exe"
$env:VN_FONT    = "C:\Windows\Fonts\DejaVuSans.ttf"

# 1. Импорт сценариев из установленной DDLC (EN и RU)
py -3 tools/import_ddlc.py "<DDLC>\game" local\en_project "<scripts>\chain.txt" --lang EN
py -3 tools/import_ddlc.py "<DDLC>\game" local\ru_project "<ru_patch>\scripts\chain.txt" `
      --lang RU --extra-images "<ru_patch>\game"

# 2. Скопировать готовые сценарии туда, откуда их берёт сборка
copy local\en_project\script\main.vns script\main.vns
copy local\ru_project\script\main.vns script\main_ru.vns

# 3. Данные и ISO
py -3 tools/build_data.py --chunk-size 60000
cmake --build build --target iso
```

Если `data/BGM/MUSIC.VAG` уже собран и музыка не менялась, добавьте
`--skip-music` — сборка данных пройдёт намного быстрее.

### Linux

```bash
export VN_FONT=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf
export VN_FFMPEG=ffmpeg
export VN_PSXAVENC=psxavenc

python3 tools/build_data.py --chunk-size 60000
cmake -S . -B build -G Ninja -DCMAKE_TOOLCHAIN_FILE="$PSN00BSDK_LIBS/cmake/sdk.cmake"
cmake --build build --target iso
```

Результат: `build/vn.bin` и `build/vn.cue`. В `build/` также лежит `vnengine.exe`
(MIPS-бинарник для PS1) — это не исполняемый файл Windows.

### PBP

```powershell
psxpackager.exe -i build\vn.cue -o out -x
```

## Структура проекта

```
src/             движок на C (PSn00bSDK)
tools/           импорт сценариев, сборка данных, конвертеры
script/          готовые .vns: EN и RU
art/             фоны, спрайты, сцены, UI
ui/              текстовое окно и плашка имени
music/           MIDI и исходники музыки
instruments.txt  манифест банка инструментов
music_xa.txt     манифест потоковой музыки
sfx.txt          манифест звуковых эффектов
game.txt         название, меню, цвета, имя файла сохранения
iso.xml          список файлов образа (обновляется build_data.py)
docs/            документация
images/          картинки для README
```

## Документация

| Файл | О чём |
|---|---|
| [docs/ddlc.md](docs/ddlc.md) | импорт DDLC, отличия от Ren'Py, особенности сцен |
| [docs/building.md](docs/building.md) | сборка, зависимости, Windows/Linux, PBP |
| [docs/assets.md](docs/assets.md) | ассеты, шрифты, музыка, звуки |
| [docs/architecture.md](docs/architecture.md) | устройство движка, VM, графика, аудио |
| [docs/formats.md](docs/formats.md) | форматы VNS, ART.PAK, VAB, MVAG, SFX |
| [docs/scenario.md](docs/scenario.md) | язык сценария и опкоды |
| [docs/platforms.md](docs/platforms.md) | платформы, эмуляторы, ODE |
| [docs/settings.md](docs/settings.md) | game.txt и настройки |

## Ограничения

- Экран 320×240, 4:3: интерфейс и спрайты адаптированы под PS1, а не скопированы
  с 1280×720 один в один.
- Шесть слотов сохранения на одной странице; переключения страниц, как в PSP-порте,
  пока нет.
- Имя игрока — до 10 символов.
- История диалогов в меню паузы пока не сделана.
- Музыка звучит в SPU-ADPCM, а не в CD-DA: качество ниже оригинала, зато чтение
  с CD не прерывает трек.
- Готовые образы не публикуются в релизах; оригинальные ассеты DDLC принадлежат
  Team Salvato.

## Лицензия и права

Код движка и инструментов распространяется по [MIT](LICENSE).

*Doki Doki Literature Club*, персонажи, музыка, графика и сценарий принадлежат
**Team Salvato**. Русский перевод — авторам русской версии/патча 3.2. Шрифт DejaVu
Sans — Bitstream Vera/dejavu-fonts. Проект некоммерческий, не связан с Team Salvato
и не заменяет покупку игры.

См. также [CREDITS.md](CREDITS.md).
