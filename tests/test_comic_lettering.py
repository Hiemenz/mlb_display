"""Our own lettering for the comic date title."""
from datetime import date, timedelta

import pytest
from PIL import Image, ImageOps

import comic_lettering as cl
import fetch_comic as fc
import image_comic as ic


def test_every_title_the_collection_can_need_has_its_characters():
    blank = Image.new('L', (1, 1))
    day, used = date(1950, 1, 1), set()
    while day <= date(2000, 12, 31):
        used |= set(ic._title_text(fc.Strip(day, blank, [])))
        later = day + timedelta(days=40)             # another month, sometimes another year
        used |= set(ic._title_text(fc.Strip(day, blank, [], partner=fc.Strip(later, blank, []))))
        day += timedelta(days=1)
    assert used - {' '} <= set(cl.GLYPHS)


@pytest.mark.parametrize('char', sorted(cl.GLYPHS))
def test_each_character_draws_ink_inside_its_image(char):
    image = cl.render(char, 50)
    left, top, right, bottom = ImageOps.invert(image.convert('L')).getbbox()
    assert 0 < left and 0 < top and right < image.width and bottom < image.height


def test_size_matches_what_is_rendered_and_grows_with_height():
    image = cl.render('MAY 20, 1992', 40)
    assert image.mode == '1'
    assert image.size == (cl.width('MAY 20, 1992', 40), cl.total_height(40))
    assert cl.width('MAY', 50) > cl.width('MAY', 30)


def test_a_character_we_have_not_drawn_is_an_error():
    with pytest.raises(KeyError):
        cl.render('Z', 40)
