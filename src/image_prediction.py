"""Draw the prediction tile (135x130) for an empty grid slot.

Reads the dict predict.py writes to data/predictions.json: the home team's win
chance and, while a batter is up, the likeliest next pitches and at-bat results.
"""
import panel_cell
from image_assets import ImageDraw, _get_font

_WIN_Y = 23
_BAR_Y = 38
_BAR_H = 7
_MATCHUP_Y = 49
_COLS_Y = 64
_ROW_H = 13


def _bold(draw, x, y, text, font):
    draw.text((x, y), text, font=font, fill=0)
    draw.text((x + 1, y), text, font=font, fill=0)


def _pct(p):
    """Whole percent that never claims certainty."""
    return f'{min(99, max(1, round(p * 100)))}%'


def _draw_win(draw, sx, sy, data):
    """Away share on the left, home on the right, with a split bar under them."""
    home = data['home_win']
    font = _get_font(13)
    left = f"{data.get('away', 'AWY')} {_pct(1 - home)}"
    right = f"{_pct(home)} {data.get('home', 'HOM')}"
    x0, x1 = sx + panel_cell.PAD, sx + panel_cell.CELL_W - panel_cell.PAD - 1
    _bold(draw, x0, sy + _WIN_Y, left, font)
    _bold(draw, x1 - int(font.getlength(right)) - 1, sy + _WIN_Y, right, font)
    top = sy + _BAR_Y
    draw.rectangle([x0, top, x1, top + _BAR_H - 1], outline=0)
    split = x0 + round((x1 - x0) * (1 - home))
    draw.rectangle([x0, top, split, top + _BAR_H - 1], fill=0)


def _draw_column(draw, x, y, w, title, rows):
    head = _get_font(10)
    _bold(draw, x, y, title, head)
    draw.line([(x, y + 12), (x + w - 1, y + 12)], fill=0)
    font = _get_font(11)
    for i, (label, p) in enumerate(rows[:4]):
        ry = y + 13 + i * _ROW_H
        value = _pct(p)
        vx = x + w - int(font.getlength(value))
        draw.text((x, ry), panel_cell.truncate(font, label, vx - x - 1), font=font, fill=0)
        draw.text((vx, ry), value, font=font, fill=0)


def draw_prediction_cell(Himage, sx, sy, data):
    """Draw the tile at pixel (sx, sy). data: predictions.json."""
    draw = ImageDraw.Draw(Himage)
    panel_cell.draw_chrome(draw, sx, sy, 'Prediction')
    _draw_win(draw, sx, sy, data)

    font = _get_font(11)
    x0 = sx + panel_cell.PAD
    width = panel_cell.CELL_W - 2 * panel_cell.PAD
    if not data.get('pitch'):
        note = data.get('note', '')
        draw.text((sx + (panel_cell.CELL_W - int(font.getlength(note))) // 2, sy + 80),
                  note, font=font, fill=0)
        return Himage

    # Say which pitch this is for: the panel can lag the broadcast.
    count = f" {data.get('balls', 0)}-{data.get('strikes', 0)}"
    name = panel_cell.truncate(font, data.get('batter', ''),
                               width - int(font.getlength('AB: ' + count)))
    matchup = f'AB: {name}{count}'
    draw.text((sx + (panel_cell.CELL_W - int(font.getlength(matchup))) // 2, sy + _MATCHUP_Y),
              matchup, font=font, fill=0)

    half = (width - 5) // 2
    _draw_column(draw, x0, sy + _COLS_Y, half, 'PITCH', data['pitch'])
    _draw_column(draw, x0 + half + 5, sy + _COLS_Y, half, 'AT-BAT', data.get('play') or [])
    return Himage
