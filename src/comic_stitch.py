"""Split per-panel comic data into stored panels, and stitch them into strips.

The Hugging Face Peanuts dataset ships individual panels named
``YYYYMMDD_NN``. NN is often NOT the reading order; the hand-checked orders in
config/comic_panel_order.yaml override it. This module is the pure,
network-free half: validate names, group panels by date, clean them up, and lay
them out as one grayscale image. scripts/build_comic_cache.py saves each date's
panels separately and `fetch_comic.LocalCacheSource` stitches them when a strip
is shown, so a new reading order applies without rebuilding the cache.

Edge cases handled here:
  * malformed names and impossible dates (e.g. 19500230) are ignored;
  * duplicate panel indexes keep the larger image; gaps in the sequence still
    stitch what exists (and are reported as `incomplete`);
  * undecodable, tiny, or blank panels are dropped;
  * panels of slightly different sizes are normalised to a common height per row;
  * single-panel strips pass through unchanged;
  * a four-panel strip is a 2x2 grid; every other strip reads three panels
    across (5 -> 3+2, 7 -> 3+3+1), with a short last row centred;
  * strips the dataset over-segmented (a detector that sliced word balloons and
    sub-panels out of the art) are rejected: more than MAX_DAILY_PANELS on a
    weekday or MAX_SUNDAY_PANELS on a Sunday can't be reassembled reliably;
  * the result is capped in size so a 3 GB dataset doesn't become a 3 GB cache.
"""
import io
import re
from datetime import date, datetime

from PIL import Image, ImageChops, ImageOps

_NAME = re.compile(r'^(\d{8})_(\d{1,3})$')

PANELS_PER_ROW = 3
MIN_PANEL_PX = 24       # anything smaller is a detection artefact
GAP = 6                 # white gutter between panels
MARGIN = 8              # white border around the finished strip
MAX_W, MAX_H = 1000, 640
MAX_PANEL_PX = 480      # stored panels are shrunk to this on their longest side
MAX_DAILY_PANELS = 5     # dailies are 4 panels; more means fragments were detected
MAX_SUNDAY_PANELS = 9    # Sundays are 7-8 panels; beyond 9 grayscale data is fragments
MAX_COLOR_PANELS = 12    # the colour Sundays are cleanly cut, and some really have 10-12
COLOR_SPREAD = 40        # a pixel whose channels differ by more than this is coloured...
COLOR_FRACTION = 0.02    # ...and a panel with more of them than this is in colour
BLANK_STDDEV = 2.0      # a panel this flat (all white / all black) carries nothing


def parse_panel_name(name):
    """('YYYY-MM-DD', index) for a valid panel name, else None."""
    m = _NAME.match(name or '')
    if not m:
        return None
    try:
        d = datetime.strptime(m.group(1), '%Y%m%d').date()
    except ValueError:
        return None
    return d.isoformat(), int(m.group(2))


def is_sunday(date_str):
    return date.fromisoformat(date_str).weekday() == 6


def group_panels(items):
    """Group (panel_name, image_bytes) pairs into {date: {index: bytes}}.

    Invalid names are skipped. A repeated index keeps the larger payload (the
    cleaner crop, in practice).
    """
    out = {}
    for name, data in items:
        parsed = parse_panel_name(name)
        if parsed is None or not data:
            continue
        day, idx = parsed
        panels = out.setdefault(day, {})
        if idx not in panels or len(data) > len(panels[idx]):
            panels[idx] = data
    return out


def iter_date_groups(items):
    """Stream (day, {index: bytes}) groups from (panel_name, bytes) pairs in dataset order.

    The dataset is sorted by date, so a group is complete when the date changes;
    this keeps memory to one strip at a time. A date that reappears later
    (out-of-order data) yields a second group; callers decide how to handle it.
    Invalid names and empty payloads are skipped; duplicate indexes keep the
    larger payload.
    """
    cur, panels = None, {}
    for name, data in items:
        parsed = parse_panel_name(name)
        if parsed is None or not data:
            continue
        day, idx = parsed
        if day != cur:
            if panels:
                yield cur, panels
            cur, panels = day, {}
        if idx not in panels or len(data) > len(panels[idx]):
            panels[idx] = data
    if panels:
        yield cur, panels


def is_color(img):
    """True when an RGB image is visibly coloured (not just a tinted or RGB-encoded scan)."""
    r, g, b = img.resize((64, 64)).split()
    spread = ImageChops.subtract(ImageChops.lighter(ImageChops.lighter(r, g), b),
                                 ImageChops.darker(ImageChops.darker(r, g), b))
    return sum(spread.histogram()[COLOR_SPREAD + 1:]) > COLOR_FRACTION * 64 * 64


def _decode(data):
    """PIL image from bytes, RGB if it is in colour and grayscale if not; None when unusable."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return None
    rgb = img.convert('RGB')
    img = rgb if is_color(rgb) else img.convert('L')
    if min(img.size) < MIN_PANEL_PX:
        return None
    extrema = img.convert('L').getextrema()
    if extrema[1] - extrema[0] <= BLANK_STDDEV:
        return None
    return img


def row_sizes(n):
    """Panels per row: 2x2 for four, else full rows of PANELS_PER_ROW then the rest (7 -> [3, 3, 1])."""
    if n == 4:
        return [2, 2]
    full, rest = divmod(n, PANELS_PER_ROW)
    return [PANELS_PER_ROW] * full + ([rest] if rest else [])


def _mode(images):
    """'RGB' if any of them is in colour, else grayscale."""
    return 'RGB' if any(i.mode == 'RGB' for i in images) else 'L'


def _row_image(imgs):
    """Panels side by side at the median height, white gutters between."""
    h = sorted(i.size[1] for i in imgs)[len(imgs) // 2]
    scaled = [i.resize((max(1, round(i.size[0] * h / i.size[1])), h), Image.LANCZOS) for i in imgs]
    w = sum(i.size[0] for i in scaled) + GAP * (len(scaled) - 1)
    row = Image.new(_mode(scaled), (w, h), 'white')
    x = 0
    for i in scaled:
        row.paste(i, (x, 0))
        x += i.size[0] + GAP
    return row


def stitch(images):
    """One strip (colour if any panel is) from ordered panel images, laid out as `row_sizes` says."""
    if len(images) == 1:
        return ImageOps.expand(images[0], MARGIN, fill='white')
    rows, start = [], 0
    for count in row_sizes(len(images)):
        rows.append(_row_image(images[start:start + count]))
        start += count
    width = max(r.size[0] for r in rows)
    height = sum(r.size[1] for r in rows) + GAP * (len(rows) - 1)
    canvas = Image.new(_mode(rows), (width, height), 'white')
    y = 0
    for r in rows:
        canvas.paste(r, ((width - r.size[0]) // 2, y))    # short last row is centred
        y += r.size[1] + GAP
    return ImageOps.expand(canvas, MARGIN, fill='white')


def cap_size(img, max_w=MAX_W, max_h=MAX_H):
    """Downscale (never upscale) so the strip fits within max_w x max_h."""
    scale = min(max_w / img.size[0], max_h / img.size[1], 1.0)
    if scale >= 1.0:
        return img
    return img.resize((max(1, round(img.size[0] * scale)), max(1, round(img.size[1] * scale))),
                      Image.LANCZOS)


def skip_reason(day, n_panels, color=False):
    """Why a date's strip should not be built, or None when the panel count is sane."""
    limit = MAX_DAILY_PANELS
    if is_sunday(day):
        limit = MAX_COLOR_PANELS if color else MAX_SUNDAY_PANELS
    if n_panels > limit:
        return f'over-segmented ({n_panels} panels)'
    return None


def reading_order(images, order):
    """`images` rearranged by a hand-checked `order` (positions, left to right).

    An order that doesn't name each position exactly once is ignored, so a strip
    whose panel count changed is never silently cut down.
    """
    if order and sorted(order) == list(range(len(images))):
        return [images[i] for i in order]
    return images


def compose(images, order=None):
    """The finished strip from panels in dataset order, rearranged by `order` when it fits them."""
    return cap_size(stitch(reading_order(images, order)))


def split_strip(day, panels):
    """(panel images, meta) for one date's {index: bytes} panels, in dataset order.

    The list is empty when the date is skipped; meta['skipped'] then says why
    ('over-segmented (N panels)' or 'no usable panels'). Otherwise meta is
    {'panels': used, 'expected': highest index + 1, 'incomplete': bool}.
    A panel's position in the list is what a reading order refers to.
    """
    if skip_reason(day, len(panels), color=True):                 # too many even for colour: don't decode
        return [], {'skipped': skip_reason(day, len(panels))}
    images = [img for img in (_decode(panels[idx]) for idx in sorted(panels)) if img is not None]
    reason = skip_reason(day, len(panels), color=_mode(images) == 'RGB')
    if reason:
        return [], {'skipped': reason}
    if not images:
        return [], {'skipped': 'no usable panels'}
    expected = max(panels) + 1
    return [cap_size(i, MAX_PANEL_PX, MAX_PANEL_PX) for i in images], {
        'panels': len(images), 'expected': expected, 'incomplete': len(images) < expected}


_ORDER_LINE = re.compile(r'^"(\d{4}-\d{2}-\d{2})":\s*\[([\d,\s]*)\]\s*(#.*)?$')


def parse_orders(text):
    """{'YYYY-MM-DD': (order, unsure)} from the reading-order file.

    Read line by line, not as YAML, because the "# unsure" comment carries meaning.
    """
    out = {}
    for line in text.splitlines():
        m = _ORDER_LINE.match(line.strip())
        if m:
            order = [int(x) for x in m[2].split(',') if x.strip()]
            out[m[1]] = (order, 'unsure' in (m[3] or ''))
    return out
