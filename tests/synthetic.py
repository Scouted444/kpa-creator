"""Build fake-but-structurally-valid KPA packages for tests.

No VTech data is involved: the key, program and artwork are all made up here.
"""
from __future__ import annotations

import hashlib
import random
import struct

from kpa_creator import cipher
from kpa_creator.kpa import UNIT, UNIT_BASE
from kpa_creator.resources import IconBank, StringTable, _rgba_to_bgra_tiles


def _pad(data: bytes) -> bytes:
    return data + bytes(-len(data) % UNIT)


def make_icon_bank() -> bytes:
    entries = [(1, 2, 128, 128, 0x200, 0x10000), (0, 2, 64, 64, 0x10200, 0x4000)]
    data = bytearray(0x14200)
    struct.pack_into("<H", data, 0, len(entries))
    for i, e in enumerate(entries):
        struct.pack_into("<HHHHII", data, 2 + i * 16, *e)
    for _, _, w, h, off, length in entries:
        art = 86 if w == 128 else 32
        rgba = bytearray(w * h * 4)
        for y in range(art):
            for x in range(art):
                rgba[(y * w + x) * 4:(y * w + x) * 4 + 4] = bytes((x * 3 % 256, y * 3 % 256, 200, 255))
        data[off:off + length] = _rgba_to_bgra_tiles(bytes(rgba), w, h)
    assert IconBank.looks_like(bytes(data))
    return bytes(data)


def make_program() -> bytes:
    body = bytes.fromhex("10402de9") + bytes(range(256)) * 40
    header = struct.pack("<4I", 0x7C0000, 0x7C0010, 16 + len(body), 16 + len(body) + 0x100)
    return _pad(header + body)


def make_kpa(seed: int = 1, title: str = "Test App") -> tuple[bytes, bytes]:
    rng = random.Random(seed)
    key = bytes(rng.getrandbits(8) for _ in range(512))

    english = StringTable([title, "Start", "Quit game?", "Café …"]).build(512)
    french = StringTable(["Appli test", "Démarrer", "Quitter ?", "été"]).build(512)
    sprites = _pad(bytes(rng.getrandbits(8) for _ in range(5000)))
    zeros = bytes(UNIT * 24)          # padding the key is recovered from
    jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xda\x00\x02" + b"\x12\x34" * 50 + b"\xff\xd9"
    photos = _pad(jpeg + bytes(300))

    layout = [  # (id, table, data, type)
        (0x8002, "common", sprites, 0),
        (0x8005, "language", english, None),
        (0x8009, "language", french, None),
        (0x800D, "common", zeros, 3),
        (0x800E, "common", photos, 0),
        (0x800F, "common", b"", 0),
        (0x8020, "language", make_icon_bank(), None),
        (0x8000, "common", make_program(), 0),
    ]
    header = bytearray(0xA00)
    header[0:6] = b"VTKiDi"
    header[6:10] = bytes((2, 8, 1, 1))
    struct.pack_into("<I", header, 13, 0xA00)
    header[0x23:0x233] = bytes(rng.getrandbits(8) for _ in range(0x210))
    header[0x234:0x23A] = b"\x01CAeng"
    header[0x23F:0x250] = b"58-000000-200-999"
    header[0x600:0x60C] = bytes.fromhex("bd869b5a80004a0000020002")
    header[0x800:0x806] = b"\x00\x80GAME"
    header[0x80A:0x81B] = b"KT-000000-000-000"
    header[0x81C:0x82D] = b"58-000000-001-001"

    payload = bytearray()
    unit = (0xA00 - UNIT_BASE) // UNIT
    lang, common = [], []
    for bank_id, table, data, kind in layout:
        size = len(data) // UNIT
        if table == "language":
            lang.append(struct.pack("<HxI", bank_id, unit) + size.to_bytes(3, "little"))
        else:
            common.append(struct.pack("<HxI", bank_id, unit) + size.to_bytes(3, "little") + bytes((kind, 0)))
        payload += data
        unit += size
    payload += bytes(-len(payload) % 512)
    struct.pack_into("<H", header, 0x60C, len(lang))
    header[0x60E:0x60E + 10 * len(lang)] = b"".join(lang)
    struct.pack_into("<I", header, 0x680, len(common))
    header[0x684:0x684 + 12 * len(common)] = b"".join(common)
    encoded = cipher.transform(bytes(payload), key, 0xA00)
    struct.pack_into("<I", header, 0x9FC, 0xA00 + len(encoded) - UNIT_BASE)
    header[0x410:0x420] = hashlib.md5(encoded).digest()
    header[0x400:0x410] = bytes(rng.getrandbits(8) for _ in range(16))
    return bytes(header) + encoded, key
