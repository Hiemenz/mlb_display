# MLB E-Ink Display

A live MLB scoreboard for a **Waveshare 7.5″ V2 e-paper display** (800×480) driven by a Raspberry Pi. It pulls games, standings and play-by-play from the MLB Stats API, draws them with Pillow, and pushes only the parts of the screen that changed. Settings can be changed from a phone-friendly web page or a Slack bot.

![Demo: cycling through the display states](docs/demo.gif)

> Screenshots are regenerated nightly, and on every push to `main` that touches a rendering file.

## What it shows

The default **scoreboard** puts every game of the day on one screen: a 5×3 grid of tiles, division standings down both edges, and a wildcard strip across the top. Each tile follows its game:

| Pre-game | Live | Final |
|---|---|---|
| ![](docs/tile_pregame.png) | ![](docs/tile_live.png) | ![](docs/tile_final.png) |
| Start time, probable pitchers, records, streak, moneyline, first-pitch weather | Score, inning, runners, outs, count, win-probability bar, current pitcher and batter | R/H/E, winning, losing and saving pitchers |

Your team's live game can grow into a 2- or 3-cell tile with a pitch zone, strikeout strip, the park's outfield wall and the batter's handedness.

![Wide cell, live game with pitch zone](docs/wide_cell.png)

Other things on the grid: standings sidebar with streak badges and clinch boxes, no-hitter and series-clinch alerts (the tile header inverts), and spare tiles that fill with a transactions ticker, news, lineups, leaders, bullpen usage or magic numbers ([details](docs/scoreboard-panels.md)).

### Display modes

Set `display_mode` in `config/config.yaml` (or the `DISPLAY_MODE` environment variable). Every image below is a real render at the panel's 800×480, made from actual MLB data with the team logos on.

#### `scoreboard` (the default)

A live afternoon: finished games with the winner's logo watermarked behind the score, games in progress with bases, count and pitch zone, the next games with lineups, and standings down both edges. Your team's game grows into a wide cell with the park's outfield wall.

![Scoreboard, mid-afternoon](docs/screens/scoreboard-live.png)

On a quiet evening every game is final and the spare tiles fill with bullpen usage, league leaders, news or transactions:

![Scoreboard, all games final](docs/screens/scoreboard-finals.png)

#### Postseason, and the end of a game

In the postseason a finished game grows into a three-cell tile: the final box, a hit and out tally with the linescore, and the park with **every ball in play** plotted, a filled dot for a hit and a cross for an out.

![Postseason scoreboard with a spray chart for each finished game](docs/screens/postseason.png)

When a single game is the only one left on the screen, as after the last out of a World Series game, the spray chart sits beside the final box with the league leaders around it:

![End of a World Series game](docs/screens/end-of-game.png)

Walk-offs are marked `WALK-OFF` in the tile header, as in the second tile of the first screen above.

#### Minor league games

When MLB has no games, or `league_mode: aaa` is set, the same grid shows Triple-A. Other levels work through `sport_id_priority` or `--sport-id` (12 Double-A, 13 High-A, 14 Single-A). Minor league clubs get their own logos, downloaded the first time they appear. With `league_mode: aaa` the standings strips switch to the IL and PCL.

![Triple-A scoreboard with live games and the Triple-A logos](docs/screens/minor-league.png)

#### Other modes

| Mode | Screen |
|---|---|
| `fields` | The same grid, but each tile is the venue's outfield, with wall distances and a spray chart, and both team logos in the header. All 30 parks are drawn. |
| `scorecard` | A scorer-style at-bat grid for both teams in one game, with a pitcher table on the right. |
| `bracket` | The postseason tree, from wild card to World Series. |
| `quadrant` | All 30 teams plotted by offense against run prevention ([details](docs/team-quadrant.md)). |
| `derby` | The Home Run Derby bracket. It switches on by itself on Derby day. |
| `race` | Every division and wild-card race on one screen, with clinch and elimination marks. |
| `wintrend` | Your team's season pace against .500. Hidden in the off-season. |
| `wintrend_all` | All 30 teams as sparklines. |
| `wintrend_div` | The six division races, one chart each. |
| `linescore` | The older layout with a date header. |

| | |
|---|---|
| ![Fields](docs/screens/fields.png) | ![Scorecard](docs/screens/scorecard.png) |
| `fields` | `scorecard` |
| ![Bracket](docs/screens/bracket.png) | ![Quadrant](docs/screens/quadrant.png) |
| `bracket` | `quadrant` |
| ![Derby](docs/screens/derby.png) | ![Race](docs/screens/race.png) |
| `derby` | `race` |
| ![Win trend](docs/screens/wintrend.png) | ![All teams](docs/screens/wintrend-all.png) |
| `wintrend` | `wintrend_all` |
| ![Divisions](docs/screens/wintrend-div.png) | |
| `wintrend_div` | |

#### Lockout mode

When there is no baseball to show (a lockout, the off-season, or an off day), the display turns into a **Peanuts comic strip** instead of a blank panel. Strips play in date order from 1950, with a year rail down the left edge, a hand-lettered date, and a QR code that opens the strip on your phone. The layout is below with the artwork left out, since the strips are Charles Schulz's work and stay on your own machine. It is the `idle_comic_rotation` setting, and [the details](docs/idle-screen-and-comics.md) cover how it shares the screen with signings and trades.

![Lockout mode layout](docs/screens/lockout.png)

#### Idle screens

On a day with no games the screen rotates through these (and lockout mode joins in when enabled):

| | |
|---|---|
| ![Next games](docs/screens/next-games.png) | ![Recent moves](docs/screens/recent-moves.png) |
| Next games, with probable pitchers and a countdown | Recent transactions, with a team mascot bouncing across the screen |
| ![This day in history](docs/screens/this-day.png) | |
| This day in history | |

## How it works

`main.py` runs three stages, and each is also a command-line tool:

```
fetch_games  →  render_scoreboard  →  display
(MLB API → data/*.json)   (data → 800×480 image)   (only changed regions → e-paper)
```

It decides when to bother: no API calls on off days, none during the night window, and a full-screen refresh at a set interval to prevent burn-in. [ARCHITECTURE.md](ARCHITECTURE.md) covers the data flow, the partial-refresh logic and the bugs that taught us things.

## Setup

You need a Raspberry Pi with SPI enabled and the display attached. Python dependencies are managed with [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Hiemenz/mlb_display.git
cd mlb_display
uv sync

uv run python src/download_logos.py     # team logos
uv run python src/download_mascots.py   # mascots for the idle screen
uv run python src/standings.py          # seed standings for the sidebar
```

The e-paper drivers are not in the lockfile. On the Pi, install them into the venv:

```bash
uv pip install --python .venv/bin/python spidev gpiozero RPi.GPIO
```

Python 3.11 or newer is required. On an older Raspberry Pi OS with Python 3.9, `uv sync --python 3.11` builds the venv with a newer Python. On a 32-bit Pi, numpy and Pillow may compile from source, which takes 20 minutes or more, so run it in `tmux`.

Copy `.env.example` to `.env` for the optional Slack tokens. On a laptop or any machine without the display, the hardware step is skipped and the image is saved to `resulting_image.bmp`.

## Running it

```bash
uv run python main.py --local            # render without hardware
uv run python main.py                    # render and send to the display
uv run python main.py --date 2026-04-19  # a specific day
uv run python main.py --sport-id 8       # another sport (8 = World Baseball Classic)
DISPLAY_MODE=fields uv run python main.py
```

Each run does one refresh, so schedule it. Cron every 14 minutes:

```cron
*/14 * * * * cd /home/pi/mlb_display && /usr/bin/flock -n /tmp/mlb_display.lock .venv/bin/python main.py >> logs/display.log 2>&1
```

On Derby day, if there are no games, a run switches to the Derby bracket and polls every 60 seconds until the event ends (up to three hours). A cron run that starts during it is harmless.

## Configuring it

All settings live in [`config/config.yaml`](config/config.yaml), commented key by key. The ones people change most:

| Setting | What it does |
|---|---|
| `display_mode` | Which screen to draw (see above). |
| `primary`, `primary_backup` | Your team, and who to follow when it is off. |
| `favorite_team_first` | Pin your team's game to the top-left tile. |
| `hide_non_live_games` | Drop finished and upcoming games while some are live, so live ones can expand. |
| `wide_cell_always`, `wide_cell_featured`, `triple_cell_live` | How the featured game is enlarged. |
| `night_mode`, `night_start`, `night_end` | Pause refreshes overnight. |
| `dark_start`, `dark_end` | White-on-black display at night. |
| `league_mode`, `sport_id_priority` | MLB, Triple-A, WBC, spring training. |
| `show_*` | Switch the standings sidebar, wildcard strip and each spare-tile panel on or off. |

**From your phone:** `uv run python src/config_server.py` serves a small settings page at `http://<pi-address>:8080/`. It edits single values in place, so the comments in `config.yaml` survive. There is no login, so keep it on your home network.

**From Slack:** `uv run python src/slack_bot.py` runs a bot that opens a settings form for every option when you mention it. It uses Socket Mode, so it needs no port forwarding. See `scripts/slack_bot.service` for the systemd unit, and `.env.example` for the two tokens.

Both can run as systemd services next to the cron job.

## Contributing

Run the checks with `uv run pytest`, `uv run ruff check .` and `uv run mypy`. [CLAUDE.md](CLAUDE.md) has the CI and branch-protection rules, and [CHANGELOG.md](CHANGELOG.md) lists what changed. Rendering is checked against byte-exact reference images in `tests/golden/`.

## More documentation

- [ARCHITECTURE.md](ARCHITECTURE.md): pipeline, refresh strategy, gotchas
- [docs/scoreboard-panels.md](docs/scoreboard-panels.md): header strip and spare-tile panels
- [docs/idle-screen-and-comics.md](docs/idle-screen-and-comics.md): off-day screens and the comic strip
- [docs/team-quadrant.md](docs/team-quadrant.md): the quadrant chart

## License

MIT
