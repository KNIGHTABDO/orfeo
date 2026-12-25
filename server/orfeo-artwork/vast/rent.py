#!/usr/bin/env python3
"""Rents one vast.ai GPU, lets it render every queued cover, and always destroys it.

  rent.py offers                     cheapest suitable machines (no key needed)
  rent.py run [--budget 1.0] [--max-hours 2] [--max-price 0.45]
  rent.py stop                       destroys every machine this tool rented

Queue the render tasks first: the clock runs from the moment the machine is rented. The machine is destroyed when the
worker is done and when this script stops. If this script is killed, the machine sees its heartbeat stop (worker.py)
and destroys itself a few minutes later; its own timer (onstart.sh) is the last resort.
The key comes from VAST_API_KEY (or a proxy that adds it).
"""
import argparse
import json
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

API = os.environ.get('VAST_URL', 'https://console.vast.ai').rstrip('/') + '/api'
FACTORY = os.environ.get('ORFEO_FACTORY', 'https://music.84-235-234-104.sslip.io/artwork/v1').rstrip('/')
LABEL = 'orfeo-render'
IMAGE = 'ubuntu:22.04'
DISK_GB = 20
GPUS = ['RTX 3090', 'RTX 4090', 'RTX 5090', 'RTX 4080', 'RTX 3090 Ti']
BOOT_LIMIT_S = 12 * 60
DEAD = ('exited', 'unknown', 'offline')


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def call(method, path, body=None, tries=4):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if os.environ.get('VAST_API_KEY'):
        headers['Authorization'] = 'Bearer ' + os.environ['VAST_API_KEY']
    for i in range(tries):
        try:
            req = urllib.request.Request(API + path, method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b'{}')
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or i == tries - 1:
                raise RuntimeError(f'vast.ai {method} {path}: {e.code} {e.read().decode(errors="replace")[:300]}') from None
        except OSError as e:
            if i == tries - 1:
                raise RuntimeError(f'vast.ai {method} {path}: {e}') from None
        time.sleep(3 * (i + 1))


def beat(bid):
    try:
        req = urllib.request.Request(f'{FACTORY}/render/beat/{bid}', method='POST', data=b'')
        urllib.request.urlopen(req, timeout=15).close()
        return True
    except (OSError, ValueError):
        return False


def start_heartbeat():
    """Beats on the factory while this process lives. Returns the id the machine watches, or '' without a factory."""
    bid = secrets.token_hex(16)
    if not beat(bid):
        log('WARNING: the factory takes no heartbeat (is it up to date?). If this script is killed, only the time '
            'limit stops the machine.')
        return ''

    def loop():
        while True:
            time.sleep(30)
            beat(bid)

    threading.Thread(target=loop, daemon=True).start()
    return bid


def on_console_close():
    """Windows only: closing the window raises no signal, so destroy from the console handler. It has ~5 s."""
    if os.name != 'nt':
        return None
    import ctypes

    def handler(event):
        if event in (2, 5, 6):      # window closed, log off, shut down
            try:
                for m in mine():
                    call('DELETE', f'/v0/instances/{m["id"]}/', {}, tries=1)
            except RuntimeError as e:
                log(e)
        return 0                    # Ctrl+C and Ctrl+Break stay with Python

    registered = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(handler)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(registered, 1)
    return registered               # must stay referenced


def offers(max_price, min_cores=24):
    q = {'rentable': {'eq': True}, 'verified': {'eq': True}, 'external': {'eq': False}, 'type': 'on-demand',
         'num_gpus': {'eq': 1}, 'gpu_name': {'in': GPUS}, 'reliability2': {'gt': 0.98},
         'cpu_cores_effective': {'gte': min_cores}, 'cpu_ram': {'gte': 32000}, 'inet_down': {'gte': 200},
         'inet_up': {'gte': 100}, 'disk_space': {'gte': DISK_GB}, 'dph_total': {'lte': max_price},
         'allocated_storage': DISK_GB, 'order': [['dph_total', 'asc']], 'limit': 20}
    return call('POST', '/v0/bundles/', q)['offers']


def mine():
    """Our machines. Throws on an unexpected answer: "no list" must never read as "no machines"."""
    rows, token = [], None
    while True:
        r = call('GET', '/v1/instances/?limit=25' + (f'&after_token={quote(str(token))}' if token else ''))
        if not isinstance(r.get('instances'), list):
            raise RuntimeError(f'vast.ai gave no machine list: {str(r)[:200]}')
        rows += r['instances']
        token = r.get('next_token')
        if not token:
            return [i for i in rows if i.get('label') == LABEL]


def destroy(iid, wait=5):
    """Destroys and checks that it is really gone; says so loudly when it can't."""
    for i in range(6):
        try:
            call('DELETE', f'/v0/instances/{iid}/', {})
        except RuntimeError as e:
            log(e)
        try:
            if all(m['id'] != iid for m in mine()):
                log(f'machine {iid} destroyed, no longer charging')
                return True
        except RuntimeError as e:
            log(e)
        time.sleep(wait)
    log(f'!!! COULD NOT CONFIRM that machine {iid} is gone. Destroy it at https://cloud.vast.ai/instances/')
    return False


def tail(iid):
    try:
        url = call('PUT', f'/v0/instances/request_logs/{iid}/', {'tail': '5000'}).get('result_url')
        for _ in range(5):
            time.sleep(2)
            try:
                with urllib.request.urlopen(url, timeout=15) as r:
                    return r.read().decode(errors='replace').splitlines()
            except OSError:
                pass
    except (RuntimeError, TypeError, AttributeError) as e:
        log('no logs yet:', str(e)[:150])
    return []


def rent(offer, seconds, heartbeat=''):
    body = {'client_id': 'me', 'image': IMAGE, 'disk': DISK_GB, 'label': LABEL, 'runtype': 'ssh_direct',
            'target_state': 'running', 'cancel_unavail': True,
            'onstart': (Path(__file__).parent / 'onstart.sh').read_text(encoding='utf-8'),
            'env': {'ORFEO_FACTORY': FACTORY, 'ORFEO_MAX_SECONDS': str(int(seconds)), 'ORFEO_WORK': '/root/render',
                    'ORFEO_PARALLEL': str(max(3, min(10, int(offer['cpu_cores_effective'] // 6)))),
                    'ORFEO_IDLE_EXIT_MIN': '1', 'ORFEO_MAX_WAIT_MIN': '4', 'NVIDIA_DRIVER_CAPABILITIES': 'all'}}
    if heartbeat:
        body['env']['ORFEO_BEAT'] = heartbeat
    r = call('PUT', f'/v0/asks/{offer["id"]}/', body, tries=1)   # never repeated: a second try could rent twice
    if not r.get('success'):
        raise RuntimeError(f'not rented: {r}')
    return r['new_contract']


def run(a):
    if mine():
        sys.exit('a render machine is already running: use "stop" first')
    found = offers(a.max_price, a.min_cores)
    if not found:
        sys.exit(f'no suitable machine with {a.min_cores}+ cores under ${a.max_price}/h right now')
    for name in ('SIGTERM', 'SIGBREAK', 'SIGHUP'):      # which exist depends on the system
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit('stopped'))
    closing = on_console_close()    # noqa: F841 (kept alive until the run ends)
    heartbeat = start_heartbeat()
    ok = False
    for o in found[:a.tries]:
        price = o['dph_total']
        seconds = min(a.max_hours, a.budget / price) * 3600
        log(f'renting {o["gpu_name"]}, {o["cpu_cores_effective"]:.0f} cores, ${price:.3f}/h, off after {seconds / 60:.0f} min at most')
        iid = None
        try:
            iid = rent(o, seconds, heartbeat)
            ok = watch(iid, seconds, a.poll)
        except RuntimeError as e:
            log(e)
        finally:
            # An unclear answer may still have rented one: destroy by label too.
            ids = {iid}
            try:
                ids |= {m['id'] for m in mine()}
            except RuntimeError as e:
                log(e)
            for i in ids - {None}:
                destroy(i)
        a.budget -= price * (time.time() - watch.started) / 3600 if iid else 0
        if ok or watch.worked or a.budget < 0.05:
            break
    return 0 if ok else 1


def watch(iid, seconds, poll):
    """True when the worker finished; False when the machine is bad or the time is up."""
    watch.started, watch.worked, seen = time.time(), False, 0
    while time.time() - watch.started < seconds:
        time.sleep(poll)
        m = next((x for x in mine() if x['id'] == iid), None)
        if m is None:
            log('the machine destroyed itself')
            return watch.worked
        status = m.get('actual_status')
        if status in DEAD:
            log(f'the machine is {status}: {m.get("status_msg") or ""}')
            return False
        lines = [x for x in tail(iid) if re.match(r'\d\d:\d\d:\d\d |ORFEO|RTX|NVIDIA', x)] if status == 'running' else []
        for x in lines[seen:] if len(lines) >= seen else lines:
            print('   |', x[:300], flush=True)
        seen = len(lines)
        text = '\n'.join(lines)
        watch.worked = watch.worked or ' done on gpu' in text
        if 'factory queue is empty' in text or 'stopping' in text:
            return watch.worked
        if 'ORFEO: worker ended' in text:
            return False
        if not lines and time.time() - watch.started > BOOT_LIMIT_S:
            log('the machine did not start in time')
            return False
    log('time or budget is up')
    return False


watch.started, watch.worked = 0, False


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('command', choices=['offers', 'run', 'stop'])
    p.add_argument('--budget', type=float, default=1.0, help='dollars, for the whole run')
    p.add_argument('--max-hours', type=float, default=2.0)
    p.add_argument('--max-price', type=float, default=0.45, help='dollars per hour')
    p.add_argument('--min-cores', type=int, default=24, help='more cores render more covers at once (6 each, 10 covers at most)')
    p.add_argument('--tries', type=int, default=3, help='machines to try when one does not start')
    p.add_argument('--poll', type=float, default=15, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.command == 'offers':
        for o in offers(a.max_price, a.min_cores):
            print(f'{o["id"]}  {o["gpu_name"]:<12} {o["cpu_cores_effective"]:>5.0f} cores  ${o["dph_total"]:.3f}/h  {o["geolocation"]}')
        return 0
    if a.command == 'stop':
        return 0 if all([destroy(m['id']) for m in mine()]) else 1
    return run(a)


if __name__ == '__main__':
    sys.exit(main())
