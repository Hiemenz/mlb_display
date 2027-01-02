"""Mobile-first local web server for editing config/config.yaml and .env.

Standalone entry point, run separately from the cron-triggered main.py
pipeline (it doesn't render or fetch anything itself):

    uv run python src/config_server.py

Binds 0.0.0.0:<config_server_port> (default 8080) so it's reachable from any
phone on the same network. No authentication — trusts the local network.

config/config.yaml is heavily hand-commented, so writes go through
_set_yaml_scalar() (a line-based patch: find "key:", replace only the value)
rather than a full yaml.safe_dump() round-trip, which would strip every
comment. Same idea for .env via _set_env_var().
"""
import argparse
import os
import re
import sys

# Allow running as a standalone script from any directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, redirect, render_template, request, url_for  # noqa: E402

import config_loader  # noqa: E402

_TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates')

app = Flask(__name__, template_folder=_TEMPLATE_DIR)

from comic_server import comic_bp  # noqa: E402  (story-arc pages the comic screen's QR code opens)
app.register_blueprint(comic_bp)

# Curated set of settings worth changing from a phone. Anything not listed
# here is left alone — this is deliberately not a full config editor.
FIELD_SPECS = [
    {'key': 'primary', 'source': 'yaml', 'type': 'text',
     'label': 'Primary Team', 'help': 'Abbreviation shown first / highlighted, e.g. NYY'},
    {'key': 'display_mode', 'source': 'yaml', 'type': 'select',
     'label': 'Display Mode', 'options': ['scoreboard', 'linescore', 'fields', 'scorecard', 'derby', 'quadrant']},
    {'key': 'DISPLAY_MODE', 'source': 'env', 'type': 'select',
     'label': 'Display Mode Override (.env)', 'options': ['', 'scoreboard', 'linescore', 'fields', 'scorecard', 'derby', 'quadrant'],
     'help': 'Overrides Display Mode above when set. Leave blank to use it.'},
    {'key': 'morning_alternate_quadrant', 'source': 'yaml', 'type': 'bool',
     'label': 'Morning: Include Quadrant',
     'help': 'Three-way morning rotation: today → yesterday → quadrant, 5 min each.'},
    {'key': 'quadrant_grain', 'source': 'yaml', 'type': 'select',
     'label': 'Quadrant Window', 'options': ['season', 'month', 'week', 'rotate'],
     'help': 'Which window the quadrant chart plots. "rotate" cycles all three.'},
    {'key': 'quadrant_rotate_minutes', 'source': 'yaml', 'type': 'text',
     'label': 'Quadrant Rotate (min)', 'help': 'Minutes per window when Quadrant Window is "rotate".'},
    {'key': 'league_mode', 'source': 'yaml', 'type': 'select',
     'label': 'League Mode', 'options': ['mlb', 'aaa']},
    {'key': 'show_leaders_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Season Leaders Panel'},
    {'key': 'show_series_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Series Leaders Panel'},
    {'key': 'show_transactions_ticker', 'source': 'yaml', 'type': 'bool', 'label': 'Transactions Ticker'},
    {'key': 'show_lineup_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Batting Lineup Panel'},
    {'key': 'show_deadline_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Trade Deadline Countdown'},
    {'key': 'trade_deadline', 'source': 'yaml', 'type': 'text', 'label': 'Trade Deadline Date/Time',
     'help': 'Local ET, format YYYY-MM-DD HH:MM, e.g. 2026-08-03 18:00 — update once MLB announces it'},
    {'key': 'show_news_panel', 'source': 'yaml', 'type': 'bool', 'label': 'News Headlines Panel'},
    {'key': 'news_team_only', 'source': 'yaml', 'type': 'bool', 'label': 'News: Team Only'},
    {'key': 'show_magic_numbers', 'source': 'yaml', 'type': 'bool', 'label': 'Magic/Elim Numbers'},
    {'key': 'sidebar_magic_badges', 'source': 'yaml', 'type': 'bool', 'label': 'M/E Badges on Sidebar'},
    {'key': 'show_streaks_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Hot Hitters Panel'},
    {'key': 'show_scoreless_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Hot Arms Panel'},
    {'key': 'show_prediction_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Prediction Tile',
     'help': 'Win chance, next pitch and at-bat odds for the live game.'},
    {'key': 'show_bullpen_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Bullpen Usage Tiles',
     'help': 'Two tiles: relief pitches thrown recently by your team and today\'s opponent.'},
    {'key': 'show_series_panel', 'source': 'yaml', 'type': 'bool', 'label': 'Playoff Series Tiles',
     'help': 'Wild Card series tiles with win dots and game scores. Needs playoff_bracket.json.'},
    {'key': 'show_debug_overlay', 'source': 'yaml', 'type': 'bool', 'label': 'Debug Overlay'},
    {'key': 'replay_date', 'source': 'yaml', 'type': 'text',
     'label': 'Replay Date', 'help': 'Date to replay (YYYY-MM-DD). Leave blank when not replaying.'},
    {'key': 'replay_step_minutes', 'source': 'yaml', 'type': 'text',
     'label': 'Replay Step (min)', 'help': 'Baseball minutes advanced per display refresh (default 1).'},
    {'key': 'replay_delay_seconds', 'source': 'yaml', 'type': 'text',
     'label': 'Replay Delay (sec)', 'help': 'Real seconds between display updates (default 20).'},
    {'key': 'offseason_replay', 'source': 'yaml', 'type': 'bool', 'label': 'Off-Season Replay',
     'help': 'After the World Series, replay a random past game day on the idle screen.'},
    {'key': 'idle_comic_rotation', 'source': 'yaml', 'type': 'bool', 'label': 'Comic Screen',
     'help': 'When idle, show comic strips in date order (strips from data/comics/).'},
    {'key': 'comic_arc_minutes', 'source': 'yaml', 'type': 'text', 'label': 'Comic: Minutes per Strip',
     'help': 'A strip stays at least this long; the next one follows the next time the comic is shown.'},
    {'key': 'comic_qr', 'source': 'yaml', 'type': 'bool', 'label': 'Comic: QR Code',
     'help': 'Show a QR code that opens the current strip on the comic web server.'},
    {'key': 'idle_free_agent_rotation', 'source': 'yaml', 'type': 'bool', 'label': 'Free-Agent Signing Cards',
     'help': 'Off-season: rotate cards for major-league free-agent signings (old team, new team, terms).'},
    {'key': 'use_team_logos', 'source': 'yaml', 'type': 'bool', 'label': 'Team Logos'},
    {'key': 'show_standings_sidebar', 'source': 'yaml', 'type': 'bool', 'label': 'Standings Sidebar'},
    {'key': 'show_wildcard_standings', 'source': 'yaml', 'type': 'bool', 'label': 'Wildcard Standings Strip'},
    {'key': 'wide_cell_always', 'source': 'yaml', 'type': 'bool', 'label': 'Always Show Wide Cell'},
    {'key': 'FEATURED_TEAM_FULLSCREEN', 'source': 'env', 'type': 'bool', 'label': 'Fullscreen Featured Game'},
    {'key': 'LEAGUE_MODE', 'source': 'env', 'type': 'select',
     'label': 'League Mode Override (.env)', 'options': ['', 'mlb', 'aaa'],
     'help': 'Overrides League Mode above when set. Leave blank to use it.'},
]

def _set_yaml_scalar(path, key, value):
    """Patch a single top-level "key: value" line in a YAML file in place,
    leaving every comment/blank-line/other key untouched. Appends the line
    if the key isn't present yet."""
    with open(path) as f:
        lines = f.readlines()
    pattern = re.compile(rf'^{re.escape(key)}:\s')
    for i, line in enumerate(lines):
        if pattern.match(line):
            lines[i] = f'{key}: {value}\n'
            break
    else:
        lines.append(f'{key}: {value}\n')
    with open(path, 'w') as f:
        f.writelines(lines)


def _set_env_var(path, key, value):
    """Patch a single "KEY=value" line in a .env file in place, appending
    it if the key isn't present yet (and the file itself if missing)."""
    lines = []
    if os.path.exists(path):
        with open(path) as f:
            lines = f.readlines()
    pattern = re.compile(rf'^{re.escape(key)}=')
    for i, line in enumerate(lines):
        if pattern.match(line):
            lines[i] = f'{key}={value}\n'
            break
    else:
        lines.append(f'{key}={value}\n')
    with open(path, 'w') as f:
        f.writelines(lines)


def _current_values():
    """Current values."""
    config = config_loader.load_config()
    env = config_loader.read_env_file()
    values = {}
    for spec in FIELD_SPECS:
        if spec['source'] == 'yaml':
            values[spec['key']] = config.get(spec['key'])
        else:
            values[spec['key']] = env.get(spec['key'], '')
    return values


@app.route('/', methods=['GET'])
def index():
    """Index."""
    return render_template(
        'config_server.html',
        fields=FIELD_SPECS,
        values=_current_values(),
        saved=request.args.get('saved') == '1',
    )


@app.route('/save', methods=['POST'])
def save():
    """Handle POST /save: write updated config.yaml and .env values from the submitted form."""
    for spec in FIELD_SPECS:
        key = spec['key']
        path = config_loader._DEFAULT_CONFIG if spec['source'] == 'yaml' else config_loader._ENV_FILE
        if spec['type'] == 'bool':
            value = 'true' if request.form.get(key) == 'on' else 'false'
        elif spec['source'] == 'yaml':
            # Quote so bare team abbreviations / mode strings are always
            # valid YAML scalars regardless of characters typed in.
            value = f'"{request.form.get(key, "").strip()}"'
        else:
            value = request.form.get(key, '').strip()

        if spec['source'] == 'yaml':
            _set_yaml_scalar(path, key, value)
        else:
            _set_env_var(path, key, value)

    return redirect(url_for('index', saved='1'))


def main():  # pragma: no cover
    """Main."""
    parser = argparse.ArgumentParser(description='Mobile-first config editor for mlb_display.')
    parser.add_argument('--port', type=int, default=None, help='Override config_server_port from config.yaml')
    args = parser.parse_args()

    config = config_loader.load_config()
    port = args.port or config.get('config_server_port', 8080)
    app.run(host='0.0.0.0', port=port)  # noqa: S104 -- deliberately LAN-reachable, no auth by design


if __name__ == '__main__':  # pragma: no cover
    main()
