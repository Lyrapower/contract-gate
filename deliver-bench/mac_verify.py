"""Independent readback of the pinned copy study. No runner imports."""
import argparse
import hashlib
import json
import re
from pathlib import Path

WEIGHT = "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"
PLAN = {1225: "d73362504de54093046cd00adf12d40d6fdeaea2c3125c709af10669232e6626",
        1228: "a2e594e999d0a21e3347b7fd1a2cfdfe839906e3130f3b8364066f259385e285"}
ORDER = [('lmstudio', 1225), ('ollama', 1225), ('ollama', 1228), ('lmstudio', 1228)]
PORT = {'lmstudio': 1234, 'ollama': 11434}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def unique(items):
    require(len(items) == len(dict(items)), 'duplicate key')
    return dict(items)


def encode(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def parse(raw):
    value = json.loads(raw, object_pairs_hook=unique)
    encode(value)
    return value


def stream(report, model, trial):
    req = dict(messages=[dict(role='user', content=trial['prompt'])], model=model,
               max_tokens=trial['limit'], stream=True, temperature=0,
               stream_options={'include_usage': True})
    require(report['status'] == 200 and report['media_type'] == 'text/event-stream'
            and encode(report['request']) == encode(req), 'HTTP request')
    lines = report['sse']
    require(type(lines) is list and len(lines) % 2 == 0 and
            lines[-2:] in (['data: [DONE]\n', '\n'], ['data: [DONE]\r\n', '\r\n']), 'DONE')
    text = ''
    finish = usage = ident = None
    for i in range(0, len(lines)-2, 2):
        line = lines[i]
        require(lines[i+1] in ('\n', '\r\n') and re.fullmatch(r'data: [^\r\n]+\r?\n', line),
                'event framing')
        event = parse(line[6:])
        ident = ident or event['id']
        require(ident and type(ident) is str and event['id'] == ident and
                event['model'] == model and event['object'] == 'chat.completion.chunk'
                and 'error' not in event and usage is None, 'identity or sequence')
        choices = event['choices']
        require(type(choices) is list and len(choices) <= 1, 'choices')
        if choices:
            c, = choices
            d = c['delta']
            require(finish is None and encode(c['index']) == b'0' and
                    set(d) <= {'role', 'content'} and d.get('role','assistant') == 'assistant',
                    'unexpected delta')
            token = d.get('content')
            require(token is None or isinstance(token, str), 'content')
            text += token or ''
            finish = c['finish_reason']
        else:
            require(finish and event.get('usage'), 'empty event')
        usage = event.get('usage')
        require(usage is None or finish, 'early usage')
    require(usage and text.strip() and finish in ('length','stop'), 'incomplete stream')
    p, n, total = (usage[k] for k in ('prompt_tokens','completion_tokens','total_tokens'))
    require(all(type(x) is int and x > 0 for x in (p,n,total)) and
            p+n == total and n <= trial['limit'], 'usage')
    require(0.2 <= len(text) / n <= 12, 'implausible usage')
    ok = finish == 'stop'
    checks = dict.fromkeys(('stream_done','finish_reason_present','no_stream_error',
                            'no_nontext_delta','terminal_sequence_valid','content_nonempty',
                            'no_bad_lines','reported_model_matches','usage_plausible'), True)
    checks.update(natural_text_stop=ok, not_cut_by_max_tokens=ok)
    require(encode(checks) == encode(report['checks']) and report['bad_lines'] == 0, 'checks')
    for k, v in dict(full_text=text, done_marker=True, output_tokens=n, usage=usage,
                     ok=ok, finish_reason=finish, chars=len(text)).items():
        require(encode(report[k]) == encode(v), k)
    if trial['pair'] == 'cut':
        require(n == 1 and finish == 'length', 'cut control')
    return text, ok


def replay(data):
    m, rows = data['meta'], data['records']
    design = hashlib.sha256(encode([r['trial'] for r in rows])).hexdigest()
    require(design == PLAN[m['seed']] == m['design_sha256'] and m['pairs'] == 20, 'plan')
    result = {a: dict(accepted=0, format_ok=0, content_ok=0, content_unknown=0,
                      stream_ok=0, fence_only=0, fence_and_wrong=0, n=20) for a in ('code','ban')}
    invalid = []
    for i, row in enumerate(rows):
        require(set(row) == {'trial','report'}, 'missing or ambiguous record')
        t = row['trial']
        text, ok = stream(row['report'], m['model'], t)
        if i != 2 and not ok:
            invalid.append(i)
        if i < 3:
            continue
        s = text.strip()
        fence = re.fullmatch(r'```([\w+.-]*)\r?\n([^`\r\n]+)\r?\n```', s, re.ASCII)
        bare = bool(re.fullmatch('[a-fA-F0-9]+', s))
        payload = (s if bare else fence[2] if fence else None) if ok else None
        exact = payload == t['expected'] if payload is not None else None
        strict = ok and len(text) <= 200 and s == t['expected']
        arm = t['arm']
        pair = data['analysis']['pairs'][t['pair']-1]
        expected = dict(stream_ok=ok, accepted=strict, content_ok=exact, payload=payload,
                        shape=('bare' if bare else 'fence' if fence else 'other') if ok else None,
                        format_ok=bare if ok else None, language=fence[1] if ok and fence else None)
        require(pair['expected'] == t['expected'] and encode(pair[arm]) == encode(expected)
                and (i % 2 == 0 or pair['first'] == arm), 'pair result')
        a = result[arm]
        a['stream_ok'] += ok
        a['accepted'] += strict
        a['format_ok'] += ok and bare
        a['content_ok'] += exact is True
        a['content_unknown'] += exact is None
        if ok and fence:
            a['fence_only' if exact else 'fence_and_wrong'] += 1
    analysis = data['analysis']
    require(bool(analysis['failures']) == bool(invalid), 'failures')
    require(len(analysis['pairs']) == 20 and analysis['valid'] is (not invalid), 'validity')
    if invalid:
        require(analysis['summary'] is None, 'invalid summary')
    else:
        for arm in result:
            require(encode(result[arm]) == encode(analysis['summary'][arm]), 'counts')
    return dict(requests=len(rows), invalid=invalid, scores=None if invalid else result)


def verify(root, pin):
    path = root / 'manifest.json'
    require(not path.is_symlink(), 'manifest symlink')
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == pin, 'external manifest digest')
    m = parse(raw)
    require(m['system'] == 'Darwin' and m['machine'] == 'arm64' and
            m['chip'].startswith('Apple M') and m['arm64'] == '1' and
            m['before'] == m['after'] == WEIGHT and m['platform'].startswith('macOS-'),
            'host or weights')
    names = [f'{b}-{s}.json' for b,s in ORDER]
    require(set(m['files']) == set(names) and {p.name for p in root.iterdir()} ==
            set(names + ['manifest.json']), 'inventory')
    out = {}
    for name, (b,s) in zip(names, ORDER):
        p = root / name
        require(p.is_file() and not p.is_symlink(), 'file type')
        raw = p.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == m['files'][name], 'file digest')
        data = parse(raw)
        meta = data['meta']
        model = m['models'][b]
        require(model.strip() and all([v['id'] for v in m[k][b]['data']].count(model) == 1
                              for k in ('start','end')), 'model inventory')
        require(meta == dict(backend=b, seed=s, model=model, platform=m['platform'],
                             port=PORT[b], timeout=60, pairs=20, notes=m['notes'],
                             python=m['python'], design_sha256=PLAN[s]), 'run binding')
        out[name] = replay(data)
        require(not out[name]['invalid'], 'invalid stream in '+name)
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('folder', type=Path)
    ap.add_argument('manifest_sha256')
    args = ap.parse_args()
    print(json.dumps(verify(args.folder, args.manifest_sha256), indent=2))
