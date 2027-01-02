"""Tests for the prediction models: features, runtime, tile and grid placement."""
import copy
import gzip
import json
from unittest.mock import patch

import pytest
from PIL import Image

import generate_image
import image_grid
import image_prediction
import main as main_mod
import predict
import predict_features as pf
import predict_report

FF, SL = pf.PITCH_TYPES.index('FF'), pf.PITCH_TYPES.index('SL')


def _pitch(code, balls, strikes, outs=0):
    return {'isPitch': True, 'details': {'type': {'code': code}},
            'count': {'balls': balls, 'strikes': strikes, 'outs': outs}}


def _play(batter, events, event_type=None, event='', top=True, inning=1, outs=0,
          runners=(), score=(0, 0), pitcher=50, bat_side='R'):
    return {
        'result': {'eventType': event_type, 'event': event,
                   'awayScore': score[0], 'homeScore': score[1]},
        'about': {'inning': inning, 'isTopInning': top, 'isComplete': event_type is not None},
        'count': {'outs': outs},
        'matchup': {'batter': {'id': batter}, 'pitcher': {'id': pitcher},
                    'batSide': {'code': bat_side}, 'pitchHand': {'code': 'R'}},
        'playEvents': events, 'runners': list(runners),
    }


def _move(start, end, out=False, index=None):
    r = {'movement': {'start': start, 'end': end, 'isOut': out}}
    if index is not None:
        r['details'] = {'playIndex': index}
    return r


def _feed(plays, game_type='R', status='Live', linescore=None, current=None):
    return {
        'gameData': {
            'game': {'type': game_type, 'season': '2026'},
            'status': {'abstractGameState': status},
            'teams': {'away': {'id': 1, 'abbreviation': 'AWY', 'record': {'wins': 5, 'losses': 5}},
                      'home': {'id': 2, 'abbreviation': 'HOM', 'record': {'wins': 9, 'losses': 1}}},
            'probablePitchers': {'away': {'id': 60}, 'home': {'id': 50}},
            'players': {'ID10': {'useLastName': 'Leadoff', 'batSide': {'code': 'S'}},
                        'ID11': {'lastName': 'Second', 'batSide': {'code': 'L'}},
                        'ID50': {'pitchHand': {'code': 'R'}}},
        },
        'liveData': {'plays': {'allPlays': plays,
                               'currentPlay': current if current is not None
                               else (plays[-1] if plays else {})},
                     'linescore': linescore or {}},
    }


# A walk, a steal mid at-bat, then an at-bat still in progress.
WALK = _play(10, [_pitch('FF', 1, 0), _pitch('SL', 4, 0)], 'walk', 'Walk',
             runners=[_move(None, '1B', index=1)])
STEAL = _play(11, [_pitch('FF', 0, 1), {'isPitch': False, 'count': {'balls': 0, 'strikes': 1}},
                   _pitch('EP', 1, 1)],
              runners=[_move('1B', '2B', index=1)])


class TestFeatures:
    def test_classes(self):
        assert pf.pitch_class('KC') == pf.PITCH_TYPES.index('CU')
        assert pf.pitch_class('KN') is None
        assert pf.play_class('field_out', 'Flyout') == pf.PLAY_TYPES.index('AO')
        assert pf.play_class('field_out', 'Groundout') == pf.PLAY_TYPES.index('GO')
        assert pf.play_class('caught_stealing_2b', 'Caught Stealing') is None
        assert [pf.count_group(*c) for c in ((0, 1), (1, 1), (2, 1), (3, 2))] == [0, 1, 2, 3]

    def test_rows_only_see_the_past(self):
        rows = list(pf.walk_game(_feed([WALK, STEAL])))
        assert [k for k, _ in rows] == ['pa', 'pitch', 'pitch', 'pa', 'pitch', 'pitch']
        second = rows[2][1]
        assert (second['balls'], second['strikes'], second['today_n']) == (1, 0, 1)
        assert second['prev1'] == FF and second['today_mix'][SL] == 0
        # Batter 11 faces a runner on first; after the steal he is on second.
        assert rows[3][1]['bases'] == 1 and rows[3][1]['today_bf'] == 1
        assert rows[5][1]['bases'] == 2 and rows[5][1]['pitch'] is None

    def test_half_inning_resets_and_extra_inning_runner(self):
        single = _play(10, [_pitch('FF', 0, 0)], 'single', 'Single', inning=9, outs=2,
                       runners=[_move(None, '1B')], score=(1, 0))
        extra = _play(12, [_pitch('FF', 0, 0)], inning=10, top=False, bat_side='S')
        no_pitch = _play(13, [], 'intent_walk', 'Intent Walk', inning=10, top=False)
        rows = list(pf.walk_game(_feed([single, {'matchup': {}}, extra, no_pitch])))
        last = rows[-1][1]
        assert (last['bases'], last['outs'], last['away']) == (2, 0, 1)
        assert last['bats'] == 'L'   # switch hitter against a right-hander

    def test_scored_rest_of_half(self):
        homer = _play(11, [_pitch('FF', 0, 0)], 'home_run', 'Home Run', score=(2, 0))
        out = _play(12, [_pitch('FF', 0, 0)], 'strikeout', 'Strikeout', score=(2, 0))
        bottom = _play(13, [_pitch('FF', 0, 0)], 'strikeout', 'Strikeout', top=False,
                       score=(2, 0))
        state = pf.GameState()
        rows = list(pf.walk_game(_feed([homer, out, bottom]), state))
        # 'pa' and 'pitch' rows for each: only those before the homer count.
        assert pf.scored_rest_of_half(rows, state.away, state.home) == [1, 1, 0, 0, 0, 0]

    def test_next_snapshot_mid_at_bat(self):
        snap = pf.next_snapshot(_feed([WALK, STEAL]))
        assert (snap['batter'], snap['balls'], snap['strikes'], snap['bases']) == (11, 1, 1, 2)
        assert snap['prev1'] == FF and snap['today_n'] == 4

    def test_next_snapshot_after_at_bat_uses_linescore(self):
        linescore = {'inningState': 'Top', 'currentInning': 1,
                     'offense': {'batter': {'id': 11}}, 'defense': {'pitcher': {'id': 50}}}
        snap = pf.next_snapshot(_feed([WALK], linescore=linescore))
        assert (snap['batter'], snap['bats'], snap['balls'], snap['bases']) == (11, 'L', 0, 1)

    def test_no_next_pitch_between_innings_or_before_start(self):
        third_out = _play(10, [_pitch('FF', 0, 0, outs=3)], 'strikeout', 'Strikeout', outs=3)
        assert pf.next_snapshot(_feed([third_out], linescore={'inningState': 'Middle'})) is None
        assert pf.next_snapshot(_feed([])) is None
        assert pf.next_snapshot(_feed([WALK], linescore={'inningState': 'Top'})) is None
        same = {'inningState': 'Top', 'offense': {'batter': {'id': 10}},
                'defense': {'pitcher': {'id': 50}}}
        assert pf.next_snapshot(_feed([WALK], linescore=same)) is None
        after = pf.half_break_snapshot(_feed([third_out]))
        assert (after['inning'], after['top'], after['outs']) == (1, False, 0)

    def test_priors_round_trip_and_decay(self):
        priors = pf.Priors()
        for kind, s in pf.walk_game(_feed([WALK, STEAL])):
            priors.add(kind, s)
        priors = pf.Priors(json.loads(json.dumps(priors.to_dict())))
        assert priors.p_mix['50'][FF] == 2 and priors.p_play['50'][1] == 1
        priors.decay(0.5)
        assert priors.p_mix['50'][FF] == 1
        priors.decay(0.1)
        assert priors.p_mix == {}

    def test_feature_widths_and_team_strength(self):
        priors = pf.Priors({'team_prior': {'2': 0.6}})
        snap = pf.next_snapshot(_feed([WALK, STEAL]))
        assert len(pf.pitch_features(snap, priors)) == len(pf.PITCH_FEATURES)
        assert len(pf.play_features(snap, priors)) == len(pf.PLAY_FEATURES)
        game = {'home_strength': 0.5, 'away_strength': 0.5, 'home_sp': 50, 'away_sp': None}
        for inning, top in ((3, True), (3, False), (11, True), (11, False)):
            row = pf.win_features(dict(snap, inning=inning, top=top), priors, game)
            assert len(row) == len(pf.WIN_FEATURES)
        assert priors.team_strength(2, 0, 0) == pytest.approx(0.6)


def _toy_models():
    """Win: a tree on the home lead. Pitch and play: one linear layer."""
    def linear(width, classes, favourite, one_hot=()):
        n = width + sum(size for _, size in one_hot)
        return {'kind': 'dense', 'one_hot': list(one_hot), 'mean': [0] * n, 'scale': [1] * n,
                'layers': [[[[0] * n for _ in range(classes)],
                            [2 if i == favourite else 0 for i in range(classes)]]]}

    return {
        'win': {'kind': 'trees', 'outputs': 1, 'trees': [[0, 0.5, -1.0, 1.0]]},
        'pitch': linear(len(pf.PITCH_FEATURES), pf.N_PITCH, SL, [(12, pf.N_PITCH)]),
        'play': linear(len(pf.PLAY_FEATURES), pf.N_PLAY, 0),
        'run': {'kind': 'trees', 'outputs': 1, 'trees': [-1.0]},
    }


BUNDLE = (_toy_models(), pf.Priors())


class TestRuntime:
    @pytest.fixture(autouse=True)
    def _log_to_tmp(self, tmp_path, monkeypatch):
        monkeypatch.setattr(predict, 'LOG_PATH', str(tmp_path / 'data' / 'log.jsonl'))

    def test_log_keeps_each_pitch_once(self):
        predict.log_prediction({})
        for number in (1, 1, 2):
            predict.log_prediction({'game_pk': 7, 'pitch_no': number})
        with open(predict.LOG_PATH) as f:
            assert [json.loads(x)['pitch_no'] for x in f] == [1, 2]

    def test_average_of_two_models(self):
        parts = [{'kind': 'trees', 'outputs': 2, 'trees': [1.0, 0.0]},
                 {'kind': 'trees', 'outputs': 2, 'trees': [0.0, 1.0]}]
        assert predict.probabilities({'kind': 'average', 'parts': parts}, [0]) == pytest.approx([0.5, 0.5])

    def test_model_kinds(self):
        assert predict.probabilities(BUNDLE[0]['win'], [1]) == pytest.approx([0.269, 0.731], 0.01)
        relu = {'kind': 'dense', 'one_hot': [], 'mean': [0], 'scale': [1],
                'layers': [[[[1], [-1]], [0, 0]], [[[1, 0], [0, 1]], [0, 0]]]}
        assert predict.probabilities(relu, [2])[0] > predict.probabilities(relu, [2])[1]
        multi = {'kind': 'trees', 'outputs': 2, 'trees': [1.0, 0.0]}
        assert predict.probabilities(multi, [])[0] == pytest.approx(0.731, 0.01)

    def test_live_prediction(self):
        out = predict.predict_feed(_feed([WALK, STEAL]), BUNDLE)
        assert out['batter'] == 'Second' and (out['balls'], out['strikes']) == (1, 1)
        assert out['pitch'][0][0] == 'Slider' and out['play'][0][0] == 'K'
        assert len(out['pitch']) == 4 and 0 < out['home_win'] < 1
        assert out['batting'] == 'AWY' and out['run'] == pytest.approx(0.269)

    def test_pregame_and_break_show_only_the_winner(self):
        pre = predict.predict_feed(_feed([], status='Preview'), BUNDLE, {1: (1, 1), 2: (2, 0)})
        assert pre['pitch'] == [] and pre['note'] == 'Before first pitch'
        third_out = _play(10, [_pitch('FF', 0, 0, outs=3)], 'strikeout', 'Strikeout', outs=3)
        assert predict.predict_feed(_feed([third_out]), BUNDLE)['note'] == 'Between innings'

    def test_out_of_scope(self):
        assert predict.predict_feed(_feed([], status='Final'), BUNDLE) is None
        assert predict.predict_feed(_feed([], game_type='S'), BUNDLE) is None

    def test_load_bundle(self, tmp_path):
        assert predict.load_bundle(str(tmp_path)) is None
        for name, data in (('models', {'a': 1}), ('priors', pf.Priors().to_dict())):
            with gzip.open(tmp_path / f'{name}.json.gz', 'wt') as f:
                json.dump(data, f)
        predict.load_bundle.cache_clear()
        assert predict.load_bundle(str(tmp_path))[0] == {'a': 1}

    def test_committed_models_run(self):
        predict.load_bundle.cache_clear()
        bundle = predict.load_bundle()
        out = predict.predict_feed(_feed([WALK, STEAL]), bundle)
        for key in ('pitch', 'play'):
            assert sum(p for _, p in out[key]) <= 1.001
        assert 0 < out['home_win'] < 1 and 0 < out['run'] < 1

    def test_choose_game(self):
        def g(pk, away, state, inning=0):
            return {'game_pk': pk, 'away_team_id': away, 'home_team_id': 99,
                    'detailed_state': state, 'current_inning': inning}
        abbrs = {'147': 'NYY'}
        games = [g(1, 1, 'In Progress', 3), g(2, 2, 'In Progress', 7), g(3, 147, 'Scheduled')]
        assert predict.choose_game(games, abbrs, 'NYY')['game_pk'] == 3
        assert predict.choose_game(games, abbrs, 'BOS')['game_pk'] == 2
        games.append(g(4, 147, 'In Progress', 1))
        assert predict.choose_game(games, abbrs, 'NYY')['game_pk'] == 4
        assert predict.choose_game([g(5, 1, 'Final')], abbrs, 'NYY') is None

    @pytest.mark.parametrize('game_type', ['R', 'W'])
    def test_update_saves_the_prediction(self, game_type):
        saved = {}
        files = {'games.json': {'games': [{'game_pk': 7, 'detailed_state': 'In Progress'}]},
                 'teams.json': {}}
        with patch.object(predict, 'load_bundle', return_value=BUNDLE), \
             patch.object(predict, 'load_json_file', side_effect=files.get), \
             patch.object(predict, 'save_off_results',
                          side_effect=lambda d, n: saved.update({n: d})), \
             patch.object(predict, '_season_records', return_value={}) as records, \
             patch.object(predict, 'fetch_live_feed',
                          return_value=_feed([WALK, STEAL], game_type)):
            predict.update({})
        assert saved['predictions']['game_pk'] == 7
        assert records.called == (game_type == 'W')

    def test_update_without_a_game_clears(self):
        with patch.object(predict, 'load_bundle', return_value=BUNDLE), \
             patch.object(predict, 'load_json_file', return_value={}), \
             patch.object(predict, 'save_off_results') as save:
            assert predict.update({}) == {}
        save.assert_called_once_with({}, 'predictions')

    def test_season_records(self):
        body = {'records': [{'teamRecords': [{'team': {'id': 5}, 'wins': 90, 'losses': 72}]}]}
        with patch.object(predict.requests, 'get') as get:
            get.return_value.json.return_value = body
            assert predict._season_records('2026') == {5: (90, 72)}

    def test_main_refresh(self):
        with patch.object(main_mod, 'update_predictions') as update:
            main_mod._refresh_predictions({'show_prediction_panel': False}, 'mlb')
            main_mod._refresh_predictions({'show_prediction_panel': True}, 'aaa')
            assert not update.called
            main_mod._refresh_predictions({'show_prediction_panel': True}, 'mlb')
            assert update.call_count == 1
        with patch.object(main_mod, 'update_predictions', side_effect=ValueError('boom')), \
             patch.object(main_mod, 'save_off_results') as save:
            main_mod._refresh_predictions({'show_prediction_panel': True}, 'mlb')
        save.assert_called_once_with({}, 'predictions')


PREDICTION = {'game_pk': 0, 'away': 'BOS', 'home': 'NYY', 'home_win': 0.64,
              'batter': 'Longnamedbatterson', 'balls': 3, 'strikes': 2,
              'run': 0.27, 'batting': 'BOS',
              'pitch': [['4-Seam', 0.4], ['Sweeper', 0.3], ['Change', 0.2], ['Curve', 0.1]],
              'play': [['Ground', 0.25], ['K', 0.2], ['2B/3B', 0.05], ['Fly', 0.999]]}
CONFIG = {'show_prediction_panel': True, 'primary': 'NYY', 'use_team_logos': False}
TEAMS = {'team_abbreviation': {'147': 'NYY', '111': 'BOS'}}


def _game(pk, state='In Progress'):
    return {'game_pk': pk, 'detailed_state': state, 'away_team_id': 111 + pk,
            'home_team_id': 200 + pk, 'current_inning': 4}


def _files(prediction=PREDICTION, old_tile=None):
    data = {'predictions.json': prediction, 'old_prediction_state.json': old_tile or {}}
    return lambda name: copy.deepcopy(data.get(name, {}))


class TestTileAndGrid:
    @pytest.mark.parametrize('extra', [{}, {'pitch': [], 'run': None, 'note': 'Between innings'}])
    def test_tile_stays_inside_its_cell(self, extra):
        img = Image.new('1', (300, 300), 255)
        image_prediction.draw_prediction_cell(img, 50, 50, dict(PREDICTION, **extra))
        box = img.point(lambda p: 255 - p).getbbox()
        assert box[0] >= 50 and box[1] >= 50 and box[2] <= 185 and box[3] <= 180

    def test_prediction_only_counts_for_a_game_on_the_slate(self):
        with patch.object(image_grid, 'load_json_file', side_effect=_files()):
            assert image_grid.prediction_for([_game(0)], CONFIG)
            assert image_grid.prediction_for([_game(1)], CONFIG) is None
            assert image_grid.prediction_for([_game(0, 'Final')], CONFIG) is None
            assert image_grid.prediction_for([_game(0)], {}) is None
        with patch.object(image_grid, 'load_json_file', return_value={}):
            assert image_grid.prediction_for([_game(0)], CONFIG) is None

    def test_full_slate_bumps_a_finished_game(self):
        games = [_game(i) for i in range(15)]
        games[9]['detailed_state'] = 'Final'
        with patch.object(image_grid, 'load_json_file', side_effect=_files()):
            ordered, slots = image_grid.compute_grid_layout(games, TEAMS, CONFIG)
        shown = [g['game_pk'] for g in ordered[:len(slots)]]
        assert len(image_grid._free_grid_slots(slots)) == 1
        assert 9 not in shown and 0 in shown

    def test_nothing_to_bump(self):
        games = [_game(i) for i in range(15)]
        for g in games:
            g['away_team_id'] = 147
        with patch.object(image_grid, 'load_json_file', side_effect=_files()):
            _, slots = image_grid.compute_grid_layout(games, TEAMS, CONFIG)
        assert image_grid._free_grid_slots(slots) == []

    def test_grid_draws_the_tile(self):
        with patch.object(image_grid, 'load_yaml_file', return_value=CONFIG), \
             patch.object(image_grid, 'load_json_file', side_effect=_files()), \
             patch.object(image_prediction, 'draw_prediction_cell') as draw:
            image_grid.draw_out_of_town_score_board(
                Image.new('1', (800, 480), 255), [_game(0, 'Scheduled')], TEAMS)
        assert draw.call_args.args[1:3] == (182, 30)

    def test_changed_tile_gets_a_partial_refresh_region(self):
        old = {'rect': [480, 330, 152, 150], 'data': {}}
        saved = {}
        with patch.object(generate_image, 'load_json_file', side_effect=_files(old_tile=old)), \
             patch.object(image_grid, 'load_json_file', side_effect=_files()), \
             patch.object(generate_image, 'save_off_results',
                          side_effect=lambda d, n: saved.update({n: d})):
            regions, _ = generate_image._compute_grid_changed_regions(
                [_game(0)], [('normal', 0, 0)], set(), False, [], False, None, False,
                [_game(0)], CONFIG, 'mlb')
        assert (176, 30, 152, 150) in regions and (480, 330, 152, 150) in regions
        assert saved['old_prediction_state']['data'] == PREDICTION


def test_score_log():
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'scripts'))
    import ml_score_log as sl

    homer = _play(11, [_pitch('FF', 0, 0)], 'home_run', 'Home Run', score=(1, 0))
    happened, home_won = sl.outcomes(_feed([homer]))
    call = {'pitcher_id': 50, 'pitch_no': 1, 'pitch': [['4-Seam', 0.4]], 'play': [['K', 0.3]],
            'run': 0.25, 'home_win': 0.5}
    totals = sl.score([call, dict(call, pitch_no=9)], happened, home_won)
    assert totals['pitch'] == [1, 1] and totals['play'] == [0, 1]
    assert 'winner' not in totals
    picked = sl.score([{'home_win': 0.7, 'note': 'Before first pitch'}, call], happened, home_won)
    assert picked['winner'] == [0, 1] and sl.report(picked)[0].endswith('0 of 1')
    assert totals['run_happened'] == [1, 1] and totals['win_happened'] == [0, 1]
    assert any('run: said 25.0%' in line for line in sl.report(totals))
    assert 'retrain' in sl.report({'pitch': [600, 2000]})[0]
    assert sl.report({}) == ['Nothing to score yet.']


def _report_feed(pk=1, kind='R', day='2026-09-26'):
    """A finished one-pitch game the home team wins 1-0."""
    play = {
        'about': {'inning': 1, 'isTopInning': False, 'isComplete': True},
        'matchup': {'batter': {'id': 2}, 'pitcher': {'id': 3},
                    'batSide': {'code': 'R'}, 'pitchHand': {'code': 'R'}},
        'result': {'eventType': 'home_run', 'awayScore': 0, 'homeScore': 1},
        'count': {'outs': 0},
        'playEvents': [{'isPitch': True, 'details': {'type': {'code': 'FF'}},
                        'count': {'balls': 0, 'strikes': 0, 'outs': 0}}],
    }
    team = {'record': {'wins': 1, 'losses': 1}}
    return {'gamePk': pk,
            'gameData': {'game': {'type': kind, 'season': '2026'},
                         'datetime': {'officialDate': day},
                         'teams': {'home': dict(team, id=10), 'away': dict(team, id=11)}},
            'liveData': {'plays': {'allPlays': [play]}}}


class TestReport:
    def test_score_game(self):
        tally = predict_report.score_game(_report_feed(), BUNDLE)
        assert tally['win'][1] == tally['pitch'][1] == tally['play'][1] == 1
        assert tally['run'][0] == 1 and tally['run'][2] == 1

    def test_score_game_out_of_scope_or_unplayed(self):
        assert predict_report.score_game(_report_feed(kind='A'), BUNDLE) is None
        empty = _report_feed()
        empty['liveData']['plays']['allPlays'] = []
        assert predict_report.score_game(empty, BUNDLE) is None

    def test_tile(self):
        assert predict_report.tile({}) is None
        tally = {'win': [1, 2], 'pitch': [1, 4], 'play': [0, 0], 'run': [0, 0.0, 0]}
        out = predict_report.tile({'date': '2026-09-06', 'tally': tally})
        assert out['date'] == 'Sun Sep 6'
        assert [b[1] for b in out['boxes']] == ['1/2', '25%', '-', '-']

    def test_update_then_tile_for_slate(self):
        files = {'games.json': {'games': [{'game_pk': 1, 'detailed_state': 'Final'},
                                          {'game_pk': 2, 'detailed_state': 'Postponed'}]}}

        def load(name):
            return files.get(name, {})

        def save(data, name):
            files[f'{name}.json'] = data

        with patch.object(predict_report, 'load_json_file', side_effect=load), \
                patch.object(predict_report, 'save_off_results', side_effect=save), \
                patch.object(predict, 'load_bundle', return_value=BUNDLE), \
                patch.object(predict, 'fetch_live_feed', return_value=_report_feed()) as fetch:
            slate = files['games.json']['games']
            assert predict_report.for_slate(slate) is None  # not scored yet
            state = predict_report.update()
            assert state['history']['2026-09-26']['win'][1] == 1
            assert predict_report.for_slate(slate)['boxes'][0][0] == 'Winners'
            assert predict_report.for_slate(slate + [{'game_pk': 3, 'detailed_state': 'In Progress'}]) is None
            predict_report.update()
            assert fetch.call_count == 1  # each game is scored once

    def test_new_day_keeps_history_and_postseason_uses_standings(self):
        files = {'games.json': {'games': [{'game_pk': 5, 'detailed_state': 'Final'}]},
                 'prediction_report.json': {'date': '2026-09-01', 'games': [4],
                                            'history': {'2026-09-01': {}}}}
        with patch.object(predict_report, 'load_json_file', side_effect=lambda n: files.get(n, {})), \
                patch.object(predict_report, 'save_off_results'), \
                patch.object(predict, 'load_bundle', return_value=BUNDLE), \
                patch.object(predict, '_season_records', return_value={10: (90, 72)}) as standings, \
                patch.object(predict, 'fetch_live_feed', return_value=_report_feed(5, 'W', '2026-10-30')):
            state = predict_report.update()
        standings.assert_called_once_with('2026')
        assert state['games'] == [5]
        assert sorted(state['history']) == ['2026-09-01', '2026-10-30']

    def test_tile_draws(self):
        from image_prediction import draw_prediction_cell
        img = Image.new('1', (150, 150), 255)
        draw_prediction_cell(img, 0, 0, {'date': 'Sat Sep 26', 'boxes': [['Winners', '1/2', 'pre-game']]})
        assert img.getbbox()
