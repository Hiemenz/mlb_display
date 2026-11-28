"""Web server for reading every cached comic from any device on your network.

    uv run python src/comic_web.py [--port 8081]

Then open http://<this machine>:8081/ . Run scripts/install_comic_web.sh to run it at
boot. The pages live in src/comic_server.py. No authentication: LAN use only.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, redirect, url_for  # noqa: E402

import config_loader  # noqa: E402
from comic_server import comic_bp  # noqa: E402


def create_app():
    app = Flask(__name__)
    app.register_blueprint(comic_bp)
    app.add_url_rule('/', 'home', lambda: redirect(url_for('comic.library')))
    return app


def main():  # pragma: no cover
    parser = argparse.ArgumentParser(description='Serve the cached comics on your network.')
    parser.add_argument('--port', type=int, help='override comic_server_port from config.yaml')
    args = parser.parse_args()
    port = args.port or int(config_loader.load_config().get('comic_server_port', 8081))
    create_app().run(host='0.0.0.0', port=port, threaded=True)  # noqa: S104 -- LAN-reachable by design


if __name__ == '__main__':  # pragma: no cover
    main()
