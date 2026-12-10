# Header strip and spare-cell panels

Part of the [MLB E-Ink Display](../README.md). The scoreboard grid has 15 tiles; this page covers the strip across the top and what fills spare tiles on a light day.

## Top Header Strip

The strip across the top of the scoreboard shows one of three things, in priority order:

- **Overflow ticker** — whenever a live game's wide/triple tile (or a >15-game slate) bumps other games off the 5×3 grid, the bumped games are shown as a compact "Away v Home &lt;status&gt;" strip instead of just disappearing: start time if the game hasn't started, inning (e.g. `Top 4`) if live, `Final`, or `Postponed`. Games still worth watching are kept on the grid — already-finished games are bumped first. Rotates through a batch of them every `overflow_ticker_rotation_minutes` (default 2) if more are bumped than fit at once. Takes over the strip outright whenever any games are bumped.
- **Postseason bracket** (`show_playoff_bracket`) — during the postseason window (mid-September to mid-November), once real bracket data exists, the strip switches to a series-win bracket fetched from the MLB schedule API.
- **Wildcard standings** (`show_wildcard_standings`) — the fallback the rest of the year: AL top-10 left-to-right on the left half, NL right-to-left on the right half; rank 1 at the outer edge, converging toward center, with abbreviation and games back per slot.

---

## Empty-Cell Panels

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
