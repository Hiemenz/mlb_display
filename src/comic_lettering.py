"""Our own hand lettering for the comic screen's date title, in the manner of the strip's.

Only what a date needs: capitals, digits, comma and ampersand. Each character is
drawn here as pen strokes (no comic artwork or font file is used), on a grid
100 units tall with y = 0 at the top of a capital and 100 on the baseline. The
pen is a slightly slanted oval nib, wider than it is tall, so upright strokes
come out heavier than level ones.

A stroke is a list of (x, y) points. A "curve" stroke is smoothed through its
points; a "line" stroke runs straight between them, keeping its corners sharp.
"""
import math

from PIL import Image, ImageDraw


def _line(*pts):
    return ('line', pts)


def _curve(*pts):
    return ('curve', pts)


def _loop(*pts):
    return ('loop', pts)


_O = _loop((29, 2), (48, 12), (56, 40), (53, 74), (40, 96), (24, 98), (8, 83), (3, 54), (8, 22), (18, 6))

# character: (advance width, strokes)
GLYPHS = {
    'A': (54, [_line((2, 100), (25, 2), (30, 2), (52, 99)), _line((13, 70), (42, 68))]),
    'B': (49, [_line((7, 3), (8, 99)),
               _curve((7, 4), (27, 1), (41, 11), (40, 31), (26, 45), (9, 48)),
               _curve((9, 48), (31, 47), (46, 60), (46, 82), (32, 97), (8, 99))]),
    'C': (51, [_curve((48, 18), (38, 4), (24, 3), (9, 19), (3, 50), (8, 81), (22, 98), (38, 96), (49, 82))]),
    'D': (53, [_line((7, 3), (8, 99)),
               _curve((7, 4), (26, 3), (43, 17), (50, 46), (44, 78), (28, 96), (8, 99))]),
    'E': (45, [_line((41, 3), (8, 5), (7, 98), (43, 96)), _line((8, 49), (34, 47))]),
    'F': (43, [_line((41, 3), (8, 5), (8, 100)), _line((8, 50), (33, 48))]),
    'G': (55, [_curve((48, 17), (37, 3), (22, 4), (8, 21), (3, 52), (9, 83), (24, 98), (40, 94), (49, 78),
                      (49, 61)), _line((30, 59), (51, 58))]),
    'H': (52, [_line((7, 3), (8, 99)), _line((45, 2), (45, 99)), _line((8, 51), (45, 48))]),
    'I': (18, [_line((9, 3), (9, 99))]),
    'J': (41, [_curve((33, 3), (34, 40), (33, 76), (26, 95), (13, 98), (3, 84))]),
    'L': (41, [_line((8, 3), (8, 97), (39, 95))]),
    'M': (66, [_line((3, 100), (13, 2), (33, 70), (51, 2), (63, 99))]),
    'N': (53, [_line((7, 100), (8, 3), (45, 98), (46, 1))]),
    'O': (60, [_O]),
    'P': (47, [_line((7, 3), (8, 100)),
               _curve((7, 4), (28, 2), (43, 13), (43, 35), (29, 51), (9, 54))]),
    'R': (50, [_line((7, 3), (8, 100)),
               _curve((7, 4), (28, 2), (42, 13), (41, 34), (27, 49), (9, 52)),
               _curve((22, 52), (33, 69), (47, 99))]),
    'S': (47, [_curve((41, 15), (30, 3), (15, 5), (7, 20), (13, 38), (31, 51), (42, 69), (38, 89), (23, 99),
                      (5, 87))]),
    'T': (47, [_line((2, 6), (45, 3)), _line((23, 5), (24, 100))]),
    'U': (52, [_curve((7, 2), (6, 40), (8, 76), (18, 95), (30, 98), (41, 87), (46, 62), (46, 2))]),
    'V': (50, [_line((3, 2), (22, 98), (27, 98), (47, 1))]),
    # the strip's rounded W: two bowls sharing a short middle stem
    'W': (70, [_curve((7, 2), (5, 45), (7, 82), (15, 97), (26, 94), (33, 76), (34, 38)),
               _curve((34, 38), (35, 76), (42, 95), (54, 97), (62, 80), (65, 45), (64, 2))]),
    'Y': (50, [_curve((3, 3), (10, 28), (25, 52)), _curve((48, 2), (38, 28), (25, 52)),
               _line((25, 52), (24, 100))]),
    '0': (52, [_loop((26, 3), (43, 16), (47, 50), (42, 84), (26, 98), (10, 85), (5, 52), (10, 17))]),
    '1': (31, [_line((5, 21), (21, 3), (21, 100))]),
    '2': (48, [_curve((7, 22), (16, 6), (31, 3), (42, 17), (38, 38), (22, 63), (6, 96)),
               _line((6, 96), (45, 94))]),
    '3': (47, [_curve((8, 13), (23, 2), (38, 10), (38, 30), (28, 44), (17, 48)),
               _curve((17, 48), (35, 50), (43, 66), (40, 86), (25, 98), (6, 90))]),
    '4': (52, [_line((35, 100), (35, 3), (4, 70), (49, 68))]),
    '5': (48, [_line((40, 4), (12, 5), (9, 46)),
               _curve((9, 46), (24, 38), (39, 46), (44, 68), (35, 91), (20, 99), (5, 90))]),
    '6': (49, [_curve((39, 5), (21, 20), (9, 45), (6, 70), (13, 92), (28, 99), (41, 87), (43, 69),
                      (31, 54), (18, 56), (8, 69))]),
    '7': (47, [_line((4, 6), (43, 3)), _curve((43, 3), (28, 42), (17, 100))]),
    '8': (49, [_loop((25, 3), (38, 12), (37, 31), (25, 45), (12, 33), (11, 13)),
               _loop((25, 45), (41, 59), (43, 82), (27, 98), (10, 87), (8, 64))]),
    '9': (48, [_curve((40, 29), (30, 48), (14, 49), (6, 34), (10, 13), (25, 3), (38, 11), (40, 30),
                      (38, 62), (28, 100))]),
    ',': (20, [_curve((11, 91), (11, 100), (4, 116))]),
    '&': (62, [_curve((54, 98), (36, 74), (15, 40), (12, 17), (23, 4), (35, 10), (34, 26), (21, 41),
                      (7, 61), (7, 83), (20, 98), (37, 91), (48, 73), (52, 55))]),
}

_WIDEN = 1.14                # the glyphs above are drawn a little narrow
_SPACE = 32                  # width of a space
_TRACKING = 8                # between characters
_NIB = (6.4, 4.3, -20)       # half-width, half-height and slant (degrees) of the pen, in units
_DESCENT = 22                # room below the baseline for the comma's tail and the pen
_PAD = 8                     # room around the grid for the pen
_SCALE = 4                   # drawn this many times too big, then shrunk, for even edges


def _spline(pts, closed):
    """Points along a Catmull-Rom curve through `pts`."""
    if closed:
        ctrl = [pts[-1], *pts, pts[0], pts[1]]
    else:
        ctrl = [pts[0], *pts, pts[-1]]
    out = []
    for p0, p1, p2, p3 in zip(ctrl, ctrl[1:], ctrl[2:], ctrl[3:]):
        for step in range(12):
            t = step / 12
            out.append(tuple(
                0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t
                       + (3 * b - a - 3 * c + d) * t * t * t)
                for a, b, c, d in zip(p0, p1, p2, p3)))
    out.append(ctrl[-2])
    return out


def _nib(radius):
    """The pen's outline as offsets, `radius` units-to-pixels already applied."""
    rx, ry, slant = _NIB
    a = math.radians(slant)
    out = []
    for i in range(16):
        t = 2 * math.pi * i / 16
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append(((x * math.cos(a) - y * math.sin(a)) * radius, (x * math.sin(a) + y * math.cos(a)) * radius))
    return out


def width(text, height):
    """How wide `text` is with capitals `height` px tall. Characters we lack raise KeyError."""
    units = sum(_SPACE if ch == ' ' else GLYPHS[ch][0] * _WIDEN for ch in text) + _TRACKING * max(0, len(text) - 1)
    return math.ceil((units + 2 * _PAD) * height / 100)


def total_height(height):
    """The full height of a line: capitals, the pen and the comma's tail."""
    return math.ceil((100 + _DESCENT + 2 * _PAD) * height / 100)


def render(text, height):
    """`text` as a 1-bit image, black on white, with capitals `height` px tall."""
    k = height * _SCALE / 100
    size = (width(text, height), total_height(height))
    big = Image.new('L', (size[0] * _SCALE, size[1] * _SCALE), 255)
    draw = ImageDraw.Draw(big)
    pen = _nib(k)
    x = _PAD
    for ch in text:
        if ch == ' ':
            x += _SPACE + _TRACKING
            continue
        advance, strokes = GLYPHS[ch]
        for kind, pts in strokes:
            path = list(pts) if kind == 'line' else _spline(pts, kind == 'loop')
            path = [((x + px * _WIDEN) * k, (_PAD + py) * k) for px, py in path]
            for (x0, y0), (x1, y1) in zip(path, path[1:]):
                steps = max(1, int(math.hypot(x1 - x0, y1 - y0) / (1.5 * _SCALE)))
                for i in range(steps + 1):
                    cx, cy = x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps
                    draw.polygon([(cx + dx, cy + dy) for dx, dy in pen], fill=0)
        x += advance * _WIDEN + _TRACKING
    small = big.resize(size, Image.LANCZOS)
    return small.point(lambda v: 255 if v > 140 else 0).convert('1', dither=Image.Dither.NONE)
