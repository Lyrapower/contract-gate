"""A real loopback peer trickles bytes, then sends an otherwise valid answer."""
import contextlib
import io
import math
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import deliver_bench as db
from test_local_series import LocalSeries, Paired  # include in the existing loopback CI job

OK = b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'


class Peer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.server.started.set()
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            if self.server.mode == 'header':
                self.wfile.write(b'HTTP/1.0 200 OK\r\nX-Test: ')
            else:
                self.end_headers()
            unit = {'header': b'a', 'partial': b' ', 'heartbeat': b': ok\n\n'}[self.server.mode]
            for _ in range(50):
                self.wfile.write(unit)
                time.sleep(.04)
            if self.server.mode == 'header':
                self.wfile.write(b'\r\n\r\n')
            self.wfile.write(OK)
        except (ConnectionError, OSError):
            self.server.closed_early.set()


class Deadline(unittest.TestCase):
    def test_trickle(self):
        for mode in ('partial', 'heartbeat', 'header'):
            with self.subTest(mode=mode), ThreadingHTTPServer(('127.0.0.1', 0), Peer) as srv:
                srv.mode = mode
                srv.started, srv.closed_early = threading.Event(), threading.Event()
                thread = threading.Thread(target=srv.handle_request, daemon=True)
                thread.start()
                base = 'http://127.0.0.1:%d' % srv.server_port
                out, err = io.StringIO(), io.StringIO()
                start = time.monotonic()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = db.main(['--base', base, '--model', 'test', '--timeout', '0.6', '--json'])
                elapsed = time.monotonic() - start
                print(mode, round(elapsed, 3), 'exit', code, flush=True)
                self.assertTrue(srv.started.is_set())
                self.assertEqual(code, 2)
                self.assertEqual(out.getvalue(), '')
                self.assertIn('deadline', err.getvalue())
                self.assertTrue(.55 <= elapsed < 1.5)
                self.assertTrue(srv.closed_early.wait(.7), 'worker still connected')

    def test_invalid_budget(self):
        for n in (0, -1, math.inf, -math.inf, math.nan):
            with self.subTest(n=n), self.assertRaisesRegex(ValueError, 'timeout'):
                db.run('http://127.0.0.1:1', 'test', 'test', timeout=n)


if __name__ == '__main__':
    unittest.main()
