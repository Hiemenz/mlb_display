#!/usr/bin/env python3
"""Try inputs the shipped models do not have, and averaging two models.

Walks the games exactly as ml_build.py does and writes extra columns whose rows
line up with its tables, so the shipped features are left alone. History is
updated after each day, so a row never sees its own day.

    uv run python scripts/ml_download.py --seasons 2022 2023 2024 2025 2026 --data-dir data/ml/velo
    uv run --group train python scripts/ml_inputs.py --build
    uv run --group train python scripts/ml_inputs.py --task pitch

Every choice is made on 2025. 2026 is printed for information.
"""
import argparse
import glob
import itertools
import json
import os
import sys

import lightgbm as lgb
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
FASTBALLS = ('FF', 'SI', 'FC')
ON_BASE = [pf.PLAY_TYPES.index(t) for t in ('BB', '1B', 'XBH', 'HR')]
HR = pf.PLAY_TYPES.index('HR')

GROUPS = {
    'pitch speed': ['usual_fb', 'today_fb_change', 'today_fb_n', 'last_pitch_speed'],
    'ballpark': ['park_runs', 'park_hr'],
    'pitcher by batter side': [f'ps_{t}' for t in pf.PLAY_TYPES],
    'who bats next': [f'next{i}_{k}' for i in (1, 2, 3) for k in ('on_base', 'hr')],
}
EXTRA = [n for names in GROUPS.values() for n in names]
TASK_GROUPS = {
    'pitch': ['pitch speed', 'who bats next'],
    'play': list(GROUPS),
    'run': list(GROUPS),
    'win': ['pitch speed', 'ballpark', 'who bats next'],
}


class Lineups:
    """The batting order slot of each plate appearance, and who follows it.

    A later slot not yet seen takes its first occupant: the starting lineup is
    public before the game.
    """

    def __init__(self, plays):
        self.slot_of = []  # per play: (side, turn)
        order = {True: [], False: []}
        for play in plays:
            top, batter = play['about']['isTopInning'], play['matchup']['batter']['id']
            seq = order[top]
            # A caught stealing can end the inning with the same batter still up.
            if not seq or seq[-1] != batter:
                seq.append(batter)
            self.slot_of.append((top, len(seq) - 1))
        self.order = order

    def following(self, play_index, n=3):
        top, turn = self.slot_of[play_index]
        seq = self.order[top]
        out = []
        for ahead in range(turn + 1, turn + 1 + n):
            slot = ahead % 9
            seen = seq[slot:turn + 1:9]
            out.append(seen[-1] if seen else (seq[slot] if slot < len(seq) else None))
        return out


class History:
    def __init__(self):
        self.park = {}  # venue -> [games, runs, home runs]
        self.side = {}  # pitcher id + batter side -> play counts
        self.speed = {}  # pitcher id -> [fastballs, total mph]

    def park_factors(self, venue):
        games = sum(v[0] for v in self.park.values())
        if not games:
            return [1.0, 1.0]
        g, runs, homers = self.park.get(venue, (0, 0, 0))
        out = []
        for value, k in ((runs, 1), (homers, 2)):
            league = sum(v[k] for v in self.park.values()) / games
            out.append((value + 60 * league) / (g + 60) / league if league else 1.0)
        return out

    def usual_speed(self, pitcher):
        n, total = self.speed.get(pitcher, (0, 0.0))
        return total / n if n else None

    def by_side(self, priors, s):
        overall, _ = priors.pitcher_play(s['pitcher'])
        return pf._smooth(self.side.get(f"{s['pitcher']}{s['bats']}"), overall, 150.0)[0]


def play_list(feed):
    """The plays walk_game() reads, in its order."""
    plays = feed.get('liveData', {}).get('plays', {}).get('allPlays', [])
    return [p for p in plays if 'pitcher' in (p.get('matchup') or {}) and 'batter' in p['matchup']]


def game_extras(feed, rows, priors, history):
    """One list of EXTRA values per walk_game() row, plus the fastballs thrown."""
    plays = play_list(feed)
    lineups = Lineups(plays)
    # (play index, pitch in this at-bat, mph, code), in the order rows are yielded.
    pitches = []
    for i, play in enumerate(plays):
        for ev in play.get('playEvents') or []:
            if ev.get('isPitch'):
                pitches.append((i, (ev.get('pitchData') or {}).get('startSpeed'),
                                ((ev.get('details') or {}).get('type') or {}).get('code'),
                                play['matchup']['pitcher']['id']))
    assert len(pitches) == sum(kind == 'pitch' for kind, _ in rows)

    venue = (feed['gameData'].get('venue') or {}).get('id')
    park = history.park_factors(venue)
    today, last, thrown = {}, {}, []
    out, n = [], 0
    for kind, s in rows:
        index, mph, code, pid = pitches[n]
        usual = history.usual_speed(pid)
        count, total = today.get(pid, (0, 0.0))
        previous = last.get(index)
        row = [usual or 0.0,
               total / count - usual if count and usual else 0.0,
               count,
               previous - usual if previous and usual else 0.0]
        row += park
        row += history.by_side(priors, s)
        for batter in lineups.following(index):
            rates = priors.batter_play(dict(s, batter=batter))[0] if batter else priors.league_play()
            row += [sum(rates[i] for i in ON_BASE), rates[HR]]
        out.append(row)
        if kind == 'pitch':
            n += 1
            if mph:
                last[index] = mph
                if code in FASTBALLS:
                    today[pid] = (count + 1, total + mph)
                    thrown.append((pid, mph))
    return out, venue, thrown


def build(data_dir):
    priors, history = pf.Priors(), History()
    extra = {task: [] for task in mt.NAMES}
    labels = {task: [] for task in mt.NAMES}
    seasons = sorted(int(os.path.basename(p)) for p in glob.glob(f'{data_dir}/velo/raw/*'))
    for season in seasons:
        feeds = sorted((mb.load(p) for p in glob.glob(f'{data_dir}/velo/raw/{season}/*.json.gz')),
                       key=mb.sort_key)
        print(f'{season}: {len(feeds)} games', flush=True)
        record = {}
        if season != seasons[0]:
            priors.decay()
            for table in (history.side, history.park, history.speed):
                for key, row in table.items():
                    table[key] = [v * 0.5 for v in row]
        for _date, day in itertools.groupby(feeds, key=lambda f: mb.sort_key(f)[0]):
            pending, parks, speeds, results = [], [], [], []
            for feed in day:
                teams = feed['gameData']['teams']
                ids = {side: str(teams[side]['id']) for side in ('away', 'home')}
                regular = feed['gameData']['game']['type'] == 'R'
                state = pf.GameState(regular_season=regular)
                rows = list(pf.walk_game(feed, state))
                if not rows or state.away == state.home:
                    continue
                home_won = int(state.home > state.away)
                values, venue, thrown = game_extras(feed, rows, priors, history)
                if season > 2022:
                    # The same conditions, in the same order, as ml_build.py.
                    scored = pf.scored_rest_of_half(rows, state.away, state.home)
                    for (kind, s), run, row in zip(rows, scored, values):
                        def add(task, label, row=row):
                            extra[task].append(row)
                            labels[task].append(label)
                        if kind == 'pa' or s['pa_pitch']:
                            add('run', run)
                        if kind == 'pa':
                            add('win', home_won)
                            if s['play'] is not None:
                                add('play', s['play'])
                        else:
                            if s['play'] is not None and s['pa_pitch']:
                                add('play', s['play'])
                            if s['pitch'] is not None:
                                add('pitch', s['pitch'])
                pending.extend(rows)
                homers = sum(kind == 'pa' and s['play'] == HR for kind, s in rows)
                parks.append((venue, state.away + state.home, homers))
                speeds.extend(thrown)
                if regular:
                    results.append((ids, home_won))
            for kind, s in pending:
                priors.add(kind, s)
                if kind == 'pa' and s['play'] is not None:
                    pf._bump(history.side, f"{s['pitcher']}{s['bats']}", pf.N_PLAY, s['play'])
            for venue, runs, homers in parks:
                row = history.park.setdefault(venue, [0, 0, 0])
                history.park[venue] = [row[0] + 1, row[1] + runs, row[2] + homers]
            for pid, mph in speeds:
                count, total = history.speed.get(pid, (0, 0.0))
                history.speed[pid] = [count + 1, total + mph]
            for ids, home_won in results:
                for side, won in (('home', home_won), ('away', 1 - home_won)):
                    record.setdefault(ids[side], [0, 0])[0 if won else 1] += 1
        priors.team_prior = {t: 0.5 + 0.6 * (w / (w + l) - 0.5) for t, (w, l) in record.items()}
    for task, rows in extra.items():
        path = os.path.join(data_dir, f'extra_{task}.npz')
        np.savez(path, x=np.array(rows, np.float32), y=np.array(labels[task], np.int8))
        print(f'extra_{task}.npz: {len(rows):,} rows x {len(EXTRA)}')


def evaluate(data_dir, task):
    d = mt.load(data_dir, task)
    extra = np.load(os.path.join(data_dir, f'extra_{task}.npz'))
    x, y, season, games = d['x'], d['y'].astype(int), d['season'], d['game']
    # Same rows in the same order, or every number below is meaningless.
    assert np.array_equal(extra['y'], d['y']), 'extra columns do not line up with the table'
    extra = extra['x']
    fit = mt.sample(np.isin(season, mt.FIT_SEASONS), mt.FIT_ROWS[task])
    stop = mt.sample(season == mt.VAL_SEASON, 100_000, seed=1)
    parts = {str(s): np.flatnonzero(season == s) for s in (mt.VAL_SEASON, mt.TEST_SEASON)}

    def table(idx, columns):
        return np.hstack([x[idx], extra[np.ix_(idx, columns)]]) if columns else x[idx]

    def boosted(columns):
        booster = lgb.train(
            dict(mt.lgb_params(task), learning_rate=0.08), lgb.Dataset(table(fit, columns), y[fit]), 800,
            valid_sets=[lgb.Dataset(table(stop, columns), y[stop])],
            callbacks=[lgb.early_stopping(20, verbose=False)])
        return {k: mt.as_matrix(task, booster.predict(table(i, columns))) for k, i in parts.items()}

    def dense_model(kind, columns):
        dense = mt.Dense(task, table(fit, columns))
        a = dense(table(fit, columns))
        if kind == 'logistic':
            m = LogisticRegression(C=0.3, max_iter=300).fit(a, y[fit])
        else:
            m = mt.fit_mlp(a, y[fit], dense(table(stop, columns)), y[stop], mt.CLASSES[task])
        return {k: m.predict_proba(dense(table(i, columns))) for k, i in parts.items()}

    ships = (lambda c: dense_model('logistic', c)) if task == 'win' else boosted
    out = {}

    def show(name, before, after):
        out[name] = {k: paired(y[i], games[i], before[k], after[k]) for k, i in parts.items()}
        print(f'{name:36s} ' + '  '.join(
            f'{k} {v["loss_change"]:+.4f} [{v["range"][0]:+.4f},{v["range"][1]:+.4f}] '
            f'{v["right_before"]:.3f}->{v["right_after"]:.3f}' for k, v in out[name].items()), flush=True)

    base = ships([])
    for label in TASK_GROUPS[task]:
        show(f'Add {label}', base, ships([EXTRA.index(n) for n in GROUPS[label]]))
    show('Add all of them', base, ships([EXTRA.index(n) for g in TASK_GROUPS[task] for n in GROUPS[g]]))

    # Average the shipped model with the runner-up from the first round.
    partner = {'win': 'boosting', 'pitch': 'neural', 'play': 'logistic', 'run': 'neural'}[task]
    other = boosted([]) if partner == 'boosting' else dense_model(partner, [])
    show(f'Average with {partner}', base, {k: (base[k] + other[k]) / 2 for k in parts})
    with open(os.path.join(data_dir, f'inputs_{task}.json'), 'w') as f:
        json.dump(out, f, indent=1)


def combine(data_dir):
    """Do the gains stack? Next pitch: every row plus the average. At-bat
    result: the new inputs on top of the average."""
    out = {}

    def show(name, y, games, before, after):
        out[name] = r = paired(y, games, before, after)
        print(f'{name:44s} {r["loss_change"]:+.4f} [{r["range"][0]:+.4f},{r["range"][1]:+.4f}] '
              f'{r["right_before"]:.3f}->{r["right_after"]:.3f}', flush=True)

    def check(task, partner):
        d = mt.load(data_dir, task)
        x, y, season = d['x'], d['y'].astype(int), d['season']
        columns = []
        if task == 'play':
            extra = np.load(os.path.join(data_dir, 'extra_play.npz'))
            assert np.array_equal(extra['y'], d['y'])
            columns = [x, extra['x']]
        fit = mt.sample(np.isin(season, mt.FIT_SEASONS), mt.FIT_ROWS[task])
        stop = mt.sample(season == mt.VAL_SEASON, 100_000, seed=1)
        val = np.flatnonzero(season == mt.VAL_SEASON)
        games = d['game'][val]

        def boosted(table, rows):
            booster = lgb.train(
                dict(mt.lgb_params(task), learning_rate=0.08), lgb.Dataset(table[rows], y[rows]), 900,
                valid_sets=[lgb.Dataset(table[stop], y[stop])],
                callbacks=[lgb.early_stopping(20, verbose=False)])
            print(f'  {task}: {booster.best_iteration} trees on {len(rows):,} rows', flush=True)
            return booster.predict(table[val])

        def second(table):
            dense = mt.Dense(task, table[fit])
            a = dense(table[fit])
            if partner == 'logistic':
                m = LogisticRegression(C=0.3, max_iter=300).fit(a, y[fit])
            else:
                m = mt.fit_mlp(a, y[fit], dense(table[stop]), y[stop], mt.CLASSES[task])
            return m.predict_proba(dense(table[val]))

        shipped, other = boosted(x, fit), second(x)
        if task == 'pitch':
            full = boosted(x, np.flatnonzero(np.isin(season, mt.FIT_SEASONS)))
            show('Next pitch: all rows, then add the average', y[val], games, full, (full + other) / 2)
            show('Next pitch: all rows and average vs now', y[val], games, shipped, (full + other) / 2)
        else:
            both = np.hstack(columns)
            with_inputs = (boosted(both, fit) + second(both)) / 2
            show('At-bat: average vs now', y[val], games, shipped, (shipped + other) / 2)
            show('At-bat: new inputs on top of the average', y[val], games, (shipped + other) / 2, with_inputs)
    check('pitch', 'neural')
    check('play', 'logistic')
    with open(os.path.join(data_dir, 'inputs_combined.json'), 'w') as f:
        json.dump(out, f, indent=1)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', default=DATA)
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument('--build', action='store_true', help='write the extra columns')
    what.add_argument('--task', choices=sorted(mt.NAMES))
    what.add_argument('--combine', action='store_true', help='check whether the gains stack')
    args = ap.parse_args()
    if args.combine:
        combine(args.data_dir)
    elif args.build:
        build(args.data_dir)
    else:
        evaluate(args.data_dir, args.task)


if __name__ == '__main__':
    main()
