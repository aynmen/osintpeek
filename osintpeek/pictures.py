"""Compares profile pictures by their overall look, with two perceptual hashes.

"dHash" compares neighbouring areas and "pHash" the picture's low frequencies.
Both must agree, which keeps merely similar pictures apart. They recognise the
same picture after resizing or recompression. This is not face recognition: two
different photos of one person do not match.
"""

from __future__ import annotations

import io
import math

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


def same_picture(a: int, b: int) -> bool:
    low = (1 << 64) - 1
    return (a >> 64 ^ b >> 64).bit_count() <= 6 and ((a ^ b) & low).bit_count() <= 10
