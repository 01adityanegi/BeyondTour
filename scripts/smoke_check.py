"""Post-deploy smoke and health verification script for BeyondTour.

Usage:
  python scripts/smoke_check.py --base-url https://your-deployment.vercel.app
"""
import argparse
import sys

import requests


def run_smoke_checks(base_url: str) -> int:
    base = base_url.rstrip('/')
    failures = []

    def _check(path: str, expected_status: int = 200, *, check_fn=None):
        try:
            r = requests.get(f'{base}{path}', timeout=(3.0, 10.0), allow_redirects=False)
            if r.status_code != expected_status:
                failures.append(f'{path}: expected {expected_status}, got {r.status_code}')
                return
            if check_fn:
                err = check_fn(r)
                if err:
                    failures.append(f'{path}: {err}')
        except requests.RequestException as exc:
            failures.append(f'{path}: request failed ({exc})')

    _check('/health/live', 200, check_fn=lambda r: None if r.json().get('status') == 'ok' else 'live != ok')
    _check('/health/ready', 200, check_fn=lambda r: None if r.json().get('status') == 'ok' else 'ready != ok')
    _check('/', 200, check_fn=lambda r: None if 'Content-Security-Policy' in r.headers else 'missing CSP header')
    _check('/destinations/', 200)
    _check('/hotels/', 200)
    _check('/safety/emergency-info', 200)
    _check('/sw.js', 200)
    _check('/my-trips/', 302, check_fn=lambda r: None if 'no-store' in (r.headers.get('Cache-Control') or '') else 'missing no-store')

    if failures:
        print('SMOKE CHECK FAILED:')
        for f in failures:
            print(f'  - {f}')
        return 1
    print('All smoke checks passed.')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='BeyondTour Smoke Check')
    parser.add_argument('--base-url', required=True)
    args = parser.parse_args()
    sys.exit(run_smoke_checks(args.base_url))
