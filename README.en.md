> **Language:** [Русский](README.md) | English

<p align="center">
  <img src="images/ddlc-ps1-logo.png" alt="Doki Doki Literature Club — PlayStation 1 Edition" width="820">
</p>

# Doki Doki Literature Club — PS1 Edition

An unofficial port of *Doki Doki Literature Club* to the original PlayStation. The full
story, original music and sound effects, poems, saves and menus run on real PS1 hardware
and in emulators. The game renders at 320×240 in 4:3; in SwanStation it can boot without
a BIOS splash and starts just like the original.

The port is written in C on top of [PSn00bSDK](https://github.com/Lameguy64/PSn00bSDK).
The script is imported from DDLC's Ren'Py files, the Russian text comes from the 3.2
translation patch, and the soundtrack is packed into a streamed SPU-ADPCM format read
from CD while the game runs. The result is a regular PS1 ISO/PBP: it runs from CD-R
(with a modchip/ODE or a `licensea.dat` file), from an ODE, in DuckStation, PCSX-Redux,
SwanStation, and on PS2 through POPS.

> **This is a fan port.** It is not affiliated with or endorsed by Team Salvato.
> *Doki Doki Literature Club*, its characters, music, art and script belong to
> Team Salvato. The repository does not contain ROMs/ISOs or ready-made builds; you
> need the game files you already own to build it.

## Screenshots

<p align="center">
  <img src="images/screenshots-en.png" width="900" alt="Title screen, Sayori dialogue, poem minigame and pause menu">
</p>

*Title screen, dialogue, poems and pause menu. The interface shown is the English build.*

## What works

- **The full DDLC story** — prologue, Act 1, Act 2, Act 3 and the credits. Dialogue,
  sprites, backgrounds, transitions, glitch effects, choices and scene calls come from
  the original scripts.
- **Original soundtrack** — DDLC tracks are converted to SPU-ADPCM and streamed: twenty
  seconds of audio are always resident in SPU RAM, and the CD drive only prefetches the
  next chunks. Loading a background or a sprite no longer cuts the music. `queue music`
  works: a queued track starts when the current one finishes.
- **Sound effects** — a separate `SFX.VAG` bank. The requested effect is read from CD
  just before playback and does not take space in the instrument bank. All `play sound`
  and `stop sound` cues from the script are supported.
- **Poem minigame** — 10 words, Sayori/Natsuki/Yuri scoring, winner selection, stickers
  and exclusive scenes. The words and scores match the original.
- **Interface** — title screen, content warnings, name entry, dialogue, name plate,
  choices, pause menu, settings, save/load and gallery.
- **Six save slots** on a PS1 memory card. The slot list is read from the card once at
  startup and refreshed after saving, so the load screen opens instantly.
- **Settings** — language (English / Russian), text speed, music and sound volume.
  Settings and the player name are stored on the memory card.
- **Gallery** — unlocked scenes with paging.
- **File manager** — hidden `L1+R1` menu with `sayori.chr`, `natsuki.chr`, `yuri.chr`
  and `monika.chr`. Deleting Monika starts the `ch0_kill` branch.
- **Russian language** — text, poems, menus and names from the Russian version;
  «Саёри», not «Сайори».
- **PSP-style controls** — Cross confirms, Circle cancels and toggles auto-forward,
  Square toggles text skip, Triangle opens the pause menu, Start/R1 hides the textbox.

## Controls

| Button | In game | In menus |
|---|---|---|
| **Cross (X)** | confirm / next line | select |
| **Circle (O)** | back; auto-forward on/off | back |
| **Square** | text skip on/off | — |
| **Triangle** | pause menu | — |
| **Start / R1** | hide or show the textbox | — |
| **L1 + R1** | character file manager | — |
| **D-pad** | choices / navigation | navigation |
| **Select** | debug overlay (debug builds only) | — |

Name entry: the D-pad picks a letter, **Cross** adds it, **Circle** deletes,
**Triangle** switches the EN/RU layout, **Start** confirms the name.

## Platforms

| Platform | Status |
|---|---|
| PlayStation / PSone, CD-R | works (modchip/ODE or `licensea.dat`) |
| PlayStation with an ODE (PicoStation and similar) | works |
| DuckStation, PCSX-Redux, SwanStation | works |
| PS2 through POPS | works partially |
| Anbernic BrickPro (SwanStation) | used for testing |

See [docs/platforms.md](docs/platforms.md) for emulator settings and details.

## Quick start

1. Build the image (see below) or take `build/vn.bin` and `build/vn.cue`.
2. Burn it to CD-R or put it into an ODE/emulator.
3. For a PBP, pack `build/vn.cue` with `psxpackager` to get a single file for
   PS3/PSP/emulators.
4. Saves go to a normal PS1 memory card; the file name and icon are configured in
   `game.txt` and `save_icon.png`.

## Build

You need [PSn00bSDK](https://github.com/Lameguy64/PSn00bSDK) 0.24, CMake, Ninja or Make,
Python 3 with Pillow, `ffmpeg`, `psxavenc` and the DejaVu Sans font. Exact versions and
gotchas are in [docs/building.md](docs/building.md).

### Windows

```powershell
$env:VN_FFMPEG   = "C:\tools\ffmpeg.exe"
$env:VN_PSXAVENC = "C:\tools\psxavenc.exe"
$env:VN_FONT     = "C:\Windows\Fonts\DejaVuSans.ttf"

# 1. Import the scripts from an installed DDLC (EN and RU)
py -3 tools/import_ddlc.py "<DDLC>\game" local\en_project "<scripts>\chain.txt" --lang EN
py -3 tools/import_ddlc.py "<DDLC>\game" local\ru_project "<ru_patch>\scripts\chain.txt" `
      --lang RU --extra-images "<ru_patch>\game"

# 2. Copy the generated scripts where the build expects them
copy local\en_project\script\main.vns script\main.vns
copy local\ru_project\script\main.vns script\main_ru.vns

# 3. Data and ISO
py -3 tools/build_data.py --chunk-size 60000
cmake --build build --target iso
```

If `data/BGM/MUSIC.VAG` is already built and the music has not changed, add
`--skip-music` — data generation becomes much faster.

### Linux

```bash
export VN_FONT=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf
export VN_FFMPEG=ffmpeg
export VN_PSXAVENC=psxavenc

python3 tools/build_data.py --chunk-size 60000
cmake -S . -B build -G Ninja -DCMAKE_TOOLCHAIN_FILE="$PSN00BSDK_LIBS/cmake/sdk.cmake"
cmake --build build --target iso
```

The result is `build/vn.bin` and `build/vn.cue`. `build/vnengine.exe` is a MIPS PS1
executable, not a Windows program.

### PBP

```powershell
psxpackager.exe -i build\vn.cue -o out -x
```

## Project layout

```
src/             C engine (PSn00bSDK)
tools/           script import, data build, converters
script/          generated .vns files: EN and RU
art/             backgrounds, sprites, scenes, UI art
ui/              textbox and name plate
music/           MIDI and music sources
instruments.txt  instrument bank manifest
music_xa.txt     streamed music manifest
sfx.txt          sound effect manifest
game.txt         title, menu, colours, save file name
iso.xml          ISO file list (regenerated by build_data.py)
docs/            documentation
images/          images used by the README
```

## Documentation

| File | Contents |
|---|---|
| [docs/ddlc.md](docs/ddlc.md) | DDLC import, differences from Ren'Py, scene specifics |
| [docs/building.md](docs/building.md) | build, dependencies, Windows/Linux, PBP |
| [docs/assets.md](docs/assets.md) | assets, fonts, music, sounds |
| [docs/architecture.md](docs/architecture.md) | engine, VM, graphics, audio |
| [docs/formats.md](docs/formats.md) | VNS, ART.PAK, VAB, MVAG, SFX formats |
| [docs/scenario.md](docs/scenario.md) | scenario language and opcodes |
| [docs/platforms.md](docs/platforms.md) | platforms, emulators, ODE |
| [docs/settings.md](docs/settings.md) | game.txt and settings |

## Known limitations

- The screen is 320×240, 4:3: the interface and sprites are adapted for PS1 rather than
  copied 1:1 from 1280×720.
- Six save slots on one page; page switching like in the PSP port is not implemented yet.
- Player names are limited to 10 characters.
- The pause menu does not have a dialogue history yet.
- Music is SPU-ADPCM rather than CD-DA: lower quality than the original, but CD reads
  never cut a track.
- Ready-made images are not published in releases; the original DDLC assets belong to
  Team Salvato.

## License and rights

The engine and tooling are released under the [MIT](LICENSE) licence.

*Doki Doki Literature Club*, its characters, music, art and script belong to
**Team Salvato**. The Russian translation belongs to the authors of the Russian
version/3.2 patch. DejaVu Sans is distributed under the Bitstream Vera/dejavu-fonts
licence. This is a non-commercial fan project, not affiliated with Team Salvato, and
it is not a replacement for buying the game.

See also [CREDITS.md](CREDITS.md).
