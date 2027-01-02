#!/usr/bin/env python3
"""Score data/predictions_log.jsonl against what happened, and say when to retrain.

Only finished games are scored. The log keeps the likeliest few choices, so this
reports how often the top pick was right and whether the run and win chances
match how often those things happened.

    uv run python scripts/ml_score_log.py
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))

import predict  # noqa: E402
import predict_features as pf  # noqa: E402
from game_detail_fetch import fetch_live_feed  # noqa: E402

# Top-pick accuracy on the 2026 test season (scripts/ml_train.py).
EXPECTED = {'pitch': 0.455, 'play': 0.334}
# Fewer calls than this and a bad stretch is just luck.
MIN_CALLS = 2000
SLACK = 0.03


def outcomes(feed):
    """{(pitcher_id, pitch_no): what happened after that call}, and who won."""
    state = pf.GameState()
    rows = list(pf.walk_game(feed, state))
    scored = pf.scored_rest_of_half(rows, state.away, state.home)
    out = {}
    for (kind, s), run in zip(rows, scored):
        if kind == 'pitch':
            out[(s['pitcher'], s['today_n'] + 1)] = {
                'pitch': None if s['pitch'] is None else predict.PITCH_LABELS[pf.PITCH_TYPES[s['pitch']]],
                'play': None if s['play'] is None else predict.PLAY_LABELS[pf.PLAY_TYPES[s['play']]],
                'run': run,
            }
    return out, int(state.home > state.away)


def score(calls, happened, home_won):
    """Running totals for one game: {name: [sum, count]}."""
    totals = {}

    def add(name, value):
        row = totals.setdefault(name, [0, 0])
        row[0] += value
        row[1] += 1

    # The winner is judged on the last pick made before first pitch: in-game
    # chances close in on the result and would flatter the model.
    pregame = [c for c in calls if 'pitch_no' not in c]
    if pregame:
        add('winner', int((pregame[-1]['home_win'] >= 0.5) == bool(home_won)))
    for call in calls:
        if 'pitch_no' not in call:
            continue
        actual = happened.get((call['pitcher_id'], call['pitch_no']))
        if not actual:
            continue
        for name in ('pitch', 'play'):
            if actual[name] is not None and call.get(name):
                add(name, int(call[name][0][0] == actual[name]))
        add('run_said', call['run'])
        add('run_happened', actual['run'])
        add('win_said', call['home_win'])
        add('win_happened', home_won)
    return totals


def report(totals):
    lines = []
    for name in ('pitch', 'play'):
        right, n = totals.get(name, [0, 0])
        if not n:
            continue
        rate = right / n
        note = ''
        if n >= MIN_CALLS and rate < EXPECTED[name] - SLACK:
            note = '  <- retrain: well below the test season'
        lines.append(f'{name}: {rate:.1%} right of {n:,} (test season {EXPECTED[name]:.1%}){note}')
    picked, games = totals.get('winner', [0, 0])
    if games:
        lines.insert(0, f'winner picked before the game: {picked} of {games}')
    for name in ('run', 'win'):
        said, n = totals.get(f'{name}_said', [0, 0])
        if n:
            lines.append(f'{name}: said {said / n:.1%} on average, '
                         f'happened {totals[f"{name}_happened"][0] / n:.1%}')
    return lines or ['Nothing to score yet.']


def main():  # pragma: no cover
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--log', default=predict.LOG_PATH)
    args = ap.parse_args()
    games = {}
    if os.path.exists(args.log):
        with open(args.log) as f:
            for line in f:
                call = json.loads(line)
                games.setdefault(call['game_pk'], []).append(call)
    totals = {}
    for game_pk, calls in games.items():
        feed = fetch_live_feed(game_pk)
        if feed['gameData']['status']['abstractGameState'] != 'Final':
            continue
        happened, home_won = outcomes(feed)
        for name, (value, n) in score(calls, happened, home_won).items():
            row = totals.setdefault(name, [0, 0])
            row[0] += value
            row[1] += n
    print('\n'.join(report(totals)))


if __name__ == '__main__':  # pragma: no cover
    main()
