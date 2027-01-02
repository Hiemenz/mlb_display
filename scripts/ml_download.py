#!/usr/bin/env python3
"""Download historical play-by-play for the prediction models.

One gzipped JSON per game under data/ml/raw/<season>/<gamePk>.json.gz (gitignored).
Re-running only fetches what is missing.

    uv run python scripts/ml_download.py --seasons 2022 2023 2024 2025 2026
"""
import argparse
import gzip
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = 'https://statsapi.mlb.com/api'

# Keeps each game to ~7 KB on the wire instead of ~120 KB.
FIELDS = (
    'gamePk,gameData,datetime,officialDate,dateTime,game,type,gameNumber,teams,away,home,id,'
    'probablePitchers,venue,liveData,plays,allPlays,result,eventType,awayScore,homeScore,'
    'event,about,inning,isTopInning,isComplete,atBatIndex,matchup,batter,pitcher,batSide,pitchHand,'
    'code,count,balls,strikes,outs,playEvents,isPitch,details,type,runners,movement,start,end,'
    'isOut,runner,playIndex,pitchData,startSpeed'
)


def season_games(session, season, game_types='R,F,D,L,W'):
    """[(gamePk, officialDate)] for every completed regular-season and playoff game."""
    r = session.get(f'{API}/v1/schedule', timeout=60, params={
        'sportId': 1, 'season': season, 'gameType': game_types})
    r.raise_for_status()
    games = {}
    for day in r.json().get('dates', []):
        for g in day.get('games', []):
            if g['status']['detailedState'] in ('Final', 'Completed Early', 'Game Over'):
                games[g['gamePk']] = g['officialDate']
    return sorted(games.items(), key=lambda kv: (kv[1], kv[0]))


def fetch_game(session, game_pk, path):
    for attempt in range(4):
        try:
            r = session.get(f'{API}/v1.1/game/{game_pk}/feed/live',
                            params={'fields': FIELDS}, timeout=30)
            r.raise_for_status()
            data = r.json()
            tmp = path + '.tmp'
            with gzip.open(tmp, 'wt') as f:
                json.dump(data, f, separators=(',', ':'))
            os.replace(tmp, path)
            return True
        except (requests.RequestException, ValueError):
            time.sleep(2 ** attempt)
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--seasons', type=int, nargs='+', required=True)
    ap.add_argument('--data-dir', default=os.path.join(ROOT, 'data', 'ml'))
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--game-types', default='R,F,D,L,W', help='S is spring training')
    args = ap.parse_args()
    session = requests.Session()
    failed = []
    for season in args.seasons:
        out = os.path.join(args.data_dir, 'raw', str(season))
        os.makedirs(out, exist_ok=True)
        todo = [(pk, os.path.join(out, f'{pk}.json.gz')) for pk, _ in season_games(session, season, args.game_types)]
        todo = [(pk, p) for pk, p in todo if not os.path.exists(p)]
        print(f'{season}: {len(todo)} games to fetch', flush=True)
        with ThreadPoolExecutor(args.workers) as pool:
            jobs = {pool.submit(fetch_game, session, pk, p): pk for pk, p in todo}
            for n, job in enumerate(as_completed(jobs), 1):
                if not job.result():
                    failed.append(jobs[job])
                if n % 500 == 0:
                    print(f'  {season}: {n}/{len(todo)}', flush=True)
    print(f'done, {len(failed)} failed: {failed[:20]}')


if __name__ == '__main__':
    main()
