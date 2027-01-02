#!/usr/bin/env python3
"""Refit each chosen model on 2023-2025 and write the committed files in models/.

Checks that the pure-Python version gives the same numbers as the library that
trained it, scores the shipped model on 2026, and compares the win model with
MLB's own win probability on a sample of 2026 games.

    uv run --group train python scripts/ml_export.py
"""
import argparse
import glob
import gzip
import json
import os
import random
import sys
import time

import numpy as np
import requests
import sklearn
from sklearn.linear_model import LogisticRegression

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

import lightgbm as lgb  # noqa: E402

import ml_train as mt  # noqa: E402
import predict  # noqa: E402
import predict_features as pf  # noqa: E402

# The display machine parses these every minute; beyond this the gain is tiny.
MAX_ROUNDS = 250
# Second-round gains (scripts/ml_round2.py, scripts/ml_inputs.py), judged on 2025.
ALL_ROWS = {'pitch': (350, 0.08)}  # task -> (rounds, learning rate)
PARTNER = {'pitch': 'Neural net (64x64)', 'play': 'Logistic regression'}
SHIP_SEASONS = (2023, 2024, 2025)


def compact_tree(node):
    if 'leaf_value' in node:
        return round(node['leaf_value'], 6)
    return [node['split_feature'], float(f"{node['threshold']:.7g}"),
            compact_tree(node['left_child']), compact_tree(node['right_child'])]


def export_trees(task, booster):
    dump = booster.dump_model()
    return {'kind': 'trees', 'outputs': 1 if task in mt.BINARY else mt.CLASSES[task],
            'trees': [compact_tree(t['tree_structure']) for t in dump['tree_info']]}


def export_dense(dense, layers):
    return {'kind': 'dense', 'one_hot': dense.hot,
            'mean': dense.mean.tolist(), 'scale': dense.scale.tolist(),
            'layers': [[np.round(w, 6).tolist(), np.round(b, 6).tolist()] for w, b in layers]}


def refit(task, chosen, x, y, game):
    """(portable model, reference predict function, description)."""
    if chosen.startswith('Gradient'):
        best = int(chosen.split('(LightGBM, ')[1].split()[0])
        rounds = min(best, MAX_ROUNDS)
        booster = lgb.train(mt.lgb_params(task), lgb.Dataset(x, y), rounds)
        return (export_trees(task, booster),
                lambda a: mt.as_matrix(task, booster.predict(a)),
                f'Gradient boosting, {rounds} rounds')
    dense = mt.Dense(task, x)
    if chosen.startswith('Logistic'):
        m = LogisticRegression(C=0.3, max_iter=300).fit(dense(x), y)
        layers = [(m.coef_, m.intercept_)]
    elif chosen.startswith('Neural'):
        # Stop on a tenth of the games, never on rows of games being fitted.
        held = game % 10 == 0
        m = mt.fit_mlp(dense(x[~held]), y[~held], dense(x[held]), y[held], mt.CLASSES[task])
        layers = [(w.T, b) for w, b in zip(m.coefs_, m.intercepts_)]
    else:
        raise SystemExit(f'No portable export for {chosen!r}')
    return export_dense(dense, layers), lambda a: m.predict_proba(dense(a)), chosen


def build(task, chosen, x, y, game, season):
    """The model to ship, refit on SHIP_SEASONS: the first-round choice, trained
    on every row and averaged with a second model where that scored better."""
    fit = mt.sample(np.isin(season, SHIP_SEASONS), int(mt.FIT_ROWS[task] * 1.5))
    if task in ALL_ROWS:
        rounds, rate = ALL_ROWS[task]
        every = np.flatnonzero(np.isin(season, SHIP_SEASONS))
        booster = lgb.train(dict(mt.lgb_params(task), learning_rate=rate),
                            lgb.Dataset(x[every], y[every]), rounds)
        first = (export_trees(task, booster), lambda a: mt.as_matrix(task, booster.predict(a)),
                 f'Gradient boosting, {rounds} rounds on every row')
    else:
        first = refit(task, chosen, x[fit], y[fit], game[fit])
    if task not in PARTNER:
        return first
    second = refit(task, PARTNER[task], x[fit], y[fit], game[fit])
    return ({'kind': 'average', 'parts': [first[0], second[0]]},
            lambda a: (first[1](a) + second[1](a)) / 2,
            f'Average of {first[2]} and {second[2]}')


def trimmed_priors(path):
    """Drop players with so little history they would read as league average."""
    with gzip.open(path, 'rt') as f:
        data = json.load(f)
    for name in pf.Priors._TABLES:
        data[name] = {k: [int(round(c)) for c in v]
                      for k, v in data[name].items() if sum(v) >= 20}
    return data


def write_gz(path, data):
    # mtime=0 so an unchanged model produces an unchanged file in git.
    with open(path, 'wb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as f:
        f.write(json.dumps(data, separators=(',', ':')).encode())


def provenance(data_dir):
    """What the shipped models were made from. MLB revises old games, so the
    download dates matter as much as the season list."""
    seasons = {}
    for folder in sorted(glob.glob(f'{data_dir}/raw/*')):
        times = [os.path.getmtime(p) for p in glob.glob(f'{folder}/*.json.gz')]
        seasons[os.path.basename(folder)] = {
            'games': len(times),
            'downloaded': [time.strftime('%Y-%m-%d', time.gmtime(t))
                           for t in (min(times), max(times))]}
    return {'python': sys.version.split()[0], 'numpy': np.__version__,
            'lightgbm': lgb.__version__, 'scikit-learn': sklearn.__version__,
            'fit_seasons': list(SHIP_SEASONS), 'test_season': mt.TEST_SEASON,
            'seasons': seasons}


def against_mlb(data_dir, model, x, y, games, test_games, n_games=300):
    """Our pre-at-bat home win chance vs MLB's, on the same moments."""
    rng = random.Random(0)
    session = requests.Session()
    ours, theirs, outcome = [], [], []
    for pk in rng.sample(sorted(set(test_games.tolist())), n_games):
        path = glob.glob(f'{data_dir}/raw/{mt.TEST_SEASON}/{pk}.json.gz')[0]
        with gzip.open(path, 'rt') as f:
            feed = json.load(f)
        r = session.get(f'https://statsapi.mlb.com/api/v1/game/{pk}/winProbability', timeout=30)
        r.raise_for_status()
        after = {e['atBatIndex']: e['homeTeamWinProbability'] / 100 for e in r.json()}
        rows = np.flatnonzero(games == pk)
        starts = [p['atBatIndex'] for p in feed['liveData']['plays']['allPlays']
                  if 'pitcher' in p.get('matchup', {})
                  and any(e.get('isPitch') for e in p.get('playEvents', []))]
        if len(starts) != len(rows):
            continue
        for row, index in zip(rows, starts):
            # MLB publishes the chance after a play: before this one = after the last.
            if index - 1 in after:
                ours.append(predict.probabilities(model, x[row].tolist())[1])
                theirs.append(after[index - 1])
                outcome.append(y[row])
    y_ = np.array(outcome)
    out = {'moments': len(y_), 'games': n_games}
    for name, p in (('ours', np.array(ours)), ('mlb', np.array(theirs))):
        p2 = np.column_stack([1 - p, p])
        out[name] = mt.scores('win', y_, p2)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', default=os.path.join(ROOT, 'data', 'ml'))
    args = ap.parse_args()
    os.makedirs(predict.MODEL_DIR, exist_ok=True)
    models, report = {}, {}
    for task in ('pitch', 'play', 'win', 'run'):
        with open(os.path.join(args.data_dir, f'results_{task}.json')) as f:
            chosen = json.load(f)['chosen']
        d = mt.load(args.data_dir, task)
        x, y, season = d['x'], d['y'].astype(int), d['season']
        model, reference, description = build(task, chosen, x, y, d['game'], season)
        test = np.flatnonzero(season == mt.TEST_SEASON)

        check = mt.sample(season == mt.TEST_SEASON, 500, seed=2)
        portable = np.array([predict.probabilities(model, x[i].tolist()) for i in check])
        gap = float(np.abs(portable - reference(x[check])).max())
        assert gap < 1e-3, f'{task}: portable model differs by {gap}'

        start = time.time()
        for i in check[:100]:
            predict.probabilities(model, x[i].tolist())
        report[task] = {'shipped': description, 'parity_gap': gap,
                        'ms_per_prediction': (time.time() - start) * 10,
                        'test': mt.scores(task, y[test], reference(x[test]))}
        frozen = os.path.join(args.data_dir, 'frozen')
        if os.path.exists(os.path.join(frozen, f'{task}.npz')):
            f_d = mt.load(frozen, task)
            f_test = np.flatnonzero(f_d['season'] == mt.TEST_SEASON)
            report[task]['test_frozen'] = mt.scores(
                task, f_d['y'].astype(int)[f_test], reference(f_d['x'][f_test]))
        if task == 'win':
            report['mlb'] = against_mlb(args.data_dir, model, x, y, d['game'], d['game'][test])
        models[task] = model
        print(task, json.dumps(report[task]))
    write_gz(os.path.join(predict.MODEL_DIR, 'models.json.gz'), models)
    write_gz(os.path.join(predict.MODEL_DIR, 'priors.json.gz'),
             trimmed_priors(os.path.join(args.data_dir, 'priors.json.gz')))
    print('mlb', json.dumps(report.get('mlb')))
    for name in ('models.json.gz', 'priors.json.gz'):
        report[name] = os.path.getsize(os.path.join(predict.MODEL_DIR, name))
    report['provenance'] = provenance(args.data_dir)
    with open(os.path.join(predict.MODEL_DIR, 'manifest.json'), 'w') as f:
        json.dump(report['provenance'], f, indent=1)
    with open(os.path.join(args.data_dir, 'results_shipped.json'), 'w') as f:
        json.dump(report, f, indent=1)


if __name__ == '__main__':
    main()
