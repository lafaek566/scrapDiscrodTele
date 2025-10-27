#!/usr/bin/env python3
"""Run a full export via the Flask test client and print/log results.

Usage (example):
  export TELEGRAM_API_ID=...
  export TELEGRAM_API_HASH=...
  export TELETHON_SESSION=telegram_mtproto_session
  python3 scripts/run_export_full.py --platform telegram --subgroup -1001283100993 --start "2025-10-19 00:00:00" --end "2025-10-26 23:59:59"

This script is intended to be run under nohup or as a background job and writes
its output to stdout/stderr which you can redirect to a log file.
"""

import argparse
import json
import time
import os
import sys
import logging

# ensure project root is on sys.path so `from app import app` works when running
# this script from the `scripts/` directory or via other working directories.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import app

# configure file logger per-subgroup; will also print minimal lines to stdout
logger = logging.getLogger('export_full')
logger.setLevel(logging.DEBUG)
handler = None


def ensure_logger(subgroup):
    global handler
    if handler:
        return
    logfn = f"export_full_{subgroup}.log"
    handler = logging.FileHandler(logfn, encoding='utf-8')
    handler.setLevel(logging.DEBUG)
    fmt = logging.Formatter('%(asctime)s %(levelname)s: %(message)s')
    handler.setFormatter(fmt)
    logger.addHandler(handler)
    # also print info to stdout
    sh = logging.StreamHandler()
    sh.setLevel(logging.INFO)
    sh.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(sh)


def run_export(payload):
    logger.info("Starting export with payload: %s", json.dumps(payload, ensure_ascii=False))
    t0 = time.time()
    with app.test_client() as c:
        r = c.post('/api/export', json=payload)
        logger.info('STATUS %s', r.status_code)
        try:
            jr = r.get_json()
        except Exception:
            jr = None
        logger.info('RESPONSE JSON: %s', json.dumps(jr, ensure_ascii=False))
    logger.info('Elapsed: %s seconds', time.time() - t0)
    return jr


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--platform', default='telegram')
    p.add_argument('--subgroup', required=True)
    p.add_argument('--start', required=True)
    p.add_argument('--end', required=True)
    p.add_argument('--formats', nargs='+', default=['csv','html'])
    args = p.parse_args()

    payload = {
        'platform': args.platform,
        'subgroup_id': str(args.subgroup),
        'start_date': args.start,
        'end_date': args.end,
        'formats': args.formats,
        'force_mtproto': True,
    }

    ensure_logger(args.subgroup)
    jr = run_export(payload)
    if jr and jr.get('files'):
        logger.info('\nExport files:')
        for f in jr.get('files'):
            logger.info(' - %s', f)
    else:
        logger.error('\nNo files in response; check logs for errors')


if __name__ == '__main__':
    main()
