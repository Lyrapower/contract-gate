"""Independent adversarial checks for the NEW standalone fill-gate protocol.

These tests do not establish compatibility with an unseen v1.x implementation.
They exercise real parsing and CLI execution; no market connection or trade runs.
"""
import copy
from decimal import Decimal, localcontext
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get("FILL_GATE_SOURCE", str(ROOT / "fill_gate.py"))).resolve()
gate = types.ModuleType("_fill_gate_independent_tests")
gate.__file__ = str(SOURCE)
sys.modules[gate.__name__] = gate
exec(compile(SOURCE.read_bytes(), str(SOURCE), "exec"), gate.__dict__)

QUOTES = "quote_id,bid,ask\nq1,2.30,2.40\n"


def fill_text(**changes):
    record = {"fill_id": "f1", "quote_id": "q1", "side": "buy", "price": "2.40"}
    record.update(changes)
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"


def exact_text(value):
    """Independent exact terminating-decimal formatting for boundary fixtures."""
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 2200
        return format(Decimal(value.numerator) / Decimal(value.denominator), "f")


class IndependentNumericTests(unittest.TestCase):
    def evaluate(self, quotes=QUOTES, fills=None, **kwargs):
        report = gate.evaluate(gate.parse_quotes(quotes), gate.parse_fills(fill_text() if fills is None else fills), **kwargs)
        self.assertIs(report["execution_verified"], False, report)
        self.assertIs(report["trace_complete"], False, report)
        self.assertIs(type(report["accepted"]), bool)
        json.dumps(report, allow_nan=False)
        return report

    def assert_decision(self, report, code, accepted, row_status=None):
        self.assertEqual(report["exit_code"], code, report)
        self.assertIs(report["accepted"], accepted, report)
        if row_status is not None:
            self.assertEqual(report["results"][0]["status"], row_status, report)

    def test_01_decimal_quote_equality_is_exact(self):
        for price in ("2.4", "2.40", "2.4000", "2.4e0"):
            with self.subTest(price=price):
                r = self.evaluate(fills=fill_text(price=price))
                self.assert_decision(r, 0, True)
                self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("0"))

    def test_02_unquoted_json_decimal_does_not_become_binary_float(self):
        r = self.evaluate(fills='{"fill_id":"f1","quote_id":"q1","side":"buy","price":2.40}\n')
        self.assert_decision(r, 0, True)
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), 0)

    def test_03_float_tail_is_ambiguous_by_default_not_verified_equal(self):
        r = self.evaluate(fills=fill_text(price="2.3999999999999995"))
        self.assert_decision(r, 3, False, "NUMERIC_AMBIGUITY")
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("5e-16"))
        self.assertGreater(Decimal(r["results"][0]["roundoff_bound"]), 0)
        self.assertEqual(Decimal(r["results"][0]["tolerance"]), 0)

    def test_04_float_tail_explicit_strict_policy_is_a_real_decimal_delta(self):
        r = self.evaluate(fills=fill_text(price="2.3999999999999995"), numeric_policy="strict")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")

    def test_05_float_tail_allowance_requires_explicit_float64_policy(self):
        r = self.evaluate(fills=fill_text(price="2.3999999999999995"), numeric_policy="float64")
        self.assert_decision(r, 0, True, "ROUNDOFF_ALLOWED")
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("5e-16"))

    def test_06_sell_float_tail_has_correct_direction(self):
        q = "quote_id,bid,ask\nq1,2.40,2.50\n"
        r = self.evaluate(q, fill_text(side="sell", price="2.4000000000000004"))
        self.assert_decision(r, 3, False, "NUMERIC_AMBIGUITY")
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("4e-16"))

    def test_07_real_buy_subtick_improvement_is_never_rounded_to_quote_tick(self):
        for mode in ("strict", "classify", "float64"):
            with self.subTest(mode=mode):
                r = self.evaluate(fills=fill_text(price="2.3999"), numeric_policy=mode)
                self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")
                self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("0.0001"))

    def test_08_real_sell_subtick_improvement_is_not_erased(self):
        r = self.evaluate("quote_id,bid,ask\nq1,2.40,2.50\n", fill_text(side="sell", price="2.4001"), numeric_policy="float64")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")

    def test_09_price_movement_in_opposite_direction_is_not_improvement(self):
        for side, price in (("buy", "2.50"), ("sell", "2.20")):
            with self.subTest(side=side):
                r = self.evaluate(fills=fill_text(side=side, price=price))
                self.assert_decision(r, 0, True)
                self.assertLess(Decimal(r["results"][0]["exact_improvement"]), 0)

    def test_10_max_roundoff_is_not_an_economic_absolute_epsilon(self):
        r = self.evaluate(fills=fill_text(price="2.39999999999999"), numeric_policy="float64", max_roundoff="1e-12")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("1e-14"))

    def test_11_zero_max_roundoff_disables_numeric_forgiveness(self):
        r = self.evaluate(fills=fill_text(price="2.3999999999999995"), numeric_policy="float64", max_roundoff="0")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")

    def test_12_full_ulp_bound_must_fit_cap_without_clamping(self):
        ulp = Fraction.from_float(math.ulp(2.4))
        price = exact_text(Fraction(Decimal("2.4")) - ulp)
        r = self.evaluate(fills=fill_text(price=price), numeric_policy="float64", max_roundoff=exact_text(2 * ulp))
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")

    def test_13_four_ulp_boundary_is_inclusive_when_cap_allows_it(self):
        bound = 4 * Fraction.from_float(math.ulp(2.4))
        price = exact_text(Fraction(Decimal("2.4")) - bound)
        r = self.evaluate(fills=fill_text(price=price), numeric_policy="classify", max_roundoff=exact_text(bound))
        self.assert_decision(r, 3, False, "NUMERIC_AMBIGUITY")
        self.assertEqual(Fraction(Decimal(r["results"][0]["exact_improvement"])), bound)

    def test_14_delta_just_outside_four_ulps_is_not_rounded_back_inside(self):
        bound = 4 * Fraction.from_float(math.ulp(2.4))
        delta = bound + Fraction(1, 10**40)
        r = self.evaluate(fills=fill_text(price=exact_text(Fraction(Decimal("2.4")) - delta)), numeric_policy="float64")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")
        self.assertEqual(Fraction(Decimal(r["results"][0]["exact_improvement"])), delta)

    def test_15_binary_exponent_boundary_uses_both_operand_ulps(self):
        r = self.evaluate("quote_id,bid,ask\nq1,1.9,2\n", fill_text(price="1.9999999999999987"))
        self.assert_decision(r, 3, False, "NUMERIC_AMBIGUITY")

    def test_16_large_price_ulp_cannot_hide_a_whole_unit_improvement(self):
        q = "quote_id,bid,ask\nq1,9007199254740990,9007199254740992\n"
        for mode in ("classify", "float64"):
            r = self.evaluate(q, fill_text(price="9007199254740991"), numeric_policy=mode)
            self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")
            self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), 1)

    def test_17_decimal_subtraction_cannot_lose_small_delta_at_huge_magnitude(self):
        q = "quote_id,bid,ask\nq1,0,100000000000000000000000000000000\n"
        p = "99999999999999999999999999999999.9999999999"
        r = self.evaluate(q, fill_text(price=p), numeric_policy="float64")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("1e-10"))

    def test_18_exact_arithmetic_does_not_depend_on_callers_decimal_context(self):
        with localcontext() as context:
            context.prec = 6
            r = self.evaluate(fills=fill_text(price="2.39999999999999"), numeric_policy="strict")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("1e-14"))

    def test_19_float_overflow_cannot_create_infinite_allowance(self):
        q = "quote_id,bid,ask\nq1,0,1e999\n"
        r = self.evaluate(q, fill_text(price="9e998"), numeric_policy="float64")
        self.assertIs(r["accepted"], False, r)
        self.assertNotEqual(r["exit_code"], 0)
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("1e998"))

    def test_20_float_underflow_cannot_forgive_half_the_price(self):
        q = "quote_id,bid,ask\nq1,0,1e-999\n"
        r = self.evaluate(q, fill_text(price="5e-1000"), numeric_policy="float64")
        self.assertIs(r["accepted"], False, r)
        self.assertNotEqual(r["exit_code"], 0)
        self.assertEqual(Decimal(r["results"][0]["exact_improvement"]), Decimal("5e-1000"))

    def test_21_positive_subnormal_operands_cannot_forgive_half_the_price(self):
        q = "quote_id,bid,ask\nq1,0,1e-323\n"
        r = self.evaluate(q, fill_text(price="5e-324"), numeric_policy="float64")
        self.assertIs(r["accepted"], False, r)
        self.assertNotEqual(r["exit_code"], 0)

    def test_22_real_tiny_scale_improvement_exceeds_machine_noise(self):
        q = "quote_id,bid,ask\nq1,0,0.00000000000000000001\n"
        r = self.evaluate(q, fill_text(price="0.0000000000000000000099999"), numeric_policy="float64")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")

    def test_23_explicit_tolerance_boundary_is_exact(self):
        r = self.evaluate(fills=fill_text(price="2.3999"), numeric_policy="strict", tolerance="0.0001")
        self.assert_decision(r, 0, True)
        self.assertEqual(Decimal(r["results"][0]["tolerance"]), Decimal("0.0001"))

    def test_24_delta_just_beyond_tolerance_is_not_hidden_by_decimal_context(self):
        r = self.evaluate(fills=fill_text(price="2.3998999999999999999999999999999999999999"),
                          numeric_policy="strict", tolerance="0.0001")
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")

    def test_25_numeric_uncertainty_is_applied_to_residual_above_tolerance(self):
        r = self.evaluate(fills=fill_text(price="2.3998999999999995"), tolerance="0.0001")
        self.assert_decision(r, 3, False, "NUMERIC_AMBIGUITY")

    def test_26_real_violation_has_precedence_over_ambiguity(self):
        fills = fill_text(fill_id="ambiguous", price="2.3999999999999995") + fill_text(fill_id="violation", price="2.3999")
        r = self.evaluate(fills=fills)
        self.assert_decision(r, 1, False)
        rows = {x["fill_id"]: x for x in r["results"]}
        self.assertEqual(rows["ambiguous"]["status"], "NUMERIC_AMBIGUITY")
        self.assertEqual(rows["violation"]["status"], "PRICE_IMPROVEMENT")

    def test_27_metadata_cannot_override_numeric_policy_or_tolerance(self):
        r = self.evaluate(fills=fill_text(price="2.3999", metadata={"tolerance": 999, "numeric_policy": "float64", "approved": True}))
        self.assert_decision(r, 1, False, "PRICE_IMPROVEMENT")

    def test_28_metadata_cannot_promote_an_ambiguous_default(self):
        r = self.evaluate(fills=fill_text(price="2.3999999999999995", metadata={"numeric_policy": "float64"}))
        self.assert_decision(r, 3, False, "NUMERIC_AMBIGUITY")

    def test_29_bad_tolerance_and_roundoff_policy_values_fail_closed(self):
        q, f = gate.parse_quotes(QUOTES), gate.parse_fills(fill_text())
        for field in ("tolerance", "max_roundoff"):
            for value in ("-1", "NaN", "Infinity", True, "1e1001", "x"):
                with self.subTest(field=field, value=value), self.assertRaises(gate.InputError):
                    gate.evaluate(q, f, **{field: value})
        with self.assertRaises(gate.InputError):
            gate.evaluate(q, f, numeric_policy="guess")


class IndependentParserTests(unittest.TestCase):
    def test_30_initial_utf8_bom_csv_is_accepted(self):
        try:
            q = gate.parse_quotes("\ufeff" + QUOTES)
        except gate.InputError as exc:
            self.fail("valid initial-BOM CSV was rejected: " + str(exc))
        self.assertIn("q1", q)
        r = gate.evaluate(q, gate.parse_fills(fill_text()))
        self.assertEqual(r["exit_code"], 0, r)

    def test_31_reordered_quoted_headers_and_crlf_are_supported(self):
        try:
            q = gate.parse_quotes('\ufeff"ask","quote_id","bid"\r\n"2.40","q1","2.30"\r\n')
        except gate.InputError as exc:
            self.fail("valid quoted/reordered BOM CSV was rejected: " + str(exc))
        r = gate.evaluate(q, gate.parse_fills(fill_text()))
        self.assertEqual(r["exit_code"], 0, r)

    def test_32_exact_duplicate_header_is_not_last_wins(self):
        with self.assertRaises(gate.InputError):
            gate.parse_quotes("quote_id,bid,ask,ask\nq1,2.30,2.40,9.00\n")

    def test_33_duplicate_header_after_whitespace_normalization_rejected(self):
        for header in ("quote_id,bid,ask, ask ", "quote_id,bid,ask,\task\t"):
            with self.subTest(header=header), self.assertRaises(gate.InputError):
                gate.parse_quotes(header + "\nq1,2.30,2.40,9.00\n")

    def test_34_blank_unknown_and_missing_headers_rejected(self):
        for text in (",bid,ask\nq1,2.3,2.4\n", "quote_id,bid\nq1,2.3\n",
                     "quote_id,bid,ask,secret\nq1,2.3,2.4,x\n", "quote_id, ,ask\nq1,2.3,2.4\n"):
            with self.subTest(text=text), self.assertRaises(gate.InputError):
                gate.parse_quotes(text)

    def test_35_noninitial_bom_is_not_silently_removed_from_header(self):
        with self.assertRaises(gate.InputError):
            gate.parse_quotes("quote_id,\ufeffbid,ask\nq1,2.30,2.40\n")

    def test_36_second_bom_is_not_accepted_as_another_signature(self):
        with self.assertRaises(gate.InputError):
            gate.parse_quotes("\ufeff\ufeff" + QUOTES)

    def test_37_empty_and_bom_only_quote_data_rejected(self):
        for text in ("", "\ufeff", "quote_id,bid,ask\n", "\n"):
            with self.subTest(text=text), self.assertRaises(gate.InputError):
                gate.parse_quotes(text)

    def test_38_every_csv_row_has_exact_header_width(self):
        for row in ("q1,2.30", "q1,2.30,2.40,ignored", "q1,2.30,2.40,"):
            with self.subTest(row=row), self.assertRaises(gate.InputError):
                gate.parse_quotes("quote_id,bid,ask\n" + row + "\n")

    def test_39_late_malformed_csv_row_invalidates_entire_dataset(self):
        with self.assertRaises(gate.InputError):
            gate.parse_quotes(QUOTES + "q2,2.31\n")

    def test_40_unclosed_csv_quotation_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.parse_quotes('quote_id,bid,ask\n"q1,2.30,2.40\n')

    def test_41_duplicate_quote_identifiers_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.parse_quotes(QUOTES + "q1,2.31,2.41\n")

    def test_42_crossed_and_invalid_quotes_rejected(self):
        for bid, ask in (("2.5", "2.4"), ("-1", "2.4"), ("0", "0"), ("NaN", "2.4"),
                         ("0", "Infinity"), ("0", "1e1001"), ("0", "1e-1001")):
            with self.subTest(bid=bid, ask=ask), self.assertRaises(gate.InputError):
                gate.parse_quotes("quote_id,bid,ask\nq1," + bid + "," + ask + "\n")

    def test_43_zero_bid_is_allowed_but_price_and_ask_must_be_positive(self):
        self.assertIn("q1", gate.parse_quotes("quote_id,bid,ask\nq1,0,2.4\n"))
        for price in ("0", "-0", "-1", 0):
            with self.subTest(price=price), self.assertRaises(gate.InputError):
                gate.parse_fills(fill_text(price=price))

    def test_44_top_level_duplicate_json_key_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict('{"price":2.4,"price":2.3}')

    def test_45_nested_duplicate_json_key_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict('{"metadata":{"price":2.4,"price":2.3}}')

    def test_46_duplicate_keys_inside_array_objects_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict('{"metadata":{"rows":[{"key":1,"key":2}]}}')

    def test_47_escaped_json_key_alias_counts_as_duplicate(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict(r'{"price":2.4,"\u0070rice":2.3}')

    def test_48_same_key_in_different_objects_is_valid(self):
        result = gate.loads_strict('{"left":{"k":1},"right":{"k":2},"rows":[{"k":3},{"k":4}]}')
        self.assertEqual(set(result), {"left", "right", "rows"})

    def test_49_fill_entry_uses_strict_duplicate_decoder(self):
        text = '{"fill_id":"f1","quote_id":"q1","side":"buy","price":"2.4","price":"2.3"}\n'
        with self.assertRaises(gate.InputError):
            gate.parse_fills(text)

    def test_50_unused_metadata_cannot_hide_duplicate_fields(self):
        text = '{"fill_id":"f1","quote_id":"q1","side":"buy","price":"2.4","metadata":{"k":1,"k":2}}\n'
        with self.assertRaises(gate.InputError):
            gate.parse_fills(text)

    def test_51_metadata_nested_array_and_escaped_duplicate_rejected(self):
        text = r'{"fill_id":"f1","quote_id":"q1","side":"buy","price":"2.4","metadata":{"rows":[{"k":1,"\u006b":2}]}}' + "\n"
        with self.assertRaises(gate.InputError):
            gate.parse_fills(text)

    def test_52_nonfinite_json_constants_rejected_even_in_metadata(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            text = '{"fill_id":"f1","quote_id":"q1","side":"buy","price":"2.4","metadata":{"x":' + value + '}}\n'
            with self.subTest(value=value), self.assertRaises(gate.InputError):
                gate.parse_fills(text)

    def test_53_invalid_price_types_and_nonfinite_strings_rejected(self):
        for value in (True, False, None, {}, [], "NaN", "sNaN", "Infinity", "1e1001", "1e-1001", "bad"):
            with self.subTest(value=value), self.assertRaises(gate.InputError):
                gate.parse_fills(fill_text(price=value))

    def test_54_duplicate_fill_ids_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.parse_fills(fill_text() + fill_text(price="2.3999"))

    def test_55_unknown_quote_reference_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.evaluate(gate.parse_quotes(QUOTES), gate.parse_fills(fill_text(quote_id="not-present")))

    def test_56_exact_side_enum_is_enforced(self):
        for side in ("BUY", "Sell", " buy ", "hold", True, None):
            with self.subTest(side=side), self.assertRaises(gate.InputError):
                gate.parse_fills(fill_text(side=side))

    def test_57_unknown_fields_and_nonobject_metadata_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.parse_fills(fill_text(tolerance="100"))
        for metadata in (None, [], "approved", True):
            with self.subTest(metadata=metadata), self.assertRaises(gate.InputError):
                gate.parse_fills(fill_text(metadata=metadata))

    def test_58_required_fill_fields_cannot_be_absent(self):
        for field in ("fill_id", "quote_id", "side", "price"):
            obj = json.loads(fill_text())
            del obj[field]
            with self.subTest(field=field), self.assertRaises(gate.InputError):
                gate.parse_fills(json.dumps(obj) + "\n")

    def test_59_empty_fill_dataset_rejected(self):
        for text in ("", "\n", " \n\n"):
            with self.subTest(text=text), self.assertRaises(gate.InputError):
                gate.parse_fills(text)

    def test_60_late_malformed_jsonl_record_invalidates_all_records(self):
        with self.assertRaises(gate.InputError):
            gate.parse_fills(fill_text() + '{"fill_id":"broken"\n')

    def test_61_jsonl_objects_cannot_be_replaced_with_arrays_or_scalars(self):
        for text in ("[]\n", "null\n", "true\n", "42\n", '"f1"\n'):
            with self.subTest(text=text), self.assertRaises(gate.InputError):
                gate.parse_fills(text)

    def test_62_oversized_decimal_token_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.parse_fills(fill_text(price="1" * 129))

    def test_63_oversized_raw_json_numeric_token_rejected(self):
        raw = '{"fill_id":"f1","quote_id":"q1","side":"buy","price":' + "1" * 129 + '}\n'
        with self.assertRaises(gate.InputError):
            gate.parse_fills(raw)

    def test_64_excessive_nesting_rejected_before_runtime_recursion_failure(self):
        obj = {"x": 1}
        for _ in range(40):
            obj = {"x": obj}
        with self.assertRaises(gate.InputError):
            gate.loads_strict(json.dumps(obj))

    def test_65_oversized_jsonl_line_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.parse_fills(fill_text(metadata={"text": "x" * (64 * 1024)}))

    def test_66_line_limit_counts_utf8_bytes_not_just_python_characters(self):
        raw = fill_text(metadata={"text": "é" * (32 * 1024)})
        self.assertLess(len(raw), 64 * 1024)
        self.assertGreater(len(raw.encode("utf-8")), 64 * 1024)
        with self.assertRaises(gate.InputError):
            gate.parse_fills(raw)

    def test_67_total_input_limit_is_enforced(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict(" " * (8 * 1024 * 1024 + 1))


class IndependentCLITests(unittest.TestCase):
    def run_cli(self, quotes=QUOTES, fills=None, *flags, env=None, hostile=False):
        with tempfile.TemporaryDirectory(prefix="fill-gate-independent-") as temp:
            base = Path(temp)
            qp, fp = base / "quotes.csv", base / "fills.jsonl"
            qp.write_bytes(quotes if isinstance(quotes, bytes) else quotes.encode("utf-8"))
            value = fill_text() if fills is None else fills
            fp.write_bytes(value if isinstance(value, bytes) else value.encode("utf-8"))
            marker = base / "untrusted_module_executed"
            if hostile:
                source = "open(%r, 'w').write('executed')\n" % str(marker)
                for name in ("json.py", "decimal.py", "sitecustomize.py"):
                    (base / name).write_text(source)
                env = dict(os.environ, PYTHONPATH=str(base))
            command = [sys.executable, "-I", "-B", str(SOURCE), str(qp), str(fp), "--json", *flags]
            p = subprocess.run(command, cwd=base, env=env, capture_output=True, text=True, timeout=15)
            self.assertNotIn("Traceback (most recent call last)", p.stderr, p.stderr + p.stdout)
            self.assertFalse(marker.exists(), "input directory or PYTHONPATH executed code")
            return p

    def test_68_actual_cli_accepts_initial_bom_and_exact_price(self):
        p = self.run_cli("\ufeff" + QUOTES)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report = json.loads(p.stdout)
        self.assertTrue(report["accepted"])
        self.assertFalse(report["execution_verified"])
        self.assertFalse(report["trace_complete"])

    def test_69_actual_cli_default_noise_is_unaccepted_not_success(self):
        p = self.run_cli(QUOTES, fill_text(price="2.3999999999999995"))
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        r = json.loads(p.stdout)
        self.assertFalse(r["accepted"])
        self.assertEqual(r["results"][0]["status"], "NUMERIC_AMBIGUITY")

    def test_70_actual_cli_strict_noise_is_reported_as_improvement(self):
        p = self.run_cli(QUOTES, fill_text(price="2.3999999999999995"), "--numeric-policy", "strict")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertFalse(json.loads(p.stdout)["accepted"])

    def test_71_actual_cli_explicit_float64_roundoff_allowance(self):
        p = self.run_cli(QUOTES, fill_text(price="2.3999999999999995"), "--numeric-policy", "float64")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["results"][0]["status"], "ROUNDOFF_ALLOWED")

    def test_72_actual_cli_genuine_subtick_improvement_is_rejected(self):
        p = self.run_cli(QUOTES, fill_text(price="2.3999"), "--numeric-policy", "float64")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)

    def test_73_actual_cli_duplicate_json_field_does_not_survive(self):
        raw = '{"fill_id":"f1","quote_id":"q1","side":"buy","price":"2.3","price":"2.4"}\n'
        p = self.run_cli(QUOTES, raw)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_74_actual_cli_duplicate_header_does_not_survive(self):
        p = self.run_cli("quote_id,bid,ask,ask\nq1,2.3,9,2.4\n")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_75_actual_cli_late_bad_record_cannot_print_accepted_result(self):
        p = self.run_cli(QUOTES, fill_text() + '{"unterminated":\n')
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        if p.stdout.strip():
            r = json.loads(p.stdout)
            self.assertIs(r.get("accepted"), False, r)

    def test_76_actual_cli_late_short_csv_row_is_an_input_error(self):
        p = self.run_cli(QUOTES + "q2,2.3\n")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_77_actual_cli_invalid_utf8_fails_without_traceback(self):
        for quotes, fills in ((b"\xff" + QUOTES.encode(), fill_text()), (QUOTES, b"\xff")):
            with self.subTest(quotes_type=type(quotes).__name__):
                p = self.run_cli(quotes, fills)
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_78_actual_cli_unknown_quote_reference_fails(self):
        p = self.run_cli(QUOTES, fill_text(quote_id="absent"))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_79_actual_cli_empty_datasets_do_not_succeed(self):
        for quotes, fills in (("\ufeff", fill_text()), (QUOTES, "")):
            p = self.run_cli(quotes, fills)
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_80_isolated_cli_ignores_shadow_modules_in_input_directory(self):
        p = self.run_cli(hostile=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
