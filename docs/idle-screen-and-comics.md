# Idle screen and the comic strip

Part of the [MLB E-Ink Display](../README.md). What the display shows when there are no games, including the optional comic strip screen.

## Idle screen

When there are no games at all for the day (e.g. the All-Star break, a postseason off day, or a deep off-season day), the display never goes blank. It rotates through 15-minute wall-clock blocks:

1. **Next games** — the next day that has games: matchups, first-pitch times, probable pitchers, and series status in the postseason, with an hour-granular countdown to first pitch. Disable with `idle_schedule_rotation: false`.
2. **Recent Moves** — two columns of recent MLB transactions with a team **mascot** bouncing across the screen. Mascots are fetched by `src/download_mascots.py`.
3. **Quadrant** — the offense-vs-pitching chart.
4. **This day in history** — disable with `idle_history_rotation: false`.

**Lockout counter:** while `lockout_start` is set, the comic screen shows the days since then in the bottom right corner, under the QR code. Set `lockout_end` and it reads "LOCKOUT IS OVER!" for `lockout_over_days` days.

**Comic screen, a.k.a. lockout mode** (opt-in, `idle_comic_rotation: true`): a full-panel comic strip. It takes the 15-minute blocks in `comic_idle_blocks` (default `[2, 3]`); in the off-season it instead takes turns with signings and trades, going by what was shown last, and has every run when there are none. Strips are never committed. They live in the gitignored `data/comics/<comic>/` (`comic_name`, default `peanuts`), either as panel folders built by `scripts/build_comic_cache.py` (below) or as your own whole images named `YYYY-MM-DD.png`. To use another source, implement the `ComicSource` protocol in `src/fetch_comic.py`.

- **Date order.** Strips play oldest first. The screen makes no claim about stories: the automatic arc detection grouped unrelated gags, so it is no longer used for the display or web pages.
- **Nothing is skipped.** The reading place moves on only after a strip has reached the screen. Once it has been up for `comic_arc_minutes` (default 25), the next one follows the next time the comic is shown. The place is saved in `data/comic_progress.json`.
- **Date title.** When there is blank room above a comic, its date is written there in large hand lettering modelled on the strip's (drawn in `src/comic_lettering.py`, no font file) and left off the year rail. The comic is never shrunk for it, and a four-panel 2x2 grid never has a title.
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

## Building the Peanuts strip cache (optional)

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
