#!/usr/bin/env python3
"""Replay a whole season with the shipped models, as the display would have scored it.

The shipped models are fitted on earlier seasons only. Player history updates
after each day, so this matches a weekly-or-better refresh, not a frozen one.

    uv run --group train python scripts/ml_replay_season.py
"""
import glob
import gzip
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

import ml_train as mt  # noqa: E402
import predict  # noqa: E402

DATA = os.path.join(ROOT, 'data', 'ml')


def tree_values(node, x, rows, out, column):
    """Add one exported tree's leaf values for x[rows] into out[:, column]."""
    if not isinstance(node, list):
        out[rows, column] += node
        return
    left = x[rows, node[0]] <= node[1]
    for child, part in ((node[2], rows[left]), (node[3], rows[~left])):
        if len(part):
            tree_values(child, x, part, out, column)


def batch_probabilities(model, x, chunk=100_000):
    """predict.probabilities() for many rows at once."""
    if model['kind'] == 'average':
        return np.mean([batch_probabilities(m, x, chunk) for m in model['parts']], axis=0)
    parts = []
    for start in range(0, len(x), chunk):
        a = x[start:start + chunk].astype(np.float64)
        if model['kind'] == 'trees':
            raw = np.zeros((len(a), model['outputs']))
            for i, tree in enumerate(model['trees']):
                tree_values(tree, a, np.arange(len(a)), raw, i % model['outputs'])
        else:
            extra = [(a[:, c, None] == np.arange(k)).astype(float) for c, k in model['one_hot']]
            raw = (np.hstack([a] + extra) - model['mean']) / model['scale']
            for i, (weights, bias) in enumerate(model['layers']):
                raw = raw @ np.array(weights).T + np.array(bias)
                if i < len(model['layers']) - 1:
                    raw = np.maximum(raw, 0)
        if raw.shape[1] == 1:
            p1 = 1 / (1 + np.exp(-raw[:, 0]))
            parts.append(np.column_stack([1 - p1, p1]))
        else:
            e = np.exp(raw - raw.max(1, keepdims=True))
            parts.append(e / e.sum(1, keepdims=True))
    return np.vstack(parts)


def game_dates(season):
    out = {}
    for path in glob.glob(f'{DATA}/raw/{season}/*.json.gz'):
        with gzip.open(path, 'rt') as f:
            feed = json.load(f)
        out[feed['gamePk']] = feed['gameData']['datetime']['officialDate']
    return out


def main():
    models = predict.load_bundle()[0]
    dates = game_dates(mt.TEST_SEASON)
    report = {'months': {}, 'days': {}}
    for task in ('win', 'pitch', 'play', 'run'):
        d = mt.load(DATA, task)
        rows = np.flatnonzero(d['season'] == mt.TEST_SEASON)
        x, y, games = d['x'][rows], d['y'].astype(int)[rows], d['game'][rows]
        p = batch_probabilities(models[task], x)
        # Agreement with the display's own evaluator, on a few rows.
        for i in range(0, len(x), max(1, len(x) // 20)):
            assert np.allclose(p[i], predict.probabilities(models[task], x[i].tolist()), atol=1e-6)
        if task == 'win':
            # A game's first row is the moment before its first pitch.
            _, first = np.unique(games, return_index=True)
            y, games, p = y[first], games[first], p[first]
        # For the run model "right" means the chance, so compare said with happened.
        value = p[:, 1] if task == 'run' else (p.argmax(1) == y).astype(float)
        day = np.array([dates[g] for g in games.tolist()])
        for label, keys in (('months', np.array([s[:7] for s in day])), ('days', day)):
            for key in np.unique(keys):
                m = keys == key
                row = report[label].setdefault(str(key), {})
                row[task] = [float(value[m].sum()), int(m.sum())]
                if task == 'run':
                    row['run_happened'] = [int(y[m].sum()), int(m.sum())]
        report[task] = [float(value.sum()), len(value)]
        if task == 'win':
            strong = np.maximum(p[:, 0], p[:, 1]) >= 0.6
            report['win_confident'] = [float(value[strong].sum()), int(strong.sum())]
            report['win_home'] = [int(y.sum()), len(y)]
        print(task, f'{value.mean():.3f} over {len(value):,}', flush=True)
    for month, row in sorted(report['months'].items()):
        print(month, '  '.join(f'{k} {v[0] / v[1]:.1%} ({v[1]:,})' for k, v in row.items()))
    with open(f'{DATA}/results_season.json', 'w') as f:
        json.dump(report, f, indent=1)


if __name__ == '__main__':
    main()
