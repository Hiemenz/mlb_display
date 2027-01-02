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
NAMES = {'pitch': pf.PITCH_FEATURES, 'play': pf.PLAY_FEATURES, 'win': pf.WIN_FEATURES,
         'run': pf.PLAY_FEATURES}
CLASSES = {'pitch': pf.N_PITCH, 'play': pf.N_PLAY, 'win': 2, 'run': 2}
BINARY = ('win', 'run')
# Rows drawn for fitting; more barely moves the score and costs a lot on a Pi.
FIT_ROWS = {'pitch': 600_000, 'play': 600_000, 'win': 400_000, 'run': 600_000}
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
    if task in BINARY:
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


def row_loss(y, p):
    p = np.clip(p, 1e-6, 1)
    return -np.log(p[np.arange(len(y)), y] / p.sum(1))


def game_interval(diff, game, draws=1000):
    """95% range for a mean per-row difference, resampling whole games because
    rows from one game are not independent."""
    _, which = np.unique(game, return_inverse=True)
    total, count = np.bincount(which, weights=diff), np.bincount(which)
    rng = np.random.default_rng(0)
    means = []
    for _ in range(draws):
        i = rng.integers(len(total), size=len(total))
        means.append(total[i].sum() / count[i].sum())
    return [float(v) for v in np.percentile(means, [2.5, 97.5])]


def class_calibration(y, p):
    """Per result: how often it was predicted, how often it happened, and the
    average gap between stated chance and observed share."""
    out = []
    for k in range(p.shape[1]):
        bins = np.minimum((p[:, k] * 20).astype(int), 19)
        gap = sum(abs(p[bins == b, k].sum() - (y[bins == b] == k).sum()) for b in range(20))
        out.append({'predicted': float(p[:, k].mean()), 'actual': float((y == k).mean()),
                    'gap': float(gap / len(y))})
    return out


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
    elif task == 'run':
        names = NAMES[task]
        state_cols = [names.index(n) for n in ('outs', 'on1', 'on2', 'on3')]

        def state_key(x):
            outs, on1, on2, on3 = (x[:, c].astype(int) for c in state_cols)
            return np.minimum(outs, 2) * 8 + on1 + 2 * on2 + 4 * on3

        scored = np.bincount(state_key(x_fit), weights=y_fit, minlength=24)
        seen_state = np.bincount(state_key(x_fit), minlength=24)
        share = (scored + 20 * base[1]) / (seen_state + 20)
        out['Outs + runners lookup table'] = lambda x: np.column_stack(
            [1 - share[state_key(x)], share[state_key(x)]])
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
    if task in BINARY:
        # Rows from one game share a label, so keep the trees small.
        params.update(objective='binary', num_leaves=15, min_data_in_leaf=2000)
    else:
        params.update(objective='multiclass', num_class=CLASSES[task])
    return params


def as_matrix(task, p):
    return np.column_stack([1 - p, p]) if task in BINARY else p


def fit_lgb(task, x, y, x_val, y_val, rounds=600):
    booster = lgb.train(
        lgb_params(task), lgb.Dataset(x, y), rounds,
        valid_sets=[lgb.Dataset(x_val, y_val)],
        callbacks=[lgb.early_stopping(20, verbose=False)])
    return booster, booster.best_iteration


def fit_mlp(x, y, x_val, y_val, classes, epochs=30, patience=4):
    """A small network, stopped on a later season rather than on a random slice
    of the fit rows: rows from one game share an outcome, so a random slice lets
    the net memorise games and never see that it is doing so."""
    net = MLPClassifier((64, 64), alpha=1e-3, batch_size=1024, learning_rate_init=1e-3,
                        random_state=0)
    rng = np.random.default_rng(0)
    best, best_weights, waited = np.inf, None, 0
    for _ in range(epochs):
        order = rng.permutation(len(y))
        net.partial_fit(x[order], y[order], classes=np.arange(classes))
        p = np.clip(net.predict_proba(x_val), 1e-6, 1)
        loss = -np.log(p[np.arange(len(y_val)), y_val]).mean()
        if loss < best - 1e-4:
            best, waited = loss, 0
            best_weights = ([w.copy() for w in net.coefs_], [b.copy() for b in net.intercepts_])
        else:
            waited += 1
            if waited >= patience:
                break
    net.coefs_, net.intercepts_ = best_weights
    return net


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
    mlp = fit_mlp(dense(x[fit]), y[fit], dense(x[stop]), y[stop], CLASSES[task])
    record('Neural net (64x64)', lambda a: mlp.predict_proba(dense(a)), time.time() - t)

    t = time.time()
    booster, best = fit_lgb(task, x[fit], y[fit], x[stop], y[stop])
    record(f'Gradient boosting (LightGBM, {best} rounds)',
           lambda a: as_matrix(task, booster.predict(a)), time.time() - t)

    learned = [n for n in result['models'] if n.startswith(('Logistic', 'Random', 'Neural',
                                                           'Gradient'))]
    result['chosen'] = min(learned, key=lambda n: result['models'][n]['val']['log_loss'])
    p = predictors[result['chosen']](x[test])
    p = p / p.sum(1, keepdims=True)
    result['calibration'] = calibration(y[test], p)
    result['by_class'] = class_calibration(y[test], p)
    # Each model's log loss minus the chosen one's; a range spanning 0 is a tie.
    chosen_loss, games = row_loss(y[test], p), d['game'][test]
    for name, predict in predictors.items():
        if name != result['chosen']:
            result['models'][name]['vs_chosen'] = game_interval(
                row_loss(y[test], predict(x[test])) - chosen_loss, games)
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
