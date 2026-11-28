"""Block and favorite strips: the writing half of data/comics/<comic>/prefs.json.

Used by the comic web pages and the Slack bot (and by build_comic_arcs.py, so a
rebuild can't lose a flag saved at the same moment).
"""
import fcntl
import json
import os
import re
import tempfile
from datetime import date

import fetch_comic as fc

KINDS = ('favorites', 'blocked')


def update_prefs(comic, mutate, root=None):
    """Read prefs.json, apply `mutate(dict)`, and write it back atomically under a lock.

    Raises ValueError rather than overwrite a file it can't parse.
    """
    folder = os.path.join(root or fc.COMICS_DIR, comic)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'prefs.json')
    with open(path + '.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prefs: dict = {}
        if os.path.exists(path):
            with open(path) as f:
                prefs = json.load(f)
            if not isinstance(prefs, dict):
                raise ValueError(f'{path} is not a JSON object')
        mutate(prefs)
        fd, tmp = tempfile.mkstemp(dir=folder, suffix='.tmp')
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump(prefs, f, indent=1)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return prefs


def set_flag(comic, day, kind, on=True, root=None):
    """Add or remove `day` (a date) in 'favorites' or 'blocked'. Setting one clears the other."""
    if kind not in KINDS:
        raise ValueError(f'unknown flag {kind!r}')
    iso = day.isoformat()

    def mutate(prefs):
        for name in KINDS:
            values = set(prefs.get(name) or [])
            if name == kind:
                values = values | {iso} if on else values - {iso}
            elif on:
                values -= {iso}
            prefs[name] = sorted(values)

    update_prefs(comic, mutate, root)


_COMMANDS = {'block': ('blocked', True), 'unblock': ('blocked', False),
             'favorite': ('favorites', True), 'favourite': ('favorites', True),
             'unfavorite': ('favorites', False), 'unfavourite': ('favorites', False)}


def handle_command(text, comic, root=None):
    """Reply to a Slack mention like "@bot block" or "@bot favorite 1966-10-31".

    Without a date it means the strip last shown on the display. Returns None when
    the message isn't a comic command.
    """
    words = re.sub(r'<@[^>]+>', ' ', text or '').lower().split()
    if not words or words[0] not in _COMMANDS or len(words) > 2:
        return None
    kind, on = _COMMANDS[words[0]]
    value = words[1] if len(words) == 2 else fc.load_progress(comic).get('shown')
    if not value:
        return 'No comic has been shown yet. Add a date, e.g. `block 1966-10-31`.'
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return f'"{value}" is not a date. Use YYYY-MM-DD.'
    if day not in fc.LocalCacheSource(comic, root).available():
        return f'There is no {comic} strip for {day.isoformat()}.'
    try:
        set_flag(comic, day, kind, on, root)
    except (OSError, ValueError) as exc:
        return f'Could not save: {exc}'
    done = {('blocked', True): 'Blocked', ('blocked', False): 'Unblocked',
            ('favorites', True): 'Added to favorites:', ('favorites', False): 'Removed from favorites:'}
    return f'{done[kind, on]} the {comic} strip from {day.isoformat()}.'
