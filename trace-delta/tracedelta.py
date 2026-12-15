"""Compare two Contract Gate format traces locally. Never replay tool calls."""
import argparse
import json
import sys
from collections import Counter
from decimal import Decimal

def require(condition):
    if not condition:
        raise ValueError

def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result

def invalid(_):
    raise ValueError

def parse(raw):
    data = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid,
                      parse_float=Decimal, parse_int=Decimal)
    require(isinstance(data, dict))
    return data

def label(s):
    return isinstance(s, str) and bool(s.strip())

def freeze(v):
    if isinstance(v, dict):
        return tuple((k, freeze(x)) for k, x in sorted(v.items())), 'object'
    if isinstance(v, list):
        return tuple(map(freeze, v)), 'array'
    return v, type(v).__name__

def read(path):
    with open(path, 'rb') as f:
        data = f.read(4_194_305)
    require(len(data) <= 4_194_304)
    return data.decode('utf8')

def contracts(path):
    tools = parse(read(path))['tools']
    require(isinstance(tools, dict) and tools)
    for name, spec in tools.items():
        require(label(name) and isinstance(spec, dict))
        require(spec['side_effect'] in ('none','local_write','external_write','irreversible'))
        require(type(spec.get('requires_confirmation', False)) is bool)
    return tools

def scan(path, tools):
    seen, writes, counts = set(), Counter(), Counter()
    successful = Counter()
    for line in read(path).split('\n'):
        if not line.strip():
            continue
        event = parse(line)
        uid, name, args = event['call_id'], event['tool'], event['args']
        require(label(uid) and uid not in seen and label(name) and isinstance(args, dict))
        status = event['result']['status']
        require(status in ('ok', 'error'))
        if 'retry_of' in event:
            require(event['retry_of'] in seen)
            counts['retries'] += 1
        seen.add(uid)
        counts['calls'] += 1
        counts['errors'] += status == 'error'
        if name not in tools:
            counts['unknown_tools'] += 1
            continue
        if status == 'ok':
            successful[name] += 1
        spec = tools[name]
        if spec['side_effect'] != 'none':
            writes[name, freeze(args)] += 1
            counts['write_attempts'] += 1
        if spec.get('requires_confirmation', spec['side_effect'] == 'irreversible') and not label(event.get('confirmed_by')):
            counts['missing_confirmation'] += 1
    require(seen)
    return counts, writes, successful

def compare(policy, baseline, candidate):
    tools = contracts(policy)
    a, before, old_ok = scan(baseline, tools)
    b, after, new_ok = scan(candidate, tools)
    metrics = {k: [a[k], b[k]] for k in ('calls','write_attempts','errors','retries',
                                         'unknown_tools','missing_confirmation')}
    flags = {k:b[k] for k in ('unknown_tools','missing_confirmation') if b[k]}
    for k in ('errors','retries'):
        if b[k] > a[k]:
            flags['additional_' + k] = b[k] - a[k]
    lost = sum((old_ok - new_ok).values())
    if lost:
        flags['fewer_successes_by_tool'] = lost
    extra = sum((after-before).values())
    if extra:
        flags['new_or_repeated_writes'] = extra
    return {'schema':1,'metrics_before_after':metrics,'review':flags}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('policy','baseline','candidate'):
        p.add_argument(key)
    ns = p.parse_args()
    try:
        report = compare(**vars(ns))
    except (OSError, ValueError, TypeError, KeyError, RecursionError, ArithmeticError):
        print('Invalid or unreadable input. Check policy and traces locally.', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return int(bool(report['review']))

if __name__ == '__main__':
    sys.exit(main())
