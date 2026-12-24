"""Operator entry point: python3 -I -S -B secure.py NEW_DIRECTORY CLIENT.py < pinned.txt"""
import contextlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import broker as b
from confine import protect

g = b.g
PY = [sys.executable, "-I", "-S", "-B"]
ENV = {"LC_ALL": "C", "PATH": os.defpath}


@contextlib.contextmanager
def roles(policy):
    channels = {}
    try:
        for role in ("collector", "authority", "verifier"):
            p = sp.Popen(PY + [str(HERE / "custodian.py"), role], stdin=sp.PIPE,
                         stdout=sp.PIPE, stderr=sp.DEVNULL, env=ENV, close_fds=True)
            channels[role] = g.RolePipe(role, p)
            p.stdin.write(g.canonical(policy) + b"\n")
            p.stdin.flush()
            b.need(channels[role].ask("ready", {}) == [role, g.digest(policy)], "STARTUP")
        yield channels
    finally:
        for chan in channels.values():
            p = chan.process
            if p.poll() is None:
                p.kill()
            p.wait(timeout=3)
            p.stdin.close()
            p.stdout.close()


class Confined(b.Session):
    def validate(self):
        super().validate()
        for role, key in self.keys.items():
            b.need(key.ask("ready", {}) == [role, g.digest(self.policy)], "ROLE_OFFLINE")

    def child(self, kind, source, payload, *args):
        if kind == "verifier":
            # Fixed trusted release verifier, no role keys or inherited channels.
            return super().child(kind, source, payload, *args)
        b.need(kind == "writer", "UNKNOWN_CHILD")
        start = time.monotonic_ns()
        with contextlib.ExitStack() as stack:
            d = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, d)
            st = os.fstat(d)
            b.need(dict(dev=st.st_dev, ino=st.st_ino) == self.policy["root"], "ROOT")
            timeout = min(b.CHILD_SECONDS, self.deadline - time.monotonic())
            b.need(timeout > 0 and time.time_ns() <= self.policy["valid_until_ns"], "TIMEOUT")
            fd = os.open(b.TARGET, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=d)
            stack.callback(os.close, fd)
            r = sp.run(PY + [str(HERE / "confine.py"), "write", str(fd)], pass_fds=(fd,),
                       input=payload["text"].encode(), env=ENV, timeout=timeout,
                       capture_output=True, check=True)
            os.fsync(d)
        out = g.loads(r.stdout)
        b.need(out["isolated"] is True, "ISOLATION")
        self.audit[kind] = dict(pid=out["pid"], elapsed_ns=time.monotonic_ns()-start, returncode=0)
        return out

    def check_bundle(self):
        self.audit["gate"] = {"mode": "local gate with live role checks"}
        return g.verify_bundle(self.contracts, self.policy, self.read("bundle"), self.keys, self.root)


def supervise(session, client_path):
    fd = os.open(client_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        import stat
        b.need(stat.S_ISREG(os.fstat(fd).st_mode), "CLIENT_SOURCE")
        p = sp.Popen(PY + [str(HERE / "confine.py"), "client", str(fd)], pass_fds=(fd,),
                     env=ENV, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, close_fds=True)
    finally:
        os.close(fd)
    saved = os.dup(0), os.dup(1)
    try:
        p.stdin.write(g.canonical(dict(run_id=session.policy["run_id"],
                                       text=session.plan[0]["args"]["text"])) + b"\n")
        p.stdin.flush()
        os.dup2(p.stdout.fileno(), 0)
        os.dup2(p.stdin.fileno(), 1)
        code = b.serve(session)
    finally:
        for i, original in enumerate(saved):
            os.dup2(original, i)
            os.close(original)
        p.stdin.close()
        p.stdout.close()
        try:
            p.wait(timeout=2)
        except sp.TimeoutExpired:
            p.kill()
            p.wait()
        session.audit.update(client_pid=p.pid, client_exit=p.returncode, completed_steps=session.step)
    b.need(code == 0 and session.step == 3 and p.returncode == 0, "INCOMPLETE")


def run(base, source, text):
    protect()
    run_id = b.prepare(base, text, ephemeral=True)
    policy = g._read_input(base / "trust/policy.json", private=True)
    with roles(policy) as channels:
        session = Confined(base, channels=channels)
        session.audit["custodians"] = {k: v.process.pid for k, v in channels.items()}
        try:
            supervise(session, source)
            result = g.consume_bundle(session.contracts, policy, session.bundle, channels,
                                      session.root, session.state)
            b.need(not result["report"]["accepted"] and
                   result["report"]["issues"][0]["code"] == "REPLAY", "REPLAY_CHECK")
            session.audit["replay"] = "REPLAY"
        finally:
            b.c._private_json(base / "trust/runtime.json", session.audit)
    return dict(status="VERIFIED_SCOPED", run_id=run_id, consumed=True, replay="REPLAY",
                global_execution_complete=False, custodians=session.audit["custodians"])


if __name__ == "__main__":
    try:
        print(json.dumps(run(Path(sys.argv[1]).absolute(), Path(sys.argv[2]),
                             sys.stdin.buffer.read(4097).decode())))
    except Exception as exc:
        print("NOT YET ACCEPTED", getattr(exc, "code", type(exc).__name__), file=sys.stderr)
        sys.exit(2)
