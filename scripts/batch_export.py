#!/usr/bin/env python3
"""Batch export helper.

Splits a large date range into smaller windows (daily by default) and runs
exports for each window via the Flask test client. Writes per-batch logs and
provides a summary at the end.

Usage example:
  export TELEGRAM_API_ID=...
  export TELEGRAM_API_HASH=...
  export TELETHON_SESSION=...
  python3 scripts/batch_export.py --platform telegram --subgroup -1001234567890 --start 2025-01-01 --end 2025-01-31 --window-days 7

"""
import argparse
from datetime import datetime, timedelta
import json
from app import app


def run_export(payload):
    with app.test_client() as c:
        r = c.post('/api/export', json=payload)
        return r.get_json()


def daterange_chunks(start_dt, end_dt, days):
    cur = start_dt
    delta = timedelta(days=days)
    while cur <= end_dt:
        nxt = min(end_dt, cur + delta - timedelta(seconds=1))
        yield cur, nxt
        cur = nxt + timedelta(seconds=1)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--platform', required=True)
    p.add_argument('--subgroup', required=True)
    p.add_argument('--start', required=True)
    p.add_argument('--end', required=True)
    p.add_argument('--window-days', type=int, default=7)
    args = p.parse_args()

    start_dt = datetime.fromisoformat(args.start)
    end_dt = datetime.fromisoformat(args.end)

    results = []
    for s, e in daterange_chunks(start_dt, end_dt, args.window_days):
        payload = {
            'platform': args.platform,
            'subgroup_id': args.subgroup,
            'start_date': s.strftime('%Y-%m-%d %H:%M:%S'),
            'end_date': e.strftime('%Y-%m-%d %H:%M:%S'),
            'formats': ['csv','html'],
            'force_mtproto': True,
        }
        print('Running batch:', payload['start_date'], '->', payload['end_date'])
        jr = run_export(payload)
        print('Result:', json.dumps(jr or {}, ensure_ascii=False))
        results.append(jr)

    # summary
    total = 0
    for r in results:
        if r and r.get('export_meta'):
            total += r['export_meta'].get('total_messages', 0)
    print('\nBatch export complete. Total messages exported across batches:', total)
