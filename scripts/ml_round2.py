#!/usr/bin/env python3
"""Second-round experiments, all with gradient boosting on the existing tables.

Every variant is judged on 2025. 2026 is printed for information and picks nothing.

    uv run --group train python scripts/ml_round2.py --task pitch
"""
import argparse
import json
import os
import sys

import lightgbm as lgb
import numpy as np
from sklearn.linear_model import LogisticRegression

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

import ml_train as mt  # noqa: E402
import predict_features as pf  # noqa: E402
from ml_replay_season import game_dates  # noqa: E402

DATA = os.path.join(ROOT, 'data', 'ml')
ROWS = 300_000
FORWARD_FROM = '2026-09-01'

GROUPS = {
    'pitch': {'count and situation': pf.PITCH_FEATURES[:10], 'this at-bat': ['pa_pitch', 'prev1', 'prev2'],
              "today's pitches": ['today_'], 'pitcher history': ['p_mix', 'p_side', 'p_count', 'pitcher_sample'],
              'batter history': ['b_mix']},
    'play': {'count': ['balls', 'strikes'], 'runners and score': ['outs', 'on1', 'on2', 'on3', 'inning', 'pitcher_lead'],
             'batter history': ['b_play', 'batter_sample'], 'pitcher history': ['p_play', 'pitcher_sample'],
             'handedness': ['bats_left', 'throws_left']},
    'run': {'outs and runners': ['outs', 'on1', 'on2', 'on3'], 'count': ['balls', 'strikes'],
            'batter history': ['b_play', 'batter_sample'], 'pitcher history': ['p_play', 'pitcher_sample']},
    'win': {'team strength': ['home_strength', 'away_strength'], 'starting pitchers': ['home_sp', 'away_sp'],
            'current pitcher': ['pit_'], 'runners and count': ['on1', 'on2', 'on3', 'balls', 'strikes']},
}


def split_dates(dates, seed=0):
    """Hold back one date in five from 2025 and 2026, before the forward test.

    Returns (choose, check): two disjoint sets of dates, never pitches, so no
    game is split between fitting and scoring.
    """
    pool = sorted({d for d in dates if '2025' <= d < FORWARD_FROM})
    picked = np.random.default_rng(seed).permutation(pool)[:len(pool) // 5]
    return set(picked[::2].tolist()), set(picked[1::2].tolist())


def drop_columns(names, patterns):
    return [i for i, n in enumerate(names) if any(n == p or (p.endswith('_') or '_' in p) and n.startswith(p)
                                                   for p in patterns)]


def rule_out_unthrown(x, p, names):
    """Zero the pitches a pitcher has all but never thrown, then rescale."""
    usual = x[:, [names.index(f'p_mix_{t}') for t in pf.PITCH_TYPES]]
    today = x[:, [names.index(f'today_{t}') for t in pf.PITCH_TYPES]]
    q = np.where((usual >= 0.005) | (today >= 0.005), p, 1e-6)
    return q / q.sum(1, keepdims=True)


def paired(y, game, before, after):
    """Change in loss from `before` to `after` with its 95% range over games
    (negative is better), and the share right for each."""
    diff = mt.row_loss(y, after) - mt.row_loss(y, before)
    return {'loss_change': float(diff.mean()), 'range': mt.game_interval(diff, game),
            'right_before': float((before.argmax(1) == y).mean()),
            'right_after': float((after.argmax(1) == y).mean()), 'rows': len(y)}


def confirm():
    """Check the promising changes on the model type that actually ships."""
    out = {}

    def show(name, result):
        out[name] = result
        print(f'{name:52s} {result["loss_change"]:+.4f} [{result["range"][0]:+.4f}, {result["range"][1]:+.4f}]'
              f'  right {result["right_before"]:.3f} -> {result["right_after"]:.3f}', flush=True)

    d, date = load_dated('win')
    x, y, season, games = d['x'], d['y'].astype(int), d['season'], d['game']
    every = range(len(mt.NAMES['win']))
    no_sp = [i for i in every if i not in set(drop_columns(mt.NAMES['win'], GROUPS['win']['starting pitchers']))]

    def logistic(fit_mask, idx, cols=tuple(every)):
        cols = list(cols)
        fit = mt.sample(fit_mask, mt.FIT_ROWS['win'])
        dense = mt.Dense('win', x[fit][:, cols])
        model = LogisticRegression(C=0.3, max_iter=300).fit(dense(x[fit][:, cols]), y[fit])
        return model.predict_proba(dense(x[idx][:, cols]))

    base = np.isin(season, (2023, 2024))
    for year in (2025, 2026):
        idx = np.flatnonzero(season == year)
        show(f'Winner without starting pitchers, {year}',
             paired(y[idx], games[idx], logistic(base, idx), logistic(base, idx, no_sp)))
    choose, check = split_dates(date.tolist())
    held = np.isin(date, list(choose | check))
    mixed = ~(held | (date >= FORWARD_FROM))
    for label, mask in (('held-back 2026 dates', np.isin(date, list(check)) & (season == 2026)),
                        ('late 2026', date >= FORWARD_FROM)):
        idx = np.flatnonzero(mask)
        show(f'Winner trained on random dates, {label}',
             paired(y[idx], games[idx], logistic(base, idx), logistic(mixed, idx)))

    d, date = load_dated('pitch')
    x, y, season, games = d['x'], d['y'].astype(int), d['season'], d['game']
    stop = mt.sample(season == 2025, 100_000, seed=1)
    val = np.flatnonzero(season == 2025)
    base = np.isin(season, (2023, 2024))

    def boosted(fit, rounds):
        return lgb.train(mt.lgb_params('pitch'), lgb.Dataset(x[fit], y[fit]), rounds,
                         valid_sets=[lgb.Dataset(x[stop], y[stop])],
                         callbacks=[lgb.early_stopping(20, verbose=False)])

    first = boosted(mt.sample(base, mt.FIT_ROWS['pitch']), 600)
    full = boosted(np.flatnonzero(base), 900)
    print(f'first round: {first.best_iteration} trees, all rows: {full.best_iteration} trees', flush=True)
    show('Next pitch trained on all rows, 2025', paired(y[val], games[val], first.predict(x[val]), full.predict(x[val])))
    show('Next pitch all rows but only 250 trees, 2025',
         paired(y[val], games[val], first.predict(x[val], num_iteration=250), full.predict(x[val], num_iteration=250)))
    with open(os.path.join(DATA, 'round2_confirm.json'), 'w') as f:
        json.dump(out, f, indent=1)


def load_dated(task):
    """The task's table and the date of every row."""
    d = mt.load(DATA, task)
    lookup = {}
    for s in range(2023, 2027):
        lookup.update(game_dates(s))
    keys = np.array(sorted(lookup))
    return d, np.array([lookup[k] for k in keys.tolist()])[np.searchsorted(keys, d['game'])]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument('--task', choices=sorted(mt.NAMES))
    what.add_argument('--confirm', action='store_true', help='check the promising changes')
    args = ap.parse_args()
    if args.confirm:
        return confirm()
    task = args.task
    names = list(mt.NAMES[task])
    d, date = load_dated(task)
    x, y, season = d['x'], d['y'].astype(int), d['season']
    val, test = np.flatnonzero(season == 2025), np.flatnonzero(season == 2026)
    out = {}

    def run(name, fit_mask, stop_mask, parts, rows=ROWS, weight=None, params=None, drop=(), post=None, rounds=500):
        keep = [i for i in range(len(names)) if i not in set(drop)]
        fit = mt.sample(fit_mask, rows) if rows else np.flatnonzero(fit_mask)
        stop = mt.sample(stop_mask, 100_000, seed=1)
        cfg = {**mt.lgb_params(task), 'learning_rate': 0.08, **(params or {})}
        booster = lgb.train(
            cfg, lgb.Dataset(x[fit][:, keep], y[fit], weight=None if weight is None else weight[fit]),
            rounds, valid_sets=[lgb.Dataset(x[stop][:, keep], y[stop])],
            callbacks=[lgb.early_stopping(20, verbose=False)])
        row = {'rounds': booster.best_iteration}
        for part, idx in parts.items():
            p = mt.as_matrix(task, booster.predict(x[idx][:, keep]))
            if post:
                p = post(x[idx], p, names)
            row[part] = mt.scores(task, y[idx], p)
        out[name] = row
        print(f'{name:40s} ' + '  '.join(f'{k} {v["log_loss"]:.4f}/{v["accuracy"]:.3f}'
                                         for k, v in row.items() if k != 'rounds')
              + f'  ({row["rounds"]} trees)', flush=True)
        return booster, keep

    base = np.isin(season, (2023, 2024))
    years = {'2025': val, '2026': test}
    booster, keep = run('Baseline: 2023-24', base, season == 2025, years)
    run('One season: 2024', season == 2024, season == 2025, years)
    run('Recent season counts double', base, season == 2025, years,
        weight=np.where(season == 2024, 2.0, 1.0))
    run('All rows', base, season == 2025, years, rows=None)
    run('Bigger trees', base, season == 2025, years, params={'num_leaves': 63})
    run('Smaller steps', base, season == 2025, years, params={'learning_rate': 0.04}, rounds=1000)
    if task == 'pitch':
        run('Rule out unthrown pitches', base, season == 2025, years, post=rule_out_unthrown)
    for label, patterns in GROUPS[task].items():
        run(f'Without {label}', base, season == 2025, years, drop=drop_columns(names, patterns))

    # Several periods: does the score hold from year to year?
    run('Period: fit 2023, score 2024', season == 2023, season == 2024, {'next': np.flatnonzero(season == 2024)})
    # The stopping rows must stay out of the fit, or it never stops.
    stopping = np.isin(date, list(split_dates(date.tolist())[0])) & (season == 2025)
    run('Period: fit 2023-25, score 2026', np.isin(season, (2023, 2024, 2025)) & ~stopping, stopping,
        {'next': test})

    # Random held-back dates, against a late-season stretch nothing trains on.
    choose, check = split_dates(date.tolist())
    in_choose, in_check = np.isin(date, list(choose)), np.isin(date, list(check))
    forward = date >= FORWARD_FROM
    parts = {'random': np.flatnonzero(in_check), 'late': np.flatnonzero(forward)}
    run('Random dates: 2023-26', ~(in_choose | in_check | forward), in_choose, parts)
    run('Same dates, baseline', base, season == 2025,
        {'random': np.flatnonzero(in_check & (season == 2026)), 'late': parts['late']})
    run('Random dates, 2026 part', ~(in_choose | in_check | forward), in_choose,
        {'random': np.flatnonzero(in_check & (season == 2026))})

    # Hard cases, from the baseline model on 2026.
    slices = {'All of 2026': test}
    month = np.array([s[5:7] for s in date[test].tolist()])
    slices['Early season (March-April)'] = test[np.isin(month, ('03', '04'))]
    if 'pitcher_sample' in names:
        column = x[test, names.index('pitcher_sample')]
        slices['Pitcher with little history'] = test[column < 200]
    if 'starter' in names:
        slices['Relievers'] = test[x[test, names.index('starter')] == 0]
    if 'batter_sample' in names:
        slices['Batter with little history'] = test[x[test, names.index('batter_sample')] < 100]
    hard = {}
    for label, idx in slices.items():
        hard[label] = dict(mt.scores(task, y[idx], mt.as_matrix(task, booster.predict(x[idx][:, keep]))),
                           rows=len(idx))
        print(f'{label:40s} {hard[label]["log_loss"]:.4f}/{hard[label]["accuracy"]:.3f}', flush=True)
    with open(os.path.join(DATA, f'round2_{task}.json'), 'w') as f:
        json.dump({'variants': out, 'hard_cases': hard}, f, indent=1)


if __name__ == '__main__':
    main()
