#!/usr/bin/env python3
"""Serve the tracker locally and keep its records fresh.

    python3 serve.py [port]     default: 8119

On a day the Senate sits it checks every minute; otherwise every ten. update.py decides
which sources are due, so a check usually costs one small request to the Press Gallery.
"""
import functools
import http.server
import json
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8119
sys.path.insert(0, ROOT)
from update import now_eastern  # noqa: E402


def pause():
    try:
        with open(os.path.join(ROOT, 'site', 'data.json'), encoding='utf-8') as f:
            d = json.load(f)
    except (OSError, ValueError):
        return 60
    today = now_eastern().date().isoformat()
    sits = not d['days'][-1]['close'] or any(x['d'] == today and not x.get('pf') for x in d['days'] + d['future'])
    return 60 if sits else 600


def refresh():
    while True:
        # A separate process, so a parsing failure never takes the site down; old data stays up.
        subprocess.run([sys.executable, os.path.join(ROOT, 'update.py')])
        time.sleep(pause())


if __name__ == '__main__':
    threading.Thread(target=refresh, daemon=True).start()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=os.path.join(ROOT, 'site'))
    print(f'Senate floor tracker: http://localhost:{PORT}', flush=True)
    http.server.ThreadingHTTPServer(('127.0.0.1', PORT), handler).serve_forever()
