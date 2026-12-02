"""Tests. Real packages are used too when KPA_SAMPLES points at a folder of .KPA files."""
import os
import struct
from pathlib import Path

import pytest

from kpa_creator import cipher
from kpa_creator.cli import main as cli
from kpa_creator.editing import icons, media_files, set_icon_rgba, strings_to_text, text_to_strings
from kpa_creator.images import decode_png, encode_png, fit_square
from kpa_creator.kpa import KPAError, KPAFile
from kpa_creator.project import pack, unpack
from kpa_creator.resources import StringTable, decode_text, encode_text
from synthetic import make_kpa

SAMPLES = sorted(Path(os.environ.get("KPA_SAMPLES", "/nonexistent")).glob("*.[kK][pP][aA]"))


@pytest.fixture
def raw():
    return make_kpa()[0]


def test_cipher_is_its_own_inverse():
    key = bytes(range(256)) * 2
    data = bytes(range(256)) * 8
    enc = cipher.transform(data, key, 0xA00)
    assert enc != data
    assert cipher.transform(enc, key, 0xA00) == data


def test_key_recovered_and_contents_parsed(raw):
    real_key = make_kpa()[1]
    kpa = KPAFile(raw)
    assert kpa.key == real_key
    assert kpa.key_verified
    assert kpa.title == "Test App"
    assert kpa.app_id == "58-000000-200-999"
    assert kpa.md5_ok and kpa.length_ok
    assert kpa.program()[1].load_address == 0x7C0000
    assert [b.id for b in kpa.language_banks()] == [0x8005, 0x8009]
    assert kpa.strings(kpa.bank(0x8005))[3] == "Café …"


def test_unchanged_rebuild_is_byte_identical(raw):
    assert KPAFile(raw).build() == raw


def test_rename_including_growth(raw, tmp_path):
    kpa = KPAFile(raw)
    long_name = "A really long app name " * 30
    kpa.set_title(long_name)
    out = kpa.save(tmp_path / "x.KPA")
    again = KPAFile.open(out)
    assert again.title == long_name
    assert again.strings(again.bank(0x8009))[0] == long_name
    assert again.md5_ok and again.length_ok and again.key_verified
    assert len(again.bank(0x8005).data) > 512           # the bank grew
    assert again.bank(0x8000).data == kpa.bank(0x8000).data  # program moved but intact
    assert again.bank(0x800F).size == 0


def test_set_icon(raw, tmp_path):
    kpa = KPAFile(raw)
    red = bytes((255, 0, 0, 255)) * (10 * 20)
    assert set_icon_rgba(kpa, red, 10, 20) == [86, 32]
    again = KPAFile(kpa.build())
    for icon, art, size in icons(again):
        mid = ((size // 2) * size + size // 2) * 4
        assert art[mid:mid + 4] == bytes((255, 0, 0, 255))
        assert art[3] == 0  # letterboxed sides stay transparent
    assert len(again.raw) == len(raw)


def test_media_found(raw):
    names = [n for n, _ in media_files(KPAFile(raw))]
    assert names == ["0x800E_000.jpg"]


def test_unpack_edit_pack(raw, tmp_path):
    src = tmp_path / "58-000000-200-999.KPA"
    src.write_bytes(raw)
    folder = unpack(src, tmp_path / "proj")
    out, changes = pack(folder)
    assert changes == [] and out.read_bytes() == raw
    txt = folder / "strings" / "English (0x8005).txt"
    lines = txt.read_text(encoding="utf-8").splitlines()
    lines[0] = "Edited"
    txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (folder / "icons" / "icon_big.png").write_bytes(encode_png(bytes((0, 0, 255, 255)) * 4, 2, 2))
    out, changes = pack(folder, tmp_path / "out.KPA")
    assert len(changes) == 2
    kpa = KPAFile.open(out)
    assert kpa.title == "Edited"
    assert kpa.strings(kpa.bank(0x8009))[0] == "Appli test"
    assert icons(kpa)[0][1][:4] == bytes((0, 0, 255, 255))


def test_wrong_string_count_rejected(raw):
    kpa = KPAFile(raw)
    with pytest.raises(KPAError):
        kpa.set_strings(kpa.bank(0x8005), ["only one"])


def test_unencodable_text_rejected(raw):
    kpa = KPAFile(raw)
    with pytest.raises(ValueError):
        kpa.set_title("snowman ☃")


def test_not_a_kpa():
    with pytest.raises(KPAError):
        KPAFile(b"hello" * 1000)


def test_text_codec_roundtrip():
    every = bytes(range(1, 256))
    assert encode_text(decode_text(every)) == every
    assert text_to_strings(strings_to_text(["a\\b", "line\nbreak", ""])) == ["a\\b", "line\nbreak", ""]


def test_string_table_roundtrip():
    table = StringTable(["one", "two", ""])
    assert StringTable.parse(table.build(64)).strings == ["one", "two", ""]


def test_png_roundtrip_and_fit():
    px = bytes((10, 20, 30, 255, 40, 50, 60, 128)) * 6
    assert decode_png(encode_png(px, 4, 3)) == (px, 4, 3)
    out = fit_square(bytes((1, 2, 3, 255)) * 8, 4, 2, 8)
    assert len(out) == 8 * 8 * 4 and out[3] == 0 and out[(4 * 8 + 4) * 4 + 3] == 255


def test_cli_commands(raw, tmp_path, capsys):
    src = tmp_path / "58-000000-200-999.KPA"
    src.write_bytes(raw)
    assert cli(["info", str(src)]) == 0
    assert "Test App" in capsys.readouterr().out
    assert cli(["verify", str(src)]) == 0
    assert cli(["rename", str(src), "CLI Name"]) == 0
    assert KPAFile.open(tmp_path / "modified" / src.name).title == "CLI Name"
    png = tmp_path / "i.png"
    png.write_bytes(encode_png(bytes((9, 9, 9, 255)) * 16, 4, 4))
    assert cli(["set-icon", str(src), str(png), "-o", str(tmp_path / "i.KPA")]) == 0
    assert cli(["rename", str(src), "x", "-o", str(src)]) == 1   # never overwrite silently
    assert cli(["export", str(src), "-o", str(tmp_path / "exp"), "--banks"]) == 0
    assert (tmp_path / "exp" / "icon_86x86.png").exists()


@pytest.mark.skipif(not SAMPLES, reason="set KPA_SAMPLES to a folder of real .KPA files")
@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.name)
def test_real_package(path, tmp_path):
    kpa = KPAFile.open(path)
    assert kpa.key_verified and kpa.md5_ok and kpa.length_ok
    assert kpa.build() == kpa.raw
    assert kpa.title
    kpa.set_title(kpa.title + " (edited)")
    set_icon_rgba(kpa, bytes((0, 200, 0, 255)) * 4, 2, 2)
    again = KPAFile.open(kpa.save(tmp_path / path.name))
    assert again.title.endswith("(edited)") and again.key_verified and again.md5_ok
    assert again.program()[0].data == kpa.program()[0].data
    assert struct.unpack_from("<I", again.raw, 0x9FC)[0] == len(again.raw) - 0x600
