"""Tests for fetch_comic (selection, local source) and image_comic (render, hook)."""
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

import fetch_comic as fc
import image_comic as ic

NOW = datetime(2026, 11, 7, 10, 40)   # minute 40 → comic half-hour


def placeholder(aspect, height=200, panels=4):
    """A generated stand-in strip (never real comic art)."""
    w = round(height * aspect)
    im = Image.new('L', (w, height), 245)
    d = ImageDraw.Draw(im)
    pw = w / panels
    for i in range(panels):
        d.rectangle([i * pw + 4, 4, (i + 1) * pw - 4, height - 5], outline=20, width=3)
        d.ellipse([i * pw + pw * 0.3, height * 0.25, i * pw + pw * 0.7, height * 0.65], outline=20, width=3)
    d.text((8, height - 20), 'PLACEHOLDER', fill=20)
    return im


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """Never read this machine's comic cache or saved place."""
    monkeypatch.setattr(fc, 'COMICS_DIR', str(tmp_path / 'no-comics'))
    monkeypatch.setattr('util._DATA_DIR', str(tmp_path / 'state'))


class FakeSource:
    def __init__(self, dates, images=None):
        self._dates, self._images = dates, images or {}

    def available(self):
        return set(self._dates)

    def load(self, when):
        return self._images.get(when)


# --- LocalCacheSource ---------------------------------------------------------

def _write(path, aspect=3.5):
    path.parent.mkdir(parents=True, exist_ok=True)
    placeholder(aspect, 40).save(path)


def test_local_source_lists_and_loads(tmp_path):
    root = tmp_path / 'peanuts'
    _write(root / '1963-11-07.png')
    _write(root / '1971-11-07.png')
    _write(root / '1971-11-08.png')
    _write(root / '1999-02-29.png')           # not a real date → skipped
    (root / 'notes.txt').write_text('x')
    (root / '1980-11-07.png').write_bytes(b'not an image')
    src = fc.LocalCacheSource('peanuts', root=str(tmp_path))
    assert sorted(src.available()) == [date(1963, 11, 7), date(1971, 11, 7), date(1971, 11, 8), date(1980, 11, 7)]
    assert src.load(date(1963, 11, 7)).mode == 'L'
    assert src.load(date(1980, 11, 7)) is None      # unreadable
    assert src.load(date(1950, 1, 1)) is None       # missing


def test_local_source_missing_directory(tmp_path):
    src = fc.LocalCacheSource('nope', root=str(tmp_path))
    assert src.available() == set() and src.load(date(1963, 11, 7)) is None


# --- selection ------------------------------------------------------------------







def test_current_strip_default_source_is_local_cache(tmp_path):
    _write(tmp_path / 'peanuts' / '1963-11-07.png')
    with patch('fetch_comic.COMICS_DIR', str(tmp_path)):
        assert fc.current_strip({}, NOW).date == date(1963, 11, 7)


# --- rendering: every strip shape ----------------------------------------------

SHAPES = {'daily': 3.5, 'wide': 4.4, 'sunday': 1.6, 'square': 1.0, 'tall': 0.55}
PANEL = 800 * 480


def _strip(aspect, years=(1963, 1971, 1999), idx=0):
    return fc.Strip(date(years[idx], 11, 7), placeholder(aspect), idx, len(years), list(years))


@pytest.mark.parametrize('name,aspect', SHAPES.items())
def test_every_shape_renders_and_fills_what_the_panel_allows(name, aspect):
    x, y, w, h = ic.strip_layout((round(200 * aspect), 200))
    assert ic._GUT <= x and x + w <= 800 and ic._MARGIN <= y and y + h <= 480 - ic._MARGIN
    # as large as the panel allows: it touches the full usable width or height
    assert w >= 800 - ic._GUT - ic._MARGIN - 3 or h >= 480 - 2 * ic._MARGIN - 3
    # …without distortion
    assert abs(w / h - aspect) / aspect < 0.02
    img = ic.draw_comic_screen(_strip(aspect), {})
    assert img.size == (800, 480) and img.mode == '1'


def test_strip_covers_majority_of_panel_for_sunday_style_strips():
    _, _, w, h = ic.strip_layout((round(200 * 1.6), 200))
    assert w * h > PANEL / 2
    # a 3.5:1 daily can't exceed the width limit (~49%), but spans the whole width
    _, _, w, h = ic.strip_layout((700, 200))
    assert w >= 776 and w * h > PANEL * 0.44


def test_wide_strip_is_centred_vertically():
    x, y, w, h = ic.strip_layout((880, 200))
    top, bot = ic._MARGIN, 480 - ic._MARGIN
    assert abs((y - top) - (bot - (y + h))) <= 1


def test_dark_mode_keeps_white_paper_no_black_edges():
    s = _strip(1.6)
    light = ic.draw_comic_screen(s, {})
    dark = ic.draw_comic_screen(s, {'dark_mode': True})
    assert list(light.getdata()) == list(dark.getdata())
    assert dark.getpixel((799, 100)) == 1 and dark.getpixel((400, 479)) == 1


def test_single_strip_and_single_year_render():
    one = fc.Strip(date(1963, 11, 7), placeholder(3.5), 0, 1, [1963])
    assert ic.draw_comic_screen(one, {}).size == (800, 480)


def test_timeline_skips_tiny_span():
    d = ImageDraw.Draw(Image.new('1', (800, 480), 1))
    ic._timeline(d, [1963], 1963, 9, 100, 110)            # too short → no-op


def test_timeline_spine_ticks_labels_and_marker():
    img = Image.new('1', (40, 300), 1)
    years = list(range(1950, 1991))
    ic._timeline(ImageDraw.Draw(img), years, 1970, 12, 0, 300)
    assert all(img.getpixel((12, y)) == 0 for y in range(10, 290))      # continuous spine
    assert img.getpixel((14, 4)) == 0                                    # decade tick at oldest year
    left = img.crop((0, 0, 11, 300)).convert('L').point(lambda v: 255 - v)
    assert left.getbbox() is not None                                    # decade labels left of spine
    mid = 4 + round(20 * 292 / 40)
    assert img.getpixel((16, mid)) == 0 and img.getpixel((16, mid + 4)) == 1   # marker triangle base


def test_timeline_single_year_and_dense_labels():
    img = Image.new('1', (40, 100), 1)
    ic._timeline(ImageDraw.Draw(img), [1960, 1961, 1962, 1970], 1961, 12, 0, 100)
    assert img.getbbox() is not None


# --- idle hook -------------------------------------------------------------------

def _kw(**over):
    base = dict(source=FakeSource([date(1963, 11, 7)], {date(1963, 11, 7): placeholder(3.5)}),
                replay_running=lambda pid: False, load=lambda name: None)
    base.update(over)
    return base


def test_idle_hook_gates():
    on = {'idle_comic_rotation': True}
    assert ic.comic_idle_image({}, NOW, **_kw()) is None                       # off by default
    assert ic.comic_idle_image(on, NOW, **_kw()).size == (800, 480)
    assert ic.comic_idle_image(on, datetime(2026, 11, 7, 10, 5), **_kw()) is None   # moves' half-hour
    assert ic.comic_idle_image(dict(on, comic_idle_blocks=[0]),
                               datetime(2026, 11, 7, 10, 5), **_kw()).size == (800, 480)
    assert ic.comic_idle_image(on, NOW, **_kw(replay_running=lambda pid: True)) is None
    assert ic.comic_idle_image(on, NOW, **_kw(source=FakeSource([]))) is None


def test_idle_hook_default_collaborators():
    with patch('offseason_replay._replay_running', return_value=False), \
         patch('util.load_json_file', return_value=None):
        img = ic.comic_idle_image({'idle_comic_rotation': True}, NOW, source=_kw()['source'])
    assert img is not None


def test_main_idle_uses_comic_and_survives_failure():
    import main
    cfg = {'timezone': 'UTC', 'idle_comic_rotation': True}
    shown = []
    with patch('main.datetime') as dt, \
         patch('main.load_json_file', return_value=None), \
         patch('main.send_to_display', side_effect=lambda *a, **k: shown.append(a)), \
         patch('refresh_tracker.needs_full_refresh', return_value=True), \
         patch('PIL.Image.Image.save'), \
         patch('image_comic.comic_idle_image', return_value=Image.new('1', (800, 480), 1)):
        dt.now.return_value = NOW
        main._show_idle_screen(cfg)
    assert shown
    with patch('main.datetime') as dt, \
         patch('main.load_json_file', return_value=None), \
         patch('main._render_next_games', side_effect=RuntimeError('reached idle')), \
         patch('image_comic.comic_idle_image', side_effect=OSError('boom')), \
         patch('offseason_replay.maybe_start_replay', return_value=False):
        dt.now.return_value = datetime(2026, 7, 1, 12, 5)   # block 0, in season
        with pytest.raises(RuntimeError, match='reached idle'):
            main._show_idle_screen(cfg)


def test_all_blocks_ignores_the_block_list():
    on = {'idle_comic_rotation': True}
    even = datetime(2026, 11, 7, 10, 5)
    assert ic.comic_idle_image(on, even, **_kw()) is None
    assert ic.comic_idle_image(on, even, all_blocks=True, **_kw()).size == (800, 480)
    assert ic.comic_idle_image(on, even, all_blocks=True,
                               **_kw(replay_running=lambda pid: True)) is None   # replay still wins


def _idle(moves_image, turn, now, comic_image='comic'):
    """Run main._show_idle_screen in the off-season: (comic hook mock, turn mock, pushed image)."""
    import main
    cfg = {'timezone': 'UTC', 'idle_comic_rotation': True, 'offseason_baseball': False}
    if comic_image == 'comic':
        comic_image = Image.new('1', (800, 480), 1)
    saved = []
    with patch('main.datetime') as dt, \
         patch('main.load_json_file', return_value=None), \
         patch('main.send_to_display'), \
         patch('refresh_tracker.needs_full_refresh', return_value=True), \
         patch('PIL.Image.Image.save', autospec=True, side_effect=lambda im, *a, **k: saved.append(im)), \
         patch('offseason_replay.is_offseason', return_value=True), \
         patch('image_free_agents.free_agent_idle_image', return_value=moves_image) as moves, \
         patch('main._idle_turn', return_value=turn) as turn_mock, \
         patch('image_comic.comic_idle_image', return_value=comic_image) as comic:
        dt.now.return_value = now
        main._show_idle_screen(cfg)
    if moves.called:
        assert moves.call_args.args[0]['free_agent_idle_blocks'] == [0, 1, 2, 3]   # never gated by the clock
    return comic, turn_mock, (saved[-1] if saved else None)


@pytest.mark.parametrize('minute', [0, 20, 35, 50])
def test_offseason_screen_follows_the_turn_not_the_clock(minute):
    moves = Image.new('1', (800, 480), 0)
    now = NOW.replace(minute=minute)
    comic, _, shown = _idle(moves, 'moves', now)
    assert shown is moves and not comic.called
    comic, _, shown = _idle(moves, 'comic', now)
    assert shown is not moves and comic.call_args.kwargs['all_blocks'] is True


def test_offseason_with_nothing_new_is_always_comic():
    comic, turn, shown = _idle(None, 'moves', NOW)
    assert comic.call_args.kwargs['all_blocks'] is True and shown is not None
    assert not turn.called                                  # no turn is spent when there is nothing to alternate


def test_missing_comic_keeps_the_moves_cards_and_says_why(capsys):
    moves = Image.new('1', (800, 480), 0)
    _, _, shown = _idle(moves, 'comic', NOW, comic_image=None)
    assert shown is moves
    assert 'no usable images in data/comics/peanuts/' in capsys.readouterr().out


def test_idle_turn_flips_for_any_run_spacing_of_14_minutes_or_more():
    import main
    for spacing in (14, 15, 30, 60, 120):
        state = {}
        with patch('main.load_json_file', side_effect=lambda name, s=state: dict(s)), \
             patch('main.save_off_results', side_effect=lambda data, name, s=state: s.update(data)):
            turns = [main._idle_turn(1_000_000 + n * spacing * 60) for n in range(4)]
        assert turns == ['moves', 'comic', 'moves', 'comic'], spacing


def test_idle_turn_holds_for_about_14_minutes_when_runs_are_frequent():
    import main
    state = {}
    with patch('main.load_json_file', side_effect=lambda name: dict(state)), \
         patch('main.save_off_results', side_effect=lambda data, name: state.update(data)):
        turns = [main._idle_turn(1_000_000 + n * 60) for n in range(42)]
        assert turns == ['moves'] * 14 + ['comic'] * 14 + ['moves'] * 14
        # a clock that jumped backwards or a damaged state file starts a fresh turn
        assert main._idle_turn(0) == 'comic'
        state.clear()
        state.update({'turn': 'junk'})
        assert main._idle_turn(5) == 'moves'


def test_no_title_bar_and_border_is_trimmed():
    from PIL import Image, ImageDraw
    img = ic.draw_comic_screen(_strip(3.5), {})
    assert all(img.getpixel((x, 2)) == 1 for x in range(0, 800, 7))   # no black bar across the top
    # a strip with a thick white scan border loses it, so the art gets bigger
    art = Image.new('L', (400, 200), 255)
    ImageDraw.Draw(art).rectangle([60, 40, 340, 160], fill=0)
    trimmed = ic.trim_border(art)
    assert trimmed.size == (280 + 1 + 4, 120 + 1 + 4)
    assert ic.trim_border(Image.new('L', (50, 50), 255)).size == (50, 50)   # blank: untouched
    assert ic.strip_layout(trimmed.size)[2] > ic.strip_layout(art.size)[2] * 0.99




def test_offseason_baseball_off_skips_final_and_replay():
    import main
    cfg = {'timezone': 'UTC', 'offseason_baseball': False}
    with patch('main.datetime') as dt, \
         patch('main.load_json_file', return_value=None), \
         patch('main.send_to_display'), \
         patch('refresh_tracker.needs_full_refresh', return_value=True), \
         patch('PIL.Image.Image.save'), \
         patch('offseason_replay.is_offseason', return_value=True), \
         patch('offseason_replay.maybe_start_replay') as replay, \
         patch('main._show_final_world_series') as final, \
         patch('image_free_agents.free_agent_idle_image', return_value=None), \
         patch('image_free_agents.has_moves', return_value=False):
        dt.now.return_value = NOW
        main._show_idle_screen(cfg)
    assert not replay.called and not final.called


def test_sunday_is_all_comic_and_falls_back_to_moves():
    sunday = datetime(2026, 11, 8, 10, 5)      # first half-hour: moves would normally win
    img = Image.new('1', (800, 480), 0)
    comic, turn, _ = _idle(img, 'moves', sunday)
    assert not turn.called
    assert comic.call_args.kwargs['all_blocks'] is True
    # no strip for today: the moves screen fills in
    import main
    with patch('main.datetime') as dt, patch('main.load_json_file', return_value=None), \
         patch('main.send_to_display'), patch('refresh_tracker.needs_full_refresh', return_value=True), \
         patch('PIL.Image.Image.save'), patch('offseason_replay.is_offseason', return_value=True), \
         patch('image_free_agents.free_agent_idle_image', return_value=img) as moves, \
         patch('image_free_agents.has_moves', return_value=True), \
         patch('image_comic.comic_idle_image', return_value=None):
        dt.now.return_value = sunday
        main._show_idle_screen({'timezone': 'UTC', 'idle_comic_rotation': True})
    assert moves.called


def test_comic_failure_falls_through():
    import main
    with patch('main.datetime') as dt, patch('main.load_json_file', return_value=None), \
         patch('main.send_to_display'), patch('refresh_tracker.needs_full_refresh', return_value=True), \
         patch('PIL.Image.Image.save'), patch('offseason_replay.is_offseason', return_value=True), \
         patch('image_free_agents.free_agent_idle_image', return_value=None), \
         patch('image_free_agents.has_moves', return_value=False), \
         patch('image_comic.comic_idle_image', side_effect=RuntimeError('x')), \
         patch('main._show_final_world_series', return_value=False):
        dt.now.return_value = datetime(2026, 11, 8, 10, 5)
        main._show_idle_screen({'timezone': 'UTC', 'idle_comic_rotation': True, 'offseason_baseball': False})




# --- selection features: fallback, week mode, prefs, tags ----------------------

def _src(*ymd):
    ds = [date(*x) for x in ymd]
    return FakeSource(ds, {d: placeholder(3.5, 40) for d in ds})














def test_load_prefs(tmp_path):
    (tmp_path / 'peanuts').mkdir()
    assert fc.load_prefs('peanuts', str(tmp_path)) == {}
    (tmp_path / 'peanuts' / 'prefs.json').write_text('{"blocked": ["1960-01-01"]}')
    assert fc.load_prefs('peanuts', str(tmp_path)) == {'blocked': ['1960-01-01']}
    (tmp_path / 'peanuts' / 'prefs.json').write_text('[1]')
    assert fc.load_prefs('peanuts', str(tmp_path)) == {}
    (tmp_path / 'peanuts' / 'prefs.json').write_text('nope')
    assert fc.load_prefs('peanuts', str(tmp_path)) == {}


def test_caption_years_ago_and_note():
    assert ic._years_ago(date(1966, 11, 8), {'comic_today': date(2026, 11, 7)}) == 59
    assert ic._years_ago(date(1966, 11, 7), {'comic_today': date(2026, 11, 7)}) == 60
    s = fc.Strip(date(1966, 11, 7), placeholder(3.5, 40), 1, 7, [1966], 'Day')
    assert ic.draw_comic_screen(s, {'comic_today': date(2026, 11, 7)}).size == (800, 480)


def test_cli_no_strip(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ic, 'current_strip', lambda *a, **k: None)
    assert ic.main([str(tmp_path / 'o.png')]) == 1
    assert 'no strip' in capsys.readouterr().out


def test_cli_success(tmp_path, monkeypatch):
    _write(tmp_path / 'peanuts' / '1966-10-31.png')
    monkeypatch.setattr(fc, 'COMICS_DIR', str(tmp_path))
    dated = tmp_path / 'd.png'
    assert ic.main([str(dated), '--date', '1966-10-31']) == 0 and dated.exists()
    assert ic.main([str(dated), '--date', '1966-11-01']) == 1
    s = fc.Strip(date(1966, 10, 31), placeholder(3.5, 40), 0, 1, [1966])
    monkeypatch.setattr(ic, 'current_strip', lambda *a, **k: s)
    out = tmp_path / 'o.png'
    assert ic.main([str(out)]) == 0 and out.exists()


def test_cache_report(tmp_path):
    import sys
    sys.path.insert(0, 'scripts')
    import comic_cache_report as r
    _write(tmp_path / 'peanuts' / '1966-10-31.png')
    text = r.report('peanuts', str(tmp_path))
    assert 'strips: 1' in text and 'years: 1966-1966' in text and 'no strip: 365 of 366' in text
    assert 'strips: 0' in r.report('missing', str(tmp_path))


# --- morning rotation ------------------------------------------------------------

def test_morning_rotation_includes_comic_only_when_enabled():
    import main as m
    base = m.morning_rotation({'idle_comic_rotation': False})
    assert 'comic' not in base
    assert m.morning_rotation({'idle_comic_rotation': True})[-1] == 'comic'
    assert 'comic' not in m.morning_rotation({'idle_comic_rotation': True, 'morning_alternate_comic': False})


def test_show_morning_comic(monkeypatch, tmp_path):
    import main as m
    img = Image.new('1', (800, 480), 1)
    sent = []
    monkeypatch.setattr(m, '_REPO_ROOT', str(tmp_path))
    monkeypatch.setattr(m, 'send_to_display', lambda p, force_full=False: sent.append(p))
    monkeypatch.setattr(ic, 'comic_idle_image', lambda *a, **k: img)
    assert m._show_morning_comic({'night_mode': False}, NOW) is True and sent
    monkeypatch.setattr(ic, 'comic_idle_image', lambda *a, **k: None)
    assert m._show_morning_comic({}, NOW) is False
    monkeypatch.setattr(ic, 'comic_idle_image', lambda *a, **k: 1 / 0)
    assert m._show_morning_comic({}, NOW) is False
    monkeypatch.setattr(ic, 'comic_idle_image', lambda *a, **k: img)
    monkeypatch.setattr(m, 'send_to_display', lambda *a, **k: 1 / 0)
    assert m._show_morning_comic({}, NOW) is True


def test_resolve_morning_comic_block(monkeypatch):
    import argparse
    import main as m
    cfg = {'idle_comic_rotation': True, 'night_end': 7}
    monkeypatch.setattr(m, 'morning_rotation', lambda c, now=None: ('comic',))
    monkeypatch.setattr(m, '_local_now', lambda c: datetime(2026, 6, 2, 8, 0))
    ctx = m._resolve_target_date(argparse.Namespace(date=None), cfg)
    assert ctx.mode_override == 'comic' and ctx.showing_previous_day is False


# --- arc mode ----------------------------------------------------------------------



# --- arc detection (comic_arcs) -------------------------------------------------------

def _rows(day, chars, cap, n=3):
    return [{'panel_name': f'{day}_{i:02d}', 'characters': chars, 'themes': [], 'caption': cap} for i in range(n)]


def test_find_arcs_groups_linked_days_and_splits_unlinked():
    import comic_arcs as ca
    rows = []
    for d in range(1, 6):                                   # Mon-Fri: Linus+Lucy blanket arc
        rows += _rows(f'196503{d + 7:02d}', ['Linus van Pelt', 'Lucy van Pelt'], 'blanket attacks lucy')
    for d in range(15, 18):                                 # an unrelated gag run, different characters
        rows += _rows(f'196503{d}', ['Snoopy'], 'doghouse sleeping')
    rows += _rows('19650320', ['Schroeder'], 'piano beethoven')   # lone strip
    rows += _rows('19650319', ['Violet Gray'], 'mud pie')
    rows += [{'panel_name': 'bad', 'characters': None}, {'panel_name': '19650230_00'}]   # ignored
    strips = ca.group_strips(rows)
    arcs = ca.find_arcs(strips)
    assert any(len(a) >= 5 for a in arcs)
    out = ca.arcs_to_json(arcs)
    assert out[0]['days'] == len(arcs[0]) and out[0]['start'] <= out[0]['end']
    assert ca.find_arcs({}) == []


def test_find_arcs_splits_overlong_chain_and_skips_overlap():
    import comic_arcs as ca
    from datetime import date as D
    rows, d = [], D(1970, 1, 5)
    for _ in range(60):                                     # one 60-day chain of identical strips (> MAX_LEN)
        while d.weekday() == 6:
            d += timedelta(days=1)
        rows += _rows(d.strftime('%Y%m%d'), ['Snoopy', 'Woodstock'], 'flying ace red baron')
        d += timedelta(days=1)
    rows += _rows('19700106', ['Rerun van Pelt'], 'bicycle ride') + _rows('19700301', ['Marcie'], 'school')
    arcs = ca.find_arcs(ca.group_strips(rows))
    assert len(arcs) >= 2 and all(ca.MIN_LEN <= len(a) <= ca.MAX_LEN for a in arcs)
    spans = [(a[0], a[-1]) for a in arcs]
    assert all(b[0] > a[1] for a, b in zip(spans, spans[1:]))


def test_find_arcs_keeps_a_seven_week_storyline_whole():
    """The strip's longest storyline ran almost seven weeks (Sep 13 - Oct 28 1976): no 14-day cap."""
    import comic_arcs as ca
    from datetime import date as D
    rows, d, n = [], D(1976, 9, 13), 0
    while n < 38:
        if d.weekday() != 6:
            rows += _rows(d.strftime('%Y%m%d'), ['Peppermint Patty', 'Marcie'], 'ace obedience school diploma')
            n += 1
        d += timedelta(days=1)
    for k in range(1, 29):                                  # unrelated filler so IDF has a corpus
        rows += _rows(f'198005{k:02d}', [f'Kid {k}'], f'topic{k} word{k}')
    arcs = ca.find_arcs(ca.group_strips(rows))
    assert [len(a) for a in arcs if a[0].year == 1976] == [38]


def test_find_arcs_pooled_window_bridges_one_noisy_day():
    """One mis-tagged day mid-storyline no longer cuts it: each gap compares several days a side."""
    import comic_arcs as ca
    rows = []
    for day in ('19650308', '19650309', '19650311', '19650312', '19650313'):
        rows += _rows(day, ['Linus van Pelt', 'Lucy van Pelt'], 'blanket attacks lucy')
    rows += _rows('19650310', ['Snoopy'], 'doghouse supper')    # Wednesday's tags/caption miss the arc
    for k in range(1, 29):
        rows += _rows(f'197005{k:02d}', [f'Kid {k}'], f'topic{k} word{k}')
    arcs = ca.find_arcs(ca.group_strips(rows))
    assert [len(a) for a in arcs if a[0].year == 1965] == [6]


def test_score_arcs_against_known_storylines():
    import comic_arcs as ca
    from datetime import date as D
    days = [D(1976, 9, 13) + timedelta(days=k) for k in range(20)]
    arcs = [days[0:5], days[6:12]]                          # two pieces; the second leaks past the end
    known = {'story': ('1976-09-13', '1976-09-22'), 'missing': ('1990-01-01', '1990-01-31'),
             'sunday only': ('1976-09-19', '1976-09-19')}
    rows, coverage = ca.score_arcs(arcs, days, known)
    story, missing, sunday = rows
    assert story['pieces'] == 2 and story['total'] == 9 and story['best'] == 5 and story['spill'] == 2
    assert missing['pieces'] == 0 and missing['best'] == 0 and missing['total'] == 0
    assert sunday['total'] == 0                             # Sundays are never in an arc, so not counted
    assert coverage == pytest.approx(5 / 9)
    assert len(ca.score_arcs([], days)[0]) == len(ca.KNOWN_STORYLINES)


def test_eval_comic_arcs_script(tmp_path, monkeypatch, capsys):
    import json
    import sys
    sys.path.insert(0, 'scripts')
    import build_comic_arcs
    import eval_comic_arcs as ev
    rows = []
    for d in range(11, 26):
        if d not in (14, 21):                               # skip the Sundays
            rows += _rows(f'196503{d:02d}', ['Linus van Pelt', 'Lucy van Pelt'], 'blanket attacks lucy')
    for k in range(1, 29):
        rows += _rows(f'197005{k:02d}', [f'Kid {k}'], f'topic{k} word{k}')
    meta = tmp_path / 'm.jsonl'
    meta.write_text('\n'.join(json.dumps(r) for r in rows) + '\n\n')
    assert ev.main(['--metadata', str(meta)]) == 0
    out = capsys.readouterr().out
    assert 'Living blanket' in out and 'best 13/13' in out and 'mean coverage' in out
    monkeypatch.setattr(build_comic_arcs, 'metadata_rows', lambda: iter(rows))
    dump = tmp_path / 'dump.jsonl'
    assert ev.main(['--dump', str(dump)]) == 0               # download path, saved for --metadata
    assert len(dump.read_text().splitlines()) == len(rows)
    assert ev.main([]) == 0
    assert 'longest 0' in ev.report([])


def test_build_comic_arcs_script(tmp_path, monkeypatch):
    import json
    import sys
    sys.path.insert(0, 'scripts')
    import build_comic_arcs as b
    meta = tmp_path / 'm.jsonl'
    rows = []
    for d in range(8, 13):
        rows += _rows(f'196503{d:02d}', ['Linus van Pelt', 'Lucy van Pelt'], 'blanket attacks lucy')
    for d in range(1, 30):                                  # unrelated filler so IDF has a corpus
        rows += _rows(f'197005{d:02d}', [f'Kid {d}'], f'topic{d} word{d}')
    meta.write_text('\n'.join(json.dumps(r) for r in rows))
    monkeypatch.setattr(b, 'COMICS_DIR', str(tmp_path))
    (tmp_path / 'peanuts').mkdir()
    (tmp_path / 'peanuts' / 'prefs.json').write_text('{"blocked": ["1960-01-01"]}')
    monkeypatch.setattr(sys, 'argv', ['x', '--metadata', str(meta)])
    b.main()
    saved = json.loads((tmp_path / 'peanuts' / 'prefs.json').read_text())
    assert saved['blocked'] == ['1960-01-01'] and saved['arcs']
    (tmp_path / 'peanuts' / 'prefs.json').write_text('garbage')
    with pytest.raises(SystemExit):                          # never overwrite a prefs file it cannot read
        b.main()
    assert (tmp_path / 'peanuts' / 'prefs.json').read_text() == 'garbage'
    (tmp_path / 'peanuts' / 'prefs.json').write_text('[1]')
    with pytest.raises(SystemExit):
        b.main()
    (tmp_path / 'peanuts' / 'prefs.json').unlink()
    b.main()                                                 # no file yet: created
    assert json.loads((tmp_path / 'peanuts' / 'prefs.json').read_text())['arcs']


def test_range_file_and_rows(monkeypatch):
    import sys
    sys.path.insert(0, 'scripts')
    import build_comic_arcs as b

    class Resp:
        def __init__(self, content=b'', headers=None, url='u'):
            self.content, self.headers, self.url = content, headers or {}, url

        def raise_for_status(self):
            pass

    data = b'0123456789'
    monkeypatch.setattr(b.requests, 'head', lambda url, **k: Resp(headers={'Content-Length': '10'}, url='real'))

    class Sess:
        def get(self, url, headers=None, timeout=0):
            lo, hi = headers['Range'].split('=')[1].split('-')
            return Resp(data[int(lo):int(hi) + 1])

    monkeypatch.setattr(b.requests, 'Session', Sess)
    f = b.RangeFile('x')
    assert f.seekable() and f.readable() and f.seek(2) == 2 and f.read(3) == b'234' and f.tell() == 5
    assert f.seek(-2, 2) == 8 and f.read() == b'89' and f.read(5) == b''
    f.seek(1)
    assert f.seek(2, 1) == 3
    buf = bytearray(4)
    assert f.readinto(buf) == 4 and bytes(buf) == b'3456'
    f.close()

    import types
    batch = types.SimpleNamespace(to_pylist=lambda: [{'panel_name': 'a'}])
    pf = types.SimpleNamespace(iter_batches=lambda **k: [batch])
    fake_pq = types.SimpleNamespace(ParquetFile=lambda fh: pf)
    monkeypatch.setitem(sys.modules, 'pyarrow.parquet', fake_pq)
    monkeypatch.setitem(sys.modules, 'pyarrow', types.SimpleNamespace(parquet=fake_pq))
    monkeypatch.setattr(b.requests, 'get', lambda url, timeout=0: types.SimpleNamespace(json=lambda: ['u1', 'u2']))
    assert list(b.metadata_rows()) == [{'panel_name': 'a'}, {'panel_name': 'a'}]


def test_find_arcs_splits_a_linked_chain_across_a_long_gap():
    import comic_arcs as ca
    rows = []
    for day in ('19691230', '19691231', '19700101', '19700105', '19700106', '19700107'):
        rows += _rows(day, ['Linus van Pelt', 'Lucy van Pelt'], 'blanket attacks lucy')
    for d in range(1, 30):
        rows += _rows(f'197005{d:02d}', [f'Kid {d}'], f'topic{d} word{d}')
    arcs = ca.find_arcs(ca.group_strips(rows))
    assert [len(a) for a in arcs if a[0].year < 1971] == [3, 3]


# --- arcs mode: one arc per day, played in order ---------------------------------------

def _arc_prefs():
    return {'arcs': [
        {'start': '1970-01-05', 'end': '1970-01-07', 'dates': ['1970-01-05', '1970-01-06', '1970-01-07']},
        {'start': '1960-03-04', 'end': '1960-03-07'},          # no 'dates': Fri, Sat, (Sun skipped), Mon
        {'start': 'x', 'end': 'y'}, 'junk', {'dates': ['bad']},
    ]}


def _arc_src():
    ds = [date(1970, 1, 5), date(1970, 1, 6), date(1970, 1, 7), date(1960, 3, 4), date(1960, 3, 5), date(1960, 3, 7)]
    return FakeSource(ds, {d: placeholder(3.5, 40) for d in ds})


def test_arc_dates_variants():
    assert fc.arc_dates({'dates': ['1970-01-06', '1970-01-05']}) == [date(1970, 1, 5), date(1970, 1, 6)]
    assert fc.arc_dates({'start': '1960-03-04', 'end': '1960-03-07'}) == [date(1960, 3, 4), date(1960, 3, 5), date(1960, 3, 7)]
    assert fc.arc_dates({'start': 'x', 'end': 'y'}) == [] and fc.arc_dates('junk') == []












# --- QR code + web server -----------------------------------------------------------------

def _arc_strip_obj(aspect=3.5, arc_start=date(1970, 1, 5)):
    return fc.Strip(date(1970, 1, 6), placeholder(aspect, 120), 1, 3, [1970], label='Day', arc_start=arc_start)


def test_arc_url_variants(monkeypatch):
    s = _arc_strip_obj()
    cfg = {'comic_qr_host': 'pi.local', 'comic_server_port': 9000}
    code = fc.arc_code(date(1970, 1, 5))
    assert ic.arc_url(cfg, s) == f'HTTP://PI.LOCAL:9000/A/{code}'
    assert ic.arc_url({'comic_qr_host': 'h', 'comic_name': 'garfield'}, s) == f'HTTP://H:8081/A/{code}/GARFIELD'
    old = s._replace(arc_start=date(1949, 12, 31))      # no short code before 1950: fall back to the date link
    assert ic.arc_url({'comic_qr_host': 'h', 'comic_name': 'garfield'}, old) == 'http://h:8081/arc/1949-12-31?comic=garfield'
    assert ic.arc_url(cfg, old) == 'http://pi.local:9000/arc/1949-12-31'
    assert ic.arc_url(cfg, s._replace(arc_start=None)) is None
    monkeypatch.setattr(ic, 'get_lan_ip', lambda: '192.0.2.1')
    assert ic.arc_url({}, s).startswith('HTTP://192.0.2.1:8081/')


def test_get_lan_ip_real_and_failing(monkeypatch):
    assert ic.get_lan_ip().count('.') == 3

    class Boom:
        def connect(self, *_):
            raise OSError('no route')

        def close(self):
            pass

    import socket
    monkeypatch.setattr(socket, 'socket', lambda *a, **k: Boom())
    assert ic.get_lan_ip() == '127.0.0.1'


def test_qr_image_is_square_and_has_quiet_zone():
    q = ic.qr_image('http://192.0.2.1:8080/arc/1970-01-05')
    assert q.mode == '1' and q.size[0] == q.size[1] and q.size[0] % ic._QR_MODULE == 0
    n = q.size[0]
    px = q.load()
    q2 = q.convert('L')
    assert all(q2.getpixel((x, 0)) == 255 for x in range(n))       # top quiet-zone row is white
    assert any(px[x, y] == 0 for x in range(n) for y in range(n))


def test_qr_drawn_under_wide_strip_and_beside_tall_strip():
    cfg = {'comic_qr': True, 'comic_qr_host': '192.0.2.1'}
    for aspect in (3.6, 1.2, 1.7):                              # wide strip, tall (side margin), then one that fills both ways
        s = _arc_strip_obj(aspect)
        with_qr = ic.draw_comic_screen(s, cfg)
        without = ic.draw_comic_screen(s, {})
        assert with_qr.tobytes() != without.tobytes() and with_qr.size == (800, 480)
        qr = ic.qr_image(ic.arc_url(cfg, s))
        corner = with_qr.crop((800 - qr.size[0] - 2, 480 - qr.size[1] - 2, 800, 480)) if aspect < 2 else \
            with_qr.crop((20, 480 - qr.size[1] - 2, 20 + qr.size[0], 480))
        assert any(p == 0 for p in corner.getdata())            # ink in the QR spot
    off = ic.draw_comic_screen(_arc_strip_obj(), {'comic_qr': False})
    assert off.size == (800, 480)
    assert ic.draw_comic_screen(_arc_strip_obj(arc_start=None), cfg).size == (800, 480)   # no arc -> no QR


def test_strip_layout_reserve_right_shrinks_strip():
    full = ic.strip_layout((1000, 1000))
    reserved = ic.strip_layout((1000, 1000), reserve_right=70)
    assert reserved[2] <= full[2] and reserved[0] + reserved[2] <= 800 - 2 - 70


def _client(tmp_path, monkeypatch, arcs=True):
    import json
    import comic_server as cs
    from flask import Flask
    root = tmp_path / 'peanuts'
    _write(root / '1970-01-05.png')
    _write(root / '1970-01-06.png')
    _write(root / '1971-02-01.png')
    prefs = {'arcs': [{'start': '1970-01-05', 'end': '1970-01-06', 'dates': ['1970-01-05', '1970-01-06']},
                      {'start': '1971-02-01', 'end': '1971-02-03', 'dates': ['1971-02-01']}]} if arcs else {}
    (root / 'prefs.json').write_text(json.dumps(prefs))
    monkeypatch.setattr(fc, 'COMICS_DIR', str(tmp_path))
    monkeypatch.setattr(fc.LocalCacheSource, '__init__',
                        lambda self, comic='peanuts', root=None: (setattr(self, 'comic', comic),
                                                                  setattr(self, 'dir', str(tmp_path / comic)))[0])
    app = Flask(__name__)
    app.register_blueprint(cs.comic_bp)
    return app.test_client()




def test_arc_code_round_trip_and_invalid():
    for d in (date(1950, 10, 2), date(1970, 1, 5), date(1987, 11, 25), date(2000, 2, 13), date(2026, 11, 9)):
        code = fc.arc_code(d)
        assert code == code.upper() and 1 <= len(code) <= 4
        assert fc.arc_start_from_code(code) == d and fc.arc_start_from_code(code.lower()) == d
    assert fc.arc_code(date(1950, 1, 1)) == '0'
    with pytest.raises(ValueError):
        fc.arc_code(date(1949, 12, 31))
    for bad in ('', None, '!!', 'ABCDEF', 'a b', 'ZZZZZ'):    # empty, junk, too long, past the max date
        assert fc.arc_start_from_code(bad) is None




def test_qr_for_arc_url_is_alphanumeric_and_compact():
    import segno
    url = ic.arc_url({'comic_qr_host': '192.168.100.123'}, _arc_strip_obj(arc_start=date(1987, 11, 25)))
    assert segno.make(url, error='h').mode == 'alphanumeric'
    assert ic.qr_image(url).size[0] == (29 + 4) * 3        # 29 modules + quiet zone at 3 px






def test_config_server_registers_comic_blueprint():
    import config_server
    assert 'comic.arc_page' in {r.endpoint for r in config_server.app.url_map.iter_rules()}


def test_find_arc_neighbors():
    prefs = _arc_prefs()
    ds, prev, nxt = fc.find_arc(prefs, date(1970, 1, 5))
    assert len(ds) == 3 and prev == date(1960, 3, 4) and nxt is None
    assert fc.find_arc(prefs, date(2000, 1, 1)) is None
    assert fc.find_arc({}, date(1970, 1, 5)) is None


# --- review fixes -----------------------------------------------------------------------

















def test_years_ago_singular_and_local_date():
    assert ic._years_ago(date(1965, 11, 7), {'comic_today': date(2026, 11, 7)}) == 61
    s = fc.Strip(date(1965, 11, 8), placeholder(3.5, 40), 0, 1, [1965])
    seen = {}
    from unittest.mock import patch as _patch
    with _patch.object(ic, 'draw_comic_screen', lambda strip, cfg: seen.update(cfg=cfg) or Image.new('1', (1, 1))), \
            _patch.object(ic, 'current_strip', lambda *a, **k: s):
        ic.comic_idle_image({'idle_comic_rotation': True}, datetime(2026, 11, 7, 23, 50), replay_running=lambda pid: False,
                            load=lambda name: {}, all_blocks=True)
    assert seen['cfg']['comic_today'] == date(2026, 11, 7)            # caption uses the display's local date


def test_cache_report_tolerates_null_prefs(tmp_path):
    import json
    import sys
    sys.path.insert(0, 'scripts')
    import comic_cache_report as r
    _write(tmp_path / 'peanuts' / '1966-10-31.png')
    (tmp_path / 'peanuts' / 'prefs.json').write_text(json.dumps({'favorites': None, 'blocked': None, 'tags': None}))
    assert 'favorites: 0, blocked: 0' in r.report('peanuts', str(tmp_path))


def test_local_source_available(tmp_path):
    _write(tmp_path / 'peanuts' / '1966-10-31.png')
    _write(tmp_path / 'peanuts' / '1999-02-29.png')
    (tmp_path / 'peanuts' / 'readme.txt').write_text('x')
    assert fc.LocalCacheSource('peanuts', str(tmp_path)).available() == {date(1966, 10, 31)}
    assert fc.LocalCacheSource('nope', str(tmp_path)).available() == set()


def test_counter_uses_hand_font_and_falls_back(monkeypatch):
    f = ic._hand_font(14)
    assert f is ic._hand_font(14) and f.getlength('Day 3 of 14') > 0
    assert 'PatrickHand' in str(getattr(f, 'path', ''))
    monkeypatch.setattr(ic, '_HAND_FONT', '/nonexistent/font.ttf')
    ic._hand_cache.clear()
    try:
        assert ic._hand_font(14).getlength('Day 3 of 14') > 0         # panel font instead of a crash
    finally:
        ic._hand_cache.clear()


def test_snoopy_head_has_ink_and_white_face_and_logo_sits_mid_code():
    h = ic.snoopy_head(24)
    assert h.size == (24, 24) and h.mode == '1'
    px = list(h.convert('L').getdata())
    assert 0.2 < px.count(0) / len(px) < 0.6 and px.count(255) > 80      # black ear/nose/outline, white face
    with_logo, plain = ic.qr_image('http://h:8080/arc/1970-01-05'), ic.qr_image('http://h:8080/arc/1970-01-05', logo=False)
    assert with_logo.size[0] > plain.size[0]                              # level H needs a bigger code
    c = with_logo.size[0] // 2
    assert with_logo.convert('L').getpixel((c - 11, c - 11)) == 255       # white plate corner around the head


# --- week-of-year split + body logo ----------------------------------------------------
