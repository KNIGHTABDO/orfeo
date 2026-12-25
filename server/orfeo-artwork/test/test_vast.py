"""rent.py against a fake vast.ai: whatever happens, no machine may be left running."""
import http.server
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

RENT = Path(__file__).resolve().parent.parent / 'vast' / 'rent.py'
DONE = '10:00:00 task 1 (A) done on gpu=0 mode=canvas: x\n10:00:09 factory queue is empty: done (1 ok, 0 failed)\n'


class Fake(http.server.ThreadingHTTPServer):
    def __init__(self, status='running', logs=DONE, rent_error=False, delete_failures=0, lists_fail=False):
        super().__init__(('127.0.0.1', 0), Handler)
        self.status, self.logs, self.rent_error, self.delete_failures = status, logs, rent_error, delete_failures
        self.lists_fail, self.machines, self.rented, self.bodies = lists_fail, {}, 0, []
        self.beats = 0
        threading.Thread(target=self.serve_forever, daemon=True).start()

    url = property(lambda s: f'http://127.0.0.1:{s.server_address[1]}')


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def reply(self, obj, code=200):
        b = obj.encode() if isinstance(obj, str) else json.dumps(obj).encode()
        self.send_response(code); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

    def handle_any(self):
        s, body = self.server, self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if '/render/beat/' in self.path:
            s.beats += 1
            return self.reply({'ok': True})
        if self.path == '/logs':
            return self.reply(s.logs)
        if self.path.endswith('/bundles/'):
            return self.reply({'offers': [{'id': n, 'gpu_name': 'RTX 3090', 'cpu_cores_effective': 24, 'dph_total': 0.3,
                                           'geolocation': 'X'} for n in (1, 2)]})
        if '/asks/' in self.path:
            s.rented += 1; s.bodies.append(json.loads(body)); s.machines[100 + s.rented] = 1
            return self.reply({'msg': 'lost'}, 400) if s.rent_error else self.reply({'success': True, 'new_contract': 100 + s.rented})
        if 'request_logs' in self.path:
            return self.reply({'result_url': s.url + '/logs'})
        if self.command == 'DELETE':
            if s.delete_failures:
                s.delete_failures -= 1
                return self.reply({}, 400)
            s.machines.pop(int(self.path.split('/')[-2]), None)
            return self.reply({'success': True})
        if s.lists_fail and s.rented and s.machines:
            return self.reply({}, 400)
        if not self.path.startswith('/api/v1/instances/'):
            return self.reply({'error': 'deprecated_endpoint'}, 410)
        if 'after_token' not in self.path:   # ours are on the second page
            return self.reply({'instances': [{'id': 7, 'label': 'something else', 'actual_status': 'running'}], 'next_token': 'p2'})
        self.reply({'next_token': None, 'instances': [{'id': i, 'label': 'orfeo-render', 'actual_status': s.status} for i in s.machines]})

    do_GET = do_PUT = do_POST = do_DELETE = handle_any


def start(fake, *args):
    env = {**os.environ, 'VAST_URL': fake.url, 'VAST_API_KEY': 'k', 'no_proxy': '127.0.0.1', 'NO_PROXY': '127.0.0.1',
           'ORFEO_FACTORY': fake.url + '/artwork/v1'}      # never the real server
    return subprocess.Popen([sys.executable, str(RENT), 'run', '--poll', '0.1', *args], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


class RentTests(unittest.TestCase):
    def go(self, fake, *args):
        p = start(fake, *args)
        out = p.communicate(timeout=50)[0]
        self.assertEqual(fake.machines, {}, out)
        return p.returncode, out

    def test_finished_queue_destroys_the_machine(self):
        f = Fake()
        code, out = self.go(f)
        self.assertEqual((code, f.rented), (0, 1), out)
        env = f.bodies[0]['env']
        self.assertEqual(env['ORFEO_MAX_SECONDS'], '7200')
        self.assertNotIn('ORFEO_RENDER_TOKEN', env)
        self.assertEqual((len(env['ORFEO_BEAT']), f.beats > 0), (32, True))
        self.assertLess(len(f.bodies[0]['onstart']), 4048)

    def test_dead_machines_are_destroyed_and_replaced(self):
        f = Fake(status='exited')
        code, out = self.go(f)
        self.assertEqual((code, f.rented), (1, 2), out)

    def test_worker_crash(self):
        self.assertEqual(self.go(Fake(logs='ORFEO: worker ended with 1\n'), '--tries', '1')[0], 1)

    def test_lost_rent_answer(self):
        self.go(Fake(rent_error=True), '--tries', '1')

    def test_machine_list_failing(self):
        # Only the id from the rent answer is known here.
        self.go(Fake(lists_fail=True), '--tries', '1')

    def test_budget_ends_the_run(self):
        self.go(Fake(logs='10:00:00 working\n'), '--budget', '0.0003', '--tries', '1')

    def test_delete_is_retried(self):
        self.go(Fake(delete_failures=1))

    def test_stopping_the_script(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            f = Fake(logs='10:00:00 working\n')
            p = start(f)
            for _ in range(100):
                if f.rented:
                    break
                time.sleep(0.1)
            time.sleep(1)
            p.send_signal(sig)
            out = p.communicate(timeout=30)[0]
            self.assertEqual((f.rented, f.machines), (1, {}), out)


if __name__ == '__main__':
    unittest.main()
