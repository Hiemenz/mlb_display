"""Web pages for the whole comic library, and for the arc the screen's QR code opens.

A Flask blueprint, served on its own by src/comic_web.py and also registered on
the config server (src/config_server.py):

    /comics                              every comic in data/comics
    /comics/<comic>                      years, on this day, random, favorites, blocked
    /comics/<comic>/<year>               the year's months and story arcs
    /comics/<comic>/<year>/<month>       every strip that month
    /comics/<comic>/strip/<date>         one strip: previous/next, arc, favorite/block
    /comics/<comic>/today                this calendar day in every year
    /comics/<comic>/random               a random strip
    /comics/<comic>/saved/<kind>         favorites or blocked
    /comics/<comic>/img/<date>           one strip's image
    /arc/<date>, /a/<code>[/<comic>]     a story arc, in order (the QR code's link)

Strips come from the local, gitignored data/comics cache and are served to your
own LAN only (no authentication, like the config server), so the artwork never
goes anywhere else. Don't forward the port to the internet.
"""
import io
import os
import random
import re
from datetime import date
from urllib.parse import urlsplit

from flask import Blueprint, abort, redirect, render_template, request, send_file, url_for

import comic_prefs
import fetch_comic as fc

_TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates')
comic_bp = Blueprint('comic', __name__, template_folder=_TEMPLATE_DIR)

_NAME_RE = re.compile(r'^[A-Za-z0-9_-]{1,40}$')
MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
          'October', 'November', 'December']


def _comic_name(name=None):
    name = request.args.get('comic', 'peanuts') if name is None else name
    if not _NAME_RE.match(name):
        abort(400)
    return name


def _parse_day(text):
    try:
        return date.fromisoformat(text)
    except ValueError:
        abort(404)


def _library(comic):
    """(source, sorted dates) for a comic that has strips, else 404."""
    source = fc.LocalCacheSource(_comic_name(comic))
    days = sorted(source.available())
    if not days:
        abort(404)
    return source, days


def _comics():
    """Names of the comics with at least one strip."""
    try:
        names = sorted(os.listdir(fc.COMICS_DIR))
    except OSError:
        return []
    return [n for n in names if _NAME_RE.match(n) and fc.LocalCacheSource(n).available()]


def _cards(source, prefs, days):
    """What a strip listing needs to know about each day."""
    blocked = fc.parse_dates(prefs.get('blocked'))
    favorites = fc.parse_dates(prefs.get('favorites'))
    return [{'date': d.isoformat(), 'weekday': d.strftime('%a'), 'blocked': d in blocked,
             'favorite': d in favorites,
             'unchecked': bool(source.panel_count(d)) and not source.is_checked(d)} for d in days]


def _listing(comic, title, source, days, **extra):
    return render_template('comics/strips.html', comic=comic, title=title,
                           strips=_cards(source, fc.load_prefs(comic), days), **extra)


@comic_bp.route('/comics')
def library():
    return render_template('comics/library.html', title='Comics',
                           comics=[(n, len(fc.LocalCacheSource(n).available())) for n in _comics()])


@comic_bp.route('/comics/<comic>')
def comic_home(comic):
    _, days = _library(comic)
    years: dict = {}
    for d in days:
        years[d.year] = years.get(d.year, 0) + 1
    return render_template('comics/home.html', title=comic.title(), comic=comic, total=len(days),
                           years=sorted(years.items()), shown=fc.load_progress(comic).get('shown'))


@comic_bp.route('/comics/<comic>/<int:year>')
def year_page(comic, year):
    source, days = _library(comic)
    months = sorted({d.month for d in days if d.year == year})
    if not months:
        abort(404)
    arcs = [(ds[0].isoformat(), ds[-1].isoformat(), len(ds))
            for ds in fc.all_arcs(fc.load_prefs(comic)) if ds[0].year == year]
    return render_template('comics/year.html', title=f'{comic.title()} {year}', comic=comic, year=year,
                           months=[(m, MONTHS[m - 1]) for m in months], arcs=arcs)


@comic_bp.route('/comics/<comic>/<int:year>/<int:month>')
def month_page(comic, year, month):
    source, days = _library(comic)
    found = [d for d in days if (d.year, d.month) == (year, month)]
    if not found:
        abort(404)
    months = sorted({(d.year, d.month) for d in days})
    i = months.index((year, month))

    def link(ym):
        return url_for('comic.month_page', comic=comic, year=ym[0], month=ym[1])

    return _listing(comic, f'{MONTHS[month - 1]} {year}', source, found,
                    prev=link(months[i - 1]) if i else None,
                    nxt=link(months[i + 1]) if i + 1 < len(months) else None,
                    up=url_for('comic.year_page', comic=comic, year=year))


@comic_bp.route('/comics/<comic>/today')
def on_this_day(comic):
    source, days = _library(comic)
    now = date.today()
    return _listing(comic, f'On this day: {MONTHS[now.month - 1]} {now.day}', source,
                    [d for d in days if (d.month, d.day) == (now.month, now.day)])


@comic_bp.route('/comics/<comic>/saved/<kind>')
def saved_page(comic, kind):
    if kind not in comic_prefs.KINDS:
        abort(404)
    source, days = _library(comic)
    wanted = fc.parse_dates(fc.load_prefs(comic).get(kind))
    return _listing(comic, kind.title(), source, [d for d in days if d in wanted])


@comic_bp.route('/comics/<comic>/random')
def random_strip(comic):
    _, days = _library(comic)
    day = random.choice(days)  # noqa: S311 -- picking a strip to read
    return redirect(url_for('comic.strip_page', comic=comic, day=day.isoformat()))


@comic_bp.route('/comics/<comic>/strip/<day>')
def strip_page(comic, day):
    source, days = _library(comic)
    when = _parse_day(day)
    if when not in days:
        abort(404)
    i = days.index(when)
    prefs = fc.load_prefs(comic)
    arc = next((ds for ds in fc.all_arcs(prefs) if when in ds), None)

    def link(d):
        return url_for('comic.strip_page', comic=comic, day=d.isoformat())

    return render_template(
        'comics/strip.html', comic=comic, title=f'{comic.title()}, {when.strftime("%a")} {when.isoformat()}',
        strip=_cards(source, prefs, [when])[0], prev=link(days[i - 1]) if i else None,
        nxt=link(days[i + 1]) if i + 1 < len(days) else None,
        up=url_for('comic.month_page', comic=comic, year=when.year, month=when.month),
        arc=url_for('comic.arc_page', start=arc[0].isoformat(), comic=comic) if arc else None,
        arc_day=arc.index(when) + 1 if arc else 0, arc_len=len(arc) if arc else 0)


def _same_origin():
    """False for a form posted from some other website through the viewer's browser."""
    if request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return False
    origin = request.headers.get('Origin')
    return not origin or urlsplit(origin).netloc == request.host


@comic_bp.route('/comics/<comic>/strip/<day>/flag', methods=['POST'])
def flag_strip(comic, day):
    if not _same_origin():
        abort(403)
    _, days = _library(comic)
    when = _parse_day(day)
    kind = request.form.get('kind')
    if when not in days:
        abort(404)
    if kind not in comic_prefs.KINDS:
        abort(400)
    comic_prefs.set_flag(comic, when, kind, request.form.get('on') == '1')
    return redirect(url_for('comic.strip_page', comic=comic, day=when.isoformat()), code=303)


def _image_response(comic, day):
    image = fc.LocalCacheSource(comic).load(_parse_day(day))
    if image is None:
        abort(404)
    buf = io.BytesIO()
    image.save(buf, 'PNG')
    buf.seek(0)
    return send_file(buf, mimetype='image/png', max_age=300)    # short: a new panel order changes it


@comic_bp.route('/comics/<comic>/img/<day>')
def strip_image(comic, day):
    return _image_response(_comic_name(comic), day)


@comic_bp.route('/a/<code>')
@comic_bp.route('/a/<code>/<comic>')
@comic_bp.route('/A/<code>')             # paths are case-sensitive and the QR code's is upper-case
@comic_bp.route('/A/<code>/<comic>')
def short_arc(code, comic='peanuts'):
    """The QR code's link: `/a/DK0` (or `/a/DK0/garfield`) is the arc starting on the date `arc_code`
    encoded. Case-insensitive, because the code is printed upper-case."""
    start = fc.arc_start_from_code(code)
    if start is None:
        abort(404)
    return _arc_response(_comic_name(comic.lower()), start)


@comic_bp.route('/arc/<start>')
def arc_page(start):
    return _arc_response(_comic_name(), _parse_day(start))


def _arc_response(comic, start):
    found = fc.find_arc(fc.load_prefs(comic), start)
    if found is None:
        abort(404)
    ds, prev, nxt = found

    def link(d):
        return url_for('comic.arc_page', start=d.isoformat(), comic=comic) if d else None

    return _listing(comic, f'{comic.title()} story arc: {ds[0].isoformat()} to {ds[-1].isoformat()}',
                    fc.LocalCacheSource(comic), ds, prev=link(prev), nxt=link(nxt), numbered=True)
