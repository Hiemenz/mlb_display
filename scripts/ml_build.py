#!/usr/bin/env python3
"""Turn downloaded games (scripts/ml_download.py) into training tables.

Games are walked in date order and player/team history is updated only after
each day is done, so no row can see its own day or anything later.

    uv run --group train python scripts/ml_build.py
"""
import argparse
import glob
import gzip
import itertools
import json
import os
import sys
from array import array

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))

import predict_features as pf  # noqa: E402


class Table:
    def __init__(self, width):
        self.width = width
        self.x, self.y = array('f'), array('b')
        self.season, self.game, self.inning = array('h'), array('i'), array('b')

    def add(self, features, label, season, game_pk, inning):
        assert len(features) == self.width
        self.x.extend(features)
        self.y.append(label)
        self.season.append(season)
        self.game.append(game_pk)
        self.inning.append(min(inning, 127))

    def save(self, path):
        np.savez(path, x=np.frombuffer(self.x, np.float32).reshape(-1, self.width),
                 y=np.frombuffer(self.y, np.int8), season=np.frombuffer(self.season, np.int16),
                 game=np.frombuffer(self.game, np.int32),
                 inning=np.frombuffer(self.inning, np.int8))
        print(f'{os.path.basename(path)}: {len(self.y):,} rows x {self.width}')


def load(path):
    with gzip.open(path, 'rt') as f:
        return json.load(f)


def sort_key(feed):
    when = feed['gameData']['datetime']
    return (when['officialDate'], when.get('dateTime', ''), feed['gamePk'])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', default=os.path.join(ROOT, 'data', 'ml'))
    ap.add_argument('--warmup', type=int, default=2022,
                    help='seasons up to this one only build history, not rows')
    ap.add_argument('--freeze', type=int,
                    help='stop updating player history from this season, as a shipped '
                         'model would; use with its own --data-dir')
    args = ap.parse_args()

    priors = pf.Priors()
    tables = {'pitch': Table(len(pf.PITCH_FEATURES)), 'play': Table(len(pf.PLAY_FEATURES)),
              'win': Table(len(pf.WIN_FEATURES)),
              'run': Table(len(pf.PLAY_FEATURES))}
    seasons = sorted(int(os.path.basename(p)) for p in glob.glob(f'{args.data_dir}/raw/*'))
    for season in seasons:
        feeds = sorted((load(p) for p in glob.glob(f'{args.data_dir}/raw/{season}/*.json.gz')),
                       key=sort_key)
        print(f'{season}: {len(feeds)} games', flush=True)
        record = {}  # team id -> [wins, losses, ...]
        if season != seasons[0]:
            priors.decay()
        for _date, day in itertools.groupby(feeds, key=lambda f: sort_key(f)[0]):
            pending, results = [], []
            for feed in day:
                teams = feed['gameData']['teams']
                ids = {side: str(teams[side]['id']) for side in ('away', 'home')}
                regular = feed['gameData']['game']['type'] == 'R'
                state = pf.GameState(regular_season=regular)
                rows = list(pf.walk_game(feed, state))
                if not rows or state.away == state.home:
                    continue
                strength = {side: priors.team_strength(ids[side], *record.get(ids[side], [0, 0]))
                            for side in ids}
                game = {'home_strength': strength['home'], 'away_strength': strength['away'],
                        'home_sp': state.starters.get('home'),
                        'away_sp': state.starters.get('away')}
                home_won = int(state.home > state.away)
                pk = feed['gamePk']
                if season > args.warmup:
                    scored = pf.scored_rest_of_half(rows, state.away, state.home)
                    for (kind, s), run in zip(rows, scored):
                        # Before each at-bat, and again at each later count.
                        if kind == 'pa' or s['pa_pitch']:
                            tables['run'].add(pf.play_features(s, priors), run,
                                              season, pk, s['inning'])
                        if kind == 'pa':
                            tables['win'].add(pf.win_features(s, priors, game), home_won,
                                              season, pk, s['inning'])
                            if s['play'] is not None:
                                tables['play'].add(pf.play_features(s, priors), s['play'],
                                                   season, pk, s['inning'])
                        else:
                            # Mid at-bat, seen from the current count (the first
                            # pitch is the 'pa' row above).
                            if s['play'] is not None and s['pa_pitch']:
                                tables['play'].add(pf.play_features(s, priors), s['play'],
                                                   season, pk, s['inning'])
                            if s['pitch'] is not None:
                                tables['pitch'].add(pf.pitch_features(s, priors), s['pitch'],
                                                    season, pk, s['inning'])
                pending.extend(rows)
                if regular:
                    results.append((ids, home_won))
            if args.freeze and season >= args.freeze:
                pending = []
            for kind, s in pending:
                priors.add(kind, s)
            for ids, home_won in results:
                for side, won in (('home', home_won), ('away', 1 - home_won)):
                    record.setdefault(ids[side], [0, 0])[0 if won else 1] += 1
        if not (args.freeze and season >= args.freeze):
            priors.team_prior = {t: 0.5 + 0.6 * (w / (w + l) - 0.5) for t, (w, l) in record.items()}

    for name, table in tables.items():
        table.save(os.path.join(args.data_dir, f'{name}.npz'))
    with gzip.open(os.path.join(args.data_dir, 'priors.json.gz'), 'wt') as f:
        json.dump(priors.to_dict(), f, separators=(',', ':'))


if __name__ == '__main__':
    main()
