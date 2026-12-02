"""The KPA payload scrambling scheme.

Every little-endian 32-bit word of the payload is stored as::

    stored = plain ^ mask[word_index_in_sector] ^ absolute_sector_number

where a sector is 512 bytes of the *file* (so the first payload sector at file
offset 0xA00 is sector 5) and ``mask`` is a 512-byte (128-word) key.

The key is different for every package. It is never stored in the clear, but it
can be recovered from the package itself: sectors that are all zero in plain
text (padding, empty buffers) come out as ``mask ^ sector_number``. Removing
the sector number makes those sectors identical, so the key is one of the most
repeated normalised sectors. Which one is decided by checking which candidate
turns the package's known structures (string tables, icon bank, program
header) into sensible data.

The same function both encodes and decodes (XOR is its own inverse).
"""
from __future__ import annotations

from collections import Counter
import struct

SECTOR = 512
KEY_SIZE = 512


def _keystream(key: bytes, file_offset: int, length: int) -> bytes:
    if len(key) != KEY_SIZE:
        raise ValueError("A KPA key is exactly 512 bytes")
    if file_offset % SECTOR:
        raise ValueError("Payload must start on a 512-byte sector boundary")
    key_int = int.from_bytes(key, "little")
    first = file_offset // SECTOR
    count = (length + SECTOR - 1) // SECTOR
    out = []
    for s in range(count):
        counter = int.from_bytes(struct.pack("<I", (first + s) & 0xFFFFFFFF) * 128, "little")
        out.append((key_int ^ counter).to_bytes(SECTOR, "little"))
    return b"".join(out)[:length]


def xor_bytes(a: bytes, b: bytes) -> bytes:
    if len(a) != len(b):
        raise ValueError("length mismatch")
    if not a:
        return b""
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(len(a), "little")


def transform(data: bytes, key: bytes, file_offset: int) -> bytes:
    """Encode or decode ``data`` that lives at ``file_offset`` in the KPA file."""
    if len(data) % 4:
        raise ValueError("Payload length must be a multiple of 4 bytes")
    return xor_bytes(bytes(data), _keystream(key, file_offset, len(data)))


def key_candidates(payload: bytes, file_offset: int, limit: int = 16) -> list[bytes]:
    """Most repeated normalised sectors, the likely keys, best first."""
    usable = len(payload) - len(payload) % SECTOR
    normalised = transform(payload[:usable], bytes(KEY_SIZE), file_offset)
    counts = Counter(normalised[i:i + SECTOR] for i in range(0, usable, SECTOR))
    return [block for block, _ in counts.most_common(limit)]
