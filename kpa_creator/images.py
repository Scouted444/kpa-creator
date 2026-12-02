"""Small dependency-free PNG reader/writer plus resizing for launcher icons.

Pillow is used automatically when installed (so JPEG, GIF, BMP... also work),
but nothing here requires it.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class ImageError(Exception):
    pass


# ---------------------------------------------------------------- PNG writing

def encode_png(rgba: bytes, width: int, height: int) -> bytes:
    if len(rgba) != width * height * 4:
        raise ImageError("pixel buffer does not match size")
    stride = width * 4
    raw = b"".join(b"\0" + rgba[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (PNG_SIGNATURE
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


# ---------------------------------------------------------------- PNG reading

def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode_png(data: bytes) -> tuple[bytes, int, int]:
    """Decode a non-interlaced PNG into RGBA bytes."""
    if data[:8] != PNG_SIGNATURE:
        raise ImageError("not a PNG file")
    pos = 8
    idat = bytearray()
    palette = b""
    trns = b""
    header = None
    while pos < len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            palette = body
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
    if header is None:
        raise ImageError("PNG has no header")
    width, height, depth, ctype, _, _, interlace = header
    if interlace:
        raise ImageError("interlaced PNGs are not supported - re-save without interlacing")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None:
        raise ImageError("unsupported PNG colour type")
    if depth not in (1, 2, 4, 8, 16) or (depth < 8 and ctype not in (0, 3)):
        raise ImageError("unsupported PNG bit depth")
    bits_pp = channels * depth
    bpp = max(1, bits_pp // 8)
    stride = (width * bits_pp + 7) // 8
    raw = zlib.decompress(bytes(idat))
    rows = []
    prev = bytearray(stride)
    p = 0
    for _ in range(height):
        ftype = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if ftype == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                upleft = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(left, prev[i], upleft)) & 255
        elif ftype != 0:
            raise ImageError("corrupt PNG filter")
        rows.append(bytes(line))
        prev = line
    out = bytearray()
    for line in rows:
        if depth == 16:
            line = line[::2]  # keep the high byte of each sample
        if depth < 8:
            per_byte = 8 // depth
            mask = (1 << depth) - 1
            samples = [(line[i // per_byte] >> (8 - depth * (i % per_byte + 1))) & mask for i in range(width)]
        else:
            samples = line
        for x in range(width):
            if ctype == 3:
                idx = samples[x]
                r, g, b = palette[idx * 3:idx * 3 + 3] or b"\0\0\0"
                a = trns[idx] if idx < len(trns) else 255
            elif ctype == 0:
                v = samples[x] * (255 // ((1 << min(depth, 8)) - 1))
                r = g = b = v
                a = 255
            elif ctype == 4:
                r = g = b = samples[x * 2]
                a = samples[x * 2 + 1]
            elif ctype == 2:
                r, g, b = samples[x * 3:x * 3 + 3]
                a = 255
            else:
                r, g, b, a = samples[x * 4:x * 4 + 4]
            out += bytes((r, g, b, a))
    return bytes(out), width, height


# ---------------------------------------------------------------- loading

def load_image(path) -> tuple[bytes, int, int]:
    """Load any image as RGBA. Uses Pillow when available, else the PNG reader."""
    path = Path(path)
    try:
        from PIL import Image  # type: ignore
    except ImportError:
        return decode_png(path.read_bytes())
    with Image.open(path) as im:
        im = im.convert("RGBA")
        return im.tobytes(), im.width, im.height


def resize(rgba: bytes, width: int, height: int, new_w: int, new_h: int) -> bytes:
    """Box-filter downscale / nearest-neighbour upscale, alpha-aware."""
    if (width, height) == (new_w, new_h):
        return bytes(rgba)
    out = bytearray(new_w * new_h * 4)
    for y in range(new_h):
        y0 = y * height // new_h
        y1 = max(y0 + 1, (y + 1) * height // new_h)
        for x in range(new_w):
            x0 = x * width // new_w
            x1 = max(x0 + 1, (x + 1) * width // new_w)
            r = g = b = a = 0
            n = 0
            for sy in range(y0, y1):
                base = (sy * width + x0) * 4
                for sx in range(x1 - x0):
                    pr, pg, pb, pa = rgba[base + sx * 4:base + sx * 4 + 4]
                    r += pr * pa
                    g += pg * pa
                    b += pb * pa
                    a += pa
                    n += 1
            o = (y * new_w + x) * 4
            if a:
                out[o:o + 4] = bytes((r // a, g // a, b // a, a // n))
    return bytes(out)


def fit_square(rgba: bytes, width: int, height: int, size: int) -> bytes:
    """Scale to fit inside a size x size square, centred on transparency."""
    scale = min(size / width, size / height)
    nw, nh = max(1, round(width * scale)), max(1, round(height * scale))
    scaled = resize(rgba, width, height, nw, nh)
    out = bytearray(size * size * 4)
    ox, oy = (size - nw) // 2, (size - nh) // 2
    for y in range(nh):
        start = ((oy + y) * size + ox) * 4
        out[start:start + nw * 4] = scaled[y * nw * 4:(y + 1) * nw * 4]
    return bytes(out)
