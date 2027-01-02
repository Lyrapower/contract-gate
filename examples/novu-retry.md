# Did a retry keep its original key?

Run from the Contract Gate root using Python 3.12. Only the package install needs a network. The script uses a synthetic credential and HTTPX MockTransport for both SDK clients. No Novu account is needed.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install novu-py==3.23.0 httpx==0.29.0
.venv/bin/python -I -B examples/novu_retry.py --strict --explicit-only
.venv/bin/python -I -B examples/novu_retry.py --strict
```

The first check should exit 0. The second intentionally exits 4 when a generated key changes on retry. Omit --strict for an exploratory comparison. Other failures, including a missing retry, are test errors. After an SDK update check the reported version and both exit codes.

We saw the same behavior on 3.22.0 and 3.23.0. Each mode runs two logical triggers for different synthetic subscribers. Each gets a 502 then a 201. The SDK reports success in both modes.

| Mode, per sync or async client | Attempts | Different keys | Contract Gate |
| --- | ---: | ---: | --- |
| Generated | 4 | 4 | R4 twice |
| Explicit per operation | 4 | 2 | No R4 |

For a single call, supply `idempotency_key=operation_key` to trigger or trigger_async. If the caller may retry after a restart, persist that key with the operation before sending and recover it for that same operation. A separate operation needs its own key. The fixture only exercises retries inside a call.

The probe captures the actual request bodies and keys at the mock transport. It also checks a changed payload reusing a key (R8) and an unknown retry parent (R4). Deleting the retry rows hides the error. A trace cannot establish its own completeness. A 502 does not tell us whether the first attempt ran. The test does not check server deduplication, delivery or any production incident.

[Optional feedback](https://github.com/Lyrapower/contract-gate/issues/new?template=using-it.yml) can include the run date, SDK version, summary lines and whether you kept this check. Omit real requests and keys.
