"""Run the committed prediction models on a live game. Pure Python.

The models are trained elsewhere (scripts/ml_*.py) and committed under models/,
so the display only loads and evaluates them.

    uv run python src/predict.py 824458     # any gamePk, live or finished
"""
import gzip
import json
import math
import os
import sys
from functools import lru_cache

import requests

import predict_features as pf
from game_detail_fetch import fetch_live_feed
from util import LIVE_STATES, load_json_file, save_off_results

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_DIR = os.path.join(_ROOT, 'models')
LOG_PATH = os.path.join(_ROOT, 'data', 'predictions_log.jsonl')
MODEL_GAME_TYPES = ('R', 'F', 'D', 'L', 'W')
_PREGAME_STATES = ('Scheduled', 'Pre-Game', 'Warmup')

PITCH_LABELS = {'FF': '4-Seam', 'SI': 'Sinker', 'FC': 'Cutter', 'SL': 'Slider',
                'ST': 'Sweeper', 'CU': 'Curve', 'CH': 'Change', 'FS': 'Split'}
PLAY_LABELS = {'K': 'K', 'BB': 'Walk', '1B': 'Single', 'XBH': '2B/3B', 'HR': 'HR',
               'GO': 'Ground', 'AO': 'Fly'}


# ── model evaluation ──────────────────────────────────────────────────────

def _softmax(z):
    top = max(z)
    e = [math.exp(v - top) for v in z]
    total = sum(e)
    return [v / total for v in e]


def _tree_value(node, x):
    """node: a leaf value, or [feature, threshold, left, right]."""
    while isinstance(node, list):
        node = node[2] if x[node[0]] <= node[1] else node[3]
    return node


def _dense_output(model, x):
    """Logistic regression (one layer) or a ReLU network."""
    x = list(x)
    for column, size in model['one_hot']:
        x += [1.0 if x[column] == i else 0.0 for i in range(size)]
    v = [(a - m) / s for a, m, s in zip(x, model['mean'], model['scale'])]
    last = len(model['layers']) - 1
    for i, (weights, bias) in enumerate(model['layers']):
        v = [b + sum(w * a for w, a in zip(row, v)) for row, b in zip(weights, bias)]
        if i < last:
            v = [a if a > 0 else 0.0 for a in v]
    return v


def probabilities(model, x):
    """Class probabilities for one feature row. Binary models give [p0, p1]."""
    if model['kind'] == 'average':
        parts = [probabilities(part, x) for part in model['parts']]
        return [sum(column) / len(parts) for column in zip(*parts)]
    if model['kind'] == 'trees':
        raw = [0.0] * model['outputs']
        for i, tree in enumerate(model['trees']):
            raw[i % model['outputs']] += _tree_value(tree, x)
    else:
        raw = _dense_output(model, x)
    if len(raw) == 1:
        p = 1 / (1 + math.exp(-raw[0]))
        return [1 - p, p]
    return _softmax(raw)


@lru_cache(maxsize=2)
def load_bundle(model_dir=MODEL_DIR):
    """(models, priors) from the committed files, or None if they are missing."""
    try:
        with gzip.open(os.path.join(model_dir, 'models.json.gz'), 'rt') as f:
            models = json.load(f)
        with gzip.open(os.path.join(model_dir, 'priors.json.gz'), 'rt') as f:
            priors = pf.Priors(json.load(f))
    except (OSError, ValueError) as e:
        print(f'Predictions: no usable model in {model_dir}: {e}')
        return None
    return models, priors


# ── one game ──────────────────────────────────────────────────────────────

def _season_records(season):
    """{team_id: (wins, losses)} for the regular season."""
    r = requests.get('https://statsapi.mlb.com/api/v1/standings',
                     params={'leagueId': '103,104', 'season': season}, timeout=10)
    r.raise_for_status()
    return {t['team']['id']: (t['wins'], t['losses'])
            for division in r.json().get('records', []) for t in division['teamRecords']}


def _top(labels, names, probs, n=4):
    ranked = sorted(zip(labels, probs), key=lambda kv: -kv[1])
    return [[names[k], round(p, 3)] for k, p in ranked[:n]]


def _short_name(people, player_id):
    person = people.get(f'ID{player_id}') or {}
    return person.get('useLastName') or person.get('lastName') or ''


def predict_feed(feed, bundle, records=None):
    """Predictions for a live or not-yet-started game, or None if out of scope.

    records: {team_id: (wins, losses)} overriding the feed's own, needed in the
    postseason when the feed only carries the series record.
    """
    models, priors = bundle
    data = feed.get('gameData', {})
    if (data.get('game') or {}).get('type') not in MODEL_GAME_TYPES:
        return None
    if (data.get('status') or {}).get('abstractGameState') == 'Final':
        return None

    teams = data['teams']
    game = {}
    for side in ('home', 'away'):
        team = teams[side]
        record = team.get('record') or {}
        wins, losses = (records or {}).get(team['id'], (record.get('wins', 0),
                                                        record.get('losses', 0)))
        game[f'{side}_strength'] = priors.team_strength(team['id'], wins, losses)

    state = pf.GameState()
    for _ in pf.walk_game(feed, state):
        pass
    probables = data.get('probablePitchers') or {}
    for side in ('home', 'away'):
        game[f'{side}_sp'] = state.starters.get(side) or (probables.get(side) or {}).get('id')

    snap = pf.next_snapshot(feed)
    situation = snap or pf.half_break_snapshot(feed)
    home_win = probabilities(models['win'], pf.win_features(situation, priors, game))[1]
    out = {'away': teams['away'].get('abbreviation', ''),
           'home': teams['home'].get('abbreviation', ''),
           'home_win': round(home_win, 3), 'run': None, 'pitch': [], 'play': []}
    if snap is None:
        live = (data.get('status') or {}).get('abstractGameState') == 'Live'
        out['note'] = 'Between innings' if live else 'Before first pitch'
        return out

    people = data.get('players') or {}
    play_row = pf.play_features(snap, priors)
    out.update(
        # Names the pitch this is for, so the log can be scored against the feed.
        pitcher_id=snap['pitcher'], batter_id=snap['batter'], pitch_no=snap['today_n'] + 1,
        inning=snap['inning'], top=snap['top'],
        run=round(probabilities(models['run'], play_row)[1], 3),
        batting=out['away' if snap['top'] else 'home'],
        batter=_short_name(people, snap['batter']),
        pitcher=_short_name(people, snap['pitcher']),
        balls=snap['balls'], strikes=snap['strikes'],
        pitch=_top(pf.PITCH_TYPES, PITCH_LABELS,
                   probabilities(models['pitch'], pf.pitch_features(snap, priors))),
        play=_top(pf.PLAY_TYPES, PLAY_LABELS,
                  probabilities(models['play'], play_row)))
    return out


# ── the display's refresh step ────────────────────────────────────────────

def choose_game(games, abbr_map, primary):
    """The game worth predicting: the primary team's if it is live or coming up,
    otherwise the live game furthest along."""
    live = [g for g in games if g.get('detailed_state') in LIVE_STATES]

    def involves_primary(g):
        return primary in (abbr_map.get(str(g.get('away_team_id'))),
                           abbr_map.get(str(g.get('home_team_id'))))

    for pool in (live, [g for g in games if g.get('detailed_state') in _PREGAME_STATES]):
        for g in pool:
            if involves_primary(g):
                return g
    if live:
        return max(live, key=lambda g: g.get('current_inning') or 0)
    return None


def log_prediction(result):
    """Keep each pre-game pick and each call that names a pitch, to check later.

    A refresh that finds the same pitch still pending writes nothing.
    """
    if 'pitch_no' not in result and result.get('note') != 'Before first pitch':
        return
    line = json.dumps(result, separators=(',', ':'))
    try:
        with open(LOG_PATH, 'rb') as f:
            f.seek(max(0, os.path.getsize(LOG_PATH) - 4096))
            if f.read().splitlines()[-1:] == [line.encode()]:
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    with open(LOG_PATH, 'a') as f:
        f.write(line + '\n')


def update(config):
    """Write data/predictions.json for the chosen game; {} when there is none."""
    result = {}
    bundle = load_bundle()
    game = choose_game((load_json_file('games.json') or {}).get('games', []),
                       (load_json_file('teams.json') or {}).get('team_abbreviation', {}),
                       config.get('primary', ''))
    if bundle and game:
        feed = fetch_live_feed(game['game_pk'])
        kind = (feed.get('gameData', {}).get('game') or {})
        records = None
        if kind.get('type') in ('F', 'D', 'L', 'W'):
            records = _season_records(kind.get('season'))
        result = predict_feed(feed, bundle, records) or {}
        if result:
            result['game_pk'] = game['game_pk']
    save_off_results(result, 'predictions')
    log_prediction(result)
    return result


def main():  # pragma: no cover
    bundle = load_bundle()
    if not bundle:
        sys.exit(1)
    print(json.dumps(predict_feed(fetch_live_feed(int(sys.argv[1])), bundle), indent=2))


if __name__ == '__main__':  # pragma: no cover
    main()
