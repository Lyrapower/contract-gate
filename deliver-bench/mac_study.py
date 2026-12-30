"""Run the paired copy matrix on a native Apple Silicon Python."""
import argparse
import hashlib
import http.client
import json
import platform
import subprocess
import sys
from pathlib import Path

import fence_study as f
import mac_verify as v


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def host():
    v.require(platform.system() == 'Darwin' and platform.machine() == 'arm64',
              'NOT YET ACCEPTED: native Apple Silicon Python required')

    def read(key):
        return subprocess.check_output(['/usr/sbin/sysctl', '-n', key],
                                       text=True, timeout=5).strip()

    chip = read('machdep.cpu.brand_string')
    arm = read('hw.optional.arm64')
    v.require(arm == '1' and chip.startswith('Apple M'), 'Apple Silicon required')
    return dict(system=platform.system(), machine=platform.machine(), chip=chip, arm64=arm,
                platform=platform.platform(), python=platform.python_version())


def inventory(models):
    result = {}
    for backend, model in models.items():
        c = http.client.HTTPConnection('127.0.0.1', v.PORT[backend], timeout=5)
        try:
            c.request('GET', '/v1/models')
            response = c.getresponse()
            v.require(response.status == 200, 'model list unavailable')
            raw = response.read(1048577)
            v.require(len(raw) <= 1048576, 'inventory too large')
            result[backend] = v.parse(raw)
            v.require([d['id'] for d in result[backend]['data']].count(model) == 1,
                      'missing or ambiguous model '+model)
        finally:
            c.close()
    return result


def save(path, data):
    with path.open('xb') as out:
        out.write(v.encode(data))
    return digest(path)


def run(out, weights, models, notes):
    m = host()
    v.require(weights.is_file() and digest(weights) == v.WEIGHT, 'unexpected GGUF')
    v.require(notes.strip() and all(x.strip() for x in models.values()), 'missing settings')
    out.mkdir(mode=0o700)
    m.update(before=v.WEIGHT, models=models, notes=notes, start=inventory(models), files={})
    for backend, seed in v.ORDER:
        name = f'{backend}-{seed}.json'
        print('Recording', name, file=sys.stderr, flush=True)
        data = f.measure(backend, models[backend], seed, 20, 60, v.PORT[backend], notes)
        m['files'][name] = save(out / name, data)
    m.update(end=inventory(models), after=digest(weights))
    pin = save(out / 'manifest.json', m)
    print('Manifest SHA256', pin, flush=True)
    subprocess.run([sys.executable, '-I', '-B', str(Path(v.__file__).resolve()), str(out), pin],
                   check=True)
    for name in m['files']:
        data = v.parse((out / name).read_bytes())
        v.require(v.encode(f.evaluate(data['meta'], data['records'])) == v.encode(data['analysis']),
                  'analysis disagreement')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--gguf', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--notes', required=True, help='runtime versions, template, GPU and cache')
    parser.add_argument('--lm-model', default='fence-qwen')
    parser.add_argument('--ollama-model', default='fence-chat:latest')
    args = parser.parse_args()
    run(args.out, args.gguf, dict(lmstudio=args.lm_model, ollama=args.ollama_model), args.notes)
