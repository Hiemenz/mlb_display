# Team quadrant

Part of the [MLB E-Ink Display](../README.md). `display_mode: quadrant`.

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
