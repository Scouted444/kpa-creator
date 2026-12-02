"""Reading and writing VTech KPA packages (KidiZoom Smartwatch apps).

File layout (all integers little-endian)::

    0x000  "VTKiDi" magic, format version bytes
    0x00D  u32 payload offset (0xA00)
    0x023  vendor blob (left untouched)
    0x235  locale, e.g. "CAeng"            0x23F  app ID, e.g. "58-193802-200-317"
    0x400  16-byte vendor checksum (left untouched)
    0x410  MD5 of the stored (scrambled) payload
    0x600  language bank table: magic, u16 count @0x60C, 10-byte entries @0x60E
    0x680  common bank table: u32 count, 12-byte entries @0x684
    0x800  "GAME" record with product code and compatibility ID
    0x9FC  u32 package length minus 0x600
    0xA00  payload, scrambled with a per-package key (see cipher.py)

Bank entries are ``u16 id, u8 0, u32 start, u24 size`` (+ ``u8 type, u8 0`` in
the common table). ``start`` and ``size`` count 256-byte units, and unit ``n``
lives at file offset ``0x600 + n * 0x100``.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import struct
from pathlib import Path

from . import cipher
from .resources import (IconBank, ProgramHeader, StringTable, describe_bank,
                        is_string_table, language_name)

MAGIC = b"VTKiDi"
UNIT = 0x100
UNIT_BASE = 0x600
LANG_TABLE = 0x600
LANG_COUNT = 0x60C
LANG_ENTRIES = 0x60E
LANG_ENTRY_SIZE = 10
LANG_LIMIT = 0x680
COMMON_TABLE = 0x680
COMMON_ENTRIES = 0x684
COMMON_ENTRY_SIZE = 12
COMMON_LIMIT = 0x800
MD5_OFFSET = 0x410
LENGTH_OFFSET = 0x9FC


class KPAError(Exception):
    pass


def _cstring(data: bytes, offset: int, limit: int) -> str:
    raw = data[offset:offset + limit]
    end = raw.find(b"\0")
    return (raw if end < 0 else raw[:end]).decode("latin-1")


def _units(nbytes: int) -> int:
    return (nbytes + UNIT - 1) // UNIT


@dataclass
class Bank:
    id: int
    table: str            # "language" or "common"
    entry: bytes          # original table entry (start/size are rewritten on save)
    start: int            # in units, as found in the file
    size: int             # in units, as found in the file
    data: bytes           # plain (decoded) contents
    changed: bool = False

    @property
    def is_language(self) -> bool:
        return self.table == "language"

    @property
    def type_byte(self) -> int | None:
        return self.entry[10] if self.table == "common" else None

    @property
    def name(self) -> str:
        return f"0x{self.id:04X}"

    def describe(self) -> str:
        return describe_bank(self.id, self.data, self.is_language)


@dataclass
class _Chunk:
    start: int            # original start (units)
    data: bytes
    banks: list           # banks stored in this chunk (empty for gaps)


class KPAFile:
    """A parsed KPA package. Edit banks, then call :meth:`build` or :meth:`save`."""

    def __init__(self, raw: bytes, key: bytes | None = None, name: str = ""):
        self.name = name
        self.raw = bytes(raw)
        if self.raw[:6] != MAGIC:
            raise KPAError("Not a KPA file (missing VTKiDi signature)")
        if len(self.raw) < 0xA00:
            raise KPAError("File is too short to be a KPA package")
        self.header = bytearray(self.raw[:self._payload_offset()])
        self.payload_offset = self._payload_offset()
        self.banks: list[Bank] = []
        self._read_tables()
        encoded = self.raw[self.payload_offset:]
        encoded = encoded[:len(encoded) - len(encoded) % 4]
        self._encoded = encoded
        if key is None:
            key, self.key_score = self._recover_key(encoded)
        else:
            self.key_score = self._score_key(encoded, key)
        self.key = key
        self._plain = cipher.transform(encoded, key, self.payload_offset)
        for bank in self.banks:
            bank.data = self._slice_units(bank.start, bank.size)

    # ------------------------------------------------------------ loading

    @classmethod
    def open(cls, path, key: bytes | None = None) -> "KPAFile":
        path = Path(path)
        return cls(path.read_bytes(), key=key, name=path.name)

    def _payload_offset(self) -> int:
        offset = struct.unpack_from("<I", self.raw, 13)[0]
        if offset < 0xA00 or offset % cipher.SECTOR or offset > len(self.raw):
            raise KPAError(f"Unexpected payload offset 0x{offset:X}")
        return offset

    @property
    def first_unit(self) -> int:
        return (self.payload_offset - UNIT_BASE) // UNIT

    def _read_tables(self) -> None:
        h = self.raw
        count = struct.unpack_from("<H", h, LANG_COUNT)[0]
        if LANG_ENTRIES + count * LANG_ENTRY_SIZE > LANG_LIMIT:
            raise KPAError("Language table is corrupt")
        for i in range(count):
            off = LANG_ENTRIES + i * LANG_ENTRY_SIZE
            self._add_bank(h[off:off + LANG_ENTRY_SIZE], "language")
        count = struct.unpack_from("<I", h, COMMON_TABLE)[0]
        if COMMON_ENTRIES + count * COMMON_ENTRY_SIZE > COMMON_LIMIT:
            raise KPAError("Bank table is corrupt")
        for i in range(count):
            off = COMMON_ENTRIES + i * COMMON_ENTRY_SIZE
            self._add_bank(h[off:off + COMMON_ENTRY_SIZE], "common")

    def _add_bank(self, entry: bytes, table: str) -> None:
        bank_id, start = struct.unpack_from("<HxI", entry)
        size = int.from_bytes(entry[7:10], "little")
        end_unit = _units(len(self.raw) - UNIT_BASE)
        if size and (start < self.first_unit or start + size > end_unit):
            raise KPAError(f"Bank 0x{bank_id:04X} points outside the file")
        self.banks.append(Bank(bank_id, table, bytes(entry), start, size, b""))

    def _slice_units(self, start: int, size: int) -> bytes:
        begin = (start - self.first_unit) * UNIT
        return self._plain[begin:begin + size * UNIT]

    # ------------------------------------------------------------ key recovery

    def _score_key(self, encoded: bytes, key: bytes) -> int:
        """How many known structures decode cleanly with this key."""
        score = 0
        for bank in self.banks:
            if not bank.size:
                continue
            begin = (bank.start - self.first_unit) * UNIT
            sector_begin = begin - begin % cipher.SECTOR
            length = min(bank.size * UNIT, 0x20000)
            stop = min(len(encoded), begin + length)
            stop -= (stop - sector_begin) % 4
            plain = cipher.transform(encoded[sector_begin:stop], key, self.payload_offset + sector_begin)
            data = plain[begin - sector_begin:]
            if IconBank.looks_like(data):
                score += 3
            elif bank.is_language and StringTable.looks_like(data):
                score += 2
            elif ProgramHeader.looks_like(data):
                score += 3
        return score

    def _recover_key(self, encoded: bytes) -> tuple[bytes, int]:
        candidates = cipher.key_candidates(encoded, self.payload_offset)
        if not candidates:
            raise KPAError("Package has no payload to decode")
        best, best_score = candidates[0], -1
        for candidate in candidates:
            score = self._score_key(encoded, candidate)
            if score > best_score:
                best, best_score = candidate, score
        return best, best_score

    @property
    def key_verified(self) -> bool:
        return self.key_score > 0

    # ------------------------------------------------------------ header info

    @property
    def app_id(self) -> str:
        return _cstring(self.header, 0x23F, 24)

    @property
    def locale(self) -> str:
        return _cstring(self.header, 0x235, 10)

    @property
    def product_code(self) -> str:
        return _cstring(self.header, 0x80A, 18)

    @property
    def compatibility_id(self) -> str:
        return _cstring(self.header, 0x81C, 18)

    @property
    def kind(self) -> str:
        return _cstring(self.header, 0x802, 8)

    @property
    def md5_ok(self) -> bool:
        return hashlib.md5(self.raw[self.payload_offset:]).digest() == self.raw[MD5_OFFSET:MD5_OFFSET + 16]

    @property
    def length_ok(self) -> bool:
        return struct.unpack_from("<I", self.raw, LENGTH_OFFSET)[0] == len(self.raw) - UNIT_BASE

    # ------------------------------------------------------------ bank access

    def bank(self, bank_id: int, table: str | None = None) -> Bank:
        for bank in self.banks:
            if bank.id == bank_id and (table is None or bank.table == table):
                return bank
        raise KPAError(f"No bank 0x{bank_id:04X} in this package")

    def set_bank_data(self, bank: Bank, data: bytes) -> None:
        """Replace a bank's contents. Size may change; the file is re-laid out on save."""
        aliases = [b for b in self.banks if b is not bank and b.size and b.start == bank.start]
        for other in aliases:
            other.data, other.changed = bytes(data), True
        bank.data, bank.changed = bytes(data), True

    def language_banks(self) -> list[Bank]:
        return [b for b in self.banks if b.is_language and b.size and is_string_table(b.data)]

    def strings(self, bank: Bank) -> list[str]:
        return StringTable.parse(bank.data).strings

    def set_strings(self, bank: Bank, strings: list[str]) -> None:
        table = StringTable.parse(bank.data)
        old = table.strings
        if len(strings) != len(old):
            raise KPAError(f"{language_name(bank.id)} needs exactly {len(old)} strings, got {len(strings)}")
        if list(strings) == old:
            return
        table.strings = list(strings)
        try:
            data = table.build(len(bank.data))
        except ValueError:
            data = table.build()
            data = data.ljust(_units(len(data)) * UNIT, bytes([table.fill]))
        self.set_bank_data(bank, data)

    @property
    def title(self) -> str:
        banks = self.language_banks()
        if not banks:
            return ""
        strings = self.strings(banks[0])
        return strings[0] if strings else ""

    def set_title(self, title: str, languages: list[int] | None = None) -> None:
        """Rename the app (the first string of each language bank)."""
        for bank in self.language_banks():
            if languages is not None and bank.id not in languages:
                continue
            strings = self.strings(bank)
            strings[0] = title
            self.set_strings(bank, strings)

    def icon_bank(self) -> tuple[Bank, IconBank] | None:
        for bank in self.banks:
            if bank.size and IconBank.looks_like(bank.data):
                return bank, IconBank.parse(bank.data)
        return None

    def program(self) -> tuple[Bank, ProgramHeader] | None:
        for bank in self.banks:
            if bank.size and ProgramHeader.looks_like(bank.data):
                return bank, ProgramHeader.parse(bank.data)
        return None

    # ------------------------------------------------------------ writing

    def _chunks(self) -> list[_Chunk]:
        regions: dict[tuple[int, int], list[Bank]] = {}
        for bank in self.banks:
            if bank.size or bank.data:  # an empty bank that was given data gets a chunk too
                regions.setdefault((bank.start, bank.size), []).append(bank)
        ordered = sorted(regions)
        for (s1, z1), (s2, _) in zip(ordered, ordered[1:]):
            if s1 + z1 > s2:
                raise KPAError("Banks overlap in a way this tool cannot re-lay out")
        chunks = []
        cursor = self.first_unit
        total = _units(len(self._plain)) + self.first_unit
        for start, size in ordered:
            if start > cursor:
                chunks.append(_Chunk(cursor, self._slice_units(cursor, start - cursor), []))
            banks = regions[(start, size)]
            chunks.append(_Chunk(start, banks[0].data, banks))
            cursor = start + size
        if cursor < total:
            chunks.append(_Chunk(cursor, self._slice_units(cursor, total - cursor), []))
        return chunks

    def build(self, update_md5: bool = True) -> bytes:
        header = bytearray(self.header)
        chunks = self._chunks()
        new_start: dict[int, int] = {}
        payload = bytearray()
        pos = self.first_unit
        for chunk in chunks:
            data = chunk.data
            data = data + bytes(_units(len(data)) * UNIT - len(data))
            new_start[chunk.start] = pos
            for bank in chunk.banks:
                bank_new = (pos, len(data) // UNIT)
                self._write_entry(header, bank, *bank_new)
            payload += data
            pos += len(data) // UNIT
        # Empty banks keep their place relative to the data around them.
        for bank in self.banks:
            if not bank.size and not bank.data:
                later = [c.start for c in chunks if c.start >= bank.start]
                self._write_entry(header, bank, new_start[min(later)] if later else pos, 0)
        if len(payload) % cipher.SECTOR:
            payload += bytes(cipher.SECTOR - len(payload) % cipher.SECTOR)
        encoded = cipher.transform(bytes(payload), self.key, self.payload_offset)
        struct.pack_into("<I", header, LENGTH_OFFSET, len(header) + len(encoded) - UNIT_BASE)
        if update_md5:
            header[MD5_OFFSET:MD5_OFFSET + 16] = hashlib.md5(encoded).digest()
        return bytes(header) + encoded

    def _write_entry(self, header: bytearray, bank: Bank, start: int, size: int) -> None:
        if size >= 1 << 24:
            raise KPAError(f"Bank {bank.name} is too large")
        if bank.table == "language":
            base, step = LANG_ENTRIES, LANG_ENTRY_SIZE
            peers = [b for b in self.banks if b.table == "language"]
        else:
            base, step = COMMON_ENTRIES, COMMON_ENTRY_SIZE
            peers = [b for b in self.banks if b.table == "common"]
        off = base + peers.index(bank) * step
        struct.pack_into("<I", header, off + 3, start)
        header[off + 7:off + 10] = size.to_bytes(3, "little")

    def save(self, path, update_md5: bool = True) -> Path:
        path = Path(path)
        data = self.build(update_md5=update_md5)
        # Make sure what we wrote reads back identically before touching the disk.
        check = KPAFile(data, key=self.key)
        for a, b in zip(self.banks, check.banks):
            padded = a.data + bytes(_units(len(a.data)) * UNIT - len(a.data))
            if a.id != b.id or padded != b.data:
                raise KPAError(f"Internal check failed for bank {a.name}; nothing was written")
        path.write_bytes(data)
        return path

    # ------------------------------------------------------------ summary

    def summary(self) -> dict:
        prog = self.program()
        return {
            "file": self.name,
            "size": len(self.raw),
            "app_id": self.app_id,
            "title": self.title,
            "locale": self.locale,
            "kind": self.kind,
            "product_code": self.product_code,
            "compatibility_id": self.compatibility_id,
            "md5_ok": self.md5_ok,
            "length_ok": self.length_ok,
            "key_verified": self.key_verified,
            "key_score": self.key_score,
            "program": None if prog is None else {
                "bank": prog[0].name,
                "load_address": f"0x{prog[1].load_address:08X}",
                "entry_address": f"0x{prog[1].entry_address:08X}",
                "initialized_size": prog[1].initialized_size,
                "memory_size": prog[1].memory_size,
            },
            "banks": [{
                "id": b.name, "table": b.table, "start_unit": b.start, "units": b.size,
                "bytes": len(b.data), "type": b.type_byte, "contents": b.describe(),
            } for b in self.banks],
        }
