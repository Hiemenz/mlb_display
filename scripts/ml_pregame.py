#!/usr/bin/env python3
"""Can who-wins be improved with better knowledge of the two teams?

Builds extra per-game inputs from earlier days only, adds them to the shipped
kind of model (logistic regression) and scores the pick before first pitch and
every later moment. Choices are made on 2025; 2026 is for information.

    uv run --group train python scripts/ml_pregame.py
"""
import glob
import itertools
import json
import math
import os
import sys
from datetime import date

import numpy as np
from sklearn.linear_model import LogisticRegression

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

import ml_build as mb  # noqa: E402
import ml_train as mt  # noqa: E402
import predict_features as pf  # noqa: E402
from ml_round2 import paired  # noqa: E402

DATA = os.path.join(ROOT, 'data', 'ml')
GROUPS = {
    'team rating': ['elo_home_chance'],
    'runs scored and allowed': ['pythag_home', 'pythag_away'],
    'last 10 games': ['form_home', 'form_away'],
    'starter rest': ['rest_home', 'rest_away'],
    'bullpen workload': ['bullpen_home', 'bullpen_away'],
    "today's lineup": ['lineup_ob_home', 'lineup_ob_away', 'lineup_hr_home', 'lineup_hr_away'],
}
NAMES = [n for group in GROUPS.values() for n in group]
SIDES = ('home', 'away')
ON_BASE = [pf.PLAY_TYPES.index(t) for t in ('BB', '1B', 'XBH', 'HR')]
HR = pf.PLAY_TYPES.index('HR')


class Teams:
    def __init__(self):
        self.elo = {}
        self.runs = {}  # team -> [scored, allowed]
        self.recent = {}  # team -> last results
        self.relief = {}  # team -> [(day, relief pitches)]
        self.started = {}  # pitcher -> day of last start

    def new_season(self):
        self.elo = {t: 1500 + 0.6 * (r - 1500) for t, r in self.elo.items()}
        # A quarter of last season's runs carries over.
        self.runs = {t: [v * 0.25 for v in r] for t, r in self.runs.items()}
        self.recent, self.relief, self.started = {}, {}, {}

    def chance(self, home, away):
        gap = self.elo.get(home, 1500) + 24 - self.elo.get(away, 1500)
        return 1 / (1 + 10 ** (-gap / 400))

    def pythag(self, team):
        scored, allowed = self.runs.get(team, (0, 0))
        s, a = (scored + 90) ** 1.83, (allowed + 90) ** 1.83
        return s / (s + a)

    def form(self, team):
        last = self.recent.get(team, [])[-10:]
        return (sum(last) + 5) / (len(last) + 10)

    def rest(self, pitcher, day):
        return min((day - self.started[pitcher]).days, 10) if pitcher in self.started else 10

    def workload(self, team, day):
        return sum(n for when, n in self.relief.get(team, []) if (day - when).days <= 3) / 100

    def result(self, home, away, home_runs, away_runs, day):
        expected = self.chance(home, away)
        won = int(home_runs > away_runs)
        step = 4 * math.log(abs(home_runs - away_runs) + 1) * (won - expected)
        self.elo[home] = self.elo.get(home, 1500) + step
        self.elo[away] = self.elo.get(away, 1500) - step
        for team, mine, theirs in ((home, home_runs, away_runs), (away, away_runs, home_runs)):
            row = self.runs.setdefault(team, [0, 0])
            row[0] += mine
            row[1] += theirs
            self.recent.setdefault(team, []).append(int(mine > theirs))


def lineup(feed, top, priors, opposing_hand):
    """Average on-base and home run rate of the first nine to bat for a side."""
    order = []
    for play in feed['liveData']['plays']['allPlays']:
        matchup = play.get('matchup') or {}
        if play['about']['isTopInning'] == top and 'batter' in matchup:
            if matchup['batter']['id'] not in order:
                order.append(matchup['batter']['id'])
            if len(order) == 9:
                break
    rates = [priors.batter_play({'batter': b, 'throws': opposing_hand})[0] for b in order]
    if not rates:
        rates = [priors.league_play()]
    return (sum(sum(r[i] for i in ON_BASE) for r in rates) / len(rates),
            sum(r[HR] for r in rates) / len(rates))


def game_inputs():
    """{gamePk: values of NAMES}, each from the days before that game."""
    priors, teams, out = pf.Priors(), Teams(), {}
    seasons = sorted(int(os.path.basename(p)) for p in glob.glob(f'{DATA}/raw/*'))
    for season in seasons:
        feeds = sorted((mb.load(p) for p in glob.glob(f'{DATA}/raw/{season}/*.json.gz')), key=mb.sort_key)
        print(f'{season}: {len(feeds)} games', flush=True)
        if season != seasons[0]:
            priors.decay()
            teams.new_season()
        for when, day_feeds in itertools.groupby(feeds, key=lambda f: mb.sort_key(f)[0]):
            day, pending, finished = date.fromisoformat(when), [], []
            for feed in day_feeds:
                ids = {s: str(feed['gameData']['teams'][s]['id']) for s in SIDES}
                state = pf.GameState(regular_season=feed['gameData']['game']['type'] == 'R')
                rows = list(pf.walk_game(feed, state))
                if not rows or state.away == state.home:
                    continue
                starters = {s: state.starters.get(s) for s in SIDES}
                hands = {}
                for _, s in rows:
                    hands.setdefault('home' if s['top'] else 'away', s['throws'])
                # The home side bats in the bottom, against the away starter.
                home_bats = lineup(feed, False, priors, hands.get('away', 'R'))
                away_bats = lineup(feed, True, priors, hands.get('home', 'R'))
                out[feed['gamePk']] = (
                    [teams.chance(ids['home'], ids['away'])]
                    + [teams.pythag(ids[s]) for s in SIDES]
                    + [teams.form(ids[s]) for s in SIDES]
                    + [teams.rest(starters[s], day) for s in SIDES]
                    + [teams.workload(ids[s], day) for s in SIDES]
                    + [home_bats[0], away_bats[0], home_bats[1], away_bats[1]])
                pending.extend(rows)
                relief = {s: sum(p['n'] for pid, p in state.pitchers.items()
                                 if pid != starters[s] and _side(rows, pid) == s) for s in SIDES}
                finished.append((ids, state.home, state.away, starters, relief))
            for kind, s in pending:
                priors.add(kind, s)
            for ids, home_runs, away_runs, starters, relief in finished:
                teams.result(ids['home'], ids['away'], home_runs, away_runs, day)
                for s in SIDES:
                    teams.relief.setdefault(ids[s], []).append((day, relief[s]))
                    teams.started[starters[s]] = day
    return out


def _side(rows, pitcher):
    for _, s in rows:
        if s['pitcher'] == pitcher:
            return 'home' if s['top'] else 'away'
    return None


def main():
    extra_by_game = game_inputs()
    d = mt.load(DATA, 'win')
    x, y, season, games = d['x'], d['y'].astype(int), d['season'], d['game']
    extra = np.array([extra_by_game[int(g)] for g in games], np.float32)
    first = np.zeros(len(games), bool)
    first[np.unique(games, return_index=True)[1]] = True
    base = np.isin(season, mt.FIT_SEASONS)

    def predict(columns, fit_mask, idx):
        fit = mt.sample(fit_mask, mt.FIT_ROWS['win'])

        def table(i):
            return np.hstack([x[i], extra[np.ix_(i, columns)]]) if columns else x[i]

        dense = mt.Dense('win', table(fit))
        model = LogisticRegression(C=0.3, max_iter=1000).fit(dense(table(fit)), y[fit])
        return model.predict_proba(dense(table(idx)))

    out = {}
    home = {s: float(y[first & (season == s)].mean()) for s in (2025, 2026)}
    print('home team won: ' + ', '.join(f'{s} {v:.1%}' for s, v in home.items()), flush=True)
    sets = [(f'Add {g}', [NAMES.index(n) for n in names]) for g, names in GROUPS.items()]
    sets.append(('Add all of them', list(range(len(NAMES)))))
    for where, fit_mask, rows in (('before first pitch', base, first),
                                  ('before first pitch, model fit on openings only', base & first, first),
                                  ('during the game', base, np.ones(len(games), bool))):
        print(f'-- {where}', flush=True)
        parts = {str(s): np.flatnonzero(rows & (season == s)) for s in (2025, 2026)}
        before = {k: predict([], fit_mask, i) for k, i in parts.items()}
        for name, columns in sets:
            result = {k: paired(y[i], games[i], before[k], predict(columns, fit_mask, i)) for k, i in parts.items()}
            out[f'{where}: {name}'] = result
            print(f'{name:32s} ' + '  '.join(
                f'{k} {v["loss_change"]:+.4f} [{v["range"][0]:+.4f},{v["range"][1]:+.4f}] '
                f'{v["right_before"]:.3f}->{v["right_after"]:.3f}' for k, v in result.items()), flush=True)
    with open(os.path.join(DATA, 'pregame.json'), 'w') as f:
        json.dump(out, f, indent=1)


if __name__ == '__main__':
    main()
