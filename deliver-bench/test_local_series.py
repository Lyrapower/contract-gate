"""Loopback checks for local-only sampling, failed answers and controls."""
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from local_series import measure


class Peer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        mode = self.server.mode
        if mode == "redirect":
            self.send_response(307)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/other")
            self.end_headers()
            return
        cut = req["max_tokens"] == 1
        prompt = req["messages"][0]["content"]
        text = "BLUE-HERON-7" if "BLUE-HERON-7" in prompt else prompt[-12:]
        if mode == "stale":
            text = "previous"
        usage = 1 if cut else 5
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        event = {"model": "other" if mode == "swap" else "m",
                 "choices": [{"delta": {"content": "x" if cut else text},
                              "finish_reason": "length" if cut and mode != "stop" else "stop"}],
                 "usage": {"completion_tokens": True if mode == "bool" else usage}}
        self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\ndata: [DONE]\n\n")


class LocalSeries(unittest.TestCase):
    def test_matrix(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Peer) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "no_proxy": "",
                                             "NO_PROXY": ""}):
                    for mode in ("ok", "stale", "swap", "bool", "redirect", "stop"):
                        with self.subTest(mode=mode):
                            server.mode = mode
                            receipt = measure(server.server_port, "m", 1, 5, 128)
                            self.assertEqual(receipt["ok"], mode == "ok")
                            for group in receipt["summary"].values():
                                self.assertEqual("total_s" in group, mode in ("ok", "stop"))
            finally:
                server.shutdown()


class Paired(unittest.TestCase):
    def test_balance_and_control(self):
        import paired
        plan = paired.design(1225, 20)
        self.assertEqual(plan, paired.design(1225, 20))
        self.assertEqual(len(set(c for c, _ in plan)), 20)
        self.assertEqual(sum(s == "plain" for _, s in plan), 10)
        with self.assertRaises(ValueError):
            paired.design(1, 3)
        with patch.object(paired, "trial", return_value={"stream_ok": True}):
            self.assertIsNone(paired.measure(1, "m", 0, 2, 1)["summary"])

    def test_real_receipt(self):
        from pathlib import Path
        import paired
        data = json.loads((Path(__file__).parent / "samples/paired.json").read_text())
        rows = data["pairs"]
        self.assertEqual([(p["expected"], p["first"]) for p in rows], paired.design(1225, 20))
        for p in rows:
            self.assertEqual(p["runs"][0]["style"], p["first"])
            self.assertCountEqual([r["style"] for r in p["runs"]], ["plain", "code"])
            for r in p["runs"]:
                self.assertTrue(r["stream_ok"])
                self.assertEqual(r["accepted"], r["text"].strip() == p["expected"])
        self.assertEqual(paired.summarize(rows), data["summary"])
        self.assertEqual(data["summary"]["exact_two_sided_p"], 2/2**20)
