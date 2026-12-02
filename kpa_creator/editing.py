"""High-level edits shared by the command line and the window app."""
from __future__ import annotations

from .images import fit_square, load_image
from .kpa import KPAError, KPAFile, _units, UNIT
from .resources import Icon, IconBank, find_embedded_files

# Visible artwork size inside each icon texture. The rest of the texture is
# transparent padding; the watch shows only the top-left corner.
DEFAULT_ART_SIZE = {128: 86, 64: 32, 32: 32}


def art_size(bank: IconBank, icon: Icon) -> int:
    """Size of the visible square of an icon.

    Known texture sizes use the fixed artwork size the watch uses; anything
    else is measured from the alpha channel.
    """
    if icon.width == icon.height and icon.width in DEFAULT_ART_SIZE:
        return DEFAULT_ART_SIZE[icon.width]
    rgba = bank.get_rgba(icon)
    w, h = icon.width, icon.height
    right = bottom = 0
    for y in range(h):
        row = rgba[y * w * 4:(y + 1) * w * 4]
        alphas = row[3::4]
        if any(alphas):
            bottom = y + 1
            right = max(right, max(i for i, a in enumerate(alphas) if a) + 1)
    measured = max(right, bottom)
    return measured or DEFAULT_ART_SIZE.get(icon.width, icon.width)


def icon_art(bank: IconBank, icon: Icon) -> tuple[bytes, int]:
    """The visible artwork of an icon as a square RGBA image."""
    size = art_size(bank, icon)
    rgba = bank.get_rgba(icon)
    out = bytearray()
    for y in range(size):
        start = y * icon.width * 4
        out += rgba[start:start + size * 4]
    return bytes(out), size


def place_art(icon: Icon, size: int, art: bytes) -> bytes:
    """Put square artwork into the top-left of a transparent texture."""
    tex = bytearray(icon.width * icon.height * 4)
    for y in range(size):
        start = y * icon.width * 4
        tex[start:start + size * 4] = art[y * size * 4:(y + 1) * size * 4]
    return bytes(tex)


def set_icon_rgba(kpa: KPAFile, rgba: bytes, width: int, height: int) -> list[int]:
    """Replace every launcher icon with this picture. Returns the sizes written."""
    found = kpa.icon_bank()
    if found is None:
        raise KPAError("This package has no launcher icon bank")
    bank, icons = found
    written = []
    for icon in icons.icons:
        size = art_size(icons, icon)
        art = fit_square(rgba, width, height, size)
        icons.set_rgba(icon, place_art(icon, size, art))
        written.append(size)
    kpa.set_bank_data(bank, icons.build())
    return written


def set_icon_file(kpa: KPAFile, path) -> list[int]:
    rgba, w, h = load_image(path)
    return set_icon_rgba(kpa, rgba, w, h)


def icons(kpa: KPAFile) -> list[tuple[Icon, bytes, int]]:
    """(icon, visible RGBA artwork, artwork size) for each launcher icon."""
    found = kpa.icon_bank()
    if found is None:
        return []
    _, bank = found
    return [(icon, *icon_art(bank, icon)) for icon in bank.icons]


def media_files(kpa: KPAFile) -> list[tuple[str, bytes]]:
    """Every JPEG/PNG stored whole inside the package: (suggested name, bytes)."""
    out = []
    for bank in kpa.banks:
        if not bank.size:
            continue
        for n, (ext, start, end) in enumerate(find_embedded_files(bank.data)):
            out.append((f"{bank.name}_{n:03d}.{ext}", bank.data[start:end]))
    return out


def replace_bank_with_file(kpa: KPAFile, bank_id: int, data: bytes) -> None:
    bank = kpa.bank(bank_id)
    kpa.set_bank_data(bank, data + bytes(_units(len(data)) * UNIT - len(data)))


# ---------------------------------------------------------------- text files

def escape_line(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")


def unescape_line(line: str) -> str:
    out = []
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            nxt = line[i + 1]
            out.append({"n": "\n", "r": "\r", "\\": "\\"}.get(nxt, "\\" + nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def strings_to_text(strings: list[str]) -> str:
    return "".join(escape_line(s) + "\n" for s in strings)


def text_to_strings(text: str) -> list[str]:
    lines = text.splitlines()
    return [unescape_line(line) for line in lines]
