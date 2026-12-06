"""Panel cache, date-order playback, block/favorite flags and the comic web pages."""
import json
import sys
from datetime import date, datetime, timedelta

import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, 'scripts')
import build_comic_cache as build
import comic_prefs as cp
import comic_stitch as cs
import comic_web
import fetch_comic as fc
import image_comic as ic

MONDAY = datetime(2026, 11, 2, 12, 0)
SUNDAY = datetime(2026, 11, 8, 12, 0)
ARC_A = [date(1965, 3, 1), date(1965, 3, 2), date(1965, 3, 3)]
ARC_B = [date(1975, 6, 2), date(1975, 6, 3)]
SUN = date(1980, 1, 6)
PREFS = {'arcs': [{'dates': [d.isoformat() for d in ds]} for ds in (ARC_A, ARC_B)]}


def _panel(shade=0, width=60):
    img = Image.new('L', (width, 60), 255)
    ImageDraw.Draw(img).rectangle([10, 10, width - 10, 50], fill=shade)
    return img


def _store(root, day, n=4, comic='peanuts'):
    folder = root / comic / 'panels' / day.isoformat()
    folder.mkdir(parents=True)
    for i in range(n):
        _panel(i * 50).save(folder / f'{i:02d}.png')


def _orders(days, n=4, unsure=()):
    return {d.isoformat(): (list(range(n)), d in unsure) for d in days}


@pytest.fixture
def library(tmp_path, monkeypatch):
    """A cache holding two arcs and a Sunday, all with checked orders."""
    for d in ARC_A + ARC_B + [SUN]:
        _store(tmp_path, d)
    (tmp_path / 'peanuts' / 'prefs.json').write_text(json.dumps(PREFS))
    order_file = tmp_path / 'order.yaml'
    order_file.write_text(''.join(f'"{d.isoformat()}": [0, 1, 2, 3]\n' for d in ARC_A + ARC_B + [SUN]))
    monkeypatch.setattr(fc, 'COMICS_DIR', str(tmp_path))
    monkeypatch.setattr(fc, 'ORDER_FILE', str(order_file))
    monkeypatch.setattr('util._DATA_DIR', str(tmp_path / 'state'))
    return tmp_path


# --- panel cache -----------------------------------------------------------------

def test_panels_are_stitched_in_the_saved_order_without_a_rebuild(tmp_path):
    day = ARC_A[0]
    _store(tmp_path, day)
    plain = fc.LocalCacheSource('peanuts', str(tmp_path), orders={}).load(day)
    swapped = fc.LocalCacheSource('peanuts', str(tmp_path), orders={day.isoformat(): ([3, 1, 2, 0], False)}).load(day)
    assert plain.size == swapped.size
    top_left = (30, 30)
    assert plain.getpixel(top_left) == 0 and swapped.getpixel(top_left) == 150


def test_order_file_edits_are_picked_up(tmp_path):
    path = tmp_path / 'order.yaml'
    assert fc.load_orders(str(path)) == {}
    path.write_text('"1965-03-01": [0]\n')
    assert fc.load_orders(str(path)) == {'1965-03-01': ([0], False)}


def test_orders_only_apply_to_the_comic_they_describe(tmp_path):
    assert fc.LocalCacheSource('garfield', str(tmp_path)).orders == {}


@pytest.mark.parametrize('entry, ok', [(([0, 1, 2, 3], False), True), (([0, 1, 2, 3], True), False),
                                       (([0, 1, 2], False), False), (([0, 0, 1, 2], False), False),
                                       (None, False)])
def test_is_checked_needs_a_fitting_order_that_is_not_unsure(tmp_path, entry, ok):
    _store(tmp_path, ARC_A[0])
    orders = {ARC_A[0].isoformat(): entry} if entry else {}
    assert fc.LocalCacheSource('peanuts', str(tmp_path), orders=orders).is_checked(ARC_A[0]) is ok


def test_unreadable_panel_gives_no_strip(tmp_path):
    _store(tmp_path, ARC_A[0])
    (tmp_path / 'peanuts' / 'panels' / ARC_A[0].isoformat() / '00.png').write_bytes(b'junk')
    (tmp_path / 'peanuts' / 'panels' / '1999-02-29').mkdir()
    src = fc.LocalCacheSource('peanuts', str(tmp_path), orders={})
    assert src.load(ARC_A[0]) is None and src.available() == {ARC_A[0]}


def test_build_script_saves_panels(tmp_path):
    folder = str(tmp_path / 'panels' / '1965-03-01')
    build.save_panels(folder, [_panel(), _panel()])
    build.save_panels(folder, [_panel()])                       # a rewrite leaves no stale panels
    assert sorted(p.name for p in (tmp_path / 'panels' / '1965-03-01').iterdir()) == ['00.png']
    assert [p.name for p in (tmp_path / 'panels').iterdir()] == ['1965-03-01']


# --- playlist ------------------------------------------------------------------------

def _source(root, unsure=()):
    return fc.LocalCacheSource('peanuts', str(root), orders=_orders(ARC_A + ARC_B + [SUN], unsure=unsure))


def test_strips_play_oldest_first_with_sundays_apart(library):
    assert fc.playlist({'comic_ordered_only': True}, _source(library), PREFS) == ARC_A + ARC_B


def test_old_arcs_in_prefs_no_longer_change_the_order(library):
    prefs = {'arcs': [{'dates': [d.isoformat() for d in ds]} for ds in (ARC_B, ARC_A[::2])]}
    assert fc.playlist({}, _source(library), prefs) == ARC_A + ARC_B


def test_ordered_only_skips_just_the_unchecked_strips(library):
    src = _source(library, unsure=[ARC_A[1]])
    assert fc.playlist({'comic_ordered_only': True}, src, {}) == [ARC_A[0], ARC_A[2]] + ARC_B
    assert fc.playlist({}, src, {}) == ARC_A + ARC_B


def test_ordered_only_shows_something_when_nothing_is_checked(library, capsys):
    src = fc.LocalCacheSource('peanuts', str(library), orders={})
    assert fc.playlist({'comic_ordered_only': True}, src, {}) == ARC_A + ARC_B
    assert 'rebuild' in capsys.readouterr().out


def test_blocked_and_favorites_only(library):
    prefs = {'blocked': [ARC_A[1].isoformat()], 'favorites': [ARC_B[1].isoformat()]}
    assert fc.playlist({}, _source(library), prefs) == [ARC_A[0], ARC_A[2]] + ARC_B
    assert fc.playlist({'comic_favorites_only': True}, _source(library), prefs) == [ARC_B[1]]


def test_a_comic_with_only_sunday_strips_still_plays(library):
    prefs = {'blocked': [d.isoformat() for d in ARC_A + ARC_B]}
    assert fc.playlist({}, _source(library), prefs) == [SUN]


@pytest.mark.parametrize('saved, since, expected', [
    (None, 0, 0), ('junk', 0, 0),
    ('1965-03-02', 1000, 1),            # still inside its minutes
    ('1965-03-02', 0, 2),               # its time is up
    ('1965-03-04', 1000, 3),            # gone from the playlist: the next later date
    ('1975-06-03', 0, 0), ('1999-01-01', 0, 0),      # past the end: back to the oldest
])
def test_next_index_follows_the_dates(saved, since, expected):
    place = None if saved is None else {'date': saved, 'since': since}
    assert fc.next_index(ARC_A + ARC_B, place, 1100, 600) == expected


def test_sunday_playlist_needs_checked_separate_panels(library):
    composite = date(1952, 1, 6)
    _store(library, composite, n=1)
    orders = _orders([SUN])
    orders[composite.isoformat()] = ([0], False)
    src = fc.LocalCacheSource('peanuts', str(library), orders=orders)
    assert fc.sunday_playlist({}, src, {}) == [SUN]
    assert fc.sunday_playlist({}, src, {'blocked': [SUN.isoformat()]}) == []
    assert fc.sunday_playlist({}, object(), {}) == []


# --- the place only moves when a strip has been shown --------------------------------

def _now_showing(when, config=None):
    return fc.current_strip({'comic_ordered_only': True, **(config or {})}, when)


def test_nothing_is_skipped_however_long_between_showings(library):
    seen, when = [], MONDAY
    for _ in range(5):
        strip = _now_showing(when, {'comic_spread_years': False})
        seen.append(strip.date)
        fc.mark_shown('peanuts', strip, when)
        when += timedelta(hours=7)
        if when.weekday() == 6:
            when += timedelta(days=1)
    assert seen == ARC_A + ARC_B
    assert _now_showing(when, {'comic_spread_years': False}).date == ARC_A[0]    # wraps round
    assert strip.years == sorted({d.year for d in fc.LocalCacheSource('peanuts').available()})


def test_a_place_saved_while_stories_played_is_ignored(library):
    (library / 'state').mkdir(exist_ok=True)
    (library / 'state' / 'comic_progress.json').write_text(
        json.dumps({'peanuts': {'daily': {'date': ARC_B[1].isoformat(), 'index': 4, 'since': 0}}}))
    assert _now_showing(MONDAY).date == ARC_A[0]


def test_looking_without_showing_does_not_move(library):
    assert _now_showing(MONDAY).date == _now_showing(MONDAY + timedelta(days=3)).date


def test_a_strip_stays_for_its_minutes_counted_from_first_showing(library):
    first = _now_showing(MONDAY)
    fc.mark_shown('peanuts', first, MONDAY)
    again = _now_showing(MONDAY + timedelta(minutes=20))
    assert again.date == first.date
    fc.mark_shown('peanuts', again, MONDAY + timedelta(minutes=20))     # must not restart the timer
    assert _now_showing(MONDAY + timedelta(minutes=25)).date != first.date
    assert _now_showing(MONDAY + timedelta(minutes=25), {'comic_arc_minutes': 60}).date == first.date


def test_blocking_the_current_strip_moves_to_what_took_its_place(library):
    first = _now_showing(MONDAY)
    fc.mark_shown('peanuts', first, MONDAY)
    expected = fc.current_strip({'comic_ordered_only': True}, MONDAY + timedelta(hours=1)).date
    cp.set_flag('peanuts', first.date, 'blocked')
    assert _now_showing(MONDAY + timedelta(minutes=1)).date == expected


def test_sunday_has_its_own_place(library):
    monday = _now_showing(MONDAY)
    fc.mark_shown('peanuts', monday, MONDAY)
    sunday = _now_showing(SUNDAY)
    assert (sunday.date, sunday.cursor) == (SUN, 'sunday')
    fc.mark_shown('peanuts', sunday, SUNDAY)
    assert fc.load_progress('peanuts')['shown'] == SUN.isoformat()
    assert fc.load_progress('peanuts')['in_order']['date'] == monday.date.isoformat()
    assert _now_showing(SUNDAY, {'comic_sunday_strips': False}).cursor == 'in_order'


def test_unloadable_and_empty(library, tmp_path):
    first = _now_showing(MONDAY)
    (library / 'peanuts' / 'panels' / first.date.isoformat() / '00.png').write_bytes(b'junk')
    assert _now_showing(MONDAY).date != first.date

    class Broken:
        def available(self):
            return set(ARC_A)

        def load(self, when):
            return None

    assert fc.current_strip({}, MONDAY, Broken(), prefs=PREFS, progress={}) is None
    assert fc.current_strip({'comic_name': 'nothing'}, MONDAY) is None


def test_idle_image_moves_on_only_after_shown(library):
    config = {'idle_comic_rotation': True, 'comic_ordered_only': True}
    kw = dict(replay_running=lambda pid: False, load=lambda name: {}, all_blocks=True)
    image = ic.comic_idle_image(config, MONDAY, **kw)
    assert fc.load_progress('peanuts') == {}
    ic.shown(image)
    assert fc.load_progress('peanuts')['shown']
    ic.shown(Image.new('1', (1, 1)))                              # not a comic: ignored


def test_shown_survives_an_unwritable_state(monkeypatch, capsys):
    def boom(*a):
        raise OSError('read-only')

    monkeypatch.setattr(ic, 'mark_shown', boom)
    image = Image.new('1', (1, 1))
    image.info['comic'] = ('peanuts', None, MONDAY)
    ic.shown(image)
    assert 'read-only' in capsys.readouterr().out


@pytest.mark.parametrize('fails', [False, True])
def test_main_records_the_comic_only_when_the_display_took_it(monkeypatch, tmp_path, fails):
    import main
    image = Image.new('1', (800, 480), 1)
    image.info['comic'] = ('peanuts', None, MONDAY)
    recorded = []

    def send(*a, **k):
        if fails:
            raise OSError('no panel')

    monkeypatch.setattr(main, '_REPO_ROOT', str(tmp_path))
    monkeypatch.setattr(main, 'send_to_display', send)
    monkeypatch.setattr(ic, 'comic_idle_image', lambda *a, **k: image)
    monkeypatch.setattr(ic, 'mark_shown', lambda *a: recorded.append(a))
    main._show_morning_comic({'night_mode': False}, MONDAY)
    assert bool(recorded) is not fails


# --- flags + Slack commands -----------------------------------------------------------

def test_set_flag_keeps_other_keys_and_the_two_lists_exclusive(library):
    cp.set_flag('peanuts', ARC_A[0], 'favorites')
    cp.set_flag('peanuts', ARC_A[0], 'blocked')
    prefs = fc.load_prefs('peanuts')
    assert prefs['blocked'] == [ARC_A[0].isoformat()] and prefs['favorites'] == []
    assert prefs['arcs'] == PREFS['arcs']
    cp.set_flag('peanuts', ARC_A[0], 'blocked', on=False)
    assert fc.load_prefs('peanuts')['blocked'] == []
    with pytest.raises(ValueError):
        cp.set_flag('peanuts', ARC_A[0], 'other')


@pytest.mark.parametrize('content', ['not json', '[1]'])
def test_flags_never_overwrite_an_unreadable_prefs_file(library, content):
    path = library / 'peanuts' / 'prefs.json'
    path.write_text(content)
    assert 'Could not save' in cp.handle_command(f'block {ARC_A[0]}', 'peanuts')
    assert path.read_text() == content
    assert not list(path.parent.glob('*.tmp'))


def test_slack_commands(library):
    assert cp.handle_command('<@U1> hello', 'peanuts') is None
    assert cp.handle_command('<@U1>', 'peanuts') is None
    assert cp.handle_command('block the other one', 'peanuts') is None
    assert 'No comic has been shown' in cp.handle_command('<@U1> block', 'peanuts')
    assert 'not a date' in cp.handle_command('block tuesday', 'peanuts')
    assert 'no peanuts strip' in cp.handle_command('block 1999-01-01', 'peanuts')
    strip = _now_showing(MONDAY)
    fc.mark_shown('peanuts', strip, MONDAY)
    assert cp.handle_command('<@U1> Block', 'peanuts') == f'Blocked the peanuts strip from {strip.date}.'
    assert 'favorites' in cp.handle_command(f'<@U1> favourite {ARC_B[0]}', 'peanuts')
    assert fc.load_prefs('peanuts')['favorites'] == [ARC_B[0].isoformat()]
    cp.handle_command('unblock', 'peanuts')
    assert fc.load_prefs('peanuts')['blocked'] == []


# --- web pages ------------------------------------------------------------------------

@pytest.fixture
def client(library):
    return comic_web.create_app().test_client()


@pytest.mark.parametrize('url, text', [
    ('/comics', '6 strips'),
    ('/comics/peanuts', '1975'),
    ('/comics/peanuts/1965', 'Mar'),
    ('/comics/peanuts/1965/3', '1965-03-02'),
    ('/comics/peanuts/1975/6', 'Previous'),
    ('/comics/peanuts/strip/1965-03-02', 'March 2 in every year'),
    ('/comics/peanuts/strip/1980-01-06', 'Block from display'),
    ('/comics/peanuts/today', 'On this day'),
    ('/comics/peanuts/saved/favorites', '0 strips'),
])
def test_pages(client, url, text):
    response = client.get(url)
    assert response.status_code == 200
    assert text in response.get_data(as_text=True)


@pytest.mark.parametrize('url', [
    '/comics/nope', '/comics/peanuts/1999', '/comics/peanuts/1965/9', '/comics/peanuts/strip/1999-01-01',
    '/comics/peanuts/strip/junk', '/comics/peanuts/saved/other', '/comics/peanuts/img/1999-01-01',
    '/arc/1965-03-01', '/a/!!', '/a/0', '/a/0/nope',
])
def test_missing_pages(client, url):
    assert client.get(url).status_code == 404


def test_home_redirects_and_bad_names_are_rejected(client):
    assert client.get('/').headers['Location'].endswith('/comics')
    assert client.get('/comics/..%2e').status_code in (400, 404)
    assert client.get('/a/0/..%2e').status_code in (400, 404)
    assert '/strip/' in client.get('/comics/peanuts/random').headers['Location']


def test_empty_library(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, 'COMICS_DIR', str(tmp_path / 'missing'))
    assert 'No comics cached' in comic_web.create_app().test_client().get('/comics').get_data(as_text=True)


def test_image_is_stitched_png(client):
    response = client.get('/comics/peanuts/img/1965-03-01')
    assert response.mimetype == 'image/png' and response.data[:4] == b'\x89PNG'


def test_flag_buttons_save_and_show(client):
    url = '/comics/peanuts/strip/1965-03-01/flag'
    response = client.post(url, data={'kind': 'blocked', 'on': '1'}, headers={'Origin': 'http://localhost'})
    assert response.status_code == 303
    assert fc.load_prefs('peanuts')['blocked'] == ['1965-03-01']
    assert 'Unblock' in client.get('/comics/peanuts/strip/1965-03-01').get_data(as_text=True)
    assert '1965-03-01' in client.get('/comics/peanuts/saved/blocked').get_data(as_text=True)
    client.post(url, data={'kind': 'blocked', 'on': '0'})
    assert fc.load_prefs('peanuts')['blocked'] == []


def test_the_strip_on_the_display_is_shown_and_marked(client):
    assert 'On the display' not in client.get('/comics/peanuts').get_data(as_text=True)
    strip = fc.Strip(ARC_A[1], _panel(), [1965])
    fc.mark_shown('peanuts', strip, MONDAY)
    home = client.get('/comics/peanuts').get_data(as_text=True)
    assert 'On the display' in home and 'Tue, Mar 2, 1965' in home
    assert 'Read on from here' in home and 'Story' not in home
    month = client.get('/comics/peanuts/1965/3').get_data(as_text=True)
    assert month.count('On the screen now') == 1
    assert 'On the screen now' in client.get('/comics/peanuts/strip/1965-03-02').get_data(as_text=True)
    assert 'On the screen now' not in client.get('/comics/peanuts/strip/1965-03-01').get_data(as_text=True)


@pytest.mark.parametrize('shown', ['1999-01-01', 'junk', 7])
def test_a_stale_or_bad_saved_place_is_ignored(client, monkeypatch, shown):
    monkeypatch.setattr(fc, 'load_progress', lambda comic: {'shown': shown})
    response = client.get('/comics/peanuts')
    assert response.status_code == 200 and 'On the display' not in response.get_data(as_text=True)


def test_year_pages_link_to_the_neighbouring_years(client):
    page = client.get('/comics/peanuts/1975').get_data(as_text=True)
    assert '/comics/peanuts/1965' in page and '/comics/peanuts/1980' in page


@pytest.mark.parametrize('url, before, after', [('/comics/peanuts/day/3/2', '3/1', '3/3'),
                                                ('/comics/peanuts/day/1/1', '12/31', '1/2'),
                                                ('/comics/peanuts/day/12/31', '12/30', '1/1'),
                                                ('/comics/peanuts/day/2/29', '2/28', '3/1')])
def test_any_day_in_every_year_steps_to_its_neighbours(client, url, before, after):
    page = client.get(url).get_data(as_text=True)
    assert f'href="/comics/peanuts/day/{before}"' in page and f'href="/comics/peanuts/day/{after}"' in page


def test_a_strip_links_to_its_day_in_every_year(client):
    assert 'March 2 in every year' in client.get('/comics/peanuts/strip/1965-03-02').get_data(as_text=True)
    assert 'Tue, Mar 2, 1965' in client.get('/comics/peanuts/day/3/2').get_data(as_text=True)
    assert client.get('/comics/peanuts/day/2/30').status_code == 404


def test_unchecked_strips_are_labelled(client, library):
    _store(library, date(1990, 1, 1))
    assert 'panel order unchecked' in client.get('/comics/peanuts/1990/1').get_data(as_text=True)


@pytest.mark.parametrize('headers', [{'Origin': 'http://evil.example'}, {'Sec-Fetch-Site': 'cross-site'}])
def test_flags_refuse_other_sites(client, headers):
    response = client.post('/comics/peanuts/strip/1965-03-01/flag', data={'kind': 'blocked', 'on': '1'},
                           headers=headers)
    assert response.status_code == 403 and not fc.load_prefs('peanuts').get('blocked')


def test_flag_bad_requests(client):
    assert client.post('/comics/peanuts/strip/1965-03-01/flag', data={'kind': 'x'}).status_code == 400
    assert client.post('/comics/peanuts/strip/1999-01-01/flag', data={'kind': 'blocked'}).status_code == 404


# --- colour ----------------------------------------------------------------------------

def _color_png(w=120, h=80, fill=(40, 120, 220)):
    import io
    img = Image.new('RGB', (w, h), 'white')
    ImageDraw.Draw(img).rectangle([10, 10, w - 10, h - 10], fill=fill, outline=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    return buf.getvalue()


def test_colour_panels_stay_in_colour_from_build_to_phone(library, client):
    import io
    day = date(1998, 2, 22)
    images, _ = cs.split_strip(day.isoformat(), {0: _color_png(), 1: _color_png()})
    assert [i.mode for i in images] == ['RGB', 'RGB']
    build.save_panels(str(library / 'peanuts' / 'panels' / day.isoformat()), images)
    strip = fc.LocalCacheSource('peanuts').load(day)
    assert strip.mode == 'RGB'
    served = Image.open(io.BytesIO(client.get(f'/comics/peanuts/img/{day}').data))
    assert served.mode == 'RGB' and (40, 120, 220) in [c for _, c in served.getcolors(100000)]
    screen = ic.draw_comic_screen(fc.Strip(day, strip, [1998]), {})
    assert screen.mode == '1'                                   # the e-ink screen stays black and white


def test_a_tinted_or_rgb_encoded_scan_is_grayscale(tmp_path):
    scan = _color_png(fill=(200, 196, 188))                     # yellowed paper
    images, _ = cs.split_strip('1965-03-01', {0: scan})
    assert images[0].mode == 'L'
    (tmp_path / 'peanuts').mkdir()
    (tmp_path / 'peanuts' / '1965-03-01.png').write_bytes(scan)
    assert fc.LocalCacheSource('peanuts', str(tmp_path)).load(date(1965, 3, 1)).mode == 'L'


def test_mixed_panels_stitch_in_colour():
    gray, color = _panel(), Image.new('RGB', (60, 60), (220, 30, 30))
    out = cs.compose([gray, color, gray])
    assert out.mode == 'RGB' and out.getpixel((0, 0)) == (255, 255, 255)


@pytest.mark.parametrize('n, fill, kept', [(12, (40, 120, 220), True), (13, (40, 120, 220), False),
                                           (10, (0, 0, 0), False)])
def test_only_colour_sundays_may_have_up_to_twelve_panels(n, fill, kept):
    images, meta = cs.split_strip('1998-02-22', {i: _color_png(fill=fill) for i in range(n)})
    assert (len(images) == n) is kept and ('skipped' in meta) is not kept


@pytest.mark.parametrize('comic', ['peanuts', 'garfield'])
def test_the_exact_link_in_the_qr_code_opens(client, library, comic):
    if comic != 'peanuts':
        _store(library, ARC_A[1], comic=comic)
        (library / comic / 'prefs.json').write_text(json.dumps(PREFS))
    strip = fc.Strip(ARC_A[1], _panel(), [1965])
    url = ic.strip_url({'comic_qr_host': 'pi.local', 'comic_name': comic}, strip)
    assert url == url.upper()
    response = client.get(url[url.index('/', len('HTTP://')):], follow_redirects=True)
    assert response.status_code == 200 and response.request.path == f'/comics/{comic}/strip/{ARC_A[1]}'


# --- hopping between years ------------------------------------------------------------

def test_spread_years_alternates_years_and_keeps_each_year_in_order():
    days = ARC_A + ARC_B
    spread = fc.spread_years(days)
    assert sorted(spread) == days                                  # nothing lost or repeated
    assert [d.year for d in spread[:2]] != [spread[0].year] * 2     # first round: one per year
    for year in (1965, 1975):
        mine = [d for d in spread if d.year == year]
        assert mine == sorted(mine)
    assert fc.spread_years(list(reversed(days))) == spread          # same dates, same order


def test_spread_years_visits_every_year_before_repeating():
    days = [date(y, 1, d) for y in range(1950, 1960) for d in (2, 3)]
    first_round = fc.spread_years(days)[:10]
    assert sorted(d.year for d in first_round) == list(range(1950, 1960))


def test_playback_does_not_walk_from_the_oldest_year(library):
    seen, when = [], MONDAY
    for _ in range(5):
        strip = _now_showing(when)
        seen.append(strip.date)
        fc.mark_shown('peanuts', strip, when)
        when += timedelta(hours=7)
        if when.weekday() == 6:
            when += timedelta(days=1)
    assert sorted(seen) == ARC_A + ARC_B                            # all of them, once each
    assert seen[:2] != ARC_A[:2]                                    # not simply the oldest two
    assert {d.year for d in seen[:2]} == {1965, 1975}


def test_next_index_follows_a_non_sorted_playlist():
    days = [ARC_B[0], ARC_A[0], ARC_A[1]]
    place = {'date': ARC_A[0].isoformat(), 'since': 0}
    assert fc.next_index(days, place, 1100, 600) == 2
    place['last'] = ARC_A[1].isoformat()
    assert fc.next_index(days, place, 1100, 600) == 0                # wraps after the pair
