"""Features for the prediction models, shared by training and the display.

Training (scripts/ml_build.py) and live inference (predict.py) both build their
model inputs here, so a feature cannot mean one thing when the model learns it
and another when the display asks for a prediction. Pure Python: the display
machine needs no numeric libraries.

walk_game() turns a Stats API game feed into one snapshot per pitch, each
holding only what was known before that pitch was thrown.
"""

PITCH_TYPES = ['FF', 'SI', 'FC', 'SL', 'ST', 'CU', 'CH', 'FS']
_PITCH_CODES = {
    'FF': 'FF', 'FA': 'FF', 'SI': 'SI', 'FT': 'SI', 'FC': 'FC', 'SL': 'SL', 'ST': 'ST',
    'CU': 'CU', 'KC': 'CU', 'CS': 'CU', 'SV': 'CU', 'CH': 'CH', 'FS': 'FS', 'FO': 'FS',
    'SC': 'FS',
}

PLAY_TYPES = ['K', 'BB', '1B', 'XBH', 'HR', 'GO', 'AO']
_PLAY_EVENTS = {
    'strikeout': 'K', 'strikeout_double_play': 'K',
    'walk': 'BB', 'intent_walk': 'BB', 'hit_by_pitch': 'BB',
    'single': '1B', 'double': 'XBH', 'triple': 'XBH', 'home_run': 'HR',
    'force_out': 'GO', 'grounded_into_double_play': 'GO', 'fielders_choice': 'GO',
    'fielders_choice_out': 'GO', 'field_error': 'GO', 'sac_bunt': 'GO',
    'sac_bunt_double_play': 'GO',
    'sac_fly': 'AO', 'sac_fly_double_play': 'AO',
}
# field_out / double_play cover both kinds; the event name tells them apart.
_AIR_EVENTS = ('Flyout', 'Lineout', 'Pop Out', 'Bunt Pop Out', 'Bunt Lineout')

N_PITCH = len(PITCH_TYPES)
N_PLAY = len(PLAY_TYPES)

# Shrinkage: how many league-average observations each player starts with.
_K_MIX, _K_SPLIT, _K_RATE, _K_TEAM = 60.0, 40.0, 150.0, 30.0


def pitch_class(code):
    """Index into PITCH_TYPES, or None for eephus, knuckleball, pitchout, unknown."""
    name = _PITCH_CODES.get(code)
    return None if name is None else PITCH_TYPES.index(name)


def play_class(event_type, event):
    """Index into PLAY_TYPES for a finished plate appearance, else None."""
    if event_type in ('field_out', 'double_play', 'triple_play'):
        name = 'AO' if event in _AIR_EVENTS else 'GO'
    else:
        name = _PLAY_EVENTS.get(event_type)
    return None if name is None else PLAY_TYPES.index(name)


def count_group(balls, strikes):
    """0 pitcher ahead, 1 even, 2 pitcher behind, 3 two strikes."""
    if strikes >= 2:
        return 3
    if strikes > balls:
        return 0
    return 1 if strikes == balls else 2


def _apply_runners(bases, runners):
    """Move runners on a {1, 2, 3} set. Leaving bases all go first, then arrivals."""
    ends = []
    for r in runners:
        move = r.get('movement') or {}
        start = {'1B': 1, '2B': 2, '3B': 3}.get(move.get('start'))
        end = {'1B': 1, '2B': 2, '3B': 3}.get(move.get('end'))
        if start:
            bases.discard(start)
        if end and not move.get('isOut'):
            ends.append(end)
    bases.update(ends)


class GameState:
    """Replays a game feed play by play, tracking everything a model may see."""

    def __init__(self, regular_season=True):
        self.regular_season = regular_season
        self.inning, self.top, self.outs = 1, True, 0
        self.bases = set()
        self.away, self.home = 0, 0
        # pitcher id -> {'n': pitches, 'mix': [..], 'bf': batters faced}
        self.pitchers = {}
        self.starters = {}  # 'home' / 'away' -> pitcher id

    def start_half(self, inning, top):
        if (inning, top) == (self.inning, self.top):
            return
        self.inning, self.top, self.outs = inning, top, 0
        self.bases = {2} if (inning >= 10 and self.regular_season) else set()

    def today(self, pitcher_id):
        return self.pitchers.setdefault(pitcher_id, {'n': 0, 'mix': [0] * N_PITCH, 'bf': 0})

    def snapshot(self, matchup, balls, strikes, outs, pa_pitches):
        """The situation facing the next pitch. pa_pitches: classes seen this at-bat."""
        pid = matchup['pitcher']['id']
        bid = matchup['batter']['id']
        throws = (matchup.get('pitchHand') or {}).get('code') or 'R'
        bats = (matchup.get('batSide') or {}).get('code') or 'R'
        if bats == 'S':
            bats = 'L' if throws == 'R' else 'R'
        today = self.today(pid)
        side = 'home' if self.top else 'away'
        self.starters.setdefault(side, pid)
        return {
            'inning': self.inning, 'top': self.top, 'outs': outs,
            'bases': (1 in self.bases) + 2 * (2 in self.bases) + 4 * (3 in self.bases),
            'away': self.away, 'home': self.home, 'balls': balls, 'strikes': strikes,
            'batter': bid, 'pitcher': pid, 'bats': bats, 'throws': throws,
            'pa_pitch': len(pa_pitches),
            'prev1': pa_pitches[-1] if pa_pitches else None,
            'prev2': pa_pitches[-2] if len(pa_pitches) > 1 else None,
            'today_n': today['n'], 'today_mix': list(today['mix']), 'today_bf': today['bf'],
            'starter': pid == self.starters[side],
        }


def walk_game(feed, state=None):
    """Yield (kind, snapshot) over a feed's plays.

    kind 'pa' is the start of a plate appearance (snapshot['play'] = its result);
    kind 'pitch' is each pitch (snapshot['pitch'] = its class, snapshot['play'] =
    how the at-bat ended). Pass a GameState to read where things stand afterwards.
    """
    game_type = (feed.get('gameData', {}).get('game') or {}).get('type', 'R')
    state = state or GameState(regular_season=game_type == 'R')
    for play in feed.get('liveData', {}).get('plays', {}).get('allPlays', []):
        about, matchup = play.get('about') or {}, play.get('matchup') or {}
        if 'pitcher' not in matchup or 'batter' not in matchup:
            continue
        state.start_half(about.get('inning', state.inning), about.get('isTopInning', state.top))
        result = play.get('result') or {}
        done = about.get('isComplete', False)
        outcome = play_class(result.get('eventType'), result.get('event')) if done else None
        today = state.today(matchup['pitcher']['id'])
        events = play.get('playEvents') or []
        runners = play.get('runners') or []
        moves = {}
        for r in runners:
            moves.setdefault((r.get('details') or {}).get('playIndex', len(events)), []).append(r)

        balls, strikes, outs = 0, 0, state.outs
        seen = []
        out_rows = []
        pa_start = None
        for i, ev in enumerate(events):
            if ev.get('isPitch'):
                snap = state.snapshot(matchup, balls, strikes, outs, seen)
                if pa_start is None:
                    pa_start = snap
                cls = pitch_class(((ev.get('details') or {}).get('type') or {}).get('code'))
                snap['pitch'], snap['play'] = cls, outcome
                out_rows.append(('pitch', snap))
                today['n'] += 1
                if cls is not None:
                    today['mix'][cls] += 1
                    seen.append(cls)
            count = ev.get('count') or {}
            balls = count.get('balls', balls)
            strikes = count.get('strikes', strikes)
            outs = count.get('outs', outs)
            # The last event's movements are the result itself; applied below.
            if i < len(events) - 1 and i in moves:
                _apply_runners(state.bases, moves.pop(i))

        if pa_start is not None:
            yield 'pa', dict(pa_start, play=outcome)
        yield from out_rows

        for index in sorted(moves):
            _apply_runners(state.bases, moves[index])
        state.outs = (play.get('count') or {}).get('outs', outs)
        if done:
            today['bf'] += 1
            state.away = result.get('awayScore', state.away)
            state.home = result.get('homeScore', state.home)


def scored_rest_of_half(rows, away, home):
    """For each walk_game() row, 1 if the batting team scored from then to the
    end of its half inning. away, home: the score after the last play."""
    end, following = {}, (away, home)
    for _, s in reversed(rows):
        half = (s['inning'], s['top'])
        if half not in end:
            end[half] = following
        following = (s['away'], s['home'])
    return [int(end[(s['inning'], s['top'])][not s['top']] > s['away' if s['top'] else 'home'])
            for _, s in rows]


def next_snapshot(feed):
    """The snapshot for the pitch about to be thrown in a live feed, or None.

    None between half innings (no batter is up yet) or before the first pitch.
    """
    game_type = (feed.get('gameData', {}).get('game') or {}).get('type', 'R')
    state = GameState(regular_season=game_type == 'R')
    for _ in walk_game(feed, state):
        pass
    live = feed.get('liveData', {})
    current = live.get('plays', {}).get('currentPlay') or {}
    linescore = live.get('linescore') or {}
    if not current.get('matchup'):
        return None
    if not (current.get('about') or {}).get('isComplete'):
        balls, strikes, outs, seen = 0, 0, state.outs, []
        for ev in current.get('playEvents') or []:
            if ev.get('isPitch'):
                cls = pitch_class(((ev.get('details') or {}).get('type') or {}).get('code'))
                if cls is not None:
                    seen.append(cls)
            count = ev.get('count') or {}
            balls, strikes = count.get('balls', balls), count.get('strikes', strikes)
            outs = count.get('outs', outs)
        return state.snapshot(current['matchup'], balls, strikes, outs, seen)

    # The at-bat is over: the linescore names who is up next.
    if linescore.get('inningState') not in ('Top', 'Bottom') or state.outs >= 3:
        return None
    batter = (linescore.get('offense') or {}).get('batter')
    pitcher = (linescore.get('defense') or {}).get('pitcher')
    if not batter or not pitcher or batter.get('id') == current['matchup']['batter']['id']:
        return None
    people = feed.get('gameData', {}).get('players') or {}
    matchup = {
        'batter': batter, 'pitcher': pitcher,
        'batSide': (people.get(f"ID{batter['id']}") or {}).get('batSide'),
        'pitchHand': (people.get(f"ID{pitcher['id']}") or {}).get('pitchHand'),
    }
    state.start_half(linescore.get('currentInning', state.inning),
                     linescore.get('inningState') == 'Top')
    return state.snapshot(matchup, 0, 0, state.outs, [])


def half_break_snapshot(feed):
    """Game situation between half innings, for the win model only."""
    game_type = (feed.get('gameData', {}).get('game') or {}).get('type', 'R')
    state = GameState(regular_season=game_type == 'R')
    for _ in walk_game(feed, state):
        pass
    if state.outs >= 3:
        state.start_half(state.inning if state.top else state.inning + 1, not state.top)
    return {
        'inning': state.inning, 'top': state.top, 'outs': state.outs,
        'bases': (1 in state.bases) + 2 * (2 in state.bases) + 4 * (3 in state.bases),
        'away': state.away, 'home': state.home, 'balls': 0, 'strikes': 0,
        'pitcher': None, 'today_n': 0,
    }


def _bump(table, key, size, index, amount=1):
    row = table.get(key)
    if row is None:
        row = table[key] = [0] * size
    row[index] += amount


def _smooth(counts, prior, strength):
    total = sum(counts) if counts else 0
    if not total:
        return list(prior), 0
    return [(c + strength * p) / (total + strength) for c, p in zip(counts, prior)], total


class Priors:
    """What was known about players and teams before a game started.

    Keys are strings so the whole thing round-trips through JSON.
    """

    _TABLES = ('p_mix', 'p_side', 'p_count', 'p_play', 'b_mix', 'b_play')

    def __init__(self, data=None):
        data = data or {}
        for name in self._TABLES:
            setattr(self, name, data.get(name, {}))
        self.lg_mix = data.get('lg_mix') or [1] * N_PITCH
        self.lg_play = data.get('lg_play') or [1] * N_PLAY
        self.team_prior = data.get('team_prior', {})

    def to_dict(self):
        out = {name: getattr(self, name) for name in self._TABLES}
        out.update(lg_mix=self.lg_mix, lg_play=self.lg_play, team_prior=self.team_prior)
        return out

    def add(self, kind, s):
        """Record one walk_game() row after its game has been featurised."""
        pid, bid = str(s['pitcher']), str(s['batter'])
        if kind == 'pitch':
            cls = s['pitch']
            if cls is None:
                return
            _bump(self.p_mix, pid, N_PITCH, cls)
            _bump(self.p_side, f"{pid}{s['bats']}", N_PITCH, cls)
            _bump(self.p_count, f"{pid}:{count_group(s['balls'], s['strikes'])}", N_PITCH, cls)
            _bump(self.b_mix, f"{bid}{s['throws']}", N_PITCH, cls)
            self.lg_mix[cls] += 1
        elif s['play'] is not None:
            _bump(self.p_play, pid, N_PLAY, s['play'])
            _bump(self.b_play, f"{bid}{s['throws']}", N_PLAY, s['play'])
            self.lg_play[s['play']] += 1

    def decay(self, factor=0.5):
        """Fade old seasons so a pitcher's new repertoire shows up quickly."""
        for name in self._TABLES:
            table = getattr(self, name)
            for key, row in list(table.items()):
                row = [round(c * factor, 2) for c in row]
                if sum(row) < 1:
                    del table[key]
                else:
                    table[key] = row

    # ── lookups ────────────────────────────────────────────────────────────

    def league_mix(self):
        total = sum(self.lg_mix)
        return [c / total for c in self.lg_mix]

    def league_play(self):
        total = sum(self.lg_play)
        return [c / total for c in self.lg_play]

    def pitcher_mix(self, s):
        """(overall, vs this side, in this count, sample size) pitch shares."""
        pid = str(s['pitcher'])
        overall, n = _smooth(self.p_mix.get(pid), self.league_mix(), _K_MIX)
        side, _ = _smooth(self.p_side.get(f"{pid}{s['bats']}"), overall, _K_SPLIT)
        key = f"{pid}:{count_group(s['balls'], s['strikes'])}"
        in_count, _ = _smooth(self.p_count.get(key), overall, _K_SPLIT)
        return overall, side, in_count, n

    def batter_mix(self, s):
        return _smooth(self.b_mix.get(f"{s['batter']}{s['throws']}"),
                       self.league_mix(), _K_MIX)[0]

    def batter_play(self, s):
        return _smooth(self.b_play.get(f"{s['batter']}{s['throws']}"),
                       self.league_play(), _K_RATE)

    def pitcher_play(self, pitcher_id):
        return _smooth(self.p_play.get(str(pitcher_id)), self.league_play(), _K_RATE)

    def team_strength(self, team_id, wins, losses):
        """Win rate so far, leaning on last season until there is enough of this one."""
        prior = self.team_prior.get(str(team_id), 0.5)
        return (wins + _K_TEAM * prior) / (wins + losses + _K_TEAM)


def _situation(s):
    return [
        s['balls'], s['strikes'], s['outs'],
        s['bases'] & 1, (s['bases'] >> 1) & 1, (s['bases'] >> 2) & 1,
        s['inning'],
        (s['home'] - s['away']) if s['top'] else (s['away'] - s['home']),  # pitcher's lead
    ]


_SITUATION_NAMES = ['balls', 'strikes', 'outs', 'on1', 'on2', 'on3', 'inning', 'pitcher_lead']


def _names(prefix, labels):
    return [f'{prefix}_{x}' for x in labels]


PITCH_FEATURES = (
    _SITUATION_NAMES
    + ['bats_left', 'throws_left', 'pa_pitch', 'prev1', 'prev2', 'today_n', 'today_bf',
       'starter', 'pitcher_sample']
    + _names('p_mix', PITCH_TYPES) + _names('p_side', PITCH_TYPES)
    + _names('p_count', PITCH_TYPES) + _names('today', PITCH_TYPES)
    + _names('b_mix', PITCH_TYPES)
)


def pitch_features(s, priors):
    overall, side, in_count, n = priors.pitcher_mix(s)
    today, _ = _smooth(s['today_mix'], overall, 15.0)
    return (
        _situation(s)
        + [int(s['bats'] == 'L'), int(s['throws'] == 'L'), s['pa_pitch'],
           -1 if s['prev1'] is None else s['prev1'],
           -1 if s['prev2'] is None else s['prev2'],
           s['today_n'], s['today_bf'], int(s['starter']), min(n, 5000)]
        + overall + side + in_count + today + priors.batter_mix(s)
    )


PLAY_FEATURES = (
    _SITUATION_NAMES
    + ['bats_left', 'throws_left', 'today_n', 'today_bf', 'starter',
       'batter_sample', 'pitcher_sample']
    + _names('b_play', PLAY_TYPES) + _names('p_play', PLAY_TYPES)
    + _names('lg_play', PLAY_TYPES)
)


def play_features(s, priors):
    batter, bn = priors.batter_play(s)
    pitcher, pn = priors.pitcher_play(s['pitcher'])
    return (
        _situation(s)
        + [int(s['bats'] == 'L'), int(s['throws'] == 'L'), s['today_n'], s['today_bf'],
           int(s['starter']), min(bn, 3000), min(pn, 3000)]
        + batter + pitcher + priors.league_play()
    )


WIN_FEATURES = [
    'home_lead', 'inning', 'top', 'outs', 'on1', 'on2', 'on3', 'balls', 'strikes',
    'outs_left_away', 'outs_left_home', 'lead_per_out_left', 'batting_home_lead_if_on_base',
    'home_strength', 'away_strength', 'home_sp_k', 'home_sp_bb', 'home_sp_hr',
    'away_sp_k', 'away_sp_bb', 'away_sp_hr',
    'pit_k', 'pit_bb', 'pit_hr', 'pit_pitches',
]


def win_features(s, priors, game):
    """game: {'home_strength', 'away_strength', 'home_sp', 'away_sp'}."""
    lead = s['home'] - s['away']
    inning, top = s['inning'], s['top']
    left_away = max(0, 27 - 3 * (inning - 1) - (s['outs'] if top else 3)) if inning <= 9 \
        else (3 - s['outs'] if top else 0)
    left_home = max(0, 27 - 3 * (inning - 1) - (0 if top else s['outs'])) if inning <= 9 \
        else (3 if top else 3 - s['outs'])
    runners = bin(s['bases']).count('1')
    league = priors.league_play()
    k, bb, hr = PLAY_TYPES.index('K'), PLAY_TYPES.index('BB'), PLAY_TYPES.index('HR')

    def rates(pitcher_id):
        r = priors.pitcher_play(pitcher_id)[0] if pitcher_id else league
        return [r[k], r[bb], r[hr]]

    return (
        [lead, inning, int(top), s['outs'], s['bases'] & 1, (s['bases'] >> 1) & 1,
         (s['bases'] >> 2) & 1, s['balls'], s['strikes'], left_away, left_home,
         lead / ((left_away + left_home + 1) ** 0.5),
         0 if top else lead + runners,
         game['home_strength'], game['away_strength']]
        + rates(game.get('home_sp')) + rates(game.get('away_sp'))
        + rates(s.get('pitcher')) + [s['today_n']]
    )
