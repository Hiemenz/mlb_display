import os
from PIL import Image, ImageDraw, ImageFont, ImageOps

from generate_image import picdir, _logo_small

EPD_WIDTH = 800
EPD_HEIGHT = 480

PITCHER_PANEL_WIDTH = 160
SCORECARD_WIDTH = 640          # EPD_WIDTH - PITCHER_PANEL_WIDTH

# Column layout constants
COL_ORDER = 14
COL_NAME = 112
COL_POS = 26
COL_INNING = 45
COL_RHE = 26

# Row layout constants
ROW_BAND = 22                  # black header band: team, inning numbers, R H E
ROW_BATTER = 21
ROW_TOTALS = 18
TEAM_HEIGHT = 238


def _load_fonts():
    """Load fonts."""
    font_path = os.path.join(picdir, 'Font.ttc')
    return {
        'f16': ImageFont.truetype(font_path, 16),
        'f14': ImageFont.truetype(font_path, 14),
        'f13': ImageFont.truetype(font_path, 13),
        'f12': ImageFont.truetype(font_path, 12),
        'f11': ImageFont.truetype(font_path, 11),
        'f9': ImageFont.truetype(font_path, 9),
    }


def _bold(draw, xy, text, font, fill=0):
    """Draw text twice, one pixel apart: the 1-bit panel's only way to get weight."""
    x, y = xy
    draw.text((x, y), text, font=font, fill=fill)
    draw.text((x + 1, y), text, font=font, fill=fill)


def _centered(draw, cx, y, text, font, fill=0, bold=False):
    """Draw `text` centred on x=cx."""
    x = cx - draw.textlength(str(text), font=font) / 2
    (_bold if bold else lambda d, xy, t, f, fill=0: d.text(xy, t, font=f, fill=fill))(
        draw, (x, y), str(text), font, fill)


def _short_name(name, limit=14):
    """'Francisco Lindor' -> 'F. Lindor'. Single names and long surnames are trimmed."""
    parts = name.split()
    if len(parts) < 2:
        return name[:limit]
    short = f"{parts[0][0]}. {' '.join(parts[1:])}"
    return short if len(short) <= limit else short[:limit - 1] + '.'


def _draw_pitch_dots(draw, x, y, balls, strikes):
    """Draw filled dots for balls, hollow dots for strikes."""
    d = 3
    dx = x
    for _ in range(min(balls, 4)):
        draw.ellipse([dx, y, dx + d, y + d], fill=0)
        dx += d + 1
    dx += 2
    for _ in range(min(strikes, 3)):
        draw.ellipse([dx, y, dx + d, y + d], outline=0)
        dx += d + 1


def _draw_mini_diamond(draw, x, y, bases, size=7):
    """Draw a diamond showing how far the batter got. bases=0-4 (4 = scored, filled)."""
    pts = [(x, y - size), (x + size, y), (x, y + size), (x - size, y)]
    draw.polygon(pts, outline=0)
    legs = [((x, y + size), (x + size, y)), ((x + size, y), (x, y - size)),
            ((x, y - size), (x - size, y))]
    for leg in legs[:min(bases, 3)]:
        draw.line(list(leg), fill=0, width=3)
    if bases >= 4:
        draw.polygon(pts, fill=0, outline=0)


def _dotted_hline(draw, x0, x1, y):
    """A dotted horizontal rule: lighter than a solid line, so the at-bat marks stand out."""
    for x in range(x0, x1, 3):
        draw.point((x, y), fill=0)


def _draw_team_scorecard(img, draw, fonts, y_offset, team_data, team_abbr, team_id,
                          num_innings, inning_totals, runs, hits, errors):
    """Draw one team's scorecard starting at y_offset."""
    x = 0
    display_innings = min(num_innings, 9)
    has_extras = num_innings > 9
    ix = x + COL_ORDER + COL_NAME + COL_POS
    n_cols = display_innings + (1 if has_extras else 0)
    rhe_x = ix + n_cols * COL_INNING

    # Header band: white-on-black team name and logo, inning numbers, R H E.
    band_top, band_bot = y_offset, y_offset + ROW_BAND
    draw.rectangle([x, band_top, SCORECARD_WIDTH, band_bot], fill=0)
    hx = x + 4
    logo = _logo_small(team_abbr, str(team_id), size=18)
    if logo:
        small = logo.convert('L') if logo.mode != 'L' else logo.copy()
        small.thumbnail((18, 18))
        draw.rectangle([hx - 1, band_top + 1, hx + 19, band_bot - 1], fill=255)
        img.paste(small.convert('1'), (hx + (18 - small.width) // 2 + 1,
                                       band_top + 2 + (18 - small.height) // 2))
        hx += 24
    _bold(draw, (hx, band_top + 2), team_abbr, fonts['f16'], fill=255)
    draw.text((x + COL_ORDER + COL_NAME + 2, band_top + 6), 'POS', font=fonts['f9'], fill=255)
    for i in range(display_innings):
        _centered(draw, ix + i * COL_INNING + COL_INNING // 2, band_top + 4, i + 1,
                  fonts['f13'], fill=255, bold=True)
    if has_extras:
        _centered(draw, ix + display_innings * COL_INNING + COL_INNING // 2, band_top + 4,
                  '10+', fonts['f12'], fill=255, bold=True)
    for k, label in enumerate('RHE'):
        _centered(draw, rhe_x + k * COL_RHE + COL_RHE // 2, band_top + 4, label,
                  fonts['f13'], fill=255, bold=True)

    y = band_bot
    for slot_idx in range(9):
        by = y + slot_idx * ROW_BATTER
        if slot_idx < len(team_data):
            entry = team_data[slot_idx]
            pos = entry.get('position', '')
            order = entry.get('order', slot_idx + 1)
            sub = entry.get('sub', False)
            at_bats = entry.get('at_bats', {})
            totals = entry.get('totals', {})

            draw.text((x + 3, by + 5), f"{'*' if sub else ''}{order}", font=fonts['f9'], fill=0)

            orig = entry.get('sub_original')
            if orig:
                draw.text((x + COL_ORDER, by + 1), _short_name(orig['name'], 15),
                          font=fonts['f9'], fill=0)
                draw.text((x + COL_ORDER, by + 10), '\u2192' + _short_name(entry.get('name', ''), 14),
                          font=fonts['f11'], fill=0)
                _centered(draw, x + COL_ORDER + COL_NAME + COL_POS // 2, by + 1,
                          orig['position'], fonts['f9'])
                _centered(draw, x + COL_ORDER + COL_NAME + COL_POS // 2, by + 10, pos, fonts['f11'])
            else:
                _bold(draw, (x + COL_ORDER, by + 3), _short_name(entry.get('name', '')), fonts['f13'])
                _centered(draw, x + COL_ORDER + COL_NAME + COL_POS // 2, by + 5, pos, fonts['f11'])

            for inn_num in range(1, display_innings + 1):
                col_x = ix + (inn_num - 1) * COL_INNING
                abs_list = at_bats.get(inn_num, [])
                if abs_list:
                    ab = abs_list[-1]
                    code = ab.get('code', '')
                    _bold(draw, (col_x + 3, by), code, fonts['f13'])
                    _draw_pitch_dots(draw, col_x + 4, by + 15, ab.get('balls', 0), ab.get('strikes', 0))
                    _draw_mini_diamond(draw, col_x + COL_INNING - 12, by + ROW_BATTER // 2 + 1,
                                       ab.get('bases', 0))

            if has_extras:
                col_x = ix + display_innings * COL_INNING
                extra_abs = []
                for inn_num in range(10, num_innings + 1):
                    extra_abs.extend(at_bats.get(inn_num, []))
                if extra_abs:
                    _bold(draw, (col_x + 4, by + 3), extra_abs[-1].get('code', ''), fonts['f13'])

            _centered(draw, rhe_x + COL_RHE // 2, by + 3, totals.get('runs', 0), fonts['f13'], bold=True)
            _centered(draw, rhe_x + COL_RHE + COL_RHE // 2, by + 3, totals.get('hits', 0), fonts['f13'])

        _dotted_hline(draw, x, SCORECARD_WIDTH, by + ROW_BATTER)

    grid_bottom = y + 9 * ROW_BATTER + ROW_TOTALS
    for i in range(n_cols + 1):
        lx = ix + i * COL_INNING
        draw.line([(lx, band_bot), (lx, grid_bottom)], fill=0)
    for i in range(4):
        lx = rhe_x + i * COL_RHE
        draw.line([(lx, band_bot), (lx, grid_bottom)], fill=0)

    # Totals row: runs by inning, then the team's R H E in bold.
    ty = y + 9 * ROW_BATTER
    draw.line([(x, ty), (SCORECARD_WIDTH, ty)], fill=0, width=2)
    draw.text((x + COL_ORDER, ty + 3), 'RUNS', font=fonts['f11'], fill=0)
    for inn_num in range(1, display_innings + 1):
        _centered(draw, ix + (inn_num - 1) * COL_INNING + COL_INNING // 2, ty + 3,
                  inning_totals.get(inn_num, 0), fonts['f13'])
    if has_extras:
        extra_runs = sum(inning_totals.get(i, 0) for i in range(10, num_innings + 1))
        _centered(draw, ix + display_innings * COL_INNING + COL_INNING // 2, ty + 3,
                  extra_runs, fonts['f13'])
    for k, v in enumerate((runs, hits, errors)):
        _centered(draw, rhe_x + k * COL_RHE + COL_RHE // 2, ty + 2, v, fonts['f14'], bold=True)
    draw.line([(x, grid_bottom), (SCORECARD_WIDTH, grid_bottom)], fill=0, width=2)


def _draw_pitcher_panel(draw, fonts, away_pitchers, home_pitchers, away_label='AWAY', home_label='HOME'):
    """Draw the right-hand pitcher panel as a table with right-aligned numbers."""
    px = SCORECARD_WIDTH + 6
    col_right = {'IP': EPD_WIDTH - 66, 'H': EPD_WIDTH - 47, 'ER': EPD_WIDTH - 28, 'K': EPD_WIDTH - 6}
    draw.line([(SCORECARD_WIDTH, 0), (SCORECARD_WIDTH, EPD_HEIGHT)], fill=0, width=2)

    def _right(x_right, y, text, font):
        draw.text((x_right - draw.textlength(str(text), font=font), y), str(text), font=font, fill=0)

    def _draw_side(pitchers, y_start, y_end, label):
        """Draw side."""
        draw.rectangle([SCORECARD_WIDTH + 1, y_start, EPD_WIDTH, y_start + ROW_BAND], fill=0)
        draw.text((px, y_start + 4), label, font=fonts['f13'], fill=255)
        for head, xr in col_right.items():
            x = xr - draw.textlength(head, font=fonts['f11'])
            draw.text((x, y_start + 6), head, font=fonts['f11'], fill=255)
        y = y_start + ROW_BAND + 4
        for p in pitchers:
            if y + 16 > y_end:
                break
            _bold(draw, (px, y), p['name'].split()[-1][:9], fonts['f12'])
            _right(col_right['IP'], y + 1, p['ip'], fonts['f12'])
            _right(col_right['H'], y + 1, p['hits'], fonts['f12'])
            _right(col_right['ER'], y + 1, p['er'], fonts['f12'])
            _right(col_right['K'], y + 1, p['k'], fonts['f12'])
            y += 17
            _dotted_hline(draw, SCORECARD_WIDTH + 4, EPD_WIDTH - 4, y - 2)

    _draw_side(away_pitchers, 2, TEAM_HEIGHT - 2, away_label)
    draw.line([(SCORECARD_WIDTH, TEAM_HEIGHT), (EPD_WIDTH, TEAM_HEIGHT)], fill=0, width=2)
    _draw_side(home_pitchers, TEAM_HEIGHT + 2, EPD_HEIGHT - 2, home_label)


def render_scorecard_view(data, dark_mode=False):
    """Render the scorecard view display. Returns an 800x480 1-bit PIL Image."""
    img = Image.new('1', (EPD_WIDTH, EPD_HEIGHT), 255)
    draw = ImageDraw.Draw(img)
    fonts = _load_fonts()

    num_innings = data.get('num_innings', 9)

    # Away team (top half: y=0 to 237)
    _draw_team_scorecard(
        img, draw, fonts,
        y_offset=2,
        team_data=data.get('away_lineup', []),
        team_abbr=data.get('away_abbr', ''),
        team_id=data.get('away_id', 0),
        num_innings=num_innings,
        inning_totals=data.get('away_inning_totals', {}),
        runs=data.get('away_runs', 0),
        hits=data.get('away_hits', 0),
        errors=data.get('away_errors', 0),
    )

    # Full-width divider (spans scorecard + pitcher panel)
    draw.line([(0, TEAM_HEIGHT), (EPD_WIDTH, TEAM_HEIGHT)], fill=0, width=2)

    # Home team (bottom half: y=240 to 479)
    _draw_team_scorecard(
        img, draw, fonts,
        y_offset=TEAM_HEIGHT + 2,
        team_data=data.get('home_lineup', []),
        team_abbr=data.get('home_abbr', ''),
        team_id=data.get('home_id', 0),
        num_innings=num_innings,
        inning_totals=data.get('home_inning_totals', {}),
        runs=data.get('home_runs', 0),
        hits=data.get('home_hits', 0),
        errors=data.get('home_errors', 0),
    )

    _draw_pitcher_panel(
        draw, fonts,
        away_pitchers=data.get('away_pitchers', []),
        home_pitchers=data.get('home_pitchers', []),
        away_label=data.get('away_abbr') or 'AWAY',
        home_label=data.get('home_abbr') or 'HOME',
    )

    if dark_mode:
        img = ImageOps.invert(img.convert('L')).convert('1')

    return img
