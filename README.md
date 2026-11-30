# MLB E-Ink Display

Real-time MLB scoreboard for a **Waveshare 7.5″ V2 e-paper display** (800×480) running on a Raspberry Pi. Fetches live MLB data and renders it in multiple display modes. Controllable via Discord bot.

![Demo — cycling through all display states](docs/demo.gif)

> Screenshots are auto-regenerated nightly and on every push to `main` that touches a rendering source file.

**Documentation:** this README covers features, configuration and setup.
For how the pipeline fits together and why — the fetch → render → display stages,
e-ink partial-refresh strategy, change detection, and the gotchas that have caused real
bugs — see **[ARCHITECTURE.md](ARCHITECTURE.md)**. Contributor workflow and CI rules live
in [CLAUDE.md](CLAUDE.md).

---

## Display Modes

Switch modes any time via `display_mode` in `config/config.yaml`, the `DISPLAY_MODE` environment variable (env wins), or the Discord bot. Valid modes: `scoreboard`, `fields`, `scorecard`, `derby`, `quadrant`, `bracket` (plus the legacy `linescore` two-game layout). The **idle screen** and **Home Run Derby** bracket appear automatically when conditions call for them — see below.

### Scoreboard — 5×3 grid (15 games)

The default mode. All 15 games fit on one screen, with a **division standings sidebar** along both edges and a **wildcard standings strip** across the top showing team logos ordered by games back.

Each tile adapts to game state — see [Tile States](#scoreboard-tile-states) below.

**Pre-game** — shows start time, stadium, probable pitchers with season stats, team records, current streak, Vegas moneyline, and a weather forecast (temp, wind, precip source).

![Scoreboard — pre-game](docs/scoreboard_pregame.png)

**Live** — two sub-states depending on whether a pitch is in flight or the half-inning has just ended:

- *Mid-inning:* shows score, inning/half indicator, **base runner diamonds**, **outs**, **ball/strike count**, per-inning linescore, and a **win probability bar** with team logos. Live detail line shows current pitcher, batter, fastball %, and pitch count.
- *Between innings:* bases, outs, and count are hidden — replaced by the **next three batters** due up and the incoming pitcher. Per-inning linescore and win probability bar remain.

![Scoreboard — live games](docs/scoreboard_live.png)

**Finals** — shows R/H/E, winning/losing pitcher (with record), save, and the winning team's logo as a large ghost watermark behind the score.

![Scoreboard — all finals](docs/scoreboard_finals.png)

**No-hitter / perfect game** — when a pitcher carries a no-hitter into the 6th inning, the game tile's header inverts (white-on-black banner) as a visual alert. The inversion applies to the regular tile, the wide featured cell, and the fullscreen view.

![Scoreboard — active no-hitter header inversion](docs/scoreboard_nohitter.png)

**Series clinch alert** — in the postseason, when a team is one win from taking the series (e.g. 2-1 in a best-of-5, 3-2 in a best-of-7), the game tile header inverts the same way. It yields to score-change and no-hitter inversions so the two never cancel out.

---

### Wide Cell (Featured Game)

When your primary team is playing, the scoreboard grid can slot their game into a **2-cell wide tile** (285×130 px) that adds a full right panel alongside the standard left panel.

The right panel shows:
- **Pitch zone** with the current at-bat's pitches plotted
- **Ball/strike/out count** with visual indicators
- **K strip** tracking each pitcher's strikeout sequence
- **Pitcher / batter rows** with last pitch type and speed

![Wide cell — live game with pitch zone](docs/wide_cell.png)

Wide-cell behavior is configurable:

- `wide_cell_always` — always show a wide cell for the in-progress game farthest along, even with a full 15-game slate (one game is dropped to make room).
- `wide_cell_featured` — reserve the wide cell for the primary team's game while it's live, falling back to the farthest-along game otherwise.
- `triple_cell_live` — expand the featured live game to a **3-cell (435 px) tile**: score/linescore, pitch zone/situation, and a third cell with the venue outfield wall, infield diamond, live runner positions, and a **bat-side stick figure** at home plate indicating the batter's handedness (switch hitters draw both). Falls back to a 2-cell tile when a 3-unit tile can't fit the column.
- `hide_non_live_games` — when at least one game is live, drop finished and not-yet-started games from the grid so live games can expand into wide/triple tiles (up to 3 live games get triple tiles). The pinned favorite game is never hidden.

---

### Standings Sidebar

Both outer edges of the scoreboard display division standings. AL divisions run down the left edge; NL divisions run down the right. Each team logo (or 3-letter abbreviation when no logo is cached) shows:

- A **streak badge** (`W7`, `L3`, etc.) centered below the logo
- A **movement indicator** — a short line on the outer edge when a team changed rank in the last 20 hours
- A **clinch box** around the slot when a team has clinched a playoff spot or division

![Standings sidebar — AL (left) and NL (right) with streak badges](docs/standings_sidebar.png)

---

### Top Header Strip

The strip across the top of the scoreboard shows one of three things, in priority order:

- **Overflow ticker** — whenever a live game's wide/triple tile (or a >15-game slate) bumps other games off the 5×3 grid, the bumped games are shown as a compact "Away v Home &lt;status&gt;" strip instead of just disappearing: start time if the game hasn't started, inning (e.g. `Top 4`) if live, `Final`, or `Postponed`. Games still worth watching are kept on the grid — already-finished games are bumped first. Rotates through a batch of them every `overflow_ticker_rotation_minutes` (default 2) if more are bumped than fit at once. Takes over the strip outright whenever any games are bumped.
- **Postseason bracket** (`show_playoff_bracket`) — during the postseason window (mid-September to mid-November), once real bracket data exists, the strip switches to a series-win bracket fetched from the MLB schedule API.
- **Wildcard standings** (`show_wildcard_standings`) — the fallback the rest of the year: AL top-10 left-to-right on the left half, NL right-to-left on the right half; rank 1 at the outer edge, converging toward center, with abbreviation and games back per slot.

---

### Empty-Cell Panels

When the slate has fewer than 15 games, the spare grid cells are filled with informational panels instead of being left blank. In priority order:

- **Trade deadline countdown** (`show_deadline_panel`) — countdown to `trade_deadline` plus recent transactions; only appears in the two weeks before the deadline.
- **Transactions ticker** (`show_transactions_ticker`) — recent MLB transactions (IL moves, call-ups/demotions, signings).
- **Batting lineup panel** (`show_lineup_panel`) — both teams' batting orders, shown within 45 minutes of the primary team's first pitch.
- **News headlines** (`show_news_panel`) — recent MLB news, optionally scoped to the primary team (`news_team_only`).
- **Magic / elimination numbers** (`show_magic_numbers`) — the primary team's division standings. The leader's row always shows its magic number (`M12`); trailing teams show games back until their elimination number drops below 20, at which point that row switches to the elimination number (`E7`) instead. A miniature version of the same M12/E7 badge (`sidebar_magic_badges`) can also be shown next to each team's logo in the standings sidebar.
- **Hot Hitters / Hot Arms** (`show_streaks_panel` / `show_scoreless_panel`) — 14-day rolling batting average and ERA leaders.
- **Bullpen usage** (`show_bullpen_panel`) — two tiles, one for the primary team and one for today's opponent, listing every non-starting pitcher on the active roster. Each bar is shaded by how long ago the pitches were thrown (solid = yesterday, dense hatch = two days ago, sparse hatch = older, up to `bullpen_lookback_days`, default 3); the number is the window total. During a live postseason game the tiles are for every team playing, whatever the setting.
- **Season leaders panel** (`show_leaders_panel`) — cycles through HR / AVG / ERA / Saves / Hits / RBI / SB, rotating category every `leaders_rotation_minutes` (default 5) and refreshed once a day.
- **Series leaders** (`show_series_panel`) — the same rotating tiles for the primary team's current series: top HR / hits / RBI / AVG hitters and K / IP pitchers of both teams, summed across the series' games. Shares the free slots and rotation with the season leaders; re-summed every 5 minutes while the game is live.

---

### Idle Screen

When there are no games at all for the day (e.g. the All-Star break, a postseason off day, or a deep off-season day), the display never goes blank. It rotates through 15-minute wall-clock blocks:

1. **Next games** — the next day that has games: matchups, first-pitch times, probable pitchers, and series status in the postseason, with an hour-granular countdown to first pitch. Disable with `idle_schedule_rotation: false`.
2. **Recent Moves** — two columns of recent MLB transactions with a team **mascot** bouncing across the screen. Mascots are fetched by `src/download_mascots.py`.
3. **Quadrant** — the offense-vs-pitching chart.
4. **This day in history** — disable with `idle_history_rotation: false`.

**Comic screen** (opt-in, `idle_comic_rotation: true`): a full-panel comic strip. It takes the 15-minute blocks in `comic_idle_blocks` (default `[2, 3]`); in the off-season it instead takes turns with signings and trades, going by what was shown last, and has every run when there are none. Strips are never committed. They live in the gitignored `data/comics/<comic>/` (`comic_name`, default `peanuts`), either as panel folders built by `scripts/build_comic_cache.py` (below) or as your own whole images named `YYYY-MM-DD.png`. To use another source, implement the `ComicSource` protocol in `src/fetch_comic.py`.

- **Date order.** Strips play oldest first. The screen makes no claim about stories: the automatic arc detection grouped unrelated gags, so it is no longer used for the display or web pages.
- **Nothing is skipped.** The reading place moves on only after a strip has reached the screen. Once it has been up for `comic_arc_minutes` (default 25), the next one follows the next time the comic is shown. The place is saved in `data/comic_progress.json`.
- **Date title.** A comic that is a single row of 2 or 3 panels has its date written above it in large hand lettering modelled on the strip's (drawn in `src/comic_lettering.py`, no font file) and left off the year rail unless it is too tall to leave room: the comic is never shrunk for it. No other layout has a title.
- **Year rail.** The left edge shows the years of the whole cached collection, filled down to the strip. A black tag names its year, with the date beside it. How many years ago is written on top of the QR code (or under the date when the QR code is off).
- **Two short strips per screen.** With `comic_pair_short: true`, when two strips in a row each have 2 or 3 panels, they are stacked on one screen (earlier date on top) and the reading place moves past both. The QR code opens the earlier one, and is left off when showing it would mean shrinking the two strips.
- **Checked panel order.** The dataset's panel numbers often aren't reading order. `config/comic_panel_order.yaml` holds orders worked out strip by strip, applied when a strip is shown. With `comic_ordered_only: true` only strips with an order that isn't marked `# unsure` play, so dates are skipped (most of 1950–1956 is checked; later years are patchy). If none qualify (for example, the cache wasn't rebuilt into panels), every strip plays.
- **Sundays.** With `comic_sunday_strips` (default true), Sundays show a Sunday strip that has a checked order and at least four separate panels, with its own saved place. While there are none, the weekday strips carry on.
- **Block and favorite.** Use the buttons on the web pages, or mention the Slack bot: `block`, `unblock`, `favorite`, `unfavorite` (the strip last shown), or add a date: `block 1966-10-31`. Blocked strips never show; `comic_favorites_only: true` shows only favorites.
- **QR code.** `comic_qr: true` (on in `config.yaml`) draws a QR code (with a Snoopy head in the middle) linking to the current strip on the comic web server (`comic_server_port`, so that server must be running). The link is short and upper-case, like `HTTP://192.168.1.5:8081/A/5OX`: `5OX` is the strip's date as base-36 days since 1950-01-01. `comic_qr_host` overrides the detected LAN address.
- `morning_alternate_comic` (default true): with `idle_comic_rotation` on, the comic is one more view in the morning rotation.
- `uv run python src/image_comic.py out.png [--date 1966-10-31]` previews a screen without moving the reading place on; `scripts/comic_cache_report.py` reports on the cache.

**Comic web server.** `uv run python src/comic_web.py`, then open `http://<pi-address>:8081/`. It serves every cached comic: browse by year and month, see this day in every year, open a random strip, and block or favorite strips. To run it now and after every reboot, run `bash scripts/install_comic_web.sh` as your own user. It installs a systemd user service that uses the existing `.venv` and turns on lingering, so nobody has to log in. Strips that are in colour in the source (mostly Sundays from 1996 on) show in colour; the e-ink screen stays black and white. The pages are made for phones: the strip on the display is on the first page, any strip links to its calendar day in every year, swipe to turn between strips, and tap a strip to open it full size. On a phone on the same Wi-Fi, use the Pi's address and add the page to your home screen. It has no login, so keep it on your home network and don't forward the port. The config server serves the same comic pages.

In the off-season, **free-agent signing cards** (headshot, old team → new team, contract terms when known) take turns with the comic while qualifying signings exist (about 14 minutes each, or one display run each when runs are further apart) — disable with `idle_free_agent_rotation: false`; `free_agent_lookback_days` (default 21) sets how far back to look. Trades are included (`free_agent_include_trades: false` to drop them); the layout adapts to the count (1 → full card, 2–10 → scaled cards, 11+ → compact rows, paged). New moves are polled every 15 minutes (`free_agent_poll_minutes`) and a newly detected move is **BREAKING** for `free_agent_breaking_minutes` (default 30): the moves screen shows just those moves under a BREAKING badge. It only uses the moves screen's turns, so the two keep alternating. MLB's API has no contract terms, so cards read "SIGNED" until a terms source is added. Deals that MLB Trade Rumors says are agreed but MLB hasn't listed yet also appear, tagged **REPORTED** (`free_agent_show_reported`, on by default); MLB's own record replaces the tag when the signing becomes official, and a deal that falls through ages out.

A block that has nothing to show falls back to the next one, and an empty transactions list falls back to the next-games screen.

During the **postseason** the Recent Moves and Quadrant slots show the next-games screen instead (and `idle_schedule_rotation` is ignored). After the **World Series** (Dec–Feb, or once the WS is complete in the bracket data) the idle screen is replaced by a **replay of a random past game day**: `src/offseason_replay.py` launches `src/replay.py` as a detached process on a random past regular-season date, and starts another once it finishes. The whole slate (up to the grid's 15 games) is shown at once, each game running on its real, staggered start time; busy days are preferred. Set `offseason_baseball: false` to skip all baseball in the off-season (the final World Series screen and replays). Toggle replays alone with `offseason_replay: true/false` in `config/config.yaml` (also in the config server); `offseason_replays_per_day` (default 2) caps how many run each day, and `offseason_replay_step_minutes` (5) / `offseason_replay_delay_seconds` (30) set the pace.

---

### Home Run Derby

On the Derby's date, when there are no regular games to show, the display auto-switches to a single-elimination **Home Run Derby bracket** (8 batters) — see `auto_derby_mode`. Setting `display_mode: derby` forces it on unconditionally. Bracket data lives in `data/derby_bracket.json`; once the event goes live the run polls MLB every 60 seconds until it ends (capped at 3 hours).

---

### Postseason Bracket (`display_mode: bracket`)

A full-screen tree of the MLB postseason: AL Wild Card, Division Series and Championship Series on the left, NL on the right, converging on the World Series in the centre. Each series box shows seeds, logos, and series wins; a finished series inverts the winner's row and strikes through the loser, and a caption gives the state (`Tied 1-1`, `NYY 2-1`, `FINAL`). Undecided slots (e.g. `ATL/PHI`) are drawn text-only from the API's placeholder teams. Honors `dark_mode`. Data comes from `data/playoff_bracket.json`, which is refreshed automatically while this mode is set. Preview from the command line with `uv run python src/bracket_view.py --open`.

### Team Quadrant (`display_mode: quadrant`)

All 30 clubs plotted by offense (X) against run prevention (Y, worse upward), split into four
corners by the league average: **SEND HELP**, **NO PITCHING**, **NO OFFENSE**, **BALANCED**. An
arrow trails each logo back to where that team sat over the baseline window, so which direction a
team is trending reads at a glance without an animation the panel can't show. Arrows are capped in
length — the bearing is exact, only long shafts are truncated, which keeps the short grains from
collapsing into a hairball.

`quadrant_grain` picks which of three views is drawn:

| Grain | Plots | Arrow comes from |
|---|---|---|
| `season` | Season to date | The first half (All-Star break split) |
| `month` | Trailing 30 days | The season *before* those 30 days |
| `week` | Trailing 7 days | The season *before* those 7 days |
| `rotate` | Cycles all three | Switches every `quadrant_rotate_minutes` |

Every window ends on the **last completed day**, never today — today's games are in progress, and
including them would mix partial box scores into the numbers (a team two innings in would
contribute two innings of ERA).

For `week` and `month` the two windows never overlap: the baseline is the season *up to* the
window, not the season to date. A baseline that already contains the last seven days damps the
very move the arrow exists to show, and the shorter the window the worse it gets. `season` is the
deliberate exception — its current position is the whole season, because that is the view's point.

Data is fetched by `src/fetch_team_quadrant.py` into `data/team_quadrant.json` (6-hour TTL) and is
only fetched when this mode is actually selected. On a no-games day, this mode shows the chart
instead of the idle screen.

**About the X axis.** It is labelled `wRC+*` because it is not FanGraphs' wRC+ — their API rejects
non-browser clients, so the number is rebuilt from the raw counting stats the MLB Stats API does
expose: wOBA from linear weights, converted to runs above average per PA, expressed against the
league. The one input that can't be reconstructed is **park factors**, so a team can drift a few
points from the published figure (COL reads high, SD/SEA low). Ordering is unaffected.

A full-colour PNG version of the same chart — shaded quadrants, colour logos — renders via:

```bash
uv run python scripts/team_quadrant_chart.py --grain month --fetch
uv run python scripts/team_quadrant_chart.py --grain all --out output/
```

**Weekly refresh.** `scripts/weekly_quadrant.sh` refreshes the data and renders the week + season
charts into `output/` in one command. It forces past the fetch's 6-hour TTL, runs under `flock` so
two invocations can't overlap, and appends to `data/quadrant.log`.

```bash
./scripts/weekly_quadrant.sh
```

**Nothing schedules this** — there is no cron entry or timer installed, by design; run it when you
want the charts. It is written to be cron-safe if you ever do schedule it (it restores
`~/.local/bin` on `PATH`, which cron's minimal environment omits), e.g.
`0 9 * * 1 /home/pi/git/mlb_display/scripts/weekly_quadrant.sh`.

---

### Fullscreen Featured Game

Single-game focus mode. Shows the live game farthest along (any team); when nothing is live, your primary team's next game (or its latest final); otherwise the latest final, else the next game to start. Enable by setting `FEATURED_TEAM_FULLSCREEN=true` in the environment.

- **Live:** custom 800×480 layout with large inning header, R/H/E columns, base-runner diagram, outs, and the same between-innings next-batters panel as the tile view.
- **Pre-game / Final:** the normal scoreboard tile scaled up 3× and centered, with wildcard strip and standings sidebars drawn around it exactly as they appear in the grid.

---

### Fields Mode

A 5×3 grid where every cell shows a **venue-accurate outfield diagram** and spray chart instead of the usual scoreboard tile. Live games are placed in the top-left slots; pre-game and final games fill the rest. Each cell has a compact header strip with team abbreviations, score, inning, and out count.

The field diagram itself is the same venue-accurate renderer used in the triple-cell mode — all 30 MLB parks are supported, with the fence drawn as a multi-segment wall and LF/LCF/CF/RCF/RF distance labels. During a game: recent batted balls are plotted as markers with Bézier flight arcs for balls with launch-angle data. Between half-innings: the full-game spray chart is shown for all batted balls.

![Fields Mode](docs/fields_mode.png)

---

### Scorecard View

Official scorer–style at-bat grid for both teams. Each cell shows the batter's result per inning (K, BB, 1B, 2B, HR, GO, FO, etc.) with a mini base diamond indicating bases reached. Per-inning run totals and R/H/E summary at the right.

![Scorecard View](docs/scorecard_mode.png)

---

## Scoreboard Tile States

Every tile in the 5×3 grid is self-contained and adapts to real-time game state.

### Pre-Game

Shows start time, stadium, **probable pitchers** with W-L and ERA, **team records** with current win/loss streak, **Vegas moneyline** odds, and a **weather forecast** for first pitch (temp, wind speed/direction, precipitation source).

![Pre-Game tile](docs/tile_pregame.png)

### Live / In Progress

The tile has two distinct layouts depending on inning state.

**Mid-inning (pitch in play):** score, inning/half indicator (e.g. `TOP 6`), **base runner diamonds** (open = empty, filled = occupied), **outs** as filled circles, **ball/strike count**, and a rolling per-inning linescore grid. Live detail line shows current pitcher, batter, fastball %, and pitch count. A **win probability bar** anchors the bottom with each team's logo at their live win chance.

![Live tile](docs/tile_live.png)

**Between innings:** bases, outs, and count are cleared — the tile shows the **next three batters** due up for the upcoming half-inning (leadoff, on-deck, in-hole) and the incoming pitcher below a separator line. Per-inning linescore and win probability bar remain.

![Live tile — detail](docs/tile_live_detail.png)

### Final

Shows R/H/E, **winning/losing pitcher** with record, and save. The winning team's logo renders as a large semi-transparent **ghost watermark** centered behind the score.

![Final tile](docs/tile_final.png)

---

## Feature Highlights

| Feature | Detail |
|---|---|
| **Overflow ticker** | Header strip shows games bumped off the grid — already-finished games are bumped first |
| **Wildcard strip** | Top row of team logos, AL left → NL right, ordered by games back |
| **Playoff bracket** | Header strip auto-switches to a series-win bracket during the postseason |
| **Standings sidebar** | AL East/Central/West on left edge, NL on right — 1st through 5th |
| **Streak badge** | `W7` / `L3` displayed below each team's logo in the standings sidebar |
| **Movement indicator** | Line on sidebar outer edge when a team changed rank in the last 20 hours |
| **Fields mode** | 5×3 grid of venue field diagrams + spray charts; live games top-left |
| **Wide / triple cell** | Featured game gets a 2- or 3-slot tile with pitch zone, K strip, BSO, outfield wall, and bat-side batter figure |
| **Hide non-live** | Drop finished/upcoming games so live games expand into wide/triple tiles |
| **No-hitter alert** | Header inverts (white-on-black) when a no-hitter or perfect game is active ≥ 6th inning |
| **Win probability** | Live bar with logos at their real-time win % position |
| **Live details** | Pitcher, current batter, fastball %, pitch count, last pitch speed |
| **Leaders panel** | HR / AVG / ERA / Saves / Hits / RBI / SB leaders in a spare cell, rotating |
| **Transactions ticker** | Recent IL moves, call-ups, and signings in a spare cell |
| **Magic / elimination numbers** | Leader shows magic number; trailing teams show games back, switching to elimination number under 20 |
| **Series clinch alert** | Header inverts when a postseason team is one win from clinching the series |
| **Bracket mode** | `display_mode: bracket` — full-screen WC/DS/CS/WS tree with seeds, series scores and winners |
| **Idle screen** | Off days rotate next games (with countdown), recent moves + bouncing mascot, quadrant, and this-day-in-history |
| **Derby bracket** | Auto Home Run Derby single-elimination bracket on Derby day |
| **Team logos** | Auto-fetched from ESPN CDN; per-team invert/darken config |
| **Ghost logo** | Winning team logo as watermark on Final tiles |
| **Weather** | Open-Meteo (no key needed) with stadium GPS coordinates |
| **Vegas odds** | Moneyline displayed on pre-game tiles |
| **Smart polling** | Skips API on off-days; finds next game date up to 30 days ahead |
| **Night mode** | Suppresses refreshes during configurable overnight window |
| **Morning mode** | Rotates today's schedule → yesterday's finals → team quadrant every 5 min until `morning_end` (separate weekday/weekend cutoffs) |
| **Auto dark mode** | White-on-black between `dark_start` and `dark_end`; full refresh forced on the transition |
| **Auto timelapse** | Generates `.gif` + `.mp4` after all games go Final |
| **Discord bot** | Switch mode or team from a Discord channel; bot posts preview image |
| **MLB / MiLB / WBC** | `league_mode` (`mlb`/`aaa`) plus a sport priority list — WBC, Spring Training, International, Triple-A |
| **Debug overlay** | Uptime + last successful fetch time in the corner (`show_debug_overlay`) |
| **Partial refresh** | Changed regions refreshed without full-screen flash |

---

## Configuration

Edit `config/config.yaml`:

```yaml
# ── Display mode ──────────────────────────────────────────────
# scoreboard | linescore | fields | scorecard | derby | quadrant
# DISPLAY_MODE env var overrides this (useful for one-off mode switches without editing YAML)
display_mode: scoreboard
auto_derby_mode: true        # auto-show the Derby bracket on Derby day when no games
quadrant_grain: month        # quadrant mode: season | month | week | rotate
quadrant_rotate_minutes: 30  # minutes per window when quadrant_grain is "rotate"

# ── Primary team (for single-game modes and favorite-first slot) ──
primary: NYY
primary_backup: BOS
primary_backup_2: NYM
favorite_team_first: true    # pin primary team to top-left slot

# ── Refresh ───────────────────────────────────────────────────
update_interval: 14          # minutes between schedule API calls
live_game_interval: 0        # 0 = use update_interval during live games
max_live_game_calls: 15      # max live-feed calls per game per run

# ── Timezone ──────────────────────────────────────────────────
timezone: America/Chicago

# ── League / sport priority (first sport with games wins) ─────
league_mode: mlb             # "mlb" (AL/NL) or "aaa" (Triple-A, IL/PCL)
sport_id_priority:           # only used when league_mode is "mlb"
  - 1    # MLB
  - 8    # World Baseball Classic
  - 16   # Spring Training
  - 51   # International
  - 11   # Triple-A

# ── Night / morning modes ─────────────────────────────────────
# Windows may wrap past midnight (e.g. 22 → 7). Setting start == end is an
# EMPTY window, not a 24-hour one — use night_mode: false to turn it off.
night_mode: true
night_start: 2               # hour (24h) to stop refreshing
night_end: 7                 # hour (24h) to resume
morning_alternate_games: true     # rotate the display every 5 min in the morning window
morning_alternate_quadrant: true  # make it three-way: today → yesterday → quadrant
                                  # (false = original two-way yesterday/today)
morning_end: 9               # weekday hour when "yesterday" gives way to today
morning_end_weekend: 11      # weekend cutoff

# ── Auto dark mode ────────────────────────────────────────────
# Independent of the night window above, and follows the same start == end rule.
dark_start: 20               # 8pm — display goes white-on-black
dark_end: 7                  # 7am — display returns to light
use_team_logos: true
small_logo_x_offset: 2

# ── Scoreboard extras ─────────────────────────────────────────
show_wildcard_standings: true
show_standings_sidebar: true
show_playoff_bracket: true    # header auto-switches to bracket in postseason
scoreboard_win_probability: true
scoreboard_live_details: true
final_linescore_minutes: 60   # minutes to keep linescore visible after Final
hide_non_live_games: true     # drop finished/upcoming games so live games expand
wide_cell_always: false       # always show a wide cell for the farthest-along game
wide_cell_featured: false     # reserve the wide cell for the primary team's live game
triple_cell_live: false       # expand featured live game to a 3-cell tile

# ── Empty-cell panels (shown when < 15 games) ─────────────────
show_transactions_ticker: false
transactions_lookback_days: 2
show_leaders_panel: true
leaders_rotation_minutes: 5
config_server_port: 8080      # port for `python src/config_server.py`
show_debug_overlay: true      # uptime + last fetch time in the corner

# ── Weather ───────────────────────────────────────────────────
weather:
  enabled: true
  cache_ttl_minutes: 60

# ── Timelapse ─────────────────────────────────────────────────
auto_generate_video: false
video_interval_min: 5
video_frame_delay_ms: 300
```

---

## Installation

```bash
git clone <repo>
cd mlb_display
uv sync

# Download team logos (MLB + WBC)
uv run python src/download_logos.py
uv run python src/download_logos.py --wbc

# Download mascot images (for the idle "Recent Moves" screen)
uv run python src/download_mascots.py

# Seed standings cache before enabling show_standings_sidebar
uv run python src/standings.py
```

**Hardware:** Waveshare 7.5″ V2 e-paper display connected to a Raspberry Pi with SPI enabled.

### Newer Python on an older Raspberry Pi OS (`uv`)

Raspberry Pi OS Bullseye ships Python 3.9. To run on Python 3.11 without touching the system Python,
use [uv](https://docs.astral.sh/uv/) to install it alongside and build the project venv with it:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.local/bin/env

cd mlb_display
uv sync --python 3.11                       # downloads Python 3.11 if needed; recreates .venv if it was built with another version

# E-paper drivers: not in the lockfile, and the system copies are built for the system Python
uv pip install --python .venv/bin/python spidev gpiozero RPi.GPIO
```

Re-run the last `uv pip install` any time the venv is rebuilt.

On a 32-bit Pi (`uname -m` → `armv7l`) there is no prebuilt numpy wheel, so `uv sync` compiles it
from source. That takes roughly 20 minutes on a Pi 3 and can exhaust memory, so run it in `tmux` or
with `nohup` and consider more swap.

For cron, call the venv's interpreter directly (cron's `PATH` is minimal) and guard against overlapping runs:

```cron
* * * * * /usr/bin/flock -n /tmp/mlb_display.lock bash -c 'cd /home/pi/mlb_display && .venv/bin/python main.py >> logs/display.log 2>&1'
```

**macOS / dev mode:** e-ink hardware update is skipped automatically; images are saved to `resulting_image.bmp` for local preview.

---

## Usage

```bash
# Single run (reads display_mode from config)
uv run python main.py --local        # macOS / no hardware
uv run python main.py                # Raspberry Pi

# Specific date or sport
uv run python main.py --date 2026-04-19
uv run python main.py --sport-id 8   # World Baseball Classic

# Fullscreen single-game focus (whichever game is live)
FEATURED_TEAM_FULLSCREEN=true uv run python main.py

# Override display mode for one run without editing config.yaml
DISPLAY_MODE=fields uv run python main.py
```

**Crontab** — run every 14 minutes:

```cron
*/14 * * * * cd /home/pi/mlb_display && uv run python main.py >> logs/display.log 2>&1
```

On the Home Run Derby's actual date, if there are no games to show, main.py automatically
switches to the Derby bracket (see `auto_derby_mode` in config.yaml) instead of exiting quietly.
Once the event goes live, that run blocks and polls MLB every 60 seconds until the derby ends
(capped at 3 hours) rather than waiting for the next 14-minute cron tick — so a concurrent cron
invocation firing mid-derby is expected and harmless (it just re-fetches/re-renders the same data).

**systemd** — recommended for auto-start on boot:

```ini
[Unit]
Description=MLB E-Ink Display
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/home/pi/mlb_display
ExecStart=/home/pi/.local/bin/uv run python main.py
Restart=always
RestartSec=60

[Install]
WantedBy=multi-user.target
```

---

## Config Web Server

A mobile-first local web page for changing the most commonly-tweaked
settings (primary team, display mode, dark mode, logos, standings/wildcard
strips, wide-cell behavior, league mode, `.env`'s `FEATURED_TEAM_FULLSCREEN`
and `LEAGUE_MODE` override) without SSHing in to hand-edit YAML. Writes go
through a line-based patcher that only touches the specific value on a
key's line, so every comment in `config/config.yaml` is preserved.

Not a full config editor — it's deliberately scoped to the handful of
settings worth changing from a phone. No authentication; it trusts the
local network.

```bash
uv run python src/config_server.py                # binds 0.0.0.0:8080 (config_server_port)
uv run python src/config_server.py --port 9000     # override the port for one run
```

Open `http://<this-machine's-LAN-IP>:8080/` from any phone/laptop on the
same Wi-Fi. Changes apply on the next scoreboard refresh cycle — no restart
needed.

**systemd** — run alongside (not instead of) the cron-triggered display
pipeline, so it's always reachable:

```ini
[Unit]
Description=MLB Display Config Server
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/home/pi/mlb_display
ExecStart=/home/pi/.local/bin/uv run python src/config_server.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

---

## Project Structure

See [ARCHITECTURE.md](ARCHITECTURE.md) for how these fit together.

```
mlb_display/
├── main.py                       # Pipeline orchestrator: scheduling, polling, refresh gates
├── ARCHITECTURE.md               # Design, data flow, and gotchas
├── config/
│   └── config.yaml               # All settings
├── src/
│   │                             # ── Fetch: network in, data/*.json out ──
│   ├── fetch_games.py            # MLB Stats API fetcher → data/games.json
│   ├── fetch_derby.py            # Derby bracket fetcher → data/derby_bracket.json
│   ├── fetch_leaders.py          # Season-leaders fetcher (MLB Stats API)
│   ├── fetch_streaks.py          # Hot Hitters / Hot Arms rolling streaks
│   ├── fetch_bullpen.py          # Reliever pitch counts, primary team + opponent
│   ├── fetch_news.py             # Team or league headlines
│   ├── fetch_idle.py             # Historical game fetcher for the idle screen
│   ├── fetch_team_quadrant.py    # Team offense/pitching quadrant data (all grains)
│   ├── game_detail_fetch.py      # MLB live feed API (pitch-by-pitch)
│   ├── standings.py              # Standings, playoff bracket, transactions + cache
│   ├── weather.py                # Open-Meteo forecast fetcher (own TTL cache)
│   │                             # ── Render: data/*.json in, PIL.Image out ──
│   ├── render_scoreboard.py      # Render image from cached data (CLI)
│   ├── generate_image.py         # Core orchestrator: change detection, refresh regions
│   ├── image_grid.py             # Grid packing — which game gets which cell, at what size
│   ├── image_box.py              # Per-tile drawing (normal / wide / triple / fields)
│   ├── image_featured.py         # Fullscreen featured-game renderer
│   ├── image_standings.py        # Standings sidebar + wildcard / playoff / ticker strips
│   ├── image_idle.py             # Idle "Recent Moves" screen + bouncing mascot
│   ├── image_derby.py            # Home Run Derby bracket renderer
│   ├── image_assets.py           # Font, logo and mascot loading + caching
│   ├── image_utils.py            # Shared pure helpers (names, geometry, magic numbers)
│   ├── image_leaders.py          # Season-leaders panel cell
│   ├── image_streaks.py          # Hot Hitters / Hot Arms panel cell
│   ├── image_bullpen.py          # Bullpen usage panel cell
│   ├── image_scoreless.py        # Scoreless-streak panel cell
│   ├── image_magic.py            # Magic / elimination number panel cell
│   ├── image_news.py             # News headlines panel cell
│   ├── image_transactions.py     # Transactions ticker cell
│   ├── image_lineup.py           # Pre-game batting-order cell
│   ├── image_deadline.py         # Trade-deadline countdown cell
│   ├── scorecard_view.py         # At-bat scorecard renderer
│   ├── quadrant_view.py          # Team offense-vs-pitching quadrant chart
│   ├── stadium_polygons.py       # Per-park field geometry for the spray chart
│   │                             # ── Display + support ──
│   ├── display.py                # CLI wrapper for display_eink
│   ├── display_eink.py           # Waveshare driver wrapper (macOS-safe)
│   ├── refresh_tracker.py        # Full-refresh interval tracker (burn-in prevention)
│   ├── timelapse.py              # End-of-day .gif / .mp4 generator
│   ├── config_server.py          # Mobile-first config web server
│   ├── config_loader.py          # load_config() — canonical config loader
│   ├── download_logos.py         # Bulk logo downloader (MLB + WBC)
│   ├── download_mascots.py       # Mascot image downloader (idle screen)
│   └── util.py                   # JSON/YAML helpers, repo-root paths, hour windows
├── templates/
│   └── config_server.html        # Mobile-first form for config_server.py
├── data/                         # Runtime cache (gitignored)
│   ├── games.json                # Cached game state from last fetch
│   ├── teams.json                # Team abbreviation cache
│   ├── standings.json            # Standings cache (refreshed on Final)
│   ├── tomorrow_games.json       # Next-day schedules for preview strips (multi-day)
│   ├── derby_bracket.json        # Home Run Derby bracket state
│   ├── schedule_state.json       # Smart-polling state: last fetch, next game date
│   └── old_*.json                # Previous-frame snapshots for partial-refresh diffing
├── tests/
│   └── golden/                   # Byte-exact reference renders (see ARCHITECTURE.md §8)
├── docs/                         # README screenshots
├── pic/
│   ├── Font.ttc                  # Display font
│   ├── logo_render_config.json   # Per-team logo invert/darken settings
│   ├── logos/                    # Team logo PNGs (auto-downloaded)
│   └── mascots/                  # Team mascot PNGs (auto-downloaded)
└── output/                       # Generated images and timelapses
```

---

## License

MIT

### Building the Peanuts strip cache (optional)

`scripts/build_comic_cache.py` builds the cache from the Hugging Face panel dataset
[`afmck/peanuts-opt-6.7b`](https://huggingface.co/datasets/afmck/peanuts-opt-6.7b) (1950-2000), saving each
date's panels in the gitignored `data/comics/peanuts/panels/YYYY-MM-DD/`:

```
uv run --group comics python scripts/build_comic_cache.py           # build missing dates
uv run --group comics python scripts/build_comic_cache.py --force   # rewrite every date
```

**Upgrading from the older whole-strip cache** (which is all grayscale): run the first command once. Panels take priority over the old
`YYYY-MM-DD.png` files, which you can then delete. After that, new panel orders apply with just a `git pull`.

Four-panel strips are laid out 2×2, others three across (5 → 3+2, 7 → 3+3+1).

It downloads six ~620 MB shards one at a time (deleted after use), skips dates already saved (so it
resumes), and prints a summary. Strips the dataset over-segmented into word-balloon fragments (more than 5
panels on a weekday, 9 on a Sunday, or 12 on a colour Sunday) are skipped. The dataset's license tag is "other" and the strips remain
Charles Schulz's copyrighted work: keep the output private, for personal display only, and never commit it.
