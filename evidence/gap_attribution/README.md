# gap_attribution 1.0

Shows, from the code alone, which added test kills which mutant that survived the first mutation run of `contract_gate.py`. It is evidence for the ICST 2027 tool paper: the mutation check found real gaps, and each test added afterwards closes exactly one of them.

From the repository root:

```
python3 -B evidence/gap_attribution/gap_attribution.py . --json attribution.json
```

Exit 0 only if all of these hold. Exit 1 if any fails, and the failing claim is printed. Exit 2 on bad input.
- The unmutated copy passes its own tests.
- With `tests/test_mutation_gaps.py` removed, some mutants survive. This is the first round.
- With all tests, no mutant survives. This is the full round.
- Every first-round survivor is killed by at least one gap test.
- Every gap test kills at least one first-round survivor.

The checkout itself is never written. Every run happens on a temporary copy, and only unittest exit codes are judged.

## Result on contract-gate main 2d0b8bb (cloud Linux, Python 3.13)

First round 26/38 caught. Full round 0 survivors. Each of the 12 survivors is killed by exactly one gap test, one to one (`attribution_2d0b8bb.txt` / `.json`):

| First-round survivor | Killed by |
|---|---|
| bool counts as integer | test_bool_is_not_integer |
| minimum inclusive flipped | test_minimum_is_inclusive |
| minLength off | test_min_length |
| array items unchecked | test_array_items_are_checked |
| unknown schema type accepted | test_unknown_schema_type_is_bad_input |
| bad side_effect accepted | test_unknown_side_effect |
| non-bool idempotent accepted | test_idempotent_must_be_boolean |
| unknown verifier accepted | test_verify_with_unknown_tool |
| blank tool accepted | test_blank_tool_name_is_bad_input |
| blank key counts as shared | test_blank_idempotency_key_is_not_shared |
| idempotent tools also checked | test_idempotent_write_may_repeat |
| verify by any tool | test_only_declared_verifier_discharges_write |

A full run takes about 32 s.

## Tests

```
python3 -B evidence/gap_attribution/test_gap_attribution.py   # uses this repository; CG_REPO=... for another checkout
```

There are 8 tests, all on trimmed copies with 3–4 mutants, about 18 s in total.

They check these cases:
- The pass case gives the expected diagonal.
- A dropped gap test leaves its survivor uncovered, so exit 1.
- A no-op gap test is reported, so exit 1.
- Gap tests unrelated to the kept survivors are reported (10 of them), so exit 1.
- An equivalent mutant survives the full round, so exit 1.
- Broken source is reported before any mutant runs, so exit 1.
- These inputs all give exit 2: no repo, a missing option value, a missing gap file, a gap file outside tests/, no MUTANTS list, a mutant pattern not in the source, and a gap file that does not parse.
- The checkout is unchanged afterwards.

## NOT RUN
- macOS and her Mac's production interpreter.
- Any repo other than contract-gate at 2d0b8bb.
- The other gates' own mutate scripts (paired-gate, repeat-gate and so on). They keep their tests in a single file, so there is no separate gap file to remove.
