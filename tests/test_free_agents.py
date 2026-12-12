"""Tests for fetch_free_agents and image_free_agents."""
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

import fetch_free_agents as ffa
import image_free_agents as ifa

TODAY = datetime(2026, 11, 19)


def _resp(code=200, data=None):
    m = MagicMock()
    m.status_code = code
    m.json.return_value = data or {}
    return m


def _tx(pid=1, name='A Player', desc='Seattle Mariners signed free agent 1B A Player.',
        code='SFA', date='2026-11-18', to_id=136):
    return {'typeCode': code, 'description': desc, 'date': date,
            'person': {'id': pid, 'fullName': name},
            'toTeam': {'id': to_id, 'name': 'Seattle Mariners'}}


def _person(debut='2019-04-29', team=(116, 'Detroit Tigers'), sport=1):
    splits = [{'season': '2026', 'sport': {'id': sport}},
              {'season': '2026', 'sport': {'id': sport}, 'team': {'id': team[0], 'name': team[1]}}]
    return {'mlbDebutDate': debut, 'primaryPosition': {'abbreviation': '1B'},
            'stats': [{'splits': splits}]}


def test_parse_terms():
    assert ffa._parse_terms('signed to a 5-year, $120 million deal') == '5 yr / $120M'
    assert ffa._parse_terms('agreed to a one-year contract') == '1 yr'
    assert ffa._parse_terms('$2 billion') == '$2B'
    assert ffa._parse_terms('signed free agent 1B A Player.') is None
    assert ffa._parse_terms(None) is None


def test_major_league_filter():
    assert ffa._is_major_league_signing(_tx())
    assert not ffa._is_major_league_signing(_tx(desc='signed to a minor league contract.'))
    assert not ffa._is_major_league_signing(_tx(code='TR'))


@pytest.fixture(autouse=True)
def _no_news_feed(monkeypatch):
    """Never hit the real terms feed; tests that want articles patch _fetch_news themselves."""
    monkeypatch.setattr(ffa, '_fetch_news', lambda url=None: [])


def test_parse_terms_understands_mlbtr_mm_notation():
    assert ffa._parse_terms('a three-year, $52.5MM contract') == '3 yr / $52.5M'


def test_parse_news_terms_takes_first_pair_and_ignores_lone_figures():
    body = ('The Twins signed him to a two-year contract that will reportedly guarantee him $55MM. '
            'He earned $12.5MM last year on a one-year, $12.5MM deal.')
    assert ffa._parse_news_terms(body) == '2 yr / $55M'
    assert ffa._parse_news_terms('He made $12.5MM last season.') is None
    assert ffa._parse_news_terms(None) is None


NEWS = [
    {'title': 'Rockies Re-Sign A Guy To Minor League Deal', 'body': 'a one-year, $1MM deal'},
    {'title': 'Tigers Acquire A Player', 'body': 'a one-year, $1MM deal'},
    {'title': 'Yankees Sign Gléyber Torres', 'body': 'agreed to a five-year, $120MM contract.'},
]


def test_lookup_terms_uses_news_when_description_has_none():
    assert ffa._lookup_terms('Gleyber Torres', 'signed as free agent', NEWS) == '5 yr / $120M'
    assert ffa._lookup_terms('Someone Else', 'signed as free agent', NEWS) is None
    assert ffa._lookup_terms('A Guy', '', NEWS) is None          # minor-league article skipped
    assert ffa._lookup_terms('A Player', '', NEWS) is None       # trade article skipped
    assert ffa._lookup_terms('Someone Else', 'a one-year contract', NEWS) == '1 yr'
    assert ffa._lookup_terms('Gleyber Torres', 'a 2-year, $4 million deal', NEWS) == '2 yr / $4M'


def test_fetch_news_parses_feed_and_survives_failures(monkeypatch):
    monkeypatch.undo()
    xml = (b'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>'
           b'<title>Twins Sign Sonny Gray</title><description>short</description>'
           b'<content:encoded><![CDATA[<p>a two-year, $55MM deal</p>]]></content:encoded></item>'
           b'<item><title>No body</title><description>plain</description></item></channel></rss>')
    ok = MagicMock(status_code=200, content=xml)
    with patch('fetch_free_agents.requests.get', return_value=ok):
        items = ffa._fetch_news()
    assert items[0] == {'title': 'Twins Sign Sonny Gray', 'body': 'a two-year, $55MM deal'}
    assert items[1]['body'] == 'plain'
    with patch('fetch_free_agents.requests.get', return_value=MagicMock(status_code=500)):
        assert ffa._fetch_news() == []
    with patch('fetch_free_agents.requests.get', side_effect=OSError('x')):
        assert ffa._fetch_news() == []


def test_fetch_fills_terms_from_news_and_retries_known_moves_without_them(monkeypatch):
    calls = []
    monkeypatch.setattr(ffa, '_fetch_news', lambda url=None: calls.append(1) or NEWS)
    tx = _tx(pid=1, name='Gleyber Torres')
    first, _ = _fetch([tx], _person())
    assert first['signings'][0]['terms'] == '5 yr / $120M'
    assert len(calls) == 1                                   # one feed fetch per poll

    # a known move that lacked terms is re-checked against the feed (no people call needed)
    prev = {'signings': [dict(first['signings'][0], terms=None)]}
    def get(url, timeout=0):
        return _resp(200, {'transactions': [tx]})
    with patch('fetch_free_agents.requests.get', side_effect=get), \
         patch('fetch_free_agents.save_off_results'):
        out = ffa.fetch_free_agents(today=TODAY, previous=prev)
    assert out['signings'][0]['terms'] == '5 yr / $120M'
    # ...and one that already has terms never touches the feed
    calls.clear()
    prev = {'signings': [first['signings'][0]]}
    with patch('fetch_free_agents.requests.get', side_effect=get), \
         patch('fetch_free_agents.save_off_results'):
        ffa.fetch_free_agents(today=TODAY, previous=prev)
    assert calls == []


def test_experienced():
    assert ffa._experienced({'mlbDebutDate': '2019-04-29'}, TODAY)
    assert not ffa._experienced({'mlbDebutDate': '2026-09-01'}, TODAY)
    assert not ffa._experienced({}, TODAY)
    assert not ffa._experienced({'mlbDebutDate': 'garbage'}, TODAY)


def test_previous_team_is_last_mlb_team():
    assert ffa._previous_team(_person()) == (116, 'Detroit Tigers')
    assert ffa._previous_team(_person(sport=11)) == (None, None)
    assert ffa._previous_team({}) == (None, None)


def _fetch(txs, person):
    def get(url, timeout=0):
        return _resp(200, {'transactions': txs}) if 'transactions' in url \
            else _resp(200, {'people': [person] if person else []})
    with patch('fetch_free_agents.requests.get', side_effect=get), \
         patch('fetch_free_agents.save_off_results') as save:
        return ffa.fetch_free_agents(today=TODAY), save


def test_fetch_keeps_experienced_major_league_signing():
    data, save = _fetch([_tx(), _tx(pid=2, desc='minor league contract')], _person())
    assert [s['player_name'] for s in data['signings']] == ['A Player']
    s = data['signings'][0]
    assert (s['from_team_name'], s['to_team_id'], s['terms']) == ('Detroit Tigers', '136', None)
    save.assert_called_once()


def test_fetch_drops_rookies_and_missing_people():
    assert _fetch([_tx()], _person(debut='2026-10-01'))[0]['signings'] == []
    assert _fetch([_tx()], None)[0]['signings'] == []


def test_fetch_skips_records_without_team_or_person():
    bad = _tx()
    bad['toTeam'] = None
    assert _fetch([bad], _person())[0]['signings'] == []


def test_fetch_api_failures_return_none():
    with patch('fetch_free_agents.requests.get', return_value=_resp(500)):
        assert ffa.fetch_free_agents(today=TODAY) is None
    with patch('fetch_free_agents.requests.get', side_effect=OSError('x')):
        assert ffa.fetch_free_agents(today=TODAY) is None


def test_fetch_person_failures():
    with patch('fetch_free_agents.requests.get', return_value=_resp(404)):
        assert ffa._fetch_person(1) is None
    with patch('fetch_free_agents.requests.get', side_effect=OSError('x')):
        assert ffa._fetch_person(1) is None


# --- rendering -------------------------------------------------------------

SIGNING = {'player_id': 1, 'player_name': 'Gleyber Torres', 'position': '2B',
           'date': '2026-11-18', 'from_team_id': '116', 'from_team_name': 'Detroit Tigers',
           'to_team_id': '147', 'to_team_name': 'New York Yankees', 'terms': '5 yr / $120M'}
TEAMS = {'team_abbreviation': {'116': 'DET', '147': 'NYY'}}


@pytest.fixture(autouse=True)
def _no_network():
    with patch('image_free_agents.requests.get', side_effect=OSError('offline')), \
         patch('image_free_agents._try_download_logo', return_value=False):
        yield


def test_draw_returns_panel_sized_1bit():
    img = ifa.draw_free_agent_screen(SIGNING, TEAMS, {}, 2, 9)
    assert img.size == (800, 480) and img.mode == '1'


def test_draw_handles_missing_terms_resign_and_bad_date():
    s = dict(SIGNING, terms=None, to_team_id='116', date='nope')
    assert ifa.draw_free_agent_screen(s, TEAMS, {}).size == (800, 480)


def _ts(day, hh, mm):
    return datetime(*map(int, day.split('-')), hh, mm).timestamp()


def test_when_label_adds_time_only_when_seen_the_same_day():
    same = dict(SIGNING, seen_at=_ts('2026-11-18', 15, 42))
    assert ifa._when_label(same) == 'NOV 18 · SEEN 3:42 PM'
    assert ifa._when_label(same, short=True) == 'NOV 18 3:42P'
    assert ifa._when_label(dict(same, seen_at=_ts('2026-11-18', 9, 5)), short=True) == 'NOV 18 9:05A'
    assert ifa._when_label(dict(SIGNING, seen_at=_ts('2026-11-19', 8, 0))) == 'NOV 18'   # seen a day later: date only
    assert ifa._when_label(dict(SIGNING, seen_at=None)) == 'NOV 18'                      # backlog from the first poll
    assert ifa._when_label(dict(SIGNING, seen_at=10 ** 30)) == 'NOV 18'                  # nonsense timestamp
    assert ifa._when_label(dict(SIGNING, date='nope', seen_at=_ts('2026-11-18', 1, 0))) == ''


def test_cards_and_grid_draw_with_a_seen_time():
    s = dict(SIGNING, seen_at=_ts('2026-11-18', 15, 42))
    plain = ifa.draw_free_agent_screen(SIGNING, TEAMS, {})
    assert ifa.draw_free_agent_screen(s, TEAMS, {}).tobytes() != plain.tobytes()
    grid = ifa.draw_free_agent_grid([s, SIGNING], TEAMS, {})
    assert grid.size == (800, 480)
    assert grid.tobytes() != ifa.draw_free_agent_grid([SIGNING, SIGNING], TEAMS, {}).tobytes()


def test_dark_mode_keeps_headshot_positive():
    photo = Image.new('1', (ifa._PHOTO_W, ifa._PHOTO_H), 1)   # an all-white portrait
    with patch('image_free_agents._load_headshot', return_value=photo):
        light = ifa.draw_free_agent_screen(SIGNING, TEAMS, {})
        dark = ifa.draw_free_agent_screen(SIGNING, TEAMS, {'dark_mode': True})
    probe = (ifa._PX + ifa._PHOTO_W // 2, ifa._PY + ifa._PHOTO_H // 2)
    assert light.getpixel(probe) == dark.getpixel(probe) == 1
    assert dark.getpixel((5, 100)) == 0   # while the page itself is dark


def test_headshot_download_and_cache(tmp_path):
    png = tmp_path / 'p.png'
    Image.new('L', (50, 50), 128).save(png)
    ok = MagicMock(status_code=200, content=png.read_bytes())
    with patch('image_free_agents._HEADSHOT_DIR', str(tmp_path / 'hs')), \
         patch('image_free_agents.requests.get', return_value=ok):
        assert ifa._load_headshot(7, 40, 60).size == (40, 60)
        assert ifa._load_headshot(7, 40, 60) is not None            # now from cache
        bad = MagicMock(status_code=404)
        with patch('image_free_agents.requests.get', return_value=bad):
            assert ifa._load_headshot(8) is None


def test_headshot_unreadable_cache(tmp_path):
    (tmp_path / '9.png').write_bytes(b'not an image')
    with patch('image_free_agents._HEADSHOT_DIR', str(tmp_path)):
        assert ifa._load_headshot(9) is None


# --- idle rotation ---------------------------------------------------------

SINGLE = {'free_agent_layout': 'single'}


def _store(**files):
    return lambda name: files.get(name)


def test_pick_signing_steps_and_wraps():
    sigs = ['a', 'b', 'c']
    t0 = datetime(2026, 11, 19, 9, 0)
    t1 = datetime(2026, 11, 19, 10, 0)
    assert ifa.pick_signing([], t0) == (None, 0)
    assert ifa.pick_signing(sigs, t0)[0] != ifa.pick_signing(sigs, t1)[0]
    assert ifa.pick_signing(sigs, t0) == ifa.pick_signing(sigs, datetime(2026, 11, 19, 9, 10))


def test_idle_image_gates():
    fresh = {'free_agents.json': {'fetched_at': 9e12, 'signings': [SIGNING]}, 'teams.json': TEAMS}
    even, odd = datetime(2026, 11, 19, 9, 0), datetime(2026, 11, 20, 9, 35)
    kw = dict(load=_store(**fresh), replay_running=lambda pid: False)
    assert ifa.free_agent_idle_image(SINGLE, even, **kw).size == (800, 480)
    assert ifa.free_agent_idle_image({}, odd, **kw) is None
    assert ifa.free_agent_idle_image({'idle_free_agent_rotation': False}, even, **kw) is None
    assert ifa.free_agent_idle_image({}, even, load=_store(**fresh),
                                     replay_running=lambda pid: True) is None
    empty = {'free_agents.json': {'fetched_at': 9e12, 'signings': []}}
    assert ifa.free_agent_idle_image({}, even, load=_store(**empty),
                                     replay_running=lambda pid: False) is None


def test_idle_image_refreshes_stale_data_and_survives_failures():
    even = datetime(2026, 11, 19, 9, 0)
    stale = _store(**{'teams.json': TEAMS})
    fetch = MagicMock(return_value={'signings': [SIGNING]})
    img = ifa.free_agent_idle_image({}, even, load=stale, fetch=fetch,
                                    replay_running=lambda pid: False)
    assert img is not None and fetch.call_args.kwargs == {'lookback_days': 21, 'include_trades': True, 'include_reported': True, 'previous': {}}
    boom = MagicMock(side_effect=RuntimeError('x'))
    assert ifa.free_agent_idle_image({}, even, load=stale, fetch=boom,
                                     replay_running=lambda pid: False) is None
    assert ifa.free_agent_idle_image({}, even, load=stale, fetch=MagicMock(return_value=None),
                                     replay_running=lambda pid: False) is None


def test_grid_renders_ten_cells_and_pages():
    many = [dict(SIGNING, player_id=i, terms=None if i % 2 else '1 yr / $5M') for i in range(10)]
    many[3]['to_team_id'] = many[3]['from_team_id']        # a re-signing
    many[4]['player_name'] = 'A Very Long Hyphenated-Name Junior'
    img = ifa.draw_free_agent_grid(many + [SIGNING], TEAMS, {}, 1, 2)   # 11th is dropped
    assert img.size == (800, 480) and img.mode == '1'
    assert ifa.draw_free_agent_grid([], TEAMS, {}).size == (800, 480)


def test_grid_dark_mode_keeps_portraits_positive():
    photo = Image.new('1', (ifa._G_PHOTO_W, ifa._G_PHOTO_H), 1)
    with patch('image_free_agents._load_headshot', return_value=photo):
        dark = ifa.draw_free_agent_grid([SIGNING], TEAMS, {'dark_mode': True})
    assert dark.getpixel((ifa._G_PX + 45, ifa._HDR_H + ifa._G_PY + 67)) == 1
    assert dark.getpixel((790, 470)) == 0


def test_idle_image_defaults_to_grid_and_pages_through_signings():
    sigs = [dict(SIGNING, player_id=i) for i in range(27)]
    kw = dict(load=_store(**{'free_agents.json': {'fetched_at': 9e12, 'signings': sigs},
                            'teams.json': TEAMS}), replay_running=lambda pid: False)
    with patch('image_free_agents.draw_free_agent_grid', wraps=ifa.draw_free_agent_grid) as g:
        ifa.free_agent_idle_image({}, datetime(2026, 11, 19, 9, 0), **kw)
        ifa.free_agent_idle_image({}, datetime(2026, 11, 19, 10, 0), **kw)
    first, second = (c.args[0] for c in g.call_args_list)
    assert len(first) + len(second) == 27 and first != second


def test_team_logo_paths():
    assert ifa._team_logo('', '1') is None
    with patch('image_free_agents._load_logo_gray', return_value=None), \
         patch('image_free_agents._logo_small', return_value=None):
        assert ifa._team_logo('DET', '116') is None
    small_wide = Image.new('1', (40, 20), 0)
    small_tall = Image.new('1', (20, 40), 0)
    big = Image.new('1', (130, 100), 0)
    with patch('image_free_agents._load_logo_gray', return_value=object()):
        for logo, want in ((small_wide, (100, 50)), (small_tall, (50, 100)), (big, (130, 100))):
            with patch('image_free_agents._logo_small', return_value=logo):
                assert ifa._team_logo('DET', '116').size == want


def test_placeholder_initials_when_no_headshot():
    with patch('image_free_agents._load_headshot', return_value=None):
        assert ifa.draw_free_agent_screen(SIGNING, TEAMS, {}).size == (800, 480)
        assert ifa.draw_free_agent_grid([SIGNING], TEAMS, {'dark_mode': True}).size == (800, 480)
        no_teams = dict(SIGNING, from_team_id='', to_team_id='')
        assert ifa.draw_free_agent_grid([no_teams], {}, {}).size == (800, 480)


def test_idle_image_default_collaborators():
    even = datetime(2026, 11, 19, 9, 0)
    with patch('offseason_replay._replay_running', return_value=False), \
         patch('fetch_free_agents.fetch_free_agents', return_value={'signings': [SIGNING]}):
        img = ifa.free_agent_idle_image(SINGLE, even, load=_store(**{'teams.json': TEAMS}))
    assert img is not None


# --- trades ----------------------------------------------------------------

def _trade(pid=5, date='2026-11-18', frm=(111, 'Boston Red Sox'), to=(147, 'New York Yankees'),
           mirrored=False):
    """One half of the API's mirrored pair; `mirrored` swaps from/to like the bad half does."""
    a, b = ({'id': to[0], 'name': to[1]}, {'id': frm[0], 'name': frm[1]})
    tx = {'typeCode': 'TR', 'date': date, 'person': {'id': pid, 'fullName': 'T Rade'},
          'description': f'{frm[1]} traded RHP T Rade to {to[1]} for cash.'}
    tx['fromTeam'], tx['toTeam'] = (b, a) if not mirrored else (a, b)
    return tx


def test_trade_direction_comes_from_description():
    for mirrored in (False, True):
        frm, to = ffa._trade_teams(_trade(mirrored=mirrored))
        assert (frm['name'], to['name']) == ('Boston Red Sox', 'New York Yankees')
    odd = {'description': 'nothing useful', 'fromTeam': {'name': 'A'}, 'toTeam': {'name': 'B'}}
    assert [t['name'] for t in ffa._trade_teams(odd)] == ['A', 'B']


def test_player_received_in_return_travels_the_other_way():
    desc = ('New York Yankees traded SS José Caballero to Seattle Mariners '
            'for RHP Michael Rucker and RHP Nathan Taylor.')
    yanks, sea = {'id': 147, 'name': 'New York Yankees'}, {'id': 136, 'name': 'Seattle Mariners'}
    for a, b in ((yanks, sea), (sea, yanks)):
        for who, expected in (('José Caballero', ('New York Yankees', 'Seattle Mariners')),
                              ('Michael Rucker', ('Seattle Mariners', 'New York Yankees'))):
            tx = {'typeCode': 'TR', 'description': desc, 'fromTeam': a, 'toTeam': b,
                  'person': {'id': 1, 'fullName': who}}
            frm, to = ffa._trade_teams(tx)
            assert (frm['name'], to['name']) == expected


def test_fetch_includes_deduplicated_trades():
    data, _ = _fetch([_trade(), _trade(mirrored=True), _tx()], _person())
    kinds = sorted(s['kind'] for s in data['signings'])
    assert kinds == ['signing', 'trade']
    trade = next(s for s in data['signings'] if s['kind'] == 'trade')
    assert (trade['from_team_name'], trade['to_team_id'], trade['terms']) == \
        ('Boston Red Sox', '147', None)


def test_fetch_can_exclude_trades_and_skips_teamless_trades():
    def get(url, timeout=0):
        return _resp(200, {'transactions': [_trade()]}) if 'transactions' in url \
            else _resp(200, {'people': [_person()]})
    with patch('fetch_free_agents.requests.get', side_effect=get), \
         patch('fetch_free_agents.save_off_results'):
        assert ffa.fetch_free_agents(today=TODAY, include_trades=False)['signings'] == []
    bad = _trade()
    bad['fromTeam'] = bad['toTeam'] = {}
    assert _fetch([bad], _person())[0]['signings'] == []


def test_titles_and_verbs_follow_kind():
    sg, tr = dict(SIGNING), dict(SIGNING, kind='trade')
    assert ifa._title_for([sg]) == 'FREE AGENT SIGNINGS'
    assert ifa._title_for([sg], single=True) == 'FREE AGENT SIGNING'
    assert ifa._title_for([tr]) == 'TRADES' and ifa._title_for([tr], single=True) == 'TRADE'
    assert ifa._title_for([sg, tr]) == 'SIGNINGS & TRADES'
    assert ifa._verb(tr) == 'TRADED' and ifa._verb(sg) == 'SIGNED'
    assert ifa._verb(dict(sg, from_team_id=5, to_team_id=5)) == 'RE-SIGNED'
    assert ifa.draw_free_agent_screen(dict(tr, terms=None), TEAMS, {}).size == (800, 480)


# --- density & paging ------------------------------------------------------

def test_paginate_balances_and_switches_tier():
    assert ifa.paginate([]) == []
    assert [len(c) for c in ifa.paginate(range(7))] == [7]
    assert [len(c) for c in ifa.paginate(range(10))] == [10]
    assert [len(c) for c in ifa.paginate(range(11))] == [11]
    assert [len(c) for c in ifa.paginate(range(20))] == [20]
    assert [len(c) for c in ifa.paginate(range(27))] == [14, 13]
    assert sum(len(c) for c in ifa.paginate(range(61))) == 61


@pytest.mark.parametrize('n', [1, 5, 10, 11, 15, 16, 20])
def test_grid_renders_any_count(n):
    moves = [dict(SIGNING, player_id=i, kind='trade' if i % 2 else 'signing',
                  terms=None if i % 3 else '1 yr / $5M') for i in range(n)]
    for dark in (False, True):
        img = ifa.draw_free_agent_grid(moves, TEAMS, {'dark_mode': dark})
        assert img.size == (800, 480)


def test_dense_pages_fill_the_panel_height():
    for n, rows in ((11, 3), (15, 3), (16, 4), (20, 4)):
        img = ifa.draw_free_agent_grid([dict(SIGNING)] * n, TEAMS, {})
        bottom_row_top = ifa._HDR_H + (rows - 1) * ((480 - ifa._HDR_H) // rows)
        # something is drawn in the last row's band, and nothing past the rows
        assert any(img.getpixel((x, bottom_row_top + 20)) == 0 for x in range(0, 800, 3))


def test_idle_image_dense_and_trade_filter():
    sigs = [dict(SIGNING, player_id=i, kind='trade' if i < 20 else 'signing') for i in range(23)]
    store = _store(**{'free_agents.json': {'fetched_at': 9e12, 'signings': sigs}, 'teams.json': TEAMS})
    even = datetime(2026, 11, 19, 9, 0)
    with patch('image_free_agents.draw_free_agent_grid', wraps=ifa.draw_free_agent_grid) as g:
        ifa.free_agent_idle_image({}, even, load=store, replay_running=lambda p: False)
        assert g.call_args.kwargs['dense'] is True
        ifa.free_agent_idle_image({'free_agent_include_trades': False}, even, load=store,
                                  replay_running=lambda p: False)
        assert g.call_args.kwargs['dense'] is False and len(g.call_args.args[0]) == 3


def test_choose_grid_fills_the_panel():
    assert ifa.choose_grid(2) == (2, 1)
    assert ifa.choose_grid(4) == (4, 1)
    assert ifa.choose_grid(6) == (3, 2)
    assert ifa.choose_grid(10) == (5, 2)
    for n in range(2, 11):
        cols, rows = ifa.choose_grid(n)
        assert cols * rows >= n


def test_single_move_uses_the_full_card_and_short_rows_are_centred():
    one = ifa.draw_free_agent_grid([SIGNING], TEAMS, {})
    assert one.tobytes() == ifa.draw_free_agent_screen(SIGNING, TEAMS, {}).tobytes()
    assert ifa.draw_free_agent_grid([SIGNING] * 7, TEAMS, {}).size == (800, 480)   # 4 + 3, centred


def test_resign_shows_the_team_once_in_every_layout():
    rs = dict(SIGNING, to_team_id='116', terms='1 yr / $5M')
    assert ifa._is_resign(rs) and not ifa._is_resign(SIGNING)
    assert not ifa._is_resign(dict(SIGNING, from_team_id='', to_team_id=''))
    single = ifa.draw_free_agent_screen(rs, TEAMS, {})
    roomy = ifa.draw_free_agent_grid([rs, SIGNING], TEAMS, {'dark_mode': True})
    dense = ifa.draw_free_agent_grid([rs] * 12, TEAMS, {})
    assert {i.size for i in (single, roomy, dense)} == {(800, 480)}


# --- polling & breaking ------------------------------------------

def test_fetch_reuses_known_moves_and_flags_new_ones_as_new():
    first, _ = _fetch([_tx(pid=1)], _person())
    assert first['signings'][0]['seen_at'] is None            # initial population: not breaking
    calls = []

    def get(url, timeout=0):
        calls.append(url)
        return _resp(200, {'transactions': [_tx(pid=1), _tx(pid=2)]}) if 'transactions' in url \
            else _resp(200, {'people': [_person()]})
    with patch('fetch_free_agents.requests.get', side_effect=get), \
         patch('fetch_free_agents.save_off_results'):
        second = ffa.fetch_free_agents(today=TODAY, previous=first)
    assert sum('/people/' in c for c in calls) == 1            # only the new player is looked up
    by_id = {m['player_id']: m for m in second['signings']}
    assert by_id[1]['seen_at'] is None and by_id[2]['seen_at']  # the new one is stamped


def test_fetch_remembers_rookies_and_retries_failures():
    rookie = _person(debut='2026-10-01')
    first, _ = _fetch([_tx(pid=3)], rookie)
    assert first['skipped'] == ['3:2026-11-18:signing'] and first['signings'] == []
    calls = []

    def get(url, timeout=0):
        calls.append(url)
        return _resp(200, {'transactions': [_tx(pid=3), _tx(pid=4)]}) if 'transactions' in url \
            else _resp(500)
    with patch('fetch_free_agents.requests.get', side_effect=get), \
         patch('fetch_free_agents.save_off_results'):
        out = ffa.fetch_free_agents(today=TODAY, previous=first)
    assert sum('/people/3' in c for c in calls) == 0           # known rookie: no refetch
    assert sum('/people/4' in c for c in calls) == 1           # failure: not remembered
    assert out['skipped'] == ['3:2026-11-18:signing'] and out['signings'] == []


def test_breaking_badge_and_window():
    assert ifa._is_breaking({'seen_at': 1000}, 1000 + 59 * 60, 60)
    assert not ifa._is_breaking({'seen_at': 1000}, 1000 + 61 * 60, 60)
    assert not ifa._is_breaking({'seen_at': None}, 1000, 60)
    assert not ifa._is_breaking({}, 1000, 60)
    plain = ifa.draw_free_agent_grid([SIGNING, SIGNING], TEAMS, {})
    badged = ifa.draw_free_agent_grid([SIGNING, SIGNING], TEAMS, {}, breaking=True)
    assert plain.tobytes() != badged.tobytes()
    assert ifa.draw_free_agent_screen(SIGNING, TEAMS, {}, breaking=True).tobytes() != \
        ifa.draw_free_agent_screen(SIGNING, TEAMS, {}).tobytes()


def test_idle_breaking_shows_only_new_moves_and_never_takes_the_comic_blocks():
    old = dict(SIGNING, player_id=1, seen_at=None)
    new = dict(SIGNING, player_id=2, seen_at=5000)
    store = _store(**{'free_agents.json': {'fetched_at': 5000, 'signings': [old, new]}, 'teams.json': TEAMS})
    even, odd = datetime(2026, 11, 19, 9, 0), datetime(2026, 11, 19, 9, 45)
    kw = dict(load=store, replay_running=lambda p: False)
    assert ifa.free_agent_idle_image({}, odd, now_ts=5000 + 600, **kw) is None         # comic's turn, even while breaking
    with patch('image_free_agents.draw_free_agent_grid', wraps=ifa.draw_free_agent_grid) as g:
        ifa.free_agent_idle_image({}, even, now_ts=5000 + 29 * 60, **kw)
    assert g.call_args.args[0] == [new] and g.call_args.kwargs['breaking'] is True
    with patch('image_free_agents.draw_free_agent_grid', wraps=ifa.draw_free_agent_grid) as g:
        ifa.free_agent_idle_image({}, even, now_ts=5000 + 31 * 60, **kw)               # aged out of the 30-min window
    assert g.call_args.args[0] == [old, new] and g.call_args.kwargs['breaking'] is False
    # a running replay still wins, even over breaking news
    assert ifa.free_agent_idle_image({}, even, now_ts=5600, load=store, replay_running=lambda p: True) is None
    # single layout also switches to the grid path while breaking
    assert ifa.free_agent_idle_image({'free_agent_layout': 'single'}, even, now_ts=5600, **kw) is not None


def test_poll_interval_is_quarter_hourly_and_configurable():
    even = datetime(2026, 11, 19, 9, 0)
    fetch = MagicMock(return_value={'signings': [SIGNING]})
    kw = dict(fetch=fetch, replay_running=lambda p: False, now_ts=10_000)

    def store(fetched_at):
        return _store(**{'free_agents.json': {'fetched_at': fetched_at, 'signings': [SIGNING]},
                         'teams.json': TEAMS})
    ifa.free_agent_idle_image({}, even, load=store(10_000 - 14 * 60), **kw)
    assert not fetch.called                                   # 14 min old: still fresh
    ifa.free_agent_idle_image({}, even, load=store(10_000 - 16 * 60), **kw)
    assert fetch.call_count == 1                              # 16 min old: re-poll
    ifa.free_agent_idle_image({'free_agent_poll_minutes': 60}, even, load=store(10_000 - 20 * 60), **kw)
    assert fetch.call_count == 1                              # configurable


def test_has_moves_respects_toggles():
    now = datetime(2026, 11, 19, 9, 0)                        # pinned: SIGNING's date must stay recent
    store = _store(**{'free_agents.json': {'signings': [dict(SIGNING, kind='trade')]}})
    assert ifa.has_moves({}, load=store, now=now)
    assert not ifa.has_moves({'free_agent_include_trades': False}, load=store, now=now)
    assert not ifa.has_moves({'idle_free_agent_rotation': False}, load=store, now=now)
    assert not ifa.has_moves({}, load=_store(), now=now)
    with patch('util.load_json_file', return_value={'signings': [SIGNING]}):
        assert ifa.has_moves({}, now=now)


def test_idle_blocks_alternate_every_15_minutes_when_configured():
    fresh = {'free_agents.json': {'fetched_at': 9e12, 'signings': [SIGNING]}, 'teams.json': TEAMS}
    kw = dict(load=_store(**fresh), replay_running=lambda pid: False)
    cfg = dict(SINGLE, free_agent_idle_blocks=[0, 2])
    shown = [m for m in (0, 15, 30, 45)
             if ifa.free_agent_idle_image(cfg, datetime(2026, 11, 19, 9, m), **kw) is not None]
    assert shown == [0, 30]


def test_recent_moves_keeps_only_the_last_48_hours():
    now = datetime(2026, 11, 20, 9, 0)
    today, yday, old = (dict(SIGNING, date=d) for d in ('2026-11-20', '2026-11-19', '2026-11-17'))
    nodate = {k: v for k, v in SIGNING.items() if k != 'date'}
    assert ifa.recent_moves([today, yday, old, nodate], now) == [today, yday]
    assert ifa.recent_moves([old], now, hours=0) == [old]              # filter can be turned off
    assert ifa.recent_moves([old], now, hours=96) == [old]             # or widened
    # a date-only move counts from the end of its day, so it lasts 48 h past that
    assert ifa.recent_moves([yday], datetime(2026, 11, 21, 23, 59)) == [yday]
    assert ifa.recent_moves([yday], datetime(2026, 11, 22, 0, 0)) == []
    # a same-day first-seen time is more exact than end-of-day
    early = dict(yday, seen_at=datetime(2026, 11, 19, 6, 0).timestamp())
    assert ifa.recent_moves([early], datetime(2026, 11, 21, 5, 59)) == [early]
    assert ifa.recent_moves([early], datetime(2026, 11, 21, 6, 1)) == []
    # a first-seen time on another day is ignored; junk seen_at falls back to the date
    other_day = dict(yday, seen_at=datetime(2026, 11, 20, 1, 0).timestamp())
    junk = dict(yday, seen_at='junk')
    assert ifa.recent_moves([other_day, junk], now) == [other_day, junk]
    assert ifa.recent_moves([], now) == []


def test_old_moves_are_not_shown_so_the_comic_keeps_the_screen():
    now = datetime(2026, 11, 20, 9, 0)                                  # a moves block
    old = {'free_agents.json': {'fetched_at': 9e12, 'signings': [dict(SIGNING, date='2026-11-17')]},
           'teams.json': TEAMS}
    kw = dict(load=_store(**old), replay_running=lambda p: False)
    assert ifa.free_agent_idle_image({}, now, **kw) is None
    assert not ifa.has_moves({}, load=_store(**old), now=now)           # -> comic gets every block
    assert ifa.free_agent_idle_image({'free_agent_show_hours': 0}, now, **kw) is not None
    assert ifa.has_moves({'free_agent_show_hours': 0}, load=_store(**old), now=now)

    fresh = {'free_agents.json': {'fetched_at': 9e12, 'signings': [dict(SIGNING, date='2026-11-20')]},
             'teams.json': TEAMS}
    assert ifa.free_agent_idle_image({}, now, load=_store(**fresh), replay_running=lambda p: False) is not None
    assert ifa.has_moves({}, load=_store(**fresh), now=now)


def test_timezone_aware_now_still_shows_moves():
    """main.py passes pytz-aware local time; the age filter must accept it."""
    import pytz
    now = pytz.timezone('America/Chicago').localize(datetime(2026, 11, 19, 9, 0))
    store = _store(**{'free_agents.json': {'fetched_at': 9e12, 'signings': [SIGNING]}, 'teams.json': TEAMS})
    assert ifa.has_moves({}, load=store, now=now)
    assert ifa.free_agent_idle_image({}, now, load=store, replay_running=lambda p: False) is not None


# --- reported (agreed, not yet official) signings --------------------------------------

def _article(title, body='The Jays are in agreement with a free agent.', published='Wed, 18 Nov 2026 18:00:00 +0000'):
    return {'title': title, 'body': body, 'published': published}


@pytest.mark.parametrize('title, expected', [
    ('Blue Jays To Sign Jazz Chisholm Jr.', ('Blue Jays', 'Jazz Chisholm Jr.')),
    ('White Sox Sign Nick Martinez', ('White Sox', 'Nick Martinez')),
    ('Braves Re-Sign Mauricio Dubon', ('Braves', 'Mauricio Dubon')),
    ('Cubs Agree To Sign Some Guy', ('Cubs', 'Some Guy')),
    ('Twins To Sign Ryan Fitzgerald To Major League Deal', ('Twins', 'Ryan Fitzgerald')),
    ('Blue Jays Sign Omar Martinez To Minors Contract', None),
    ('Rangers To Sign Joe Jimenez To Minor League Deal', None),
    ('Mets Re-Sign Brett Harris, Andrew Hoffmann On Minor League Deals', None),
    ('Mets Sign A.J. Ewing To Extension', None),
    ('Mets Extend A.J. Ewing', None),
    ("NPB's Hanshin Tigers Close To Signing Christopher Morel", None),
    ('Yankees Interested In Signing Some Guy', None),
    ('Orioles Designate Braden Nett For Assignment', None),
])
def test_only_single_major_league_signing_headlines_count(title, expected):
    assert ffa._parse_headline(_article(title)) == expected


def test_a_minor_league_deal_named_only_in_the_text_is_left_out():
    assert ffa._parse_headline(_article('Cubs Sign Some Guy', 'The Cubs gave him a minor league deal.')) is None


@pytest.mark.parametrize('body', [
    'x ' * 200 + 'MLBTR expects another player to land a three-year, $69MM deal.',
    'He is paid more over the next three years, and then $24MM in the last season.',
])
def test_terms_further_down_or_about_a_span_of_years_are_not_trusted(body):
    assert ffa._parse_news_terms(body) is None


def _poll(monkeypatch, articles, txs=(), people=None, previous=None, search_code=200, today=TODAY):
    """One fetch with a fake MLB API and feed; `people` is {name: [(id, person)]}."""
    people = {'Jazz Man': [(7, _person(team=(147, 'New York Yankees')))]} if people is None else people
    by_id = {pid: dict(rec, id=pid, fullName=name) for name, found in people.items() for pid, rec in found}
    calls = []

    def get(url, timeout=0):
        calls.append(url)
        if 'transactions' in url:
            return _resp(200, {'transactions': list(txs)})
        if '/people/search' in url:
            from urllib.parse import unquote
            name = unquote(url.split('names=')[1])
            return _resp(search_code, {'people': [{'id': pid, 'fullName': name} for pid, _ in people.get(name, [])]})
        return _resp(200, {'people': [by_id[int(url.split('/people/')[1].split('?')[0])]]})

    monkeypatch.setattr(ffa, '_fetch_news', lambda url=None: list(articles) if url == ffa._NEWS_URL else [])
    with patch('fetch_free_agents.requests.get', side_effect=get), patch('fetch_free_agents.save_off_results'):
        out = ffa.fetch_free_agents(today=today, previous=previous, include_reported=True)
    return out, calls


NEWS_DEAL = _article('Mariners To Sign Jazz Man', 'The Mariners agreed to a two-year, $20MM deal with Jazz Man.')


def test_an_agreed_deal_appears_as_reported(monkeypatch):
    out, _ = _poll(monkeypatch, [NEWS_DEAL, NEWS_DEAL])
    (move,) = out['signings']
    assert (move['reported'], move['player_id'], move['from_team_name'], move['to_team_id'], move['terms']) == \
        (True, 7, 'New York Yankees', '136', '2 yr / $20M')
    assert move['date'] == '2026-11-18' and move['seen_at']


def test_a_reported_deal_stays_after_leaving_the_feed_and_ages_out(monkeypatch):
    first, _ = _poll(monkeypatch, [dict(NEWS_DEAL, body='No terms yet.')])
    filled, calls = _poll(monkeypatch, [NEWS_DEAL], previous=first)
    assert filled['signings'][0]['terms'] == '2 yr / $20M' and not any('/people/' in c for c in calls)
    kept, _ = _poll(monkeypatch, [], previous=filled)
    assert len(kept['signings']) == 1
    gone, _ = _poll(monkeypatch, [], previous=kept, today=datetime(2027, 1, 1))
    assert gone['signings'] == []


def test_the_official_signing_replaces_the_report_without_breaking_twice(monkeypatch):
    first, _ = _poll(monkeypatch, [NEWS_DEAL])
    official = _tx(pid=7, name='Jazz Man', date='2026-11-19')
    out, _ = _poll(monkeypatch, [NEWS_DEAL], txs=[official], previous=first)
    (move,) = out['signings']
    assert 'reported' not in move and move['seen_at'] == first['signings'][0]['seen_at']
    again, _ = _poll(monkeypatch, [NEWS_DEAL], txs=[official], previous=out)
    assert len(again['signings']) == 1 and 'reported' not in again['signings'][0]


def test_an_official_minor_league_record_also_ends_the_report(monkeypatch):
    first, _ = _poll(monkeypatch, [NEWS_DEAL])
    minor = _tx(pid=7, desc='signed free agent to a minor league contract.')
    out, _ = _poll(monkeypatch, [NEWS_DEAL], txs=[minor], previous=first)
    assert out['signings'] == []


def test_last_years_signing_does_not_hide_a_new_report(monkeypatch):
    out, _ = _poll(monkeypatch, [NEWS_DEAL], txs=[_tx(pid=7, desc='minor league contract', date='2026-11-01')])
    assert [m['reported'] for m in out['signings']] == [True]


@pytest.mark.parametrize('people', [
    {},                                                                       # MLB doesn't know the name
    {'Jazz Man': [(7, _person(debut=None))]},                                 # never played in the majors
    {'Jazz Man': [(7, _person()), (8, _person())]},                           # two players: can't tell
])
def test_unclear_players_are_skipped_and_not_looked_up_again(monkeypatch, people):
    out, _ = _poll(monkeypatch, [NEWS_DEAL], people=people)
    assert out['signings'] == [] and out['skipped'] == ['news:jazz man:2026-11-18']
    again, calls = _poll(monkeypatch, [NEWS_DEAL], people=people, previous=out)
    assert again['skipped'] == out['skipped'] and not any('/people/' in c for c in calls)


def test_a_failed_player_search_is_retried(monkeypatch):
    out, _ = _poll(monkeypatch, [NEWS_DEAL], search_code=500)
    assert out['signings'] == [] and out['skipped'] == []
    with patch('fetch_free_agents.requests.get', side_effect=OSError('x')):
        assert ffa._find_players('Jazz Man') is None


@pytest.mark.parametrize('article', [
    _article('Mariners To Sign Jazz Man', published='Sat, 01 Aug 2026 18:00:00 +0000'),   # too old
    _article('Mariners To Sign Jazz Man', published='junk'),
    {'title': 'Mariners To Sign Jazz Man', 'body': ''},
])
def test_old_or_undated_articles_are_ignored(monkeypatch, article):
    assert _poll(monkeypatch, [article])[0]['signings'] == []


def test_later_feed_pages_are_read_until_one_is_empty(monkeypatch):
    seen = []
    monkeypatch.setattr(ffa, '_fetch_news', lambda url=None: seen.append(url) or ([NEWS_DEAL] if len(seen) < 2 else []))
    assert ffa._fetch_news_pages() == [NEWS_DEAL] and seen == [ffa._NEWS_URL, ffa._NEWS_URL + '?paged=2']


def test_reported_deals_can_be_switched_off_for_the_screen(monkeypatch):
    move = {'kind': 'signing', 'reported': True, 'date': '2026-11-19', 'player_name': 'Jazz Man', 'player_id': 7,
            'from_team_id': '147', 'to_team_id': '136', 'terms': None}

    def load(name):
        return {'signings': [move], 'fetched_at': 1e12} if name == 'free_agents.json' else {}

    now = datetime(2026, 11, 19, 12, 0)
    assert ifa.has_moves({}, load=load, now=now)
    assert not ifa.has_moves({'free_agent_show_reported': False}, load=load, now=now)
    kw = dict(load=load, replay_running=lambda pid: False, now_ts=1e9)
    assert ifa.free_agent_idle_image({'free_agent_show_reported': False}, now, **kw) is None


def test_reported_is_marked_in_every_layout():
    base = {'kind': 'signing', 'date': '2026-11-19', 'player_name': 'Jazz Man', 'player_id': 7, 'position': '2B',
            'from_team_id': '147', 'from_team_name': 'New York Yankees', 'to_team_id': '141',
            'to_team_name': 'Toronto Blue Jays', 'terms': '1 yr / $34.5M'}
    reported = dict(base, reported=True)
    assert ifa._verb(reported) == 'REPORTED' and ifa._verb(base) == 'SIGNED'
    with patch('image_free_agents._load_headshot', return_value=None):
        for draw in (lambda m: ifa.draw_free_agent_screen(m, {}, {}),
                     lambda m: ifa.draw_free_agent_grid([m] * 4, {}, {}, dense=False),
                     lambda m: ifa.draw_free_agent_grid([m] * 16, {}, {}, dense=True)):
            for terms in ('1 yr / $34.5M', None):
                assert draw(dict(reported, terms=terms)).tobytes() != draw(dict(base, terms=terms)).tobytes()


@pytest.mark.parametrize('count, dense', [(4, False), (16, True)])
def test_reported_tag_survives_the_dark_mode_portrait_repaste(count, dense):
    base = dict(SIGNING, player_id=7)
    reported = dict(base, reported=True)

    def white_photo(_pid, w=ifa._PHOTO_W, h=ifa._PHOTO_H):
        return Image.new('1', (w, h), 1)

    pastes = []
    real_paste = ifa._paste_rounded

    def spy(img, photo, xy, radius=8):
        pastes.append((xy, photo.size))
        real_paste(img, photo, xy, radius)

    config = {'dark_mode': True}
    with patch('image_free_agents._load_headshot', side_effect=white_photo), \
            patch('image_free_agents._paste_rounded', side_effect=spy):
        tagged = ifa.draw_free_agent_grid([reported] * count, TEAMS, config, dense=dense)
        plain = ifa.draw_free_agent_grid([base] * count, TEAMS, config, dense=dense)
    (x, y), (w, h) = pastes[-1]                       # the last portrait pasted back
    foot = (x + 6, y + h - 12, x + w - 6, y + h - 1)  # inside the rounded corners
    assert plain.crop(foot).convert('L').getextrema() == (255, 255)
    assert tagged.crop(foot).convert('L').getextrema() == (0, 255)
