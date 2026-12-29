#!/usr/bin/env python3
"""deliver_bench v1.2 — 本地模型"交付"测量 (OpenAI 兼容 /v1/chat/completions, 流式)。

只用标准库。测一个请求从发出到交付完成的全过程，而不只是 tok/s：
  TTFT、ITL、单用户解码速率(AIPerf 定义)、总时长，以及交付检查：
  流以 [DONE] 结束、唯一自然 stop、无错误/拒绝/工具调用、内容非空、usage 与内容大致相符、
  可选"针"检查（长上下文里埋一句话，答案里必须出现）。
任一检查失败 -> exit 1；网络/协议错误 -> exit 2。

用法:
  python3 -B deliver_bench.py --base http://127.0.0.1:8000 --model qwen4-35b \
      --prompt "用一句话解释MoE" [--needle-ctx 48000] [--max-tokens 256] [--json]
"""
import argparse, json, math, os, subprocess, sys, time, urllib.request, urllib.error

NEEDLE = "暗号是 BLUE-HERON-7"

def build_messages(prompt, needle_ctx_chars):
    if not needle_ctx_chars:
        return [{"role": "user", "content": prompt}], None
    filler = "这是一段无关的填充文字，用来撑长上下文。" * (needle_ctx_chars // 20 + 1)
    half = len(filler) // 2
    ctx = filler[:half] + NEEDLE + "。" + filler[half:needle_ctx_chars]
    q = ctx + "\n\n问题：上文中的暗号是什么？只回答暗号。"
    return [{"role": "user", "content": q}], "BLUE-HERON-7"

def run(base, model, prompt, max_tokens=256, needle_ctx=0, timeout=600, api_key=None, *, local_check=False, capture=False):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and positive")
    deadline = time.monotonic() + timeout
    # A socket inactivity timer cannot bound DNS, trickled headers or a partial
    # SSE line. Give all network I/O to one disposable interpreter. Credentials
    # and prompt travel only over stdin, never argv or a temporary file.
    payload = json.dumps([base, model, prompt, max_tokens, needle_ctx, timeout, api_key, local_check, capture]).encode()
    command = [sys.executable, "-I", "-S", "-B", "-c",
               "import runpy,sys; runpy.run_path(sys.argv[1])['_worker']()",
               os.path.abspath(__file__)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            raw, _ = proc.communicate(payload, timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise TimeoutError("request deadline exceeded") from None
    if time.monotonic() >= deadline:
        raise TimeoutError("request deadline exceeded")
    if proc.returncode:
        raise OSError("stream worker failed")
    result = json.loads(raw)
    if time.monotonic() >= deadline:
        raise TimeoutError("request deadline exceeded")
    if "error" in result:
        raise OSError(result["error"])
    return result["report"]


def _worker():
    try:
        result = {"report": _stream(*json.load(sys.stdin))}
    except (OSError, ValueError) as exc:
        result = {"error": str(exc)}
    sys.stdout.write(json.dumps(result))


def _stream(base, model, prompt, max_tokens, needle_ctx, timeout, api_key, local_check=False, capture=False):
    msgs, must_contain = build_messages(prompt, needle_ctx)
    body = json.dumps({"model": model, "messages": msgs, "stream": True,
                       "max_tokens": max_tokens,
                       "stream_options": {"include_usage": True}}).encode()
    if capture:
        if not local_check:
            raise ValueError("capture requires local checks")
        body = json.dumps(dict(json.loads(body), temperature=0)).encode()
    req = urllib.request.Request(base.rstrip("/") + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    if api_key:
        req.add_header("Authorization", "Bearer " + api_key)
    t0 = time.perf_counter()
    open_request = urllib.request.urlopen
    if local_check:
        import re
        if not re.fullmatch(r"http://127[.]0[.]0[.]1:[0-9]{1,5}", base):
            raise ValueError("expected IPv4 loopback and port")
        # HTTPHandler alone has neither environment proxies nor redirect handlers.
        client = urllib.request.OpenerDirector()
        client.add_handler(urllib.request.HTTPHandler())
        open_request = client.open
    with open_request(req, timeout=timeout) as resp:
        if local_check and (resp.status != 200 or resp.headers.get_content_type() != "text/event-stream"):
            raise ValueError("expected HTTP 200 SSE")
        report = _read(resp, model, max_tokens, must_contain, local_check, t0, capture)
        if capture:
            report.update(request=json.loads(body), status=resp.status,
                          media_type=resp.headers.get_content_type())
        return report


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate JSON key")
    return result


def _read(resp, model, max_tokens, must_contain, local_check, t0, capture):
    model_seen = model_mismatch = False
    lines = []
    content_times, text, finish, usage, done, bad_lines = [], [], None, None, False, 0
    stream_error = nontext_delta = sequence_error = False
    for raw in resp:
        if capture:
            if len(lines) >= 4096 or len(raw) > 65536:
                raise ValueError("oversize stream")
            lines.append(raw.decode("utf-8"))
            if done and raw.strip():
                sequence_error = True
        line = raw.decode("utf-8", "replace").strip()
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            bad_lines += 1; continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            done = True
            if capture:
                continue
            break
        try:
            obj = json.loads(payload, object_pairs_hook=_unique if capture else None)
        except json.JSONDecodeError:
            bad_lines += 1; continue
        if not isinstance(obj, dict):
            bad_lines += 1; continue
        if local_check and "model" in obj:
            model_seen = True
            model_mismatch |= obj["model"] != model
        if "error" in obj:
            stream_error = True
        if capture:
            choices = obj.get("choices", [])
            if not isinstance(choices, list) or len(choices) > 1:
                bad_lines += 1
                continue
            if obj.get("usage") is not None:
                if usage is not None or not isinstance(obj["usage"], dict):
                    bad_lines += 1
            if not choices and not obj.get("usage"):
                bad_lines += 1
            for choice in choices:
                if (not isinstance(choice, dict) or type(choice.get("index", 0)) is not int
                        or not isinstance(choice.get("delta", {}), dict)
                        or "message" in choice or "text" in choice or "error" in choice):
                    bad_lines += 1
        if obj.get("usage"):
            if isinstance(obj["usage"], dict):
                usage = obj["usage"]
            else:
                bad_lines += 1
        choices = obj.get("choices") or []
        if not isinstance(choices, list):
            bad_lines += 1; continue
        for ch in choices:
            if not isinstance(ch, dict) or ch.get("index", 0) != 0:
                bad_lines += 1; continue
            if finish is not None:
                sequence_error = True
                continue  # preserve first terminal reason; usage-only trailer is allowed
            delta = ch.get("delta") or {}
            if not isinstance(delta, dict):
                bad_lines += 1; continue
            if delta.get("refusal") or delta.get("tool_calls") or delta.get("function_call"):
                nontext_delta = True
            piece = delta.get("content")
            if piece is not None and not isinstance(piece, str):
                bad_lines += 1; continue
            if piece:
                content_times.append(time.perf_counter()); text.append(piece)
            if ch.get("finish_reason") is not None:
                finish = ch["finish_reason"]
    t_end = time.perf_counter()
    out = "".join(text)
    r = {"total_s": t_end - t0, "chunks": len(content_times), "chars": len(out),
         "finish_reason": finish, "usage": usage, "done_marker": done,
         "bad_lines": bad_lines, "text_head": out[:200]}
    r["ttft_s"] = (content_times[0] - t0) if content_times else None
    n = (usage or {}).get("completion_tokens")
    if local_check and (type(n) is not int or not 0 < n <= max_tokens):
        raise ValueError("missing or invalid completion count")
    r["token_source"] = "usage" if n else "chunks(估计)"
    n = n or len(content_times)
    r["output_tokens"] = n
    if r["ttft_s"] is not None and n and n > 1:
        # AIPerf: ITL = (request_latency - TTFT) / (OSL - 1); 单用户速率 = 1/ITL
        itl = (content_times[-1] - t0 - r["ttft_s"]) / (n - 1)
        r["itl_s"] = itl
        r["tok_per_s_user"] = (1.0 / itl) if itl > 0 else None
    else:
        r["itl_s"] = r["tok_per_s_user"] = None
    checks = {
        "stream_done": done,
        "finish_reason_present": finish is not None,
        "not_cut_by_max_tokens": finish != "length",
        "natural_text_stop": finish == "stop",
        "no_stream_error": not stream_error,
        "no_nontext_delta": not nontext_delta,
        "terminal_sequence_valid": not sequence_error,
        "content_nonempty": len(out.strip()) > 0,
        "no_bad_lines": bad_lines == 0,
    }
    if local_check:
        checks["reported_model_matches"] = model_seen and not model_mismatch
    if usage and usage.get("completion_tokens") is not None:
        ct = usage["completion_tokens"]
        # 宽松一致性：每 token 0.2–12 个字符之外视为 usage 不可信
        checks["usage_plausible"] = ct > 0 and 0.2 <= len(out) / ct <= 12
    if must_contain:
        checks["needle_found"] = must_contain in out
    if capture:
        r.update(sse=lines, full_text=out)
    r["checks"] = checks
    r["ok"] = all(checks.values())
    # Failed deliveries can still have useful timing, but never compare as completed answers.
    r["metrics_scope"] = "accepted_text" if r["ok"] else "unaccepted_observed_text"
    return r

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True); ap.add_argument("--model", required=True)
    ap.add_argument("--prompt", default="用一句话解释什么是混合专家模型。")
    ap.add_argument("--max-tokens", type=int, default=256)
    ap.add_argument("--needle-ctx", type=int, default=0, help="长上下文字符数，0=不测")
    ap.add_argument("--timeout", type=float, default=600, help="whole-request deadline in seconds")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        r = run(a.base, a.model, a.prompt, a.max_tokens, a.needle_ctx, a.timeout)
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr); return 2
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        f = lambda v, u="": "n/a" if v is None else f"{v:.3f}{u}"
        print(f"TTFT {f(r['ttft_s'],'s')} | ITL {f(r['itl_s'],'s')} | "
              f"单用户 {f(r['tok_per_s_user'],' tok/s')} | 总 {f(r['total_s'],'s')} | "
              f"tokens {r['output_tokens']} ({r['token_source']})")
        print(f"metrics scope: {r['metrics_scope']}")
        for k, v in r["checks"].items():
            print(f"  [{'PASS' if v else 'FAIL'}] {k}")
        print("OK" if r["ok"] else "交付检查未通过")
    return 0 if r["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
