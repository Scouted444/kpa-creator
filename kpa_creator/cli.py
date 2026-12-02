"""Command line interface. Run with no arguments to open the window app."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .editing import icons, media_files, replace_bank_with_file, set_icon_file, strings_to_text, text_to_strings
from .images import encode_png
from .kpa import KPAError, KPAFile
from .project import pack, unpack
from .resources import language_name


def _out_path(src: Path, given) -> Path:
    if given:
        return Path(given)
    # Keep the original file name: the watch finds apps by it.
    return src.parent / "modified" / src.name


def _parse_id(text: str) -> int:
    return int(text, 16) if text.lower().startswith("0x") else int(text, 16)


def _save(kpa: KPAFile, src: Path, args) -> None:
    out = _out_path(src, args.output)
    if out.resolve() == src.resolve() and not args.in_place:
        raise KPAError("Refusing to overwrite the input file; pass --in-place to allow it")
    out.parent.mkdir(parents=True, exist_ok=True)
    kpa.save(out, update_md5=not args.keep_md5)
    print(f"Saved {out}")


def cmd_info(args) -> int:
    kpa = KPAFile.open(args.file)
    info = kpa.summary()
    if args.json:
        print(json.dumps(info, indent=2))
        return 0
    print(f"File:           {info['file']} ({info['size']:,} bytes)")
    print(f"App name:       {info['title'] or '(unknown)'}")
    print(f"App ID:         {info['app_id']}")
    print(f"Locale:         {info['locale']}")
    print(f"Product code:   {info['product_code']}  (compatible with {info['compatibility_id']})")
    print(f"Checksum (MD5): {'OK' if info['md5_ok'] else 'MISMATCH'}")
    print(f"Decoding key:   {'recovered and verified' if info['key_verified'] else 'NOT VERIFIED'}")
    if info["program"]:
        p = info["program"]
        print(f"Program:        bank {p['bank']}, loads at {p['load_address']}, "
              f"entry {p['entry_address']}, {p['initialized_size']:,} bytes")
    print("\nBanks:")
    for b in info["banks"]:
        print(f"  {b['id']}  {b['table']:<8}  {b['bytes']:>9,} bytes  {b['contents']}")
    return 0


def cmd_strings(args) -> int:
    kpa = KPAFile.open(args.file)
    for bank in kpa.language_banks():
        if args.lang and bank.id != _parse_id(args.lang):
            continue
        print(f"== {language_name(bank.id)} ({bank.name})")
        for i, s in enumerate(kpa.strings(bank)):
            print(f"{i:4}  {s}")
    return 0


def cmd_rename(args) -> int:
    src = Path(args.file)
    kpa = KPAFile.open(src)
    old = kpa.title
    langs = [_parse_id(x) for x in args.lang] if args.lang else None
    kpa.set_title(args.name, langs)
    print(f"Renamed '{old}' -> '{args.name}'")
    _save(kpa, src, args)
    return 0


def cmd_set_icon(args) -> int:
    src = Path(args.file)
    kpa = KPAFile.open(src)
    sizes = set_icon_file(kpa, args.image)
    print("Icon replaced (" + ", ".join(f"{s}x{s}" for s in sizes) + ")")
    _save(kpa, src, args)
    return 0


def cmd_set_strings(args) -> int:
    src = Path(args.file)
    kpa = KPAFile.open(src)
    bank = kpa.bank(_parse_id(args.lang), "language")
    kpa.set_strings(bank, text_to_strings(Path(args.textfile).read_text(encoding="utf-8-sig")))
    print(f"Updated {language_name(bank.id)} text")
    _save(kpa, src, args)
    return 0


def cmd_replace_bank(args) -> int:
    src = Path(args.file)
    kpa = KPAFile.open(src)
    replace_bank_with_file(kpa, _parse_id(args.bank), Path(args.datafile).read_bytes())
    print(f"Replaced bank {args.bank}")
    _save(kpa, src, args)
    return 0


def cmd_export(args) -> int:
    kpa = KPAFile.open(args.file)
    out = Path(args.output or Path(args.file).with_suffix("")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    count = 0
    for icon, art, size in icons(kpa):
        (out / f"icon_{size}x{size}.png").write_bytes(encode_png(art, size, size))
        count += 1
    for name, data in media_files(kpa):
        (out / name).write_bytes(data)
        count += 1
    for bank in kpa.language_banks():
        (out / f"strings {language_name(bank.id)}.txt").write_text(
            strings_to_text(kpa.strings(bank)), encoding="utf-8")
        count += 1
    if args.banks:
        for bank in kpa.banks:
            if bank.size:
                (out / f"bank_{bank.name}_{bank.table}.bin").write_bytes(bank.data)
                count += 1
    print(f"Exported {count} files to {out}")
    return 0


def cmd_unpack(args) -> int:
    src = Path(args.file)
    folder = Path(args.output) if args.output else src.with_name(src.stem + "_project")
    unpack(src, folder)
    print(f"Unpacked to {folder}\nEdit the files there, then run: kpa-creator pack \"{folder}\"")
    return 0


def cmd_pack(args) -> int:
    out, changes = pack(args.folder, args.output, update_md5=not args.keep_md5)
    for c in changes or ["no changes - output is identical to the original"]:
        print(f"  * {c}")
    print(f"Saved {out}")
    return 0


def cmd_verify(args) -> int:
    ok = True
    for name in args.files:
        kpa = KPAFile.open(name)
        rebuilt = kpa.build(update_md5=False) == kpa.raw
        good = kpa.key_verified and kpa.md5_ok and kpa.length_ok and rebuilt
        ok &= good
        print(f"{'OK  ' if good else 'FAIL'} {name}: key={'yes' if kpa.key_verified else 'no'} "
              f"md5={'ok' if kpa.md5_ok else 'bad'} length={'ok' if kpa.length_ok else 'bad'} "
              f"rebuild={'identical' if rebuilt else 'differs'}")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kpa-creator",
        description="Open, edit and rebuild VTech KidiZoom Smartwatch app packages (.KPA). "
                    "Run without a command to open the window app.")
    p.add_argument("--version", action="version", version=f"KPA Creator {__version__}")
    sub = p.add_subparsers(dest="command")

    def saving(sp):
        sp.add_argument("-o", "--output", help="where to save (default: modified/<same name> next to the input)")
        sp.add_argument("--in-place", action="store_true", help="allow overwriting the input file")
        sp.add_argument("--keep-md5", action="store_true",
                        help="leave the stored checksum unchanged instead of updating it")

    sp = sub.add_parser("gui", help="open the window app")
    sp.add_argument("file", nargs="?")

    sp = sub.add_parser("info", help="show what is inside a KPA")
    sp.add_argument("file")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser("strings", help="list the text in a KPA")
    sp.add_argument("file")
    sp.add_argument("--lang", help="language bank, e.g. 0x8005")
    sp.set_defaults(func=cmd_strings)

    sp = sub.add_parser("rename", help="change the app's name on the watch menu")
    sp.add_argument("file")
    sp.add_argument("name")
    sp.add_argument("--lang", action="append", help="only this language bank (repeatable)")
    saving(sp)
    sp.set_defaults(func=cmd_rename)

    sp = sub.add_parser("set-icon", help="replace the launcher icon with a picture")
    sp.add_argument("file")
    sp.add_argument("image")
    saving(sp)
    sp.set_defaults(func=cmd_set_icon)

    sp = sub.add_parser("set-strings", help="replace one language's text from a .txt file (one line per string)")
    sp.add_argument("file")
    sp.add_argument("lang", help="language bank, e.g. 0x8005")
    sp.add_argument("textfile")
    saving(sp)
    sp.set_defaults(func=cmd_set_strings)

    sp = sub.add_parser("replace-bank", help="replace a whole decoded bank (advanced)")
    sp.add_argument("file")
    sp.add_argument("bank", help="bank id, e.g. 0x8000")
    sp.add_argument("datafile")
    saving(sp)
    sp.set_defaults(func=cmd_replace_bank)

    sp = sub.add_parser("export", help="save icons, photos and text out of a KPA")
    sp.add_argument("file")
    sp.add_argument("-o", "--output")
    sp.add_argument("--banks", action="store_true", help="also save every decoded bank")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("unpack", help="turn a KPA into an editable project folder")
    sp.add_argument("file")
    sp.add_argument("-o", "--output")
    sp.set_defaults(func=cmd_unpack)

    sp = sub.add_parser("pack", help="build a KPA from a project folder")
    sp.add_argument("folder")
    sp.add_argument("-o", "--output")
    sp.add_argument("--keep-md5", action="store_true")
    sp.set_defaults(func=cmd_pack)

    sp = sub.add_parser("verify", help="check that KPA files decode and rebuild exactly")
    sp.add_argument("files", nargs="+")
    sp.set_defaults(func=cmd_verify)
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in (None, "gui"):
        from .gui import run
        return run(getattr(args, "file", None))
    try:
        return args.func(args)
    except BrokenPipeError:  # output piped into e.g. `head`
        return 0
    except (KPAError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
