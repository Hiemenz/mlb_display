"""The lockout day counter on the comic screen."""
from datetime import date

import pytest
from PIL import Image, ImageChops

import image_comic as ic
from fetch_comic import Strip

_START = {'lockout_start': '2026-12-02'}


def _cfg(today, **over):
    return dict(_START, comic_today=today, **over)


@pytest.mark.parametrize('today, end, words', [
    (date(2026, 12, 1), '', None),
    (date(2026, 12, 3), '', ('LOCKOUT', '1 DAY')),
    (date(2026, 12, 25), '', ('LOCKOUT', '23 DAYS')),
    (date(2027, 2, 1), date(2027, 2, 1), ('LOCKOUT', 'IS OVER!')),
    (date(2027, 2, 8), '2027-02-01', None),
])
def test_words(today, end, words):
    assert ic.lockout_words(_cfg(today, lockout_end=end)) == words


@pytest.mark.parametrize('start', [None, '', 'soon'])
def test_no_start_no_pill(start):
    assert ic.lockout_words({'lockout_start': start}) is None


def _boxes_overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


# width/height of the art: side margins, bands below of every height, a full panel
@pytest.mark.parametrize('aspect', [0.6, 1.0, 1.3, 1.45, 1.56, 1.6, 1.8, 2.1, 2.6, 3.5, 5.0])
@pytest.mark.parametrize('with_qr', [True, False])
@pytest.mark.parametrize('pair', [True, False])
def test_nothing_overlaps(aspect, with_qr, pair):
    qr = ic.qr_image('HTTP://192.168.100.100:8081/A/DK0') if with_qr else None
    size = (round(200 * aspect), 200)
    sizes = [size, size] if pair else [size]
    boxes, qr_xy, pill, pill_xy = ic._place_with_pill(sizes, qr, ('LOCKOUT', '123 DAYS'))
    extras = [(*pill_xy, *pill.size)]
    if with_qr:
        extras.append((*qr_xy, *qr.size))
        assert not _boxes_overlap(extras[0], extras[1])
    for extra in extras:
        x, y, w, h = extra
        assert x >= 0 and y >= 0 and x + w <= 800 and y + h <= 480
        assert not any(_boxes_overlap(extra, box) for box in boxes)


@pytest.mark.parametrize('qr', [True, False])
def test_screen_shows_the_pill(qr):
    strip = Strip(date(1965, 3, 8), Image.new('L', (700, 500), 255), [1950, 2000])
    cfg = {'comic_qr': qr, 'comic_qr_host': 'h', 'comic_today': date(2026, 12, 25)}
    plain = ic.draw_comic_screen(strip, cfg)
    counted = ic.draw_comic_screen(strip, dict(cfg, **_START))
    box = ImageChops.difference(plain.convert('L'), counted.convert('L')).getbbox()
    assert box is not None and box[2] > 750 and box[3] > 440
