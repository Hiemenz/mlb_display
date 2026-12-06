"""Pick which comic strip to show, and remember where each story has got to.

This module deliberately contains NO downloader. Where strips come from is a
`ComicSource`; the one that ships, `LocalCacheSource`, reads a gitignored folder:

    data/comics/<comic>/panels/YYYY-MM-DD/NN.png   (scripts/build_comic_cache.py)
    data/comics/<comic>/YYYY-MM-DD.png             (or .jpg/.jpeg/.gif, your own whole strips)

Panels are stitched when a strip is loaded, in the order
config/comic_panel_order.yaml gives, so a new order applies without a rebuild.

Strips play oldest first, one after another. The place is saved in
data/comic_progress.json and only moves when a strip has actually been on the
screen (`mark_shown`), so nothing is skipped while the display is doing
something else.
"""
import json
import os
import random
import re
from datetime import date, timedelta
from datetime import date as _Date    # Strip has a field named 'date' that shadows the type
from typing import NamedTuple, Optional, Protocol

from PIL import Image

from comic_stitch import compose, is_color, parse_orders

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMICS_DIR = os.path.join(_REPO_ROOT, 'data', 'comics')   # gitignored
ORDER_FILE = os.path.join(_REPO_ROOT, 'config', 'comic_panel_order.yaml')
ORDERED_COMIC = 'peanuts'        # the comic ORDER_FILE describes
PROGRESS_FILE = 'comic_progress.json'
MIN_SUNDAY_PANELS = 4            # fewer means one composite image with its panels scrambled inside
SHORT_PANELS = (2, 3)            # these stitch to a single row, so two of them share a screen

_FILE_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})\.(png|jpe?g|gif)$', re.I)
_DIR_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})$')
_orders_cache: dict = {}


def load_orders(path=None):
    """{'YYYY-MM-DD': (order, unsure)} from the reading-order file; {} when it can't be read."""
    path = path or ORDER_FILE
    try:
        stamp = os.stat(path).st_mtime_ns
        if _orders_cache.get(path, (None,))[0] != stamp:
            with open(path) as f:
                _orders_cache[path] = (stamp, parse_orders(f.read()))
    except OSError:
        return {}
    return _orders_cache[path][1]


class ComicSource(Protocol):
    """Where strips come from. Implement these to add a source."""

    def available(self) -> set:
        """Publication dates (datetime.date) of every strip."""
        ...

    def load(self, when: date) -> Optional[Image.Image]:
        """The strip published on `when` as a PIL image, or None if unavailable."""
        ...


def _match_date(m):
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


class LocalCacheSource:
    """Strips stored under data/comics/<comic>/ as panel folders or whole images."""

    def __init__(self, comic='peanuts', root=None, orders=None):
        self.comic = comic
        self.dir = os.path.join(root or COMICS_DIR, comic)
        self.panels_dir = os.path.join(self.dir, 'panels')
        if orders is None:
            orders = load_orders() if comic == ORDERED_COMIC else {}
        self.orders = orders

    @staticmethod
    def _list(path):
        try:
            return os.listdir(path)
        except OSError:
            return []

    def _whole_files(self):
        """{date: file name} for the whole-strip images."""
        out = {}
        for name in self._list(self.dir):
            m = _FILE_RE.match(name)
            if m and (d := _match_date(m)):
                out[d] = name
        return out

    def _panel_files(self, when):
        folder = os.path.join(self.panels_dir, when.isoformat())
        return [os.path.join(folder, n) for n in sorted(self._list(folder)) if n.endswith('.png')]

    def available(self):
        """Every date that has a strip on disk."""
        out = set(self._whole_files())
        for name in self._list(self.panels_dir):
            m = _DIR_RE.match(name)
            if m and (d := _match_date(m)):
                out.add(d)
        return out

    def panel_count(self, when):
        """Stored panels for `when`; 0 for a whole-image strip."""
        return len(self._panel_files(when))

    def is_checked(self, when):
        """True when the panels have a reading order that fits them and isn't marked unsure."""
        entry = self.orders.get(when.isoformat())
        if entry is None or entry[1]:
            return False
        order = entry[0]
        return sorted(order) == list(range(len(order))) and len(order) == self.panel_count(when)

    @staticmethod
    def _open(path):
        """The image file as RGB if it is in colour, else grayscale."""
        with Image.open(path) as im:
            if im.mode in ('1', 'L'):
                return im.convert('L')
            rgb = im.convert('RGB')
            return rgb if is_color(rgb) else rgb.convert('L')

    def load(self, when):
        """The strip, in colour if the source is: stitched from panels, else the whole-image file."""
        try:
            files = self._panel_files(when)
            if files:
                panels = [self._open(path) for path in files]
                entry = self.orders.get(when.isoformat())
                return compose(panels, entry[0] if entry else None)
            name = self._whole_files().get(when)
            if name is None:
                return None
            return self._open(os.path.join(self.dir, name))
        except Exception:
            return None


class Strip(NamedTuple):
    date: date                # original publication date
    image: Image.Image        # RGB for a colour strip, else grayscale
    years: list               # publication years in the source (sorted), for the screen's timeline
    cursor: str = 'in_order'  # which saved place this strip belongs to: 'in_order' or 'sunday'
    partner: Optional['Strip'] = None    # a second short strip sharing the screen, shown below
    panels: int = 0           # stored panels; 0 when unknown (a whole-image strip)


def load_prefs(comic, root=None):
    """Optional data/comics/<comic>/prefs.json.

        {"favorites": ["1966-10-31"], "blocked": ["1971-03-02"]}

    Missing or unreadable files mean no preferences. Dates are ISO strings.
    """
    path = os.path.join(root or COMICS_DIR, comic, 'prefs.json')
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def parse_dates(values):
    """The valid ISO dates in `values`, as a set."""
    out = set()
    for v in values or []:
        try:
            out.add(date.fromisoformat(v))
        except (TypeError, ValueError):
            continue
    return out


_CODE_EPOCH = _Date(1950, 1, 1)
_B36 = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'


def date_code(when):
    """A 3-4 character base-36 code for a date (days since 1950-01-01), as in 'DK0'.

    It depends only on the date, so a printed or displayed code keeps working. It is upper-case
    alphanumeric on purpose: a QR code can then use its denser mode.
    """
    n = (when - _CODE_EPOCH).days
    if n < 0:
        raise ValueError('date is before 1950')
    out = ''
    while True:
        n, r = divmod(n, 36)
        out = _B36[r] + out
        if not n:
            return out


def date_from_code(code):
    """The date `date_code` encoded, or None when `code` is not a valid code."""
    code = (code or '').upper()
    if not 1 <= len(code) <= 5 or any(c not in _B36 for c in code):
        return None
    try:
        return _CODE_EPOCH + timedelta(days=int(code, 36))
    except OverflowError:
        return None


def _wanted_days(config, source, prefs):
    """Cached dates that aren't blocked (and are favorites, with `comic_favorites_only`), oldest first."""
    blocked = parse_dates(prefs.get('blocked'))
    favorites = parse_dates(prefs.get('favorites')) if config.get('comic_favorites_only', False) else None
    return [d for d in sorted(source.available())
            if d not in blocked and (favorites is None or d in favorites)]


def playlist(config, source, prefs):
    """The weekday playlist: every eligible strip's date, oldest first.

    Sundays have their own playlist, so they are left out unless there is nothing else.
    With `comic_ordered_only` only strips with a checked reading order play. If that leaves
    nothing (a cache that wasn't rebuilt into panels), every strip plays and a warning is
    printed.
    """
    wanted = _wanted_days(config, source, prefs)
    days = [d for d in wanted if d.weekday() != 6] or wanted
    ordered_only = (config.get('comic_ordered_only', False)
                    and config.get('comic_name', 'peanuts') == ORDERED_COMIC
                    and hasattr(source, 'is_checked'))
    if ordered_only:
        found = [d for d in days if source.is_checked(d)]
        if found:
            return found
        if days:
            print('Comic: no checked strips in the cache (rebuild it with build_comic_cache.py); showing unchecked strips')
    return days


def sunday_playlist(config, source, prefs):
    """Sunday strips fit to show, oldest first: checked order and real separate panels.

    Always strict about the order, whatever `comic_ordered_only` says: many early
    Sundays are one image with the panels scrambled inside it.
    """
    if not hasattr(source, 'is_checked'):
        return []
    return [d for d in _wanted_days(config, source, prefs)
            if d.weekday() == 6 and source.panel_count(d) >= MIN_SUNDAY_PANELS and source.is_checked(d)]


def load_progress(comic):
    """This comic's saved places: {'in_order': {...}, 'sunday': {...}, 'shown': 'YYYY-MM-DD'}."""
    from util import load_json_file
    entry = (load_json_file(PROGRESS_FILE) or {}).get(comic)
    return entry if isinstance(entry, dict) else {}


def spread_years(days):
    """`days` reordered so the screen hops from year to year instead of reading oldest first.

    Each year keeps its own strips in date order. The result takes one strip from every
    year that still has some, years in a different (fixed) order each round, then
    starts the next round. The same dates always give the same order, so the reading
    place saved between runs stays valid.
    """
    by_year = {}
    for d in sorted(days):
        by_year.setdefault(d.year, []).append(d)
    spread, rnd = [], 0
    while by_year:
        years = sorted(by_year)
        random.Random(rnd).shuffle(years)
        for y in years:
            spread.append(by_year[y].pop(0))
            if not by_year[y]:
                del by_year[y]
        rnd += 1
    return spread


def _saved_day(place):
    """The date in a saved reading place, or None."""
    try:
        return date.fromisoformat((place or {}).get('date'))
    except (TypeError, ValueError):
        return None


def next_index(days, place, now_ts, dwell_seconds):
    """Which date in the playlist is up, given the saved `place` (the last strip actually shown).

    That strip stays up until `dwell_seconds` after it first appeared, then the one
    after it in the list is next. However long ago it was shown, nothing is skipped.
    If it has since left the playlist, the next later date is up. Wraps to the start.
    """
    try:
        saved = date.fromisoformat((place or {}).get('date'))
    except (TypeError, ValueError):
        return 0
    pos = {d: i for i, d in enumerate(days)}
    if saved not in pos:    # gone from the playlist: carry on from the next later date
        later = [d for d in days if d > saved]
        return pos[min(later)] if later else 0
    i = pos[saved]
    if not 0 <= now_ts - place.get('since', 0) < dwell_seconds:
        try:    # 'last' is the second strip of a shared screen: carry on after it
            i = max(i, pos[date.fromisoformat(place.get('last'))])
        except (KeyError, TypeError, ValueError):
            pass
        i += 1
    return i % len(days)


def is_short(source, when):
    """True when the strip is a single row of panels, short enough to share a screen."""
    return hasattr(source, 'panel_count') and source.panel_count(when) in SHORT_PANELS


def _partner(config, source, days, i):
    """The image of the strip after days[i], if the two should share a screen, else None."""
    if not config.get('comic_pair_short', False) or i + 1 >= len(days):
        return None
    if not (is_short(source, days[i]) and is_short(source, days[i + 1])):
        return None
    return source.load(days[i + 1])


def panel_count(source, when):
    """The source's panel count for `when`, or 0 when it can't say."""
    return source.panel_count(when) if hasattr(source, 'panel_count') else 0


def current_strip(config, now, source=None, prefs=None, progress=None):
    """The Strip to show now, or None when the source has nothing usable. Saves nothing.

    On Sundays (`comic_sunday_strips`, default on) a checked Sunday strip is shown if
    there is one; otherwise the next weekday strip. Unreadable strips are skipped.
    With `comic_pair_short`, two short strips in a row come back together (`partner`).
    """
    comic = config.get('comic_name', 'peanuts')
    source = source or LocalCacheSource(comic)
    prefs = load_prefs(comic) if prefs is None else prefs
    progress = load_progress(comic) if progress is None else progress
    cursor, days = 'in_order', []
    if now.weekday() == 6 and config.get('comic_sunday_strips', True):
        cursor, days = 'sunday', sunday_playlist(config, source, prefs)
    if not days:
        cursor, days = 'in_order', playlist(config, source, prefs)
    if not days:
        return None
    dwell = max(0, int(config.get('comic_arc_minutes', 25))) * 60
    place = progress.get(cursor)
    if config.get('comic_spread_years', True):
        gone = _saved_day(place)
        if gone is not None and gone not in days:
            # the strip on screen was blocked or left the list: take the one that followed it
            full = spread_years(days + [gone])
            days = [d for d in full if d != gone]
            start = full.index(gone) % len(days)
        else:
            days = spread_years(days)
            start = next_index(days, place, now.timestamp(), dwell)
    else:
        start = next_index(days, place, now.timestamp(), dwell)
    years = sorted({d.year for d in source.available()})    # the whole run, not just what plays
    for offset in range(len(days)):
        i = (start + offset) % len(days)
        when = days[i]
        image = source.load(when)
        if image is not None:
            second = _partner(config, source, days, i)
            partner = None if second is None else Strip(days[i + 1], second, years, cursor)
            return Strip(when, image, years, cursor, partner, panel_count(source, when))
    return None


def mark_shown(comic, strip, now):
    """Save that `strip` is on the screen: reading moves on from here next time."""
    from util import load_json_file, save_off_results
    data = load_json_file(PROGRESS_FILE) or {}
    entry = data.get(comic) if isinstance(data.get(comic), dict) else {}
    day = strip.date.isoformat()
    place = entry.get(strip.cursor) or {}
    since = place.get('since') if place.get('date') == day else None
    entry[strip.cursor] = {'date': day,
                           'since': now.timestamp() if since is None else since}
    if strip.partner is not None:
        entry[strip.cursor]['last'] = strip.partner.date.isoformat()
    entry['shown'] = day
    data[comic] = entry
    save_off_results(data, PROGRESS_FILE[:-len('.json')])
