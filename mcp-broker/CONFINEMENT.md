# Confined local handoff on Linux x86-64

**VERIFIED_SCOPED** applies to the supervised single-threaded client, descriptor-only
writer and three live role custodians exercised here. The operator must start
the client inside this profile. An existing external agent cannot acquire this
isolation by connecting to an ordinary stdio server.

## Reproduce

Run from a protected repository checkout with trusted CPython 3.12 and a private
parent directory. No third-party Python modules, privileges or network are needed.

```sh
umask 077
root="$(mktemp -d)"
printf '%s' 'approved text' | python3 -I -S -B mcp-broker/secure.py "$root/job" mcp-broker/client_example.py
cat "$root/job/trust/runtime.json"
python3 -I -S -B mcp-broker/test_secure.py
```

Use a fresh absent job directory. The operator selects the payload, workspace,
Python executable and a regular client source file of at most 64 KiB. Keep these
paths outside agent control. The client receives the public run ID and pinned text
in a bootstrap JSON line. Subsequent traffic follows the [MCP profile](README.md).
The client only has preloaded Python functionality. The example needs no imports
from disk. Client stdout carries protocol traffic. The supervisor's stdout carries
the scoped verdict. Check its exit status and the protected runtime record. Exit 2
means NOT YET ACCEPTED. An interrupted transfer may already have spent its marker.

## Enforcement and evidence

- The launcher starts isolated Python without site startup, supplies a minimal
  environment and closes unrelated descriptors. Client source is compiled and
  executed only after the kernel filter is active. Linux [seccomp](https://docs.kernel.org/userspace-api/seccomp_filter.html)
  checks the architecture and a syscall allowlist. No path opens, link operations,
  sockets, process creation, exec or process inspection are allowed by that list.
  Unsupported setup stops the worker. Never retry via the legacy server.
- The broker checks the pinned grant before creating the output exclusively. The
  writer receives one write-only output descriptor and fixed pipes. It runs under
  the same syscall profile. The fixed, trusted verifier still reads the artifact
  in a separate process and checks its identity and contents. The supervisor runs
  the release gate in-process with live role checks. No reusable CLI key file exists.
- Three fresh processes each generate one ephemeral role key after confinement.
  Each private pipe is bound to a role and policy. Issuance checks the role,
  sequence, run, challenge and selected payload constraints. Authentication only
  checks previously issued bodies. It cannot request a new tag. The authority
  checks the pinned argument digest. The verifier custodian checks the pinned
  predicate against the reported snapshot. The trusted verifier measures the file.
  Key bytes never enter the wire protocol or role API. Process exit ends live
  authentication. Losing a role blocks progress. An aborted run needs fresh approval.
- The supervisor sets no-new-privileges and disables core dumps and dumpability.
  It trusts the kernel, interpreter, installed code, file system, OS randomness,
  operator and fixed measurement process. Owners of the supervisor control the
  trust root. The role services are separate processes on the same host, without
  independent administration. They do not prove an honest supervisor.
- The original broker.py prepare/serve workflow retains its original trust model
  and single-process key file. It rejects a confined workspace. The new profile
  has no automatic fallback and does not replace an existing deployment.

## Negative controls and residual scope

The tests compare an unrestricted same-UID writer with a confined client targeting
the same fixture. They probe file creation, deletion, hard links, reads, inherited
descriptors, fork and exec, frame forgery, service loss, wrong-role signing, bad
grant digests, duplicate issuance, post-write disconnect, mode mismatch and reuse.
A separate unmanaged process can still create a file in the tree. The test
requires rejection at consumption. The original ambient-writer test demonstrates
that unrelated writes outside the tree can still succeed.

**NOT YET ACCEPTED** for prevention of effects by unrelated same-UID processes,
global shadow-executor coverage, shell or arbitrary third-party client containment,
privileged or compromised supervisors, kernel exploits, denial-of-service resistance,
transient or reverted effects, transaction rollback, offline authentication after
custodian exit, hardware-backed or independently administered key custody,
production deployment, macOS, ARM and other platforms. No new field FCR is claimed.
