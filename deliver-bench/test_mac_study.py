"""Offline captures and real loopback HTTP with recorded replies. No model inference."""
import copy
import json
import platform
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import mac_study as runner
import mac_verify as v


def capture(name):
    return v.parse((Path(__file__).parent / 'evidence' / (name+'.json')).read_bytes())


class Matrix(unittest.TestCase):
    def test_history(self):
        for name in ('linux', 'linux-1228', 'lmstudio', 'chatml', 'ollama'):
            data = v.replay(capture(name))
            self.assertEqual(data['requests'], 43)
            self.assertEqual(len(data['invalid']), 26 if name == 'ollama' else 0)
            print('Historical', name, json.dumps(data))

    def test_mutations(self):
        src = capture('lmstudio')
        for case in ('omit','duplicate','order','request','role','model','done','suffix',
                     'usage','text','verdict','score','duplicate_key','error'):
            with self.subTest(case=case), self.assertRaises(ValueError):
                data = copy.deepcopy(src)
                rows = data['records']
                r = rows[3]['report']
                lines = r['sse']
                event = json.loads(lines[0][6:])
                if case == 'omit': rows.pop()
                if case == 'duplicate': rows[4] = rows[3]
                if case == 'order': rows.reverse()
                if case == 'request': r['request']['temperature'] = 1
                if case == 'role': event['choices'][0]['delta']['role'] = 'tool'
                if case == 'model': event['model'] = 'other'
                if case == 'error': event['error'] = 'bad'
                lines[0] = 'data: '+json.dumps(event)+'\n'
                if case == 'done': del lines[-2:]
                if case == 'suffix': lines.extend(lines[:2])
                if case == 'usage': r['usage']['completion_tokens'] += 1
                if case == 'text': r['full_text'] += ' '
                if case == 'verdict': r['ok'] = False
                if case == 'score': data['analysis']['summary']['code']['accepted'] += 1
                if case == 'duplicate_key': lines[0] = lines[0].replace('{','{"id":"x",',1)
                v.replay(data)

    def test_platform(self):
        if (platform.system(), platform.machine()) != ('Darwin','arm64'):
            with self.assertRaisesRegex(ValueError, 'native Apple'):
                runner.host()
        else:
            self.assertEqual(runner.host()['arm64'], '1')

    def test_recorded_http(self):
        # Synthetic metadata exercises the bundle verifier without a production override.
        class Peer(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, mime, content):
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def do_GET(self):
                self.reply('application/json', b'{"data":[{"id":"Qwen-local"}]}')

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                r = pending.pop(0)['report']
                if req != r['request'] or self.path != '/v1/chat/completions':
                    return self.send_error(400)
                self.reply('text/event-stream', ''.join(r['sse']).encode())

        with tempfile.TemporaryDirectory() as tmp, HTTPServer(('127.0.0.1',0), Peer) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            root = Path(tmp)
            models = dict.fromkeys(v.PORT, 'Qwen-local')
            with patch.dict(v.PORT, dict.fromkeys(models, srv.server_port)):
                inventory = runner.inventory(models)
                with self.assertRaises(ValueError):
                    runner.inventory({'ollama':'wrong'})
            files = {}
            for b,s in v.ORDER:
                pending = capture('linux' if s == 1225 else 'linux-1228')['records']
                data = runner.f.measure(b, models[b], s, 20, 60, srv.server_port, 'fixture')
                self.assertFalse(pending)
                self.assertTrue(data['analysis']['valid'])
                meta = data['meta']
                meta.update(platform='macOS-fixture', port=v.PORT[b])
                files[f'{b}-{s}.json'] = runner.save(root / f'{b}-{s}.json', data)
            srv.shutdown()
            thread.join()
            manifest = dict(system='Darwin', machine='arm64', chip='Apple M fixture',
                            arm64='1', platform=meta['platform'], before=v.WEIGHT, after=v.WEIGHT,
                            files=files, models=models, start=inventory, end=inventory,
                            python=meta['python'], notes='fixture')
            path = root / 'manifest.json'
            pin = runner.save(path, manifest)
            self.assertEqual(len(v.verify(root, pin)), 4)
            with self.assertRaises(ValueError):
                v.verify(root, '0'*64)
            for k in ('system','before','platform','chip','after'):
                raw = v.encode(dict(manifest, **{k:'invalid'}))
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    v.verify(root, runner.digest(path))
            path.write_bytes(v.encode(manifest))
            p = root / next(iter(files))
            p.write_bytes(p.read_bytes()+b' ')
            with self.assertRaises(ValueError):
                v.verify(root, pin)
            p.unlink()
            with self.assertRaises(ValueError):
                v.verify(root, pin)


if __name__ == '__main__':
    unittest.main(verbosity=2)
