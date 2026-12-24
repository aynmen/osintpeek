"""Compares profile pictures by their overall look, with two perceptual hashes.

"dHash" compares neighbouring areas and "pHash" the picture's low frequencies.
Both must agree, which keeps merely similar pictures apart. They recognise the
same picture after resizing or recompression. This is not face recognition: two
different photos of one person do not match.
"""

from __future__ import annotations

import io
import math
from collections import Counter

_SIZE = 32
_COS = [[math.cos(math.pi * u * (2 * x + 1) / (2 * _SIZE)) for x in range(_SIZE)] for u in range(9)]


def _phash(pixels: bytes) -> int:
    rows = [pixels[y * _SIZE:(y + 1) * _SIZE] for y in range(_SIZE)]
    half = [[sum(p * c for p, c in zip(row, _COS[u], strict=True)) for u in range(1, 9)] for row in rows]
    values = [sum(half[y][u] * _COS[v][y] for y in range(_SIZE)) for v in range(1, 9) for u in range(8)]
    middle = sorted(values)[32]
    return sum(1 << i for i, value in enumerate(values) if value > middle)


def picture_hash(data: bytes) -> int | None:
    try:
        from PIL import Image, ImageStat
    except ImportError:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.draft("L", (128, 128))
            grey = image.convert("L")
            small, medium = grey.resize((9, 8)), grey.resize((_SIZE, _SIZE))
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    if ImageStat.Stat(small).stddev[0] < 12:
        return None  # nearly plain: default avatars would all look alike
    pixels = small.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = bits << 1 | (pixels[row * 9 + col] > pixels[row * 9 + col + 1])
    return bits << 64 | _phash(medium.tobytes())


def square(data: bytes) -> bytes | None:
    """The middle of a picture that is not square, as sites cut it for a profile. None for a square one."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.draft("RGB", (256, 256))
            wide, high = image.size
            side = min(wide, high)
            if max(wide, high) < side * 1.05:
                return None
            left, top, out = (wide - side) // 2, (high - side) // 2, io.BytesIO()
            image.convert("RGB").crop((left, top, left + side, top + side)).save(out, "PNG")
            return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def is_drawn_by_site(data: bytes) -> bool:
    """A letter, a pattern or a figure in two flat colours, as sites make for accounts without a picture.
    Thousands of strangers have the same one. Simple logos and line drawings count as well."""
    try:
        from PIL import Image
    except ImportError:
        return False
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.draft("RGB", (256, 256))
            small = image.convert("RGB").resize((64, 64))
    except (OSError, ValueError, Image.DecompressionBombError):
        return False
    raw = small.tobytes()
    colours = Counter(tuple(v // 24 for v in raw[i:i + 3]) for i in range(0, len(raw), 3))
    return sum(n for _, n in colours.most_common(2)) >= 0.75 * 64 * 64


def smaller(data: bytes, side: int = 1000) -> bytes:
    """The picture as a JPEG no larger than this, without the notes that a camera adds."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return data
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.draft("RGB", (side, side))
            out, small = io.BytesIO(), ImageOps.exif_transpose(image).convert("RGB")
            small.thumbnail((side, side))
            small.save(out, "JPEG", quality=90)
            return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return data


def same_picture(a: int, b: int) -> bool:
    low = (1 << 64) - 1
    return (a >> 64 ^ b >> 64).bit_count() <= 6 and ((a ^ b) & low).bit_count() <= 10
