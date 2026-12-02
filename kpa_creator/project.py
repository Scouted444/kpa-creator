"""Unpack a KPA into an editable folder, and pack that folder back into a KPA.

Folder layout::

    my_app/
      project.json          what was unpacked (do not edit)
      original.kpa          untouched copy of the source package
      key.bin               the package's recovered key
      strings/<lang>.txt    one line per string - edit freely, keep the line count
      icons/icon_big.png    launcher artwork (any size picture works)
      icons/icon_small.png
      banks/0x8000.bin ...  decoded raw banks - replace for advanced edits
      media/...             photos found in the package (read-only export)

``pack`` starts from original.kpa and applies whatever changed.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import __version__
from .editing import (icons, media_files, replace_bank_with_file, set_icon_file,
                      strings_to_text, text_to_strings)
from .images import encode_png, load_image
from .kpa import KPAError, KPAFile
from .resources import language_name

PROJECT_FILE = "project.json"
ICON_NAMES = {0: "icon_small.png", 1: "icon_big.png"}

README = """KPA Creator project
===================

Edit the files here, then run:  kpa-creator pack "{folder}"

  strings/*.txt   One line per piece of text. Line 1 is the app's name.
                  Keep the same number of lines.
  icons/          Replace icon_big.png / icon_small.png with any picture.
                  It is resized automatically (big: 86x86, small: 32x32).
                  If you only replace icon_big.png, the small icon is made from it.
  banks/          Raw decoded data, for advanced users.
  media/          Photos found in the package (export only).

original.kpa and key.bin are needed to pack - leave them in place.
"""


def _icon_name(icon, all_icons) -> str:
    ordered = sorted(all_icons, key=lambda i: i.width)
    return ICON_NAMES.get(ordered.index(icon), f"icon_{icon.width}.png") if len(ordered) <= 2 \
        else f"icon_{icon.width}.png"


def _string_file(bank) -> str:
    return f"{language_name(bank.id)} ({bank.name}).txt"


def unpack(source, folder) -> Path:
    source = Path(source)
    kpa = KPAFile.open(source)
    if not kpa.key_verified:
        raise KPAError("Could not recognise the contents of this package (key not verified)")
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()):
        raise KPAError(f"{folder} already exists and is not empty")
    for sub in ("strings", "icons", "banks", "media"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    (folder / "original.kpa").write_bytes(kpa.raw)
    (folder / "key.bin").write_bytes(kpa.key)

    manifest = {"tool": f"KPA Creator {__version__}", "source": source.name,
                "app_id": kpa.app_id, "title": kpa.title,
                "banks": {}, "strings": {}, "icons": {}}
    for bank in kpa.banks:
        if not bank.size:
            continue
        name = f"{bank.name}_{bank.table}.bin"
        (folder / "banks" / name).write_bytes(bank.data)
        manifest["banks"][name] = {"id": bank.name, "table": bank.table, "contents": bank.describe()}
    for bank in kpa.language_banks():
        name = _string_file(bank)
        text = strings_to_text(kpa.strings(bank))
        (folder / "strings" / name).write_text(text, encoding="utf-8", newline="\n")
        manifest["strings"][name] = bank.name
    found = icons(kpa)
    all_icons = [i for i, _, _ in found]
    for icon, art, size in found:
        name = _icon_name(icon, all_icons)
        png = encode_png(art, size, size)
        (folder / "icons" / name).write_bytes(png)
        manifest["icons"][name] = {"texture": icon.width, "art": size}
    for name, data in media_files(kpa):
        (folder / "media" / name).write_bytes(data)
    (folder / PROJECT_FILE).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (folder / "README.txt").write_text(README.format(folder=folder.name), encoding="utf-8")
    return folder


def pack(folder, output=None, update_md5: bool = True) -> tuple[Path, list[str]]:
    """Build a KPA from a project folder. Returns (output path, list of changes)."""
    folder = Path(folder)
    manifest = json.loads((folder / PROJECT_FILE).read_text(encoding="utf-8"))
    key = (folder / "key.bin").read_bytes()
    original = KPAFile.open(folder / "original.kpa", key=key)
    kpa = KPAFile.open(folder / "original.kpa", key=key)
    changes: list[str] = []

    # 1. raw banks
    for name, info in manifest["banks"].items():
        path = folder / "banks" / name
        if not path.exists():
            continue
        data = path.read_bytes()
        bank = kpa.bank(int(info["id"], 16), info["table"])
        if data.rstrip(b"\0") != bank.data.rstrip(b"\0"):
            replace_bank_with_file(kpa, bank.id, data)
            changes.append(f"bank {bank.name} replaced ({len(data)} bytes)")

    # 2. strings
    for name, bank_id in manifest["strings"].items():
        path = folder / "strings" / name
        if not path.exists():
            continue
        bank = kpa.bank(int(bank_id, 16), "language")
        new = text_to_strings(path.read_text(encoding="utf-8-sig"))
        old = original.strings(original.bank(bank.id, "language"))
        if new != old:
            if bank.changed:
                raise KPAError(f"{name} and banks/ both change {bank.name}; edit only one of them")
            kpa.set_strings(bank, new)
            changes.append(f"text updated: {language_name(bank.id)}")

    # 3. icons
    originals = {name: (art, size, size)
                 for (icon, art, size), name in zip(icons(original), manifest["icons"])}
    edited = {}
    for name in manifest["icons"]:
        path = folder / "icons" / name
        if path.exists() and load_image(path) != originals.get(name):
            edited[name] = path
    if edited:
        found = kpa.icon_bank()
        if found[0].changed:
            raise KPAError("icons/ and banks/ both change the icon bank; edit only one of them")
        if len(edited) == 1:
            # one picture given: use it for every size
            changes.append(f"icons replaced from {next(iter(edited))}")
            set_icon_file(kpa, next(iter(edited.values())))
        else:
            from .editing import art_size, place_art
            from .images import fit_square
            bank, icon_bank = found
            for icon, name in zip(icon_bank.icons, manifest["icons"]):
                if name in edited:
                    rgba, w, h = load_image(edited[name])
                    size = art_size(icon_bank, icon)
                    icon_bank.set_rgba(icon, place_art(icon, size, fit_square(rgba, w, h, size)))
                    changes.append(f"icon replaced: {name}")
            kpa.set_bank_data(bank, icon_bank.build())

    if output is None:
        output = folder / "build" / manifest["source"]
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    kpa.save(output, update_md5=update_md5)
    return output, changes
