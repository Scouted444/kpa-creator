"""Readers and writers for the resource banks found inside a KPA payload."""
from __future__ import annotations

from dataclasses import dataclass, field
import struct

# Text is Windows-1252 ("\x85" is an ellipsis). The five byte values that
# Windows-1252 leaves undefined are passed through as Latin-1.
_DECODE = []
for _b in range(256):
    try:
        _DECODE.append(bytes([_b]).decode("cp1252"))
    except UnicodeDecodeError:
        _DECODE.append(chr(_b))
_ENCODE = {ch: b for b, ch in enumerate(_DECODE)}


def decode_text(raw: bytes) -> str:
    return "".join(_DECODE[b] for b in raw)


def encode_text(text: str) -> bytes:
    try:
        return bytes(_ENCODE[ch] for ch in text)
    except KeyError as exc:
        raise ValueError(f"{text!r} uses a character the watch cannot show: {exc.args[0]!r}") from None

# Language bank IDs seen in KidiZoom Smartwatch packages. The labels come from
# the strings found in each bank (e.g. 0x8007 holds Dutch text).
LANGUAGE_NAMES = {
    0x8005: "English",
    0x8006: "English (UK)",
    0x8007: "Dutch",
    0x8008: "Spanish",
    0x8009: "French",
    0x800A: "German",
}

KNOWN_BANKS = {
    0x8000: "Program (ARM code)",
    0x8002: "Sprite data",
    0x8003: "Graphics",
    0x800C: "Sounds",
    0x800D: "Save data",
    0x800E: "Photos (JPEG)",
    0x8020: "Launcher icons",
    0x801A: "Launcher icons",
}


def language_name(bank_id: int) -> str:
    return LANGUAGE_NAMES.get(bank_id, f"Language 0x{bank_id:04X}")


# ---------------------------------------------------------------- strings

class StringTable:
    """A bank of NUL-terminated strings preceded by a table of u16 offsets.

    The table has one entry per string and the first offset equals the size
    of the table, so the string count is ``first_offset // 2``.
    """

    def __init__(self, strings: list[str], fill: int = 0xFF):
        self.strings = list(strings)
        self.fill = fill

    @staticmethod
    def looks_like(data: bytes) -> bool:
        try:
            StringTable.parse(data)
            return True
        except ValueError:
            return False

    @classmethod
    def parse(cls, data: bytes) -> "StringTable":
        if len(data) < 4:
            raise ValueError("too small for a string table")
        first = struct.unpack_from("<H", data)[0]
        if first < 2 or first % 2 or first >= len(data):
            raise ValueError("bad string table header")
        count = first // 2
        offsets = struct.unpack_from(f"<{count}H", data)
        previous = first
        strings = []
        for off in offsets:
            if off < previous or off >= len(data):
                raise ValueError("string offsets out of order")
            end = data.find(b"\0", off)
            if end < 0:
                raise ValueError("unterminated string")
            strings.append(decode_text(data[off:end]))
            previous = off
        if offsets[0] != first:
            raise ValueError("first string must follow the offset table")
        used = max(data.find(b"\0", o) for o in offsets) + 1
        tail = data[used:]
        fill = tail[0] if tail else 0xFF
        return cls(strings, fill)

    def build(self, size: int | None = None) -> bytes:
        """Serialise. ``size`` pads to that length (raises if it does not fit)."""
        count = len(self.strings)
        body = bytearray()
        offsets = []
        for text in self.strings:
            raw = encode_text(text)
            if b"\0" in raw:
                raise ValueError("strings cannot contain NUL characters")
            offsets.append(count * 2 + len(body))
            body += raw + b"\0"
        if offsets and offsets[-1] > 0xFFFF:
            raise ValueError("string table is larger than 64 KiB")
        data = struct.pack(f"<{count}H", *offsets) + bytes(body)
        if size is not None:
            if len(data) > size:
                raise ValueError(f"strings need {len(data)} bytes but the bank holds {size}")
            data = data.ljust(size, bytes([self.fill]))
        return data


def is_string_table(data: bytes) -> bool:
    return StringTable.looks_like(data) and not IconBank.looks_like(data)


# ---------------------------------------------------------------- icons

ICON_FORMAT_BGRA = 2
_ICON_ENTRY = struct.Struct("<HHHHII")  # index, format, width, height, offset, length


@dataclass
class Icon:
    index: int
    fmt: int
    width: int
    height: int
    offset: int
    length: int


@dataclass
class IconBank:
    """Launcher icons: u16 count, 16-byte entries, then BGRA8888 pixels."""
    data: bytearray
    icons: list[Icon] = field(default_factory=list)

    @staticmethod
    def looks_like(data: bytes) -> bool:
        try:
            IconBank.parse(data)
            return True
        except ValueError:
            return False

    @classmethod
    def parse(cls, data: bytes) -> "IconBank":
        if len(data) < 2 + _ICON_ENTRY.size:
            raise ValueError("too small for an icon bank")
        count = struct.unpack_from("<H", data)[0]
        if not 1 <= count <= 16:
            raise ValueError("implausible icon count")
        icons = []
        for i in range(count):
            icon = Icon(*_ICON_ENTRY.unpack_from(data, 2 + i * _ICON_ENTRY.size))
            if icon.fmt != ICON_FORMAT_BGRA:
                raise ValueError("unknown icon pixel format")
            if not (8 <= icon.width <= 256 and 8 <= icon.height <= 256):
                raise ValueError("implausible icon size")
            if icon.length != icon.width * icon.height * 4 or icon.offset + icon.length > len(data):
                raise ValueError("icon data out of range")
            icons.append(icon)
        return cls(bytearray(data), icons)

    def get_rgba(self, icon: Icon) -> bytes:
        raw = self.data[icon.offset:icon.offset + icon.length]
        return _bgra_tiles_to_rgba(raw, icon.width, icon.height)

    def set_rgba(self, icon: Icon, rgba: bytes) -> None:
        if len(rgba) != icon.width * icon.height * 4:
            raise ValueError("pixel data does not match icon size")
        self.data[icon.offset:icon.offset + icon.length] = _rgba_to_bgra_tiles(rgba, icon.width, icon.height)

    def build(self) -> bytes:
        return bytes(self.data)


TILE = 64  # textures wider than 64 px are stored as 64x64 tiles, row-major


def _tiles(width, height):
    t = min(TILE, width)
    th = min(TILE, height)
    for ty in range(0, height, th):
        for tx in range(0, width, t):
            yield tx, ty, t, th


def _swap_rb(px: bytes) -> bytes:
    out = bytearray(px)
    out[0::4], out[2::4] = px[2::4], px[0::4]
    return bytes(out)


def _bgra_tiles_to_rgba(raw: bytes, width: int, height: int) -> bytes:
    out = bytearray(width * height * 4)
    pos = 0
    for tx, ty, tw, th in _tiles(width, height):
        for row in range(th):
            line = raw[pos:pos + tw * 4]
            pos += tw * 4
            start = ((ty + row) * width + tx) * 4
            out[start:start + tw * 4] = _swap_rb(line)
    return bytes(out)


def _rgba_to_bgra_tiles(rgba: bytes, width: int, height: int) -> bytes:
    out = bytearray()
    for tx, ty, tw, th in _tiles(width, height):
        for row in range(th):
            start = ((ty + row) * width + tx) * 4
            out += _swap_rb(rgba[start:start + tw * 4])
    return bytes(out)


# ---------------------------------------------------------------- program

@dataclass
class ProgramHeader:
    load_address: int
    entry_address: int
    initialized_size: int
    memory_size: int

    @classmethod
    def parse(cls, data: bytes) -> "ProgramHeader":
        if len(data) < 16:
            raise ValueError("too small for a program")
        hdr = cls(*struct.unpack_from("<4I", data))
        if hdr.load_address % 4 or hdr.entry_address % 4 or hdr.load_address < 0x10000:
            raise ValueError("not a program header")
        if data[19] >> 4 != 0xE:  # first instruction must be an unconditional ARM opcode
            raise ValueError("no ARM code after the header")
        if not 16 <= hdr.initialized_size <= hdr.memory_size <= 0x400000:
            raise ValueError("implausible program size")
        if not hdr.load_address < hdr.entry_address < hdr.load_address + hdr.initialized_size:
            raise ValueError("entry point outside the program")
        if hdr.initialized_size > len(data):
            raise ValueError("program larger than its bank")
        return hdr

    @staticmethod
    def looks_like(data: bytes) -> bool:
        try:
            ProgramHeader.parse(data)
            return True
        except ValueError:
            return False


# ---------------------------------------------------------------- media

def find_embedded_files(data: bytes) -> list[tuple[str, int, int]]:
    """Find whole JPEG and PNG files inside a bank: (extension, start, end)."""
    found = []
    pos = 0
    while True:
        start = data.find(b"\x89PNG\r\n\x1a\n", pos)
        if start < 0:
            break
        end = data.find(b"IEND", start)
        if end < 0:
            break
        end += 8
        found.append(("png", start, end))
        pos = end
    pos = 0
    while True:
        start = data.find(b"\xff\xd8\xff", pos)
        if start < 0:
            break
        end = _jpeg_end(data, start)
        if end is None:
            pos = start + 3
            continue
        found.append(("jpg", start, end))
        pos = end
    return sorted(found, key=lambda f: f[1])


def _jpeg_end(data: bytes, start: int) -> int | None:
    """Walk JPEG segments so thumbnails inside EXIF do not end the file early."""
    pos = start + 2
    n = len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker == 0xD9:
            return pos + 2
        length = struct.unpack_from(">H", data, pos + 2)[0]
        if length < 2:
            return None
        pos += 2 + length
        if marker == 0xDA:  # entropy-coded data until the next real marker
            while pos + 1 < n:
                if data[pos] == 0xFF and data[pos + 1] not in (0x00,) and not 0xD0 <= data[pos + 1] <= 0xD7:
                    break
                pos += 1
    return None


def describe_bank(bank_id: int, data: bytes, is_language: bool) -> str:
    if ProgramHeader.looks_like(data):
        return "Program (ARM code)"
    if IconBank.looks_like(data):
        return "Launcher icons"
    if is_language and is_string_table(data):
        return f"Text: {language_name(bank_id)}"
    if data[:3] == b"\xff\xd8\xff":
        return "Photos (JPEG)"
    if not data:
        return "(empty)"
    return KNOWN_BANKS.get(bank_id, "Data")
