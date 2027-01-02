"""Draw the prediction tile (135x130) for an empty grid slot.

Reads the dict predict.py writes to data/predictions.json: the home team's win
chance and, while a batter is up, the likeliest next pitches and at-bat results
and the chance of a run this inning.
"""
import panel_cell
from image_assets import ImageDraw, _get_font

_WIN_Y = 23
_WIN_H = 19
_RUN_Y = 45
_MATCHUP_Y = 61
_COLS_Y = 76
_ROW_H = 13


def _bold(draw, x, y, text, font, fill=0):
    draw.text((x, y), text, font=font, fill=fill)
    draw.text((x + 1, y), text, font=font, fill=fill)


def _pct(p):
    """Whole percent that never claims certainty."""
    return f'{min(99, max(1, round(p * 100)))}%'


def _draw_win(draw, sx, sy, data):
    """One split box: the favorite's side is solid, each side labelled inside."""
    home = data['home_win']
    font = _get_font(13)
    x0, x1 = sx + panel_cell.PAD, sx + panel_cell.CELL_W - panel_cell.PAD - 1
    top, bottom = sy + _WIN_Y, sy + _WIN_Y + _WIN_H - 1
    mid = (x0 + x1) // 2
    draw.rectangle([x0, top, x1, bottom], outline=0)
    home_favored = home >= 0.5
    draw.rectangle([mid, top, x1, bottom] if home_favored else [x0, top, mid, bottom], fill=0)
    left = f"{data.get('away', 'AWY')} {_pct(1 - home)}"
    right = f"{_pct(home)} {data.get('home', 'HOM')}"
    _bold(draw, x0 + 4, top + 2, left, font, fill=0 if home_favored else 255)
    _bold(draw, x1 - 4 - int(font.getlength(right)), top + 2, right, font,
          fill=255 if home_favored else 0)


def _draw_run(draw, sx, sy, data):
    """Chance of a run this inning, with a ten-block meter."""
    x0, x1 = sx + panel_cell.PAD, sx + panel_cell.CELL_W - panel_cell.PAD - 1
    y = sy + _RUN_Y
    font = _get_font(11)
    label = f"{data.get('batting', '')} run"
    draw.text((x0, y), label, font=font, fill=0)
    value = _pct(data['run'])
    big = _get_font(12)
    vx = x1 - int(big.getlength(value))
    _bold(draw, vx, y - 1, value, big)
    start = x0 + int(font.getlength(label)) + 5
    step = (vx - 4 - start) // 10
    lit = round(data['run'] * 10)
    for i in range(10):
        box = [start + i * step, y + 2, start + i * step + step - 2, y + 11]
        draw.rectangle(box, outline=0, fill=0 if i < lit else None)


def _draw_column(draw, x, y, w, title, rows):
    """Title bar, then the likeliest choices with the top one in bold."""
    head = _get_font(10)
    draw.rectangle([x, y, x + w - 1, y + 12], fill=0)
    _bold(draw, x + 3, y + 1, title, head, fill=255)
    font = _get_font(11)
    for i, (label, p) in enumerate(rows[:3]):
        ry = y + 14 + i * _ROW_H
        value = _pct(p)
        vx = x + w - int(font.getlength(value))
        if i == 0:
            _bold(draw, x, ry, panel_cell.truncate(font, label, vx - x - 2), font)
            _bold(draw, vx - 1, ry, value, font)
        else:
            draw.text((x, ry), panel_cell.truncate(font, label, vx - x - 1), font=font, fill=0)
            draw.text((vx, ry), value, font=font, fill=0)


def draw_prediction_cell(Himage, sx, sy, data):
    """Draw the tile at pixel (sx, sy). data: predictions.json."""
    if 'boxes' in data:
        return draw_report_cell(Himage, sx, sy, data)
    draw = ImageDraw.Draw(Himage)
    panel_cell.draw_chrome(draw, sx, sy, 'Prediction')
    _draw_win(draw, sx, sy, data)

    font = _get_font(11)
    x0 = sx + panel_cell.PAD
    width = panel_cell.CELL_W - 2 * panel_cell.PAD
    if data.get('run') is not None:
        _draw_run(draw, sx, sy, data)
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

    left = width // 2 + 2  # 'Sweeper' is the longest label
    _draw_column(draw, x0, sy + _COLS_Y, left, 'PITCH', data['pitch'])
    _draw_column(draw, x0 + left + 3, sy + _COLS_Y, width - left - 3, 'AT-BAT', data.get('play') or [])
    return Himage


def _centered(draw, cx, y, text, font, fill=0, bold=False):
    x = cx - int(font.getlength(text)) // 2
    if bold:
        _bold(draw, x, y, text, font, fill=fill)
    else:
        draw.text((x, y), text, font=font, fill=fill)


def draw_report_cell(Himage, sx, sy, report):
    """How the last day's calls turned out, as four big numbers. report:
    {'date', 'boxes': [[label, value, detail]]}."""
    draw = ImageDraw.Draw(Himage)
    panel_cell.draw_chrome(draw, sx, sy, 'How we did')
    small, big = _get_font(10), _get_font(20)
    _centered(draw, sx + panel_cell.CELL_W // 2, sy + 22, report.get('date', ''), _get_font(11))
    w = (panel_cell.CELL_W - 2 * panel_cell.PAD - 3) // 2
    for i, (label, value, detail) in enumerate(report.get('boxes', [])[:4]):
        x = sx + panel_cell.PAD + (i % 2) * (w + 3)
        y = sy + 37 + (i // 2) * 47
        draw.rectangle([x, y, x + w - 1, y + 44], outline=0)
        draw.rectangle([x, y, x + w - 1, y + 12], fill=0)
        _centered(draw, x + w // 2, y + 1, label, small, fill=255, bold=True)
        _centered(draw, x + w // 2, y + 12, value, big, bold=True)
        _centered(draw, x + w // 2, y + 32, detail, small)
    return Himage
