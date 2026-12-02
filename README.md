# KPA Creator

KPA Creator opens, edits and rebuilds **`.KPA` app packages** for the VTech
**KidiZoom Smartwatch** line. These are the files the
watch keeps in `VTE_DATA\LL\APPS` and that VTech's Learning Lodge downloads.

With it you can:

- **Rename an app**: change the name shown on the watch menu, in one or every language.
- **Change the launcher icon** to any picture (PNG works out of the box; JPG/GIF/BMP too when Pillow is installed).
- **Edit every piece of text** in the app (menus, messages, captions).
- **Export** icons, photos and text out of a package.
- **Unpack** a package into a folder of normal files, edit them, and **pack** it back.
- **Advanced:** export and replace the raw decoded data banks, including the ARM program.

Unchanged packages rebuild **byte-for-byte identical**, so opening and saving a file never damages it.

## Getting it

**Windows, no install:** download `KPA-Creator.exe` from the latest
[GitHub Actions run](../../actions) (artifact *KPA-Creator-windows*) or from
[Releases](../../releases), then double-click it.

**Any computer with Python 3.10+:**

```
git clone https://github.com/Scouted444/kpa-creator
cd kpa-creator
python main.py                 # opens the window app
python main.py --help          # command line
```

There are no required dependencies. `pip install pillow` adds support for more
image formats and photo previews.

## Using the window app

1. **File → Open KPA…** and pick a `.KPA`.
2. **App** tab: type a new name and press *Rename*; press *Change icon…* to pick a picture.
3. **Text** tab: double-click any line to edit it. *Export/Import .txt* edits a whole language at once.
4. **Photos** tab: save pictures stored in the package.
5. **File → Save As…** Keep the same file name (e.g. `58-193802-200-317.KPA`); the watch finds apps by it.

## Putting it on the watch

1. Plug the watch in by USB and **copy the whole `VTE_DATA` folder somewhere safe first.**
2. Replace the app's `.KPA` in `VTE_DATA\LL\APPS` with your edited copy (same file name).
3. Eject safely, unplug, and open the app.

To undo, copy your backed-up file back over it.

## Command line

```
kpa-creator info    APP.KPA                     # what's inside
kpa-creator strings APP.KPA [--lang 0x8005]     # list all text
kpa-creator rename  APP.KPA "My Game"           # -> modified/APP.KPA
kpa-creator set-icon APP.KPA picture.png        # -> modified/APP.KPA
kpa-creator set-strings APP.KPA 0x8005 english.txt
kpa-creator export  APP.KPA -o out_folder [--banks]
kpa-creator unpack  APP.KPA -o my_project       # edit files in my_project/
kpa-creator pack    my_project                  # -> my_project/build/APP.KPA
kpa-creator replace-bank APP.KPA 0x8000 program.bin   # advanced
kpa-creator verify  *.KPA                       # decode + exact-rebuild check
```

(`python main.py …` works the same as `kpa-creator …`. Install the command with `pip install .`)

Edits are written to a `modified/` folder next to the input unless you pass
`-o`. The input file is never overwritten unless you add `--in-place`.

## How the format works

All numbers are little-endian.

| Offset | Contents |
| --- | --- |
| `0x000` | `VTKiDi` signature and format version |
| `0x00D` | u32 payload offset (`0xA00`) |
| `0x235` | locale (`CAeng`) |
| `0x23F` | app ID (`58-193802-200-317`) |
| `0x410` | MD5 of the stored payload (updated on save) |
| `0x600` | language bank table: u16 count at `0x60C`, 10-byte entries at `0x60E` |
| `0x680` | common bank table: u32 count, 12-byte entries at `0x684` |
| `0x800` | `GAME` record with product code and compatibility ID |
| `0x9FC` | u32 file length − `0x600` |
| `0xA00` | scrambled payload |

Bank entries are `u16 id, u8 0, u32 start, u24 size` (+ `u8 type, u8 0` in the
common table), with `start`/`size` counted in 256-byte units from file offset
`0x600`.

**Scrambling.** Each 32-bit payload word is stored as
`plain ^ key[word % 128] ^ (file_offset / 512)`. The 512-byte key is different
for every package and is not stored in the clear. KPA Creator recovers it from
the package itself: all-zero sectors become `key ^ sector_number`, so the key is
one of the most repeated normalised sectors. The right one is then chosen by
checking which candidate makes the known structures (text tables, icon bank,
program header) decode sensibly.

**Banks seen in watch apps**

| Bank | Contents |
| --- | --- |
| `0x8000` | ARM program: u32 load address (`0x7C0000`), entry, initialised size, memory size, then code |
| `0x8002` | sprite data (`SPF2`) |
| `0x8003` | graphics |
| `0x8005`–`0x800A` | text, one bank per language (English, English UK, Dutch, Spanish, French, German): a u16 offset table then NUL-terminated Windows-1252 strings. String 0 is the app name. |
| `0x800C` | sounds |
| `0x800D` | save data |
| `0x800E` | photos (JPEG) |
| `0x8020` (DX2) / `0x801A` (DX3) | launcher icons: u16 count, 16-byte entries `index, format, width, height, offset, length`, then BGRA8888 pixels stored in 64×64 tiles. The visible art is 86×86 in a 128×128 texture and 32×32 in a 64×64 one. |

## Limits

- A package can't be made **from nothing**. Each one carries a per-package key
  and vendor data that can't be generated, so KPA Creator always starts from an
  existing package (a "template") and changes its contents.
- The app ID, product code and file name are left as they are. The watch
  identifies apps by them, so changing them would most likely stop it working.
- Replacing the program bank needs ARM code built for the watch's runtime. See
  [vtechvibes](https://github.com/geopalmsolutions/vtechvibes) for research on
  that.
- Tested against real DX2 app packages. The DX3 uses the same container
  format (its icon bank is `0x801A`), but it hasn't been tested here. Edited
  packages haven't been tried on a watch yet either. Always keep a backup of
  the original file.

## Development

```
pip install pytest
python -m pytest tests                         # uses synthetic packages
KPA_SAMPLES=path/to/kpas python -m pytest tests  # also tests real packages
```

The tests build fake packages with a made-up key, so no VTech files are needed
or included. `.KPA` files are git-ignored. Please don't commit real packages.

This is an unofficial fan tool, not affiliated with or endorsed by VTech.
