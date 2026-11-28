"""Pick which comic strip to show, and remember where each story has got to.

This module deliberately contains NO downloader. Where strips come from is a
`ComicSource`; the one that ships, `LocalCacheSource`, reads a gitignored folder:

    data/comics/<comic>/panels/YYYY-MM-DD/NN.png   (scripts/build_comic_cache.py)
    data/comics/<comic>/YYYY-MM-DD.png             (or .jpg/.jpeg/.gif, your own whole strips)

Panels are stitched when a strip is loaded, in the order
config/comic_panel_order.yaml gives, so a new order applies without a rebuild.

Strips play as story arcs, one strip after another. The place is saved in
data/comic_progress.json and only moves when a strip has actually been on the
screen (`mark_shown`), so nothing is skipped while the display is doing
something else.
"""
import hashlib
import json
import os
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
    position: int             # 0-based position within its arc
    total: int                # strips in the arc
    years: list               # publication years in the arc (sorted)
    label: str = ''           # prefix for the gutter's 'n of N' counter, e.g. 'Day'
    arc_start: Optional[_Date] = None   # first date of the arc being shown; keys the web page
    cursor: str = 'daily'     # which saved place this strip belongs to: 'daily' or 'sunday'
    slot: int = 0             # position in that playlist


class Item(NamedTuple):
    """One playlist entry."""
    date: date
    position: int
    arc: list                 # the arc's strip dates


def load_prefs(comic, root=None):
    """Optional data/comics/<comic>/prefs.json.

        {"favorites": ["1966-10-31"], "blocked": ["1971-03-02"], "arcs": [...]}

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


def arc_dates(arc):
    """The strip dates of one prefs.json arc: its stored 'dates', else every non-Sunday from start to end."""
    try:
        if arc.get('dates'):
            return sorted(date.fromisoformat(x) for x in arc['dates'])
        start, end = date.fromisoformat(arc['start']), date.fromisoformat(arc['end'])
    except (AttributeError, KeyError, TypeError, ValueError):
        return []
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    return [d for d in days if d.weekday() != 6]


_CODE_EPOCH = _Date(1950, 1, 1)
_B36 = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'


def arc_code(start):
    """A 3-4 character base-36 code for an arc's start date (days since 1950-01-01), as in 'DK0'.

    It depends only on the date, so a printed or displayed code keeps working when the arcs are
    rebuilt. It is upper-case alphanumeric on purpose: a QR code can then use its denser mode.
    """
    n = (start - _CODE_EPOCH).days
    if n < 0:
        raise ValueError('arc starts before 1950')
    out = ''
    while True:
        n, r = divmod(n, 36)
        out = _B36[r] + out
        if not n:
            return out


def arc_start_from_code(code):
    """The start date `arc_code` encoded, or None when `code` is not a valid code."""
    code = (code or '').upper()
    if not 1 <= len(code) <= 5 or any(c not in _B36 for c in code):
        return None
    try:
        return _CODE_EPOCH + timedelta(days=int(code, 36))
    except OverflowError:
        return None


def all_arcs(prefs):
    """Every arc in prefs as a list of its dates, oldest first."""
    return sorted((ds for ds in (arc_dates(a) for a in prefs.get('arcs') or []) if ds), key=lambda ds: ds[0])


def find_arc(prefs, start):
    """(strip dates, previous arc start, next arc start) for the arc starting on `start`, or None."""
    arcs = all_arcs(prefs)
    for i, ds in enumerate(arcs):
        if ds[0] == start:
            return ds, arcs[i - 1][0] if i else None, arcs[i + 1][0] if i + 1 < len(arcs) else None
    return None


def _mix_key(when):
    """A fixed shuffle key, so neighbouring arcs come from different years.

    It depends only on the arc's start date: adding or removing other arcs (new
    reading orders, a blocked strip) doesn't reshuffle the ones already there.
    """
    return hashlib.sha256(when.isoformat().encode()).digest()


def _arc_playlist(arcs, keep_day, keep_arc):
    out = []
    for arc in sorted(arcs, key=lambda ds: _mix_key(ds[0])):
        days = [d for d in arc if keep_day(d)]
        if days and keep_arc(days):
            out += [Item(d, i, days) for i, d in enumerate(days)]
    return out


def playlist(config, source, prefs):
    """The weekday playlist: every eligible arc, strip by strip, in a mixed order.

    Blocked strips are always dropped, as are non-favorites with `comic_favorites_only`.
    With `comic_ordered_only` an arc plays only if every one of its remaining strips has
    a checked reading order, so stories never have holes. If that leaves nothing (a
    cache that wasn't rebuilt into panels), every arc plays and a warning is printed.
    A comic with no arcs plays its strips oldest first.
    """
    blocked = parse_dates(prefs.get('blocked'))
    favorites = parse_dates(prefs.get('favorites')) if config.get('comic_favorites_only', False) else None
    present = source.available()

    def wanted(d):
        return d not in blocked and (favorites is None or d in favorites)

    arcs = all_arcs(prefs)
    ordered_only = (config.get('comic_ordered_only', False)
                    and config.get('comic_name', 'peanuts') == ORDERED_COMIC
                    and hasattr(source, 'is_checked'))

    def build(checked):
        if arcs:
            # A strip missing from the cache is a hole too, so it counts against a checked arc.
            if checked:
                return _arc_playlist(arcs, wanted, lambda ds: all(d in present and source.is_checked(d) for d in ds))
            return _arc_playlist(arcs, lambda d: wanted(d) and d in present, lambda ds: True)
        return [Item(d, 0, [d]) for d in sorted(present)
                if wanted(d) and (not checked or source.is_checked(d))]

    if ordered_only:
        found = build(True)
        if found:
            return found
        print('Comic: no fully checked arcs in the cache (rebuild it with build_comic_cache.py); showing unchecked strips')
    return build(False)


def sunday_playlist(config, source, prefs):
    """Sunday strips fit to show: checked order and real separate panels, in a mixed order.

    Always strict about the order, whatever `comic_ordered_only` says: many early
    Sundays are one image with the panels scrambled inside it.
    """
    if not hasattr(source, 'is_checked'):
        return []
    blocked = parse_dates(prefs.get('blocked'))
    favorites = parse_dates(prefs.get('favorites')) if config.get('comic_favorites_only', False) else None
    days = [d for d in source.available()
            if d.weekday() == 6 and d not in blocked and (favorites is None or d in favorites)
            and source.panel_count(d) >= MIN_SUNDAY_PANELS and source.is_checked(d)]
    return [Item(d, 0, [d]) for d in sorted(days, key=_mix_key)]


def load_progress(comic):
    """This comic's saved places: {'daily': {...}, 'sunday': {...}, 'shown': 'YYYY-MM-DD'}."""
    from util import load_json_file
    entry = (load_json_file(PROGRESS_FILE) or {}).get(comic)
    return entry if isinstance(entry, dict) else {}


def next_index(items, place, now_ts, dwell_seconds):
    """Which playlist entry is up, given the saved `place` (the last strip actually shown).

    That strip stays up until `dwell_seconds` after it first appeared, then the one
    after it is next. However long ago it was shown, nothing is skipped. If it has
    since left the playlist, whatever now sits at its old position is next.
    """
    if not place:
        return 0
    for i, item in enumerate(items):
        if item.date.isoformat() == place.get('date'):
            held = 0 <= now_ts - place.get('since', 0) < dwell_seconds
            return i if held else (i + 1) % len(items)
    return int(place.get('index', 0)) % len(items)


def current_strip(config, now, source=None, prefs=None, progress=None):
    """The Strip to show now, or None when the source has nothing usable. Saves nothing.

    On Sundays (`comic_sunday_strips`, default on) a checked Sunday strip is shown if
    there is one; otherwise the next strip of the current arc. Unreadable strips are
    skipped.
    """
    comic = config.get('comic_name', 'peanuts')
    source = source or LocalCacheSource(comic)
    prefs = load_prefs(comic) if prefs is None else prefs
    progress = load_progress(comic) if progress is None else progress
    cursor, items = 'daily', []
    if now.weekday() == 6 and config.get('comic_sunday_strips', True):
        cursor, items = 'sunday', sunday_playlist(config, source, prefs)
    if not items:
        cursor, items = 'daily', playlist(config, source, prefs)
    if not items:
        return None
    dwell = max(0, int(config.get('comic_arc_minutes', 25))) * 60
    start = next_index(items, progress.get(cursor), now.timestamp(), dwell)
    has_arcs = cursor == 'daily' and bool(prefs.get('arcs'))
    for offset in range(len(items)):
        i = (start + offset) % len(items)
        item = items[i]
        image = source.load(item.date)
        if image is not None:
            return Strip(item.date, image, item.position, len(item.arc), sorted({d.year for d in item.arc}),
                         label='Day' if has_arcs else '', arc_start=item.arc[0] if has_arcs else None,
                         cursor=cursor, slot=i)
    return None


def mark_shown(comic, strip, now):
    """Save that `strip` is on the screen: the story moves on from here next time."""
    from util import load_json_file, save_off_results
    data = load_json_file(PROGRESS_FILE) or {}
    entry = data.get(comic) if isinstance(data.get(comic), dict) else {}
    day = strip.date.isoformat()
    place = entry.get(strip.cursor) or {}
    since = place.get('since') if place.get('date') == day else None
    entry[strip.cursor] = {'date': day, 'index': strip.slot,
                           'since': now.timestamp() if since is None else since}
    entry['shown'] = day
    data[comic] = entry
    save_off_results(data, PROGRESS_FILE[:-len('.json')])
