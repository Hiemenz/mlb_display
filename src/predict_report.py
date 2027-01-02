"""The "How we did" report: score the day's finished games.

Each finished game is replayed through the models pitch by pitch, a few games
per refresh, and the running totals kept in data/prediction_report.json. The
calls are the ones the models would have made, whether or not that game was on
screen. Each day's totals are also kept under 'history'. Player history stays as it was before the day, so nothing is scored with
knowledge of itself.
"""
import datetime

import predict
import predict_features as pf
from util import load_json_file, save_off_results

STATE = 'prediction_report'
FINAL_STATES = ('Final', 'Game Over', 'Completed Early')
NOT_PLAYED = ('Postponed', 'Cancelled', 'Suspended')
# Scoring one game takes a second or two on a Pi; don't hold up a refresh for a
# whole slate.
PER_REFRESH = 3


def _best(p):
    return max(range(len(p)), key=p.__getitem__)


def score_game(feed, bundle, records=None):
    """How the models did on one finished game, or None if out of scope.

    records: {team_id: (wins, losses)} for the postseason. Otherwise the feed's
    own records are used, less this game's result.
    """
    models, priors = bundle
    data = feed.get('gameData', {})
    kind = (data.get('game') or {}).get('type')
    if kind not in predict.MODEL_GAME_TYPES:
        return None
    state = pf.GameState(regular_season=kind == 'R')
    rows = list(pf.walk_game(feed, state))
    if not rows or state.away == state.home:
        return None
    home_won = int(state.home > state.away)

    game = {}
    for side, won in (('home', home_won), ('away', 1 - home_won)):
        team = data['teams'][side]
        record = team.get('record') or {}
        wins, losses = record.get('wins', 0), record.get('losses', 0)
        if records and team['id'] in records:
            wins, losses = records[team['id']]
        elif kind == 'R':
            wins, losses = max(0, wins - won), max(0, losses - (1 - won))
        game[f'{side}_strength'] = priors.team_strength(team['id'], wins, losses)
        game[f'{side}_sp'] = state.starters.get(side)

    tally = {'win': [0, 0], 'pitch': [0, 0], 'play': [0, 0], 'run': [0, 0.0, 0]}
    first = True
    scored = pf.scored_rest_of_half(rows, state.away, state.home)
    for (row_kind, s), run in zip(rows, scored):
        if row_kind == 'pitch':
            if s['pitch'] is not None:
                p = predict.probabilities(models['pitch'], pf.pitch_features(s, priors))
                tally['pitch'][0] += _best(p) == s['pitch']
                tally['pitch'][1] += 1
            continue
        if first:  # the pick made before first pitch
            p = predict.probabilities(models['win'], pf.win_features(s, priors, game))
            tally['win'] = [int(_best(p) == home_won), 1]
            first = False
        x = pf.play_features(s, priors)
        if s['play'] is not None:
            tally['play'][0] += _best(predict.probabilities(models['play'], x)) == s['play']
            tally['play'][1] += 1
        tally['run'][0] += run
        tally['run'][1] += predict.probabilities(models['run'], x)[1]
        tally['run'][2] += 1
    return tally


def tile(report):
    """What the tile draws, or None while there is nothing to report."""
    tally = report.get('tally') or {}
    if not tally.get('win', [0, 0])[1]:
        return None
    (won, games), scored = tally['win'], tally['run']
    boxes = [['Winners', f'{won}/{games}', 'pre-game']]
    for label, key in (('Next pitch', 'pitch'), ('At-bat', 'play')):
        right, calls = tally[key]
        boxes.append([label, f'{right / calls:.0%}' if calls else '-', f'{right}/{calls}'])
    n = scored[2]
    boxes.append(['Scoring', f'{scored[0] / n:.0%}' if n else '-',
                  f'said {scored[1] / n:.0%}' if n else ''])
    day = datetime.date.fromisoformat(report['date'])
    return {'date': f'{day:%a %b} {day.day}', 'boxes': boxes}


def update():
    """Score any newly finished games. Returns the report state."""
    bundle = predict.load_bundle()
    state = load_json_file(f'{STATE}.json') or {}
    games = (load_json_file('games.json') or {}).get('games', [])
    done = set(state.get('games', []))
    todo = [g['game_pk'] for g in games
            if g.get('detailed_state') in FINAL_STATES and g.get('game_pk') not in done]
    if not bundle or not todo:
        return state

    records = None
    for pk in todo[:PER_REFRESH]:
        feed = predict.fetch_live_feed(pk)
        data = feed.get('gameData', {})
        day = (data.get('datetime') or {}).get('officialDate', '')
        kind = (data.get('game') or {}).get('type')
        if records is None and kind in ('F', 'D', 'L', 'W'):
            records = predict._season_records(data['game'].get('season'))
        if day > state.get('date', ''):
            state = {'date': day, 'games': [], 'tally': {}, 'history': state.get('history', {})}
        tally = score_game(feed, bundle, records)
        # Remembered either way, so an unscorable game is not fetched forever.
        state.setdefault('games', []).append(pk)
        if tally and day == state.get('date'):
            totals = state.setdefault('tally', {})
            for key, values in tally.items():
                totals[key] = [a + b for a, b in zip(totals.get(key, [0] * len(values)), values)]
            # One entry per day, kept for good, to see how accuracy drifts.
            state.setdefault('history', {})[day] = totals
        save_off_results(state, STATE)
    return state


def for_slate(games):
    """The tile's contents once every game on this slate is over, else None."""
    if not games or any(g.get('detailed_state') not in FINAL_STATES + NOT_PLAYED for g in games):
        return None
    state = load_json_file(f'{STATE}.json') or {}
    finished = {g.get('game_pk') for g in games if g.get('detailed_state') in FINAL_STATES}
    if not finished or not finished <= set(state.get('games', [])):
        return None
    return tile(state)
