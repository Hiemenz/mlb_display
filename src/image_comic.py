"""Full-panel (800x480, 1-bit) comic strip screen.

The strip is the screen: no title bar, no frame, and a left gutter that
carries everything else: a year rail with a tag on the strip's year and its
date beside the tag (how long ago sits on top of the QR code, or there without one). The art gets the full height. Its white scan border
is trimmed first, then it is scaled as large as the panel allows.

    ┌────┬─────────────────────────────────────────┐
    │1950┤ ┌─────────────────────────────────────┐ │
    │    ┃ │                                     │ │
    │1970┫ │           the strip, dithered       │ │
    │▐91▌▶ │                                     │ │
    │Jul5│ └─────────────────────────────────────┘ │
    │    │                                 35 yrs  │
    │2000┤     (wide strips are centred vertically)│
    └────┴─────────────────────────────────────────┘

During an MLB lockout a black pill in the bottom right counts the days, with
the QR code on top of it.

The page stays white paper with black ink in dark mode too (no black edges).
"""
from PIL import Image, ImageDraw, ImageFilter, ImageOps

import comic_lettering
from fetch_comic import LocalCacheSource, Strip, current_strip, date_code, mark_shown, panel_count
from image_assets import _get_font

_W, _H = 800, 480
_GUT = 46                    # left gutter: the year rail and the strip's date
_MARGIN = 2                  # gap above/beside the frame
_TRIM_BELOW = 240            # pixels lighter than this are scan-border white
_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


# --- strip preparation -------------------------------------------------------

def trim_border(gray, pad=2):
    """Crop the white scan border off a grayscale strip (keeps `pad` px; a blank image is returned as is)."""
    box = gray.point(lambda v: 255 if v < _TRIM_BELOW else 0).getbbox()
    if box is None:
        return gray
    left, top, right, bottom = box
    return gray.crop((max(0, left - pad), max(0, top - pad),
                      min(gray.size[0], right + pad), min(gray.size[1], bottom + pad)))


def prepare_strip(gray, max_w, max_h):
    """Grayscale strip → 1-bit image scaled to fit max_w × max_h (aspect kept)."""
    gray = ImageOps.autocontrast(gray.convert('L'), cutoff=1)
    scale = min(max_w / gray.size[0], max_h / gray.size[1])
    size = (max(1, round(gray.size[0] * scale)), max(1, round(gray.size[1] * scale)))
    gray = gray.resize(size, Image.LANCZOS)
    if scale < 1:
        gray = gray.filter(ImageFilter.SHARPEN)
    art = gray.convert('1')    # Floyd-Steinberg dither
    # Diffused error trails into blank paper as dotted streaks: keep white areas white.
    art.paste(1, mask=gray.point(lambda v: 255 if v >= 250 else 0).convert('1', dither=Image.Dither.NONE))
    return art


def strip_layout(size, reserve_right=0):
    """Where a strip of pixel `size` (w, h) lands: (x, y, w, h) on the panel.

    The one fit rule: scale uniformly by min(avail_w / w, avail_h / h) so the
    strip is as large as the panel allows without distortion. The available box
    is everything right of the left gutter (which holds the year rail),
    inside a hairline frame. Wide strips fill the width, tall
    ones fill the height, and whichever dimension is left over is centred.
    """
    avail_w = _W - _GUT - _MARGIN - 2 - reserve_right
    avail_h = _H - 2 * _MARGIN - 2
    scale = min(avail_w / size[0], avail_h / size[1])
    w, h = max(1, round(size[0] * scale)), max(1, round(size[1] * scale))
    left, right = _GUT, _W - _MARGIN - reserve_right
    return left + (right - left - w) // 2, _MARGIN + (_H - 2 * _MARGIN - h) // 2, w, h


# --- QR code to the strip's web page ---------------------------------------------------

_QR_MODULE = 3               # px per module (the short link fits a 29-module code, ~100 px with its quiet zone)
_QR_QUIET = 2                # white modules around it
_LOGO_FRAC = 0.20            # head side as a fraction of the code width (a small code tolerates less covered)


def get_lan_ip():
    """This machine's LAN address (the interface that would reach the internet), else 127.0.0.1."""
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(('10.255.255.255', 1))      # UDP connect sends nothing; it just picks a route
        return sock.getsockname()[0]
    except OSError:
        return '127.0.0.1'
    finally:
        sock.close()


def strip_url(config, strip):
    """Where the QR code points: this strip's page on the comic server, or None before 1950.

    The link is short and all upper-case (`HTTP://HOST:8081/A/DK0`, plus `/GARFIELD` for other comics), so the QR code can use its
    denser alphanumeric mode and stays small. Scheme and host are case-insensitive and the server
    lower-cases the rest. `DK0` is `date_code` of the strip's date.
    """
    host = config.get('comic_qr_host') or get_lan_ip()
    port = config.get('comic_server_port', 8081)
    comic = config.get('comic_name', 'peanuts')
    try:
        path = f'/a/{date_code(strip.date)}' + ('' if comic == 'peanuts' else f'/{comic}')
    except ValueError:                                  # before 1950: there is no code
        return None
    return f'http://{host}:{port}{path}'.upper()


def snoopy_head(size):
    """A small drawn Snoopy head in profile, `size` px square, 1-bit.

    White face with one clean outline (head and long snout merged, no inner lines), a
    big black nose, a droopy black ear and a dot eye. Drawn procedurally at 8x and
    averaged down, so there is no image asset to ship.
    """
    k = 8
    big = size * k
    img = Image.new('L', (big, big), 255)
    d = ImageDraw.Draw(img)

    def box(x0, y0, x1, y1, grow=0.0):
        return [round((v + g) * big / 100) for v, g in zip((x0, y0, x1, y1), (-grow, -grow, grow, grow))]

    face = [(34, 14, 92, 72), (6, 40, 60, 70)]                          # head, snout (facing left)
    for shape in face:                                                   # union outline: grow in black,
        d.ellipse(box(*shape, grow=4), fill=0)
    for shape in face:                                                   # then fill white on top
        d.ellipse(box(*shape), fill=255)
    d.ellipse(box(0, 40, 22, 62), fill=0)                                # nose
    d.polygon([tuple(round(v * big / 100) for v in pt) for pt in
               [(66, 22), (84, 18), (96, 40), (94, 72), (84, 94), (72, 80), (66, 52)]], fill=0)   # ear
    d.ellipse(box(44, 32, 54, 44), fill=0)                               # eye
    d.arc(box(14, 50, 52, 74), 20, 120, fill=0, width=max(2, big // 40))  # smile
    small = img.resize((size, size), Image.LANCZOS)
    return small.point(lambda v: 255 if v > 150 else 0).convert('1')


def qr_image(url, logo=True):
    """1-bit QR code for `url` with its quiet zone, a Snoopy head in the middle if `logo`.

    The head hides part of the code, so it then uses the highest error correction
    (level H) and comes out a little bigger.
    """
    import segno
    matrix = segno.make(url, error='h' if logo else 'l').matrix
    n = len(matrix) + 2 * _QR_QUIET
    img = Image.new('1', (n * _QR_MODULE, n * _QR_MODULE), 1)
    draw = ImageDraw.Draw(img)
    for y, row in enumerate(matrix):
        for x, cell in enumerate(row):
            if cell:
                px, py = (x + _QR_QUIET) * _QR_MODULE, (y + _QR_QUIET) * _QR_MODULE
                draw.rectangle([px, py, px + _QR_MODULE - 1, py + _QR_MODULE - 1], fill=0)
    if logo:
        size = img.size[0]
        side = max(14, round(size * _LOGO_FRAC)) // 2 * 2                    # ~4% of the code area
        art = snoopy_head(side)
        plate = side + 4
        c = size // 2
        draw.rectangle([c - plate // 2, c - plate // 2, c + plate // 2 - 1, c + plate // 2 - 1], fill=1)
        img.paste(art, (c - side // 2, c - side // 2))
    return img


def _years_ago(published, config):
    """Whole years between the strip and the reference date (config['comic_today'] or today)."""
    from datetime import date as _date
    ref = config.get('comic_today') or _date.today()
    return max(0, ref.year - published.year - ((ref.month, ref.day) < (published.month, published.day)))


_TAG_HALF = 11               # half the height of the black year tag
_LINE_H = 16                 # between the lines of text beside the tag
_TEXT_X = 19                 # centre of the tag and its text


def _title_text(strip):
    """The date as the title: the weekday and day, or both days of a shared screen."""
    first = strip.date
    if strip.partner is None:
        text = f'{first:%A}, {first:%B} {first.day}, {first.year}'
    else:
        second = strip.partner.date
        if second.year != first.year:
            text = f'{first:%B} {first.day}, {first.year} & {second:%B} {second.day}, {second.year}'
        elif second.month != first.month:
            text = f'{first:%B} {first.day} & {second:%B} {second.day}, {first.year}'
        else:
            text = f'{first:%B} {first.day} & {second.day}, {first.year}'
    return text.upper()


def _draw_title(img, text, space):
    """Letter `text` big in the blank `space` px above the art. False when it doesn't fit.

    It uses the largest size that fits; the art is never moved or shrunk for it.
    """
    for height in range(_TITLE_MAX, _TITLE_MIN - 1, -2):
        w, h = comic_lettering.width(text, height), comic_lettering.total_height(height)
        if w <= _W - _GUT - 2 * _MARGIN and h <= space - 4:
            img.paste(comic_lettering.render(text, height), ((_GUT + _W - w) // 2, (space - h) // 2))
            return True
    return False


def _ago_text(ago):
    return f'{ago} yr ago' if ago == 1 else f'{ago} yrs ago'


def _draw_ago(draw, ago, qr_xy, qr_width):
    """How long ago, centred on top of the QR code."""
    x, y = qr_xy
    draw.fontmode = '1'
    draw.text((x + qr_width // 2, y - 2), _ago_text(ago), font=_get_font(15), fill=0, anchor='mb')


def _date_lines(strip, ago, dated=True):
    """The short lines under the year tag: the day(s), then how long ago unless `ago` is 0.

    The tag names the first strip's year, so a year is only written here when a
    shared screen's second strip is from another one.
    """
    first = strip.date
    day = f'{_MONTHS[first.month - 1]} {first.day}'
    lines = [day]
    if strip.partner is not None:
        second = strip.partner.date
        if (second.year, second.month) == (first.year, first.month):
            lines = [_MONTHS[first.month - 1], f'{first.day}–{second.day}']
        else:
            lines = [day, f'{_MONTHS[second.month - 1]} {second.day}']
            if second.year != first.year:
                lines.append(str(second.year))
    if not dated:
        lines = []
    if ago:
        lines += [_ago_text(ago).rsplit(' ', 1)[0], 'ago']
    return lines


def _timeline(draw, years, when, lines):
    """Year rail down the left gutter, oldest at the top, with the strip's date on it.

    It spans the first to the last year in `years` and is thick down to `when`.
    A black tag names the year there; `lines` sit under it, or above it when
    there is no room below. Year labels the tag or its text would cover are left out.
    """
    cx, top, bottom = _GUT - 8, 12, _H - 12
    lo, hi = min(years), max(years)
    span = max(1, hi - lo)

    def ypos(year):
        return top + round(max(0, min(1, (year - lo) / span)) * (bottom - top))

    cy = ypos(when.year + (when.timetuple().tm_yday - 1) / 366)
    tag_y = max(_TAG_HALF + 1, min(_H - _TAG_HALF - 2, cy))
    height = len(lines) * _LINE_H
    text_top = tag_y + _TAG_HALF + 4
    if text_top + height > _H - 2:
        text_top = tag_y - _TAG_HALF - 4 - height
    covered = (min(text_top, tag_y - _TAG_HALF) - 7, max(text_top + height, tag_y + _TAG_HALF) + 7)

    draw.fontmode = '1'
    draw.line([cx, top, cx, bottom], fill=0, width=1)
    draw.rectangle([cx - 1, top, cx + 1, cy], fill=0)
    small = _get_font(12)
    placed = []
    # the two ends first, so they win over a decade right next to them
    for year in [lo, hi] + [y for y in range(lo + 1, hi) if y % 10 == 0]:
        y = ypos(year)
        if any(abs(y - other) < 16 for other in placed):
            continue
        placed.append(y)
        if not covered[0] <= y <= covered[1]:
            draw.line([cx - 4, y, cx, y], fill=0, width=1)
            draw.text((cx - 7, y), str(year), font=small, fill=0, anchor='rm')

    draw.rounded_rectangle([2, tag_y - _TAG_HALF, 36, tag_y + _TAG_HALF], radius=3, fill=0)
    draw.text((_TEXT_X, tag_y), str(when.year), font=_get_font(13), fill=1, anchor='mm')
    draw.polygon([(36, tag_y - 6), (cx + 5, tag_y), (36, tag_y + 6)], fill=0)
    font = _get_font(12)
    for i, line in enumerate(lines):
        draw.text((_TEXT_X, text_top + i * _LINE_H + _LINE_H // 2), line, font=font, fill=0, anchor='mm')


_AGO_H = 20                  # room for the "years ago" line on top of the QR code
_TITLE_MAX, _TITLE_MIN = 50, 28          # title capital heights, px
_PAIR_GAP = 8                # between two strips sharing a screen


def pair_layout(sizes, reserve_right=0):
    """Where two stacked strips of pixel `sizes` land: [(x, y, w, h), ...], top first.

    Each is scaled to fit the width and half the height; the pair is centred.
    """
    left, right = _GUT, _W - _MARGIN - reserve_right
    avail_h = (_H - 2 * _MARGIN - _PAIR_GAP) // 2
    fitted = []
    for w, h in sizes:
        scale = min((right - left - 2) / w, avail_h / h)
        fitted.append((max(1, round(w * scale)), max(1, round(h * scale))))
    y = (_H - sum(h for _, h in fitted) - _PAIR_GAP) // 2
    boxes = []
    for w, h in fitted:
        boxes.append((left + (right - left - w) // 2, y, w, h))
        y += h + _PAIR_GAP
    return boxes


def _layout(sizes, reserve_right=0):
    if len(sizes) == 1:
        return [strip_layout(sizes[0], reserve_right)]
    return pair_layout(sizes, reserve_right)


# --- MLB lockout counter ------------------------------------------------------

_PILL_FONT = 16
_PILL_PAD = 9                # beside the text
_PILL_GAP = 3                # between the pill and the QR code above it


def _as_date(value):
    from datetime import date as _date
    if isinstance(value, _date):
        return value
    try:
        return _date.fromisoformat(str(value).strip())
    except ValueError:
        return None


def lockout_words(config):
    """The pill's two halves for the reference date, or None when there is no pill.

    Counts days since `lockout_start`. From `lockout_end` it says the lockout is
    over, for `lockout_over_days` days. A blank or unreadable start turns it off.
    """
    from datetime import date as _date
    today = config.get('comic_today') or _date.today()
    start, end = _as_date(config.get('lockout_start')), _as_date(config.get('lockout_end'))
    if start is None or today < start:
        return None
    if end is not None and today >= end:
        over = (today - end).days < config.get('lockout_over_days', 7)
        return ('LOCKOUT', 'IS OVER!') if over else None
    days = (today - start).days
    return 'LOCKOUT', f'{days} DAY' if days == 1 else f'{days} DAYS'


def lockout_pill(words, stacked=False):
    """1-bit black pill: one line, or two when `stacked` (for a narrow margin)."""
    lines = list(words) if stacked else [(' ' if words[1] == 'IS OVER!' else ' · ').join(words)]
    font = _get_font(_PILL_FONT)
    width = max(round(font.getlength(t)) for t in lines) + 2 * _PILL_PAD
    height = 18 * len(lines) + 10
    img = Image.new('1', (width, height), 1)
    draw = ImageDraw.Draw(img)
    draw.fontmode = '1'
    draw.rounded_rectangle([0, 0, width - 1, height - 1], radius=6, fill=0)
    for i, line in enumerate(lines):
        draw.text((width // 2, 5 + 18 * i + 9), line, font=font, fill=1, anchor='mm')
    return img


def _place_with_pill(sizes, qr, words):
    """Art boxes plus where the QR code and the lockout pill go, none overlapping.

    Returns (boxes, qr_xy, pill, pill_xy). The QR code sits on top of the pill in
    the bottom right corner. The art only shrinks when there is no blank space.
    """
    wide, narrow = lockout_pill(words), lockout_pill(words, stacked=True)
    qw, qh = qr.size if qr is not None else (0, 0)
    boxes = _layout(sizes)
    right = max(x + w for x, _, w, _ in boxes)
    bottom = max(y + h for _, y, _, h in boxes)
    margin = _W - right - _MARGIN - 2

    def column(pill):
        x, y = _W - _MARGIN - pill.width, _H - _MARGIN - pill.height
        qr_xy = None if qr is None else (_W - _MARGIN - qw, y - _PILL_GAP - qh)
        return qr_xy, pill, (x, y)

    def stack_height(pill):
        return pill.height + (_PILL_GAP + qh + _AGO_H if qr is not None else 0)

    for pill in (wide, narrow):                                  # a side margin takes the column
        if margin >= max(qw, pill.width):
            return (boxes, *column(pill))
        moved = _layout(sizes, reserve_right=max(qw, pill.width) + 2)
        if [b[2:] for b in moved] == [b[2:] for b in boxes]:     # sliding the art left is free
            return (moved, *column(pill))
    if bottom <= _H - stack_height(wide) - _MARGIN - 2:          # or a tall band underneath
        return (boxes, *column(wide))
    if bottom <= _H - max(wide.height, qh + _AGO_H if qr is not None else 0) - _MARGIN - 2:
        _, pill, pill_xy = column(wide)                          # a low band: side by side
        left = min(x for x, _, _, _ in boxes)
        return boxes, None if qr is None else (left, _H - qh - _MARGIN), pill, pill_xy
    boxes = _layout(sizes, reserve_right=max(qw, narrow.width) + 2)
    return (boxes, *column(narrow))


def draw_comic_screen(strip, config):
    """Render one Strip (see fetch_comic.Strip) as a full panel."""
    img = Image.new('1', (_W, _H), 1)
    draw = ImageDraw.Draw(img)

    # Strip(s): border trimmed, then as big as the area right of the gutter allows.
    parts = [strip] if strip.partner is None else [strip, strip.partner]
    grays = [trim_border(p.image.convert('L')) for p in parts]
    sizes = [g.size for g in grays]
    boxes = _layout(sizes)
    qr = None
    if config.get('comic_qr', False) and (url := strip_url(config, strip)):
        qr = qr_image(url)
    qr_xy = pill = pill_xy = None
    words = lockout_words(config)
    if words is not None:
        boxes, qr_xy, pill, pill_xy = _place_with_pill(sizes, qr, words)
    elif qr is not None:
        qw, qh = qr.size
        left = min(x for x, _, _, _ in boxes)
        right = max(x + w for x, _, w, _ in boxes)
        bottom = max(y + h for _, y, _, h in boxes)
        if bottom <= _H - qh - _AGO_H - _MARGIN - 2:              # wide strip: free band underneath
            qr_xy = (left, _H - qh - _MARGIN)
        elif right <= _W - _MARGIN - qw - 2:                       # strip leaves a side margin (2x2, Sundays, ...)
            qr_xy = (_W - qw - _MARGIN, _H - qh - _MARGIN)
        elif strip.partner is not None:                            # two stacked strips never shrink for it
            qr = None
        else:                                                      # fills both ways: shrink it for a column
            boxes = _layout(sizes, reserve_right=qw + 2)
            qr_xy = (_W - qw - _MARGIN, _H - qh - _MARGIN)
    for gray, (ax, ay, aw, ah) in zip(grays, boxes):
        img.paste(prepare_strip(gray, aw, ah), (ax, ay))
    if qr is not None:
        img.paste(qr, qr_xy)
    if pill is not None:
        img.paste(pill, pill_xy)

    # The date is a big title wherever there's blank room above the art, but never on a 2x2 grid.
    grid = strip.partner is None and strip.panels == 4
    titled = not grid and _draw_title(img, _title_text(strip), min(y for _, y, _, _ in boxes))

    # How long ago goes on top of the QR code; without one it joins the date on the year rail.
    ago = _years_ago(strip.date, config)
    if qr is not None and ago:
        _draw_ago(draw, ago, qr_xy, qr.size[0])

    # Left gutter: the year rail with this strip's date.
    _timeline(draw, strip.years, strip.date, _date_lines(strip, 0 if qr is not None else ago, dated=not titled))

    return img    # always white paper, even at night: no black edges around the strip


# --- idle-screen hook ----------------------------------------------------------

def comic_idle_image(config, now, source=None, replay_running=None, load=None, all_blocks=False):
    """The comic screen for this moment, or None when it isn't its turn.

    Off unless `idle_comic_rotation` is on. Takes the 15-minute blocks listed in
    `comic_idle_blocks` (default [2, 3], the odd ones, leaving the even blocks to
    other idle views), never interrupts a running off-season replay, and yields
    quietly when there is no strip to show. `all_blocks=True` ignores the block
    list (the off-season hook uses it when there are no moves to show, so the
    comic gets every block).

    Rendering doesn't move the reading place on: call `shown(image)` once it is on screen.
    """
    from util import load_json_file
    if not config.get('idle_comic_rotation', False):
        return None
    if not all_blocks and now.minute // 15 not in config.get('comic_idle_blocks', [2, 3]):
        return None
    if replay_running is None:
        from offseason_replay import _replay_running
        replay_running = _replay_running
    load = load or load_json_file
    if replay_running((load('offseason_replay.json') or {}).get('pid')):
        return None
    strip = current_strip(config, now, source)
    if strip is None:
        return None
    also = '' if strip.partner is None else f' and {strip.partner.date}'
    print(f'Idle: showing comic strip from {strip.date}{also}')
    image = draw_comic_screen(strip, dict(config, comic_today=now.date()))
    image.info['comic'] = (config.get('comic_name', 'peanuts'), strip, now)
    return image


def shown(image):
    """Record that a screen from `comic_idle_image` reached the display (others are ignored)."""
    info = getattr(image, 'info', {}).get('comic')
    if info:
        try:
            mark_shown(*info)
        except OSError as e:
            print(f'Warning: could not save the comic place: {e}')


def main(argv=None):
    """CLI: preview a screen without moving the reading place on.

    `image_comic.py out.png` draws what would show next;
    `image_comic.py out.png --date 1966-10-31` draws that day's strip.
    """
    import argparse
    from datetime import date, datetime
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument('out', help='output image path')
    ap.add_argument('--date', type=date.fromisoformat, help='YYYY-MM-DD')
    ap.add_argument('--comic', default='peanuts')
    args = ap.parse_args(argv)
    config = {'comic_name': args.comic, 'comic_ordered_only': True, 'comic_pair_short': True}
    if args.date:
        source = LocalCacheSource(args.comic)
        art = source.load(args.date)
        strip = None if art is None else Strip(args.date, art, [args.date.year],
                                               panels=panel_count(source, args.date))
    else:
        strip = current_strip(config, datetime.now())
    if strip is None:
        print('no strip available')
        return 1
    draw_comic_screen(strip, config).save(args.out)
    print(f'wrote {args.out} ({strip.date})')
    return 0


if __name__ == '__main__':   # pragma: no cover
    raise SystemExit(main())
