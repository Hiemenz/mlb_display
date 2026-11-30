"""Two short comic strips sharing one screen."""
from datetime import date, datetime

import pytest
from PIL import Image, ImageDraw, ImageOps

import fetch_comic as fc
import image_comic as ic

NOW = datetime(2026, 11, 30, 12, 0)          # a Monday
DAYS = [date(1991, 12, d) for d in (9, 10, 11, 12)]


class Source:
    def __init__(self, counts, missing=()):
        self.counts, self.missing = dict(zip(DAYS, counts)), set(missing)

    def available(self):
        return set(self.counts)

    def panel_count(self, when):
        return self.counts[when]

    def load(self, when):
        if when in self.missing:
            return None
        im = Image.new('L', (900, 270), 255)
        ImageDraw.Draw(im).rectangle([5, 5, 894, 264], outline=0, width=4)
        return im


def pick(source, progress=None, pair=True):
    return fc.current_strip({'comic_pair_short': pair}, NOW, source, {}, progress or {})


def test_two_short_strips_come_together():
    strip = pick(Source([2, 3, 4, 4]))
    assert (strip.date, strip.partner.date) == (DAYS[0], DAYS[1])


def test_no_pair_when_off_or_either_is_long_or_unreadable_or_last():
    assert pick(Source([2, 3, 4, 4]), pair=False).partner is None
    assert pick(Source([4, 3, 4, 4])).partner is None
    assert pick(Source([3, 4, 4, 4])).partner is None
    assert pick(Source([3, 1, 4, 4])).partner is None
    assert pick(Source([3, 3, 4, 4], missing=[DAYS[1]])).partner is None
    last = pick(Source([4, 4, 4, 3]), {'in_order': {'date': DAYS[2].isoformat(), 'since': 0}})
    assert (last.date, last.partner) == (DAYS[3], None)


def test_reading_place_moves_past_both(monkeypatch):
    saved = {}
    monkeypatch.setattr('util.load_json_file', lambda name: saved)
    monkeypatch.setattr('util.save_off_results', lambda data, name: saved.update(data))
    source = Source([2, 3, 4, 4])
    fc.mark_shown('peanuts', pick(source), NOW)
    place = saved['peanuts']['in_order']
    assert place['last'] == DAYS[1].isoformat()
    # still within its time on screen: the same pair stays up
    assert pick(source, saved['peanuts']).partner.date == DAYS[1]
    place['since'] = 0
    assert pick(source, saved['peanuts']).date == DAYS[2]


def test_bad_last_value_is_ignored():
    place = {'date': DAYS[0].isoformat(), 'since': 0, 'last': 'nonsense'}
    assert fc.next_index(DAYS, place, NOW.timestamp(), 60) == 1


def test_pair_layout_stacks_without_overlap_and_stays_on_screen():
    for reserve in (0, 110):
        (x0, y0, w0, h0), (x1, y1, w1, h1) = ic.pair_layout([(900, 270), (600, 270)], reserve)
        assert y0 >= 0 and y0 + h0 < y1 and y1 + h1 <= 480
        assert min(x0, x1) >= ic._GUT and max(x0 + w0, x1 + w1) <= 800 - reserve


def test_date_lines_name_the_day_and_how_long_ago():
    image = Image.new('L', (10, 10))

    def lines(a, b=None, ago=35):
        partner = None if b is None else fc.Strip(b, image, [b.year])
        return ic._date_lines(fc.Strip(a, image, [a.year], partner=partner), ago)

    assert lines(DAYS[0]) == ['Dec 9', '35 yrs', 'ago']
    assert lines(DAYS[0], ago=1) == ['Dec 9', '1 yr', 'ago']
    assert lines(DAYS[0], ago=0) == ['Dec 9']
    assert lines(DAYS[0], DAYS[1]) == ['Dec', '9–10', '35 yrs', 'ago']
    assert lines(date(1991, 7, 31), date(1991, 8, 1), 0) == ['Jul 31', 'Aug 1']
    assert lines(date(1991, 12, 31), date(1992, 1, 1), 0) == ['Dec 31', 'Jan 1', '1992']


def test_screen_draws_both_strips_with_and_without_qr():
    strip = pick(Source([2, 3, 4, 4]))
    for qr in (False, True):
        screen = ic.draw_comic_screen(strip, {'comic_qr': qr, 'comic_qr_host': 'comics.local'})
        assert screen.size == (800, 480)
        assert screen.crop((100, 0, 600, 240)).getextrema()[0] == 0
        assert screen.crop((100, 240, 600, 480)).getextrema()[0] == 0


def test_years_ago_sits_by_the_qr_code(monkeypatch):
    drawn, rail = [], []
    monkeypatch.setattr(ic, '_draw_ago', lambda draw, ago, xy, size, beside: drawn.append((ago, beside)))
    monkeypatch.setattr(ic, '_timeline', lambda draw, years, when, lines: rail.append(lines))
    strip = pick(Source([2, 3, 4, 4]), pair=False)
    config = {'comic_today': date(2026, 11, 30), 'comic_qr_host': 'comics.local'}
    ic.draw_comic_screen(strip, dict(config, comic_qr=True))
    ic.draw_comic_screen(strip, dict(config, comic_qr=False))
    assert [ago for ago, _ in drawn] == [34]
    assert rail == [['Dec 9'], ['Dec 9', '34 yrs', 'ago']]


@pytest.mark.parametrize('beside', [True, False])
def test_years_ago_text_stays_clear_of_the_qr_code(beside):
    img = Image.new('1', (800, 480), 1)
    ic._draw_ago(ImageDraw.Draw(img), 61, (650, 370), (100, 100), beside)
    left, top, right, bottom = ImageOps.invert(img.convert('L')).getbbox()
    assert (left >= 750) if beside else (bottom <= 370)
    assert right <= 800 and top >= 0


@pytest.mark.parametrize('size,shown', [((900, 270), False), ((1800, 270), True)])
def test_stacked_strips_never_shrink_to_make_room_for_the_qr_code(monkeypatch, size, shown):
    boxes, drawn = [], []
    real = ic.prepare_strip
    monkeypatch.setattr(ic, 'prepare_strip', lambda g, w, h: boxes.append((w, h)) or real(g, w, h))
    monkeypatch.setattr(ic, '_draw_ago', lambda *a: drawn.append(a))
    art = Image.new('L', size, 0)
    strip = fc.Strip(DAYS[0], art, [1991], partner=fc.Strip(DAYS[1], art, [1991]))
    for qr in (False, True):
        ic.draw_comic_screen(strip, {'comic_qr': qr, 'comic_qr_host': 'comics.local',
                                     'comic_today': date(2026, 11, 30)})
    assert boxes[:2] == boxes[2:]
    assert bool(drawn) is shown
