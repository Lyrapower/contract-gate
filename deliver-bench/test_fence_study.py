import copy
import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fence_study as f


class Study(unittest.TestCase):
    def test_original(self):
        h = f.historical()
        self.assertEqual(h["summary"]["code"]["fence_only"], 19)
        self.assertEqual(h["summary"]["plain"]["accepted"], 20)
        row = h["pairs"][6]["code"]
        self.assertEqual((row["language"], row["payload"]), ("c", "66b420c95a1"))
        self.assertFalse(row["content_ok"])

    def test_only_one_change(self):
        self.assertEqual(f.PROMPTS["ban"].replace(f.CLAUSE, ""), f.BASE)
        self.assertEqual(f.PROMPTS["ban"].count(f.CLAUSE), 1)
        pairs = f.plan(1225, 20)[3:]
        self.assertEqual(sum(t["arm"] == "code" for t in pairs[::2]), 10)
        for a,b in zip(pairs[::2], pairs[1::2]):
            self.assertEqual(a["expected"], b["expected"])
            self.assertEqual({a["arm"], b["arm"]}, {"code","ban"})
            self.assertEqual(a["prompt"].replace(f.CLAUSE,""), b["prompt"].replace(f.CLAUSE,""))
        for n in (0, 3, 202):
            with self.assertRaises(ValueError):
                f.plan(1,n)

    def test_diagnostics_never_promote(self):
        target = "012345abcdef"
        for out, stream, fmt, content, accepted in [
            (" "+target+"\n", True, True, True, True),
            (target+" "*201, True, True, True, False),
            (target[1:], True, True, False, False),
            (target.upper(), True, True, False, False),
            (target, False, None, None, False),
            ("```py\r\n"+target+"\r\n```", True, False, True, False),
            ("```\n "+target+"\n```", True, False, False, False),
            ("```"+target+"```", True, False, None, False),
            ("prefix "+target, True, False, None, False),
            (target+" "*220+"x", True, False, None, False),
            ("```\n"+target+"\n```\n```\n"+target+"\n```",True,False,None,False)]:
            s = f.score(out,target,stream)
            self.assertEqual((s["format_ok"],s["content_ok"],s["accepted"]),
                             (fmt,content,accepted))

    def test_replay_mutations(self):
        d = json.loads((f.HERE/"evidence/linux.json").read_bytes())
        self.assertEqual(f.evaluate(d["meta"],d["records"]),d["analysis"])
        for mutation in ("drop","swap","alter","wire","prompt","truncate"):
            rows = copy.deepcopy(d["records"])
            r = rows[3]["report"]
            if mutation == "drop":
                rows.pop()
            if mutation == "swap":
                rows[3],rows[4] = rows[4],rows[3]
            if mutation == "alter":
                r["ok"] = False
            if mutation == "wire":
                r["sse"].append("data: [DONE]\n")
            if mutation == "prompt":
                r["request"]["temperature"] = 1
            if mutation == "truncate":
                r["full_text"] = ""
            with self.assertRaises(ValueError):
                f.evaluate(d["meta"], rows)
        del rows[4]["report"]
        rows[4]["error"] = "timeout"
        rows[3] = d["records"][3]
        self.assertIsNone(f.evaluate(d["meta"], rows)["summary"])

    def test_stream_faults(self):
        event = b'data: {"model":"m","choices":[{"delta":{"content":"abc"},"finish_reason":"stop"}],"usage":{"completion_tokens":1}}\n\n'
        end = b'data: [DONE]\n\n'
        def read(data):
            return f.db._read(io.BytesIO(data), "m", 128, None, True, time.perf_counter(), True)
        self.assertTrue(read(event+end)["ok"])
        for bad in (event, event+end+end, event+event+end, event+end+event,
                    event.replace(b'"m"', b'"other"')+end,
                    event.replace(b'"content"', b'"refusal":"no","content"')+end,
                    event.replace(b'"content"', b'"tool_calls":[{}],"content"')+end,
                    event.replace(b'"stop"', b'"length"')+end):
            self.assertFalse(read(bad)["ok"])
        for bad in (event.replace(b'abc', b'\xff'), event.replace(b':1}', b':true}'),
                    event.replace(b'"model"', b'"model":"bad","model"')):
            with self.assertRaises(ValueError):
                read(bad+end)


class Peer(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v1/chat/completions" and req["temperature"] == 0
        self.server.count += 1
        cut = req["max_tokens"] == 1
        target = req["messages"][0]["content"][-12:]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        def send(choices, **more):
            obj = dict(model=req["model"],choices=choices,**more)
            self.wfile.write(b"data: "+json.dumps(obj).encode()+b"\n\n")
        send([dict(delta=dict(content=target[:1] if cut else target))])
        final = [dict(delta={},finish_reason="length" if cut and self.server.control else "stop")]
        usage = dict(completion_tokens=1 if cut else 6)
        if self.server.trailer:
            send(final)
            send([], usage=usage)
        else:
            send(final, usage=usage)
        self.wfile.write(b"data: [DONE]\n\n")


class Loopback(unittest.TestCase):
    def test_cli_profiles_and_false_cut(self):
        with ThreadingHTTPServer(("127.0.0.1",0),Peer) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                for backend, trailer, control in [("lmstudio", True, True),
                                                   ("ollama", False, True),
                                                   ("lmstudio", True, False)]:
                    server.trailer, server.control, server.count = trailer, control, 0
                    d = f.measure(backend, "m", 1225, 2, 8, server.server_port, "synthetic")
                    self.assertEqual(server.count,7)
                    self.assertEqual(d["analysis"]["valid"],control)
                    self.assertEqual(d["analysis"]["summary"] is None,not control)
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
