"""Tests for comic_stitch: panel grouping, layout, stitching and quality gates."""
import io
import os
from datetime import date

import pytest
import yaml
from PIL import Image, ImageDraw

import comic_stitch as cs

DAILY, SUNDAY = '2026-11-07', '2026-11-08'   # a Saturday and a Sunday


def _png(w=200, h=150, ink=True):
    img = Image.new('L', (w, h), 255)
    if ink:
        m = min(10, w // 4, h // 4)
        ImageDraw.Draw(img).rectangle([m, m, w - m, h - m], outline=0, width=2)
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    return buf.getvalue()


def _panels(n, **kw):
    return {i: _png(**kw) for i in range(n)}


def test_parse_panel_name():
    assert cs.parse_panel_name('19501002_00') == ('1950-10-02', 0)
    assert cs.parse_panel_name('20000213_12') == ('2000-02-13', 12)
    for bad in ('19500230_00', 'x', '', None, '19501002', '19501002_', '1950100_00'):
        assert cs.parse_panel_name(bad) is None


def test_is_sunday():
    assert cs.is_sunday(SUNDAY) and not cs.is_sunday(DAILY)


def test_group_panels_skips_junk_and_keeps_larger_duplicate():
    small, big = _png(50, 50), _png(300, 200)
    g = cs.group_panels([('20261107_00', small), ('20261107_00', big), ('bogus', big),
                         ('20261107_01', b''), ('20261107_02', small)])
    assert g == {'2026-11-07': {0: big, 2: small}}


def test_iter_date_groups_streams_in_order():
    items = [('20261107_00', b'a'), ('20261107_01', b'b'), ('20261108_00', b'c'),
             ('nope', b'x'), ('20261108_00', b'bigger'), ('20261109_00', b'')]
    assert list(cs.iter_date_groups(items)) == [
        ('2026-11-07', {0: b'a', 1: b'b'}), ('2026-11-08', {0: b'bigger'})]
    assert list(cs.iter_date_groups([])) == []
    # a date that reappears later yields a second group
    again = [('20261107_00', b'a'), ('20261108_00', b'b'), ('20261107_01', b'c')]
    assert [d for d, _ in cs.iter_date_groups(again)] == ['2026-11-07', '2026-11-08', '2026-11-07']


def test_decode_rejects_bad_tiny_and_blank_panels():
    assert cs._decode(b'not an image') is None
    assert cs._decode(_png(10, 10)) is None                 # below MIN_PANEL_PX
    assert cs._decode(_png(200, 150, ink=False)) is None    # blank
    assert cs._decode(_png()).mode == 'L'


@pytest.mark.parametrize('n, expected', [
    (1, [1]), (2, [2]), (3, [3]), (4, [2, 2]), (5, [3, 2]), (6, [3, 3]),
    (7, [3, 3, 1]), (8, [3, 3, 2]), (9, [3, 3, 3])])
def test_row_sizes_two_by_two_else_three_across(n, expected):
    assert cs.row_sizes(n) == expected


@pytest.mark.parametrize('n, cols, rows', [(2, 2, 1), (3, 3, 1), (4, 2, 2), (7, 3, 3)])
def test_stitch_is_at_most_three_panels_wide(n, cols, rows):
    out = cs.stitch([cs._decode(_png(200, 150)) for _ in range(n)])
    assert out.mode == 'L'
    assert out.size == (cols * 200 + (cols - 1) * cs.GAP + 2 * cs.MARGIN,
                        rows * 150 + (rows - 1) * cs.GAP + 2 * cs.MARGIN)
    assert out.getpixel((0, 0)) == 255                        # white margin


def test_stitch_single_panel_passes_through_with_margin():
    img = cs._decode(_png(200, 150))
    assert cs.stitch([img]).size == (200 + 2 * cs.MARGIN, 150 + 2 * cs.MARGIN)


def test_stitch_normalises_mismatched_panel_sizes_and_centres_short_rows():
    imgs = [cs._decode(_png(w, h)) for w, h in
            [(200, 150), (180, 160), (210, 140), (200, 150), (190, 150)]]
    out = cs.stitch(imgs)
    assert out.size[0] > 0 and out.size[1] > 0
    # five panels are two rows, the short one centred inside the margin
    assert out.getpixel((out.size[0] // 2, out.size[1] - 1)) == 255


def test_cap_size_only_shrinks():
    big = Image.new('L', (3000, 600), 255)
    out = cs.cap_size(big)
    assert out.size[0] <= cs.MAX_W and out.size[1] <= cs.MAX_H
    assert abs(out.size[0] / out.size[1] - 5) < 0.05          # aspect preserved
    small = Image.new('L', (300, 100), 255)
    assert cs.cap_size(small) is small
    tall = cs.cap_size(Image.new('L', (400, 2000), 255))
    assert tall.size[1] <= cs.MAX_H


def test_skip_reason_thresholds():
    assert cs.skip_reason(DAILY, 4) is None
    assert cs.skip_reason(DAILY, cs.MAX_DAILY_PANELS) is None
    assert 'over-segmented' in cs.skip_reason(DAILY, cs.MAX_DAILY_PANELS + 1)
    assert cs.skip_reason(SUNDAY, cs.MAX_SUNDAY_PANELS) is None
    assert 'over-segmented' in cs.skip_reason(SUNDAY, cs.MAX_SUNDAY_PANELS + 1)










def test_saved_reading_order_rearranges_panels():
    assert cs.reading_order(['a', 'b', 'c'], [2, 0, 1]) == ['c', 'a', 'b']


@pytest.mark.parametrize('order', [None, [], [1, 0], [0, 0, 1], [1, 2, 3]])
def test_unusable_reading_order_keeps_dataset_order(order):
    assert cs.reading_order(['a', 'b', 'c'], order) == ['a', 'b', 'c']


def test_saved_order_file_holds_complete_permutations():
    path = os.path.join(os.path.dirname(cs.__file__), '..', 'config', 'comic_panel_order.yaml')
    with open(path) as f:
        orders = yaml.safe_load(f)
    for day, order in orders.items():
        date.fromisoformat(day)
        assert sorted(order) == list(range(len(order))), day


def test_split_strip_complete_incomplete_and_skipped():
    images, meta = cs.split_strip(DAILY, _panels(4))
    assert len(images) == 4 and meta == {'panels': 4, 'expected': 4, 'incomplete': False}
    gappy = {0: _png(), 3: _png()}                            # panels 1 and 2 are missing
    images, meta = cs.split_strip(DAILY, gappy)
    assert len(images) == 2 and meta['incomplete'] and meta['expected'] == 4
    images, meta = cs.split_strip(DAILY, _panels(cs.MAX_DAILY_PANELS + 1))
    assert images == [] and meta['skipped'].startswith('over-segmented')
    images, meta = cs.split_strip(DAILY, {0: b'junk', 1: _png(200, 150, ink=False)})
    assert images == [] and meta == {'skipped': 'no usable panels'}


def test_split_strip_shrinks_huge_panels():
    images, _ = cs.split_strip(DAILY, {0: _png(1200, 900)})
    assert max(images[0].size) == cs.MAX_PANEL_PX


@pytest.mark.parametrize('n', range(1, 10))
def test_compose_any_panel_count_stays_within_the_cap(n):
    images, _ = cs.split_strip(SUNDAY, _panels(n))
    img = cs.compose(images)
    assert img.size[0] <= cs.MAX_W and img.size[1] <= cs.MAX_H


def test_parse_orders_keeps_the_unsure_mark():
    text = '''# comment
"1965-02-15": [1, 0, 2, 3]
"1965-02-19": [0, 3, 2, 1]  # unsure
"1965-02-20": [0]  # fixed by hand
not a line'''
    assert cs.parse_orders(text) == {'1965-02-15': ([1, 0, 2, 3], False), '1965-02-19': ([0, 3, 2, 1], True),
                                     '1965-02-20': ([0], False)}


def test_parse_orders_reads_every_line_of_the_real_file():
    path = os.path.join(os.path.dirname(cs.__file__), '..', 'config', 'comic_panel_order.yaml')
    with open(path) as f:
        text = f.read()
    assert set(cs.parse_orders(text)) == set(yaml.safe_load(text))
