#!/usr/bin/env python3
"""Score the shipped models on the 2026 postseason and spring training apart.

Spring rows come from their own build, whose history stops before that spring:

    uv run python scripts/ml_download.py --seasons 2026 --game-types S --data-dir data/ml/spring
    (link data/ml/raw/2022..2025 into data/ml/spring/raw, then ml_build.py --data-dir data/ml/spring)
    uv run --group train python scripts/ml_eval_gametypes.py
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
SAMPLE = 20_000


def game_types(folder):
    """{gamePk: 'R', 'S', 'F', ...} for the downloaded games in a season folder."""
    out = {}
    for path in glob.glob(f'{folder}/*.json.gz'):
        with gzip.open(path, 'rt') as f:
            feed = json.load(f)
        out[feed['gamePk']] = feed['gameData']['game']['type']
    return out


def main():
    models = predict.load_bundle()[0]
    season = game_types(f'{DATA}/raw/{mt.TEST_SEASON}')
    groups = {'Regular season': (DATA, {pk for pk, t in season.items() if t == 'R'}),
              'Postseason': (DATA, {pk for pk, t in season.items() if t != 'R'}),
              'Spring training': (f'{DATA}/spring',
                                  set(game_types(f'{DATA}/spring/raw/{mt.TEST_SEASON}')))}
    report = {}
    for task in ('pitch', 'play', 'run', 'win'):
        for label, (folder, games) in groups.items():
            d = mt.load(folder, task)
            mask = (d['season'] == mt.TEST_SEASON) & np.isin(d['game'], list(games))
            rows = mt.sample(mask, SAMPLE, seed=3)
            if not len(rows):
                continue
            p = np.array([predict.probabilities(models[task], d['x'][i].tolist()) for i in rows])
            score = mt.scores(task, d['y'].astype(int)[rows], p)
            score.update(games=int(len(set(d['game'][mask].tolist()))), rows=len(rows))
            report.setdefault(task, {})[label] = score
            print(f"{task:6s} {label:16s} right {score['accuracy']:.3f}  "
                  f"loss {score['log_loss']:.4f}  games {score['games']}", flush=True)
    with open(f'{DATA}/results_gametypes.json', 'w') as f:
        json.dump(report, f, indent=1)


if __name__ == '__main__':
    main()
