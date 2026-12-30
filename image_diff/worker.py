"""Isolated PNG decode/encode. C estimates signed Cp differences; stdout only."""
import ctypes as c
import os
from pathlib import Path
import sys

from PIL import Image, UnidentifiedImageError

MAX_PIXELS = 12_000_000
PROFILE = ((0, (28, 29, 138)), (100, (17, 66, 130)), (200, (36, 110, 185)),
           (300, (98, 176, 208)), (400, (252, 247, 87)), (500, (254, 192, 76)),
           (600, (253, 121, 62)), (700, (236, 59, 36)), (766, (136, 46, 16)))


def color_bar(image):
    """Recognize the reference UT Cp palette/layout, calibrated from reference renders."""
    w, h = image.size
    if w*9 != h*16 or w < 1000:
        return None
    x0, x1, y = round(w*1591/2000), round(w*1991/2000), round(h*81/1125)
    row = image.crop((x0, y, x1, y+1)).tobytes()
    for offset, expected in PROFILE:
        i = round(offset*(x1-x0-1)/767)*3
        if max(abs(a-b) for a,b in zip(row[i:i+3], expected)) > 18:
            return None
    return row


def main():
    if hasattr(os, 'nice'):
        os.nice(5)
    a, b, low, high = sys.argv[1:]
    with Image.open(a, formats=['PNG']) as base, Image.open(b, formats=['PNG']) as sub:
        if base.size != sub.size:
            return 3
        w, h = base.size
        if w*h > MAX_PIXELS:
            return 4
        a_rgb, b_rgb = base.convert('RGB'), sub.convert('RGB')
        p, q = color_bar(a_rgb), color_bar(b_rgb)
        if not p or not q or max(abs(x-y) for x,y in zip(p,q)) > 18:
            return 6
        output = (c.c_ubyte * (w*h*3))()
        library = c.CDLL(str(Path(__file__).resolve().with_name('engine.dll' if os.name == 'nt' else 'engine.so')))
        render = library.render_signed
        render.argtypes = [c.c_char_p, c.c_char_p, c.c_void_p, c.c_uint, c.c_uint, c.c_char_p, c.c_uint, c.c_double, c.c_double]
        render.restype = c.c_int
        if not render(a_rgb.tobytes(), b_rgb.tobytes(), output, w, h, p, len(p)//3, float(low), float(high)):
            return 7
        Image.frombytes('RGB', (w,h), bytes(output)).save(sys.stdout.buffer, format='PNG', compress_level=2)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Image.DecompressionBombError:
        sys.exit(4)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        if isinstance(exc, OSError) and ('engine.so' in str(exc) or 'engine.dll' in str(exc)):
            raise
        sys.exit(5)
