#!/usr/bin/env python3
"""Compare models for each prediction task and write the results.

Fit on 2023-2024, choose on 2025, report on 2026 (which chooses nothing).
Results go to data/ml/results_<task>.json; scripts/ml_export.py ships the winners.

    uv run --group train python scripts/ml_train.py --task pitch
"""
import argparse
import json
import os
import sys
import time

import lightgbm as lgb
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))

import predict_features as pf  # noqa: E402

FIT_SEASONS, VAL_SEASON, TEST_SEASON = (2023, 2024), 2025, 2026
NAMES = {'pitch': pf.PITCH_FEATURES, 'play': pf.PLAY_FEATURES, 'win': pf.WIN_FEATURES}
CLASSES = {'pitch': pf.N_PITCH, 'play': pf.N_PLAY, 'win': 2}
# Rows drawn for fitting; more barely moves the score and costs a lot on a Pi.
FIT_ROWS = {'pitch': 600_000, 'play': 600_000, 'win': 400_000}
ONE_HOT = {'prev1': pf.N_PITCH, 'prev2': pf.N_PITCH}


def load(data_dir, task):
    d = np.load(os.path.join(data_dir, f'{task}.npz'))
    return {k: d[k] for k in d.files}


def sample(mask, n, seed=0):
    idx = np.flatnonzero(mask)
    if len(idx) > n:
        idx = np.sort(np.random.default_rng(seed).choice(idx, n, replace=False))
    return idx


class Dense:
    """One-hot the categorical columns and standardise, for LR and the MLP."""

    def __init__(self, task, x):
        self.hot = [(NAMES[task].index(n), k) for n, k in ONE_HOT.items() if n in NAMES[task]]
        z = self._expand(x)
        self.mean, self.scale = z.mean(0), z.std(0)
        self.scale[self.scale < 1e-6] = 1.0

    def _expand(self, x):
        extra = [(x[:, col, None] == np.arange(k)).astype(np.float32) for col, k in self.hot]
        return np.hstack([x] + extra) if extra else x

    def __call__(self, x):
        return ((self._expand(x) - self.mean) / self.scale).astype(np.float32)


def scores(task, y, p):
    p = np.clip(p, 1e-6, 1)
    p /= p.sum(1, keepdims=True)
    hit = p.argmax(1) == y
    out = {'log_loss': float(-np.log(p[np.arange(len(y)), y]).mean()),
           'accuracy': float(hit.mean())}
    if task == 'win':
        out['brier'] = float(((p[:, 1] - y) ** 2).mean())
    else:
        top = np.argsort(p, axis=1)
        out['top2'] = float((top[:, -2:] == y[:, None]).any(1).mean())
        out['top3'] = float((top[:, -3:] == y[:, None]).any(1).mean())
    return out


def calibration(y, p):
    """How far stated confidence is from observed frequency (all classes pooled)."""
    flat_p = p.ravel()
    flat_y = (np.arange(p.shape[1])[None, :] == y[:, None]).ravel()
    bins = np.minimum((flat_p * 10).astype(int), 9)
    table = []
    for b in range(10):
        m = bins == b
        if m.sum() > 200:
            table.append([float(flat_p[m].mean()), float(flat_y[m].mean()), int(m.sum())])
    return table


def columns(task, x, prefix):
    names = NAMES[task]
    return x[:, [i for i, n in enumerate(names) if n.startswith(prefix)]]


def baselines(task, x_fit, y_fit):
    """name -> function(x) -> probabilities. These are what a model has to beat."""
    k = CLASSES[task]
    base = np.bincount(y_fit, minlength=k) / len(y_fit)
    out = {'Always the league average': lambda x: np.tile(base, (len(x), 1))}
    if task == 'pitch':
        out["Pitcher's usual mix"] = lambda x: columns(task, x, 'p_mix_').copy()
        out["Pitcher's mix in this count"] = lambda x: columns(task, x, 'p_count_').copy()
    elif task == 'play':
        out["Batter's usual results"] = lambda x: columns(task, x, 'b_play_').copy()
        out['Batter x pitcher / league (log5)'] = lambda x: (
            columns(task, x, 'b_play_') * columns(task, x, 'p_play_')
            / columns(task, x, 'lg_play_'))
    else:
        names = NAMES[task]
        cols = [names.index(n) for n in ('home_lead', 'inning', 'top')]

        def key(x):
            lead = np.clip(x[:, cols[0]], -7, 7).astype(int) + 7
            inning = np.clip(x[:, cols[1]], 1, 10).astype(int) - 1
            return lead * 20 + inning * 2 + x[:, cols[2]].astype(int)

        wins = np.bincount(key(x_fit), weights=y_fit, minlength=300)
        seen = np.bincount(key(x_fit), minlength=300)
        rate = (wins + 20 * base[1]) / (seen + 20)
        out['Score + inning lookup table'] = lambda x: np.column_stack(
            [1 - rate[key(x)], rate[key(x)]])
    return out


def lgb_params(task):
    params = {'learning_rate': 0.05, 'num_leaves': 31, 'min_data_in_leaf': 500,
              'feature_fraction': 0.8, 'bagging_fraction': 0.8, 'bagging_freq': 1,
              'lambda_l2': 5.0, 'verbosity': -1, 'seed': 0, 'num_threads': 4}
    if task == 'win':
        # Rows from one game share a label, so keep the trees small.
        params.update(objective='binary', num_leaves=15, min_data_in_leaf=2000)
    else:
        params.update(objective='multiclass', num_class=CLASSES[task])
    return params


def as_matrix(task, p):
    return np.column_stack([1 - p, p]) if task == 'win' else p


def fit_lgb(task, x, y, x_val, y_val, rounds=600):
    booster = lgb.train(
        lgb_params(task), lgb.Dataset(x, y), rounds,
        valid_sets=[lgb.Dataset(x_val, y_val)],
        callbacks=[lgb.early_stopping(20, verbose=False)])
    return booster, booster.best_iteration


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--task', choices=sorted(NAMES), required=True)
    ap.add_argument('--data-dir', default=os.path.join(ROOT, 'data', 'ml'))
    args = ap.parse_args()
    task = args.task
    d = load(args.data_dir, task)
    x, y, season = d['x'], d['y'].astype(int), d['season']
    fit = sample(np.isin(season, FIT_SEASONS), FIT_ROWS[task])
    val, test = np.flatnonzero(season == VAL_SEASON), np.flatnonzero(season == TEST_SEASON)
    stop = sample(season == VAL_SEASON, 100_000, seed=1)
    result = {'task': task, 'rows': {'fit': len(fit), 'val': len(val), 'test': len(test)},
              'models': {}}
    predictors = {}

    def record(name, predict, seconds=0.0):
        row = {'seconds': round(seconds)}
        for part, idx in (('val', val), ('test', test)):
            row[part] = scores(task, y[idx], predict(x[idx]))
        result['models'][name] = row
        predictors[name] = predict
        print(f"{name:34s} val {row['val']['log_loss']:.4f}/{row['val']['accuracy']:.3f}  "
              f"test {row['test']['log_loss']:.4f}/{row['test']['accuracy']:.3f}  "
              f"{seconds:.0f}s", flush=True)

    for name, predict in baselines(task, x[fit], y[fit]).items():
        record(name, predict)

    dense = Dense(task, x[fit])
    t = time.time()
    lr = LogisticRegression(C=0.3, max_iter=300).fit(dense(x[fit]), y[fit])
    record('Logistic regression', lambda a: lr.predict_proba(dense(a)), time.time() - t)

    t = time.time()
    rf_idx = fit[::max(1, len(fit) // 200_000)]
    rf = RandomForestClassifier(n_estimators=120, min_samples_leaf=100, max_features='sqrt',
                                max_depth=16, n_jobs=4, random_state=0).fit(x[rf_idx], y[rf_idx])
    record('Random forest', rf.predict_proba, time.time() - t)
    del rf

    t = time.time()
    mlp = MLPClassifier((64, 64), alpha=1e-3, batch_size=1024, learning_rate_init=1e-3,
                        max_iter=25, early_stopping=True, n_iter_no_change=4,
                        validation_fraction=0.05, random_state=0).fit(dense(x[fit]), y[fit])
    record('Neural net (64x64)', lambda a: mlp.predict_proba(dense(a)), time.time() - t)

    t = time.time()
    booster, best = fit_lgb(task, x[fit], y[fit], x[stop], y[stop])
    record(f'Gradient boosting (LightGBM, {best} rounds)',
           lambda a: as_matrix(task, booster.predict(a)), time.time() - t)

    learned = [n for n in result['models'] if n.startswith(('Logistic', 'Random', 'Neural',
                                                           'Gradient'))]
    result['chosen'] = min(learned, key=lambda n: result['models'][n]['val']['log_loss'])
    p = predictors[result['chosen']](x[test])
    result['calibration'] = calibration(y[test], p / p.sum(1, keepdims=True))
    gains = booster.feature_importance('gain')
    result['importance'] = [[NAMES[task][i], float(gains[i] / gains.sum())]
                            for i in np.argsort(gains)[::-1][:10]]
    if task == 'win':
        inning = d['inning'][test]
        result['by_inning'] = {
            str(i): scores(task, y[test][m], p[m])
            for i in range(1, 11) for m in [(np.minimum(inning, 10) == i)] if m.any()}
    with open(os.path.join(args.data_dir, f'results_{task}.json'), 'w') as f:
        json.dump(result, f, indent=1)
    print('chosen:', result['chosen'])


if __name__ == '__main__':
    main()
