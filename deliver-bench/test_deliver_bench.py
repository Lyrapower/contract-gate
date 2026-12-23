#!/usr/bin/env python3
"""测试：进程内假服务器，五种模式。期望值来自假服务器自己设定的延迟和内容，不来自被测代码。"""
import io, json, os, sys, threading, time, unittest, contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deliver_bench as db

FIRST_DELAY = 0.30   # 首 token 前延迟
STEP = 0.02          # 每 token 间隔
TOKENS = ["暗号", "是", " BLUE", "-HERON", "-7", "。", "完", "毕", "了", "。"]  # 10 个
MODE = {"m": "good"}
SENT = {"start": 0.0, "at": []}   # 假服务器自己记的:收到请求、每个 token 发出的时刻

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); req = json.loads(self.rfile.read(n))
        assert req["stream"] is True
        m = MODE["m"]; SENT["start"] = time.perf_counter(); SENT["at"] = []
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        def send(o): self.wfile.write(b"data: " + json.dumps(o).encode() + b"\n\n"); self.wfile.flush()
        time.sleep(FIRST_DELAY)
        toks = [] if m == "empty" else (["别的", "答案"] if m == "no_needle" else TOKENS)
        for t in toks:
            SENT["at"].append(time.perf_counter())
            send({"choices": [{"delta": {"content": t}, "finish_reason": None}]}); time.sleep(STEP)
        if m == "truncated":
            return  # 不发 finish_reason / usage / [DONE]
        if m == "inband_error":
            send({"error": {"message": "synthetic failure", "type": "api_error"}})
        if m == "refusal":
            send({"choices": [{"delta": {"refusal": "synthetic refusal"}, "finish_reason": None}]})
        if m == "tool_delta":
            send({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "fake"}]}, "finish_reason": None}]})
        reason = {"cut": "length", "filter": "content_filter", "tool_finish": "tool_calls",
                  "unknown_finish": "api_error", "overwrite_finish": "content_filter"}.get(m, "stop")
        send({"choices": [{"delta": {}, "finish_reason": reason}]})
        if m == "overwrite_finish":
            send({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        if m == "post_finish_text":
            send({"choices": [{"delta": {"content": "extra"}, "finish_reason": None}]})
        if m == "nondict": send([1, 2])
        ct = 5000 if m == "lying_usage" else len(toks)
        send({"choices": [], "usage": {"completion_tokens": ct, "prompt_tokens": 10}})
        self.wfile.write(b"data: [DONE]\n\n")

class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()
    def go(self, mode, needle=0):
        MODE["m"] = mode; return db.run(self.base, "fake", "hi", needle_ctx=needle, timeout=10)

    def test_good_metrics(self):
        r = self.go("good", needle=2000)
        self.assertTrue(r["ok"], r["checks"])
        self.assertEqual(r["metrics_scope"], "accepted_text")
        self.assertGreaterEqual(r["ttft_s"], FIRST_DELAY)          # 独立期望：≥ 0.30s
        # 和服务器自己的时钟比,不和写死的上限比:机器忙时 sleep 会变长,两边一起变长
        at = SENT["at"]; slack = 0.25
        self.assertLess(abs(r["ttft_s"] - (at[0] - SENT["start"])), slack)
        self.assertEqual(r["output_tokens"], 10)
        self.assertEqual(r["token_source"], "usage")
        self.assertGreaterEqual(r["itl_s"], STEP * 0.8)            # 独立期望：≈ 0.02s
        self.assertLess(abs(r["itl_s"] - (at[-1] - at[0]) / 9), slack / 9)
    def test_truncated_stream_fails(self):     # 反面：流被截断
        r = self.go("truncated")
        self.assertFalse(r["ok"]); self.assertFalse(r["checks"]["stream_done"])
        self.assertFalse(r["checks"]["finish_reason_present"])
        self.assertEqual(r["token_source"], "chunks(估计)")
    def test_empty_content_fails(self):        # 反面：跑完但没内容（只看速度会被当成"很快"）
        r = self.go("empty"); self.assertFalse(r["ok"]); self.assertFalse(r["checks"]["content_nonempty"])
    def test_lying_usage_fails(self):          # 反面：usage 虚报 token 数会把 tok/s 吹高
        r = self.go("lying_usage"); self.assertFalse(r["checks"]["usage_plausible"]); self.assertFalse(r["ok"])
    def test_needle_missing_fails(self):       # 反面：长上下文答错
        r = self.go("no_needle", needle=2000); self.assertFalse(r["checks"]["needle_found"]); self.assertFalse(r["ok"])
    def test_cut_by_max_tokens_fails(self):    # v1.1:finish_reason=length 是没说完,不算交付
        r = self.go("cut"); self.assertFalse(r["checks"]["not_cut_by_max_tokens"]); self.assertFalse(r["ok"])
        self.assertEqual([k for k, v in r["checks"].items() if not v], ["not_cut_by_max_tokens", "natural_text_stop"])
    def test_rejects_nontext_finishes(self):
        for mode in ("filter", "tool_finish", "unknown_finish"):
            with self.subTest(mode=mode):
                r = self.go(mode)
                self.assertFalse(r["ok"])
                self.assertFalse(r["checks"]["natural_text_stop"])
                self.assertEqual(r["metrics_scope"], "unaccepted_observed_text")
                self.assertIsNotNone(r["ttft_s"])
    def test_rejects_error_even_then_stop(self):
        r = self.go("inband_error")
        self.assertFalse(r["ok"]); self.assertFalse(r["checks"]["no_stream_error"])
        self.assertEqual(r["finish_reason"], "stop")
        self.assertTrue(r["done_marker"])
    def test_rejects_refusal_and_tool_delta_even_then_stop(self):
        for mode in ("refusal", "tool_delta"):
            with self.subTest(mode=mode):
                r = self.go(mode)
                self.assertFalse(r["ok"]); self.assertFalse(r["checks"]["no_nontext_delta"])
    def test_rejects_overwritten_finish_and_postfinish_content(self):
        for mode in ("overwrite_finish", "post_finish_text"):
            with self.subTest(mode=mode):
                r = self.go(mode)
                self.assertFalse(r["ok"]); self.assertFalse(r["checks"]["terminal_sequence_valid"])
                if mode == "overwrite_finish":
                    self.assertEqual(r["finish_reason"], "content_filter")
    def test_non_object_event_is_a_bad_line(self):   # v1.1:以前是 traceback
        r = self.go("nondict"); self.assertEqual(r["bad_lines"], 1); self.assertFalse(r["ok"])
    def test_cli_exit_codes(self):
        MODE["m"] = "good"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(db.main(["--base", self.base, "--model", "f"]), 0)
            MODE["m"] = "truncated"
            self.assertEqual(db.main(["--base", self.base, "--model", "f"]), 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(db.main(["--base", "http://127.0.0.1:1", "--model", "f", "--timeout", "2"]), 2)
    def test_needle_embedded_mid_context(self):
        msgs, must = db.build_messages("x", 1000)
        c = msgs[0]["content"]; i = c.find(db.NEEDLE)
        self.assertEqual(must, "BLUE-HERON-7"); self.assertTrue(300 < i < 700, i)

if __name__ == "__main__":
    unittest.main(verbosity=2)
