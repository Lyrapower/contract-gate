"""Behavioral tests for the new public protocol and local file snapshots."""

from copy import deepcopy
from decimal import Decimal, localcontext, ROUND_UP
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock

CORE_PATH = Path(__file__).resolve().parents[1] / "fill_gate.py"
gate = types.ModuleType("fill_gate_test_core")
gate.__file__ = str(CORE_PATH)
exec(compile(CORE_PATH.read_bytes(), str(CORE_PATH), "exec"), gate.__dict__)


def quotes(bid="2.30", ask="2.40"):
    return gate.parse_quotes("quote_id,bid,ask\nq1,%s,%s\n" % (bid, ask))


def fills(price="2.40", side="buy", fill_id="f1"):
    return gate.parse_fills(json.dumps({"fill_id": fill_id, "quote_id": "q1", "side": side, "price": price}) + "\n")


class NumericPolicyTests(unittest.TestCase):
    def test_exact_buy(self):
        result = gate.evaluate(quotes(), fills())
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["results"][0]["exact_improvement"], "0")
        self.assertEqual(result["results"][0]["status"], "NO_IMPROVEMENT")

    def test_exact_sell(self):
        result = gate.evaluate(quotes(), fills("2.30", "sell"))
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["results"][0]["reference"], "2.3")

    def test_worse_prices_are_consistent_with_declared_model(self):
        for side, price in (("buy", "2.50"), ("sell", "2.20")):
            with self.subTest(side=side):
                result = gate.evaluate(quotes(), fills(price, side))
                self.assertEqual(result["exit_code"], 0)
                self.assertEqual(result["results"][0]["exact_improvement"], "-0.1")

    def test_noise_default_is_unresolved_not_violation(self):
        result = gate.evaluate(quotes(), fills("2.3999999999999995"))
        self.assertEqual(result["exit_code"], 3)
        self.assertEqual(result["status"], "NOT_YET_ACCEPTED")
        self.assertFalse(result["accepted"])
        self.assertEqual(result["violation_count"], 0)
        self.assertEqual(result["ambiguous_count"], 1)
        self.assertEqual(result["results"][0]["exact_improvement"], "0.0000000000000005")

    def test_explicit_float64_noise_policy(self):
        result = gate.evaluate(quotes(), fills("2.3999999999999995"), numeric_policy="float64")
        self.assertEqual(result["exit_code"], 0)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["results"][0]["status"], "ROUNDOFF_ALLOWED")
        self.assertGreater(Fraction(result["results"][0]["roundoff_bound"]), Fraction("5e-16"))

    def test_strict_policy_preserves_exact_difference(self):
        result = gate.evaluate(quotes(), fills("2.3999999999999995"), numeric_policy="strict")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["results"][0]["roundoff_bound"], "0")

    def test_nonzero_tolerance_is_reported(self):
        result = gate.evaluate(quotes(), fills("2.3999"), tolerance="0.0001", numeric_policy="strict")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["explicit_tolerance"], "0.0001")
        self.assertEqual(result["results"][0]["status"], "TOLERANCE_ALLOWED")

    def test_tolerance_is_inclusive_both_sides(self):
        for price, side in (("2.3999", "buy"), ("2.3001", "sell")):
            with self.subTest(side=side):
                result = gate.evaluate(quotes(), fills(price, side), tolerance="0.0001", numeric_policy="strict")
                self.assertEqual(result["exit_code"], 0)

    def test_tolerance_has_exact_upper_boundary(self):
        result = gate.evaluate(quotes(), fills("2.399899999999999999999"), tolerance="0.0001", numeric_policy="strict")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["results"][0]["exact_improvement"], "0.000100000000000000001")

    def test_zero_roundoff_cap_disables_heuristic(self):
        result = gate.evaluate(quotes(), fills("2.3999999999999995"), numeric_policy="float64", max_roundoff="0")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["results"][0]["roundoff_bound"], "0")

    def test_entire_ulp_band_must_fit_cap(self):
        result = gate.evaluate(quotes(), fills("2.3999999999999995"), numeric_policy="float64", max_roundoff="1e-15")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["results"][0]["roundoff_reason"], "ulp_band_exceeds_cap")

    def test_exact_cap_boundary_is_inclusive(self):
        cap = "0.0000000000000017763568394002504646778106689453125"
        result = gate.evaluate(quotes(), fills("2.3999999999999995"), numeric_policy="float64", max_roundoff=cap)
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["results"][0]["roundoff_bound"], cap)

    def test_large_integer_ulp_cannot_hide_unit_improvement(self):
        result = gate.evaluate(quotes("9007199254740990", "9007199254740992"),
                               fills("9007199254740991"), numeric_policy="float64")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["results"][0]["exact_improvement"], "1")

    def test_subnormal_cannot_hide_relative_improvement(self):
        result = gate.evaluate(quotes("0", "1e-323"), fills("5e-324"), numeric_policy="float64")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["results"][0]["roundoff_bound"], "0")

    def test_underflow_cannot_hide_relative_improvement(self):
        result = gate.evaluate(quotes("0", "1e-999"), fills("5e-1000"), numeric_policy="float64")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(Fraction(result["results"][0]["exact_improvement"]), Fraction(Decimal("5e-1000")))

    def test_overflow_cannot_produce_infinite_tolerance(self):
        result = gate.evaluate(quotes("1e999", "2e999"), fills("1.9e999"), numeric_policy="float64")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["results"][0]["roundoff_bound"], "0")

    def test_ambient_decimal_context_cannot_round_away_difference(self):
        with localcontext() as context:
            context.prec = 2
            context.rounding = ROUND_UP
            result = gate.evaluate(quotes(), fills("2.3999999999999999999999999999999999"), numeric_policy="strict")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(Fraction(result["results"][0]["exact_improvement"]), Fraction(1, 10 ** 34))

    def test_real_violation_takes_precedence_over_ambiguity(self):
        records = fills("2.3999999999999995") + fills("2.3999", fill_id="f2")
        result = gate.evaluate(quotes(), records)
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["violation_count"], 1)
        self.assertEqual(result["ambiguous_count"], 1)

    def test_report_never_certifies_execution_or_completeness(self):
        result = gate.evaluate(quotes(), fills())
        self.assertFalse(result["execution_verified"])
        self.assertFalse(result["quote_authenticity_verified"])
        self.assertFalse(result["trace_complete"])
        self.assertEqual(result["execution_acceptance"], "NOT YET ACCEPTED")
        self.assertEqual(result["quote_count"], 1)
        self.assertEqual(result["fill_count"], 1)

    def test_evaluate_does_not_modify_supplied_records(self):
        q, f = quotes(), fills()
        before = deepcopy((q, f))
        gate.evaluate(q, f)
        self.assertEqual((q, f), before)

    def test_policy_arguments_are_validated(self):
        for keyword, value in (("tolerance", True), ("tolerance", "-0.01"), ("tolerance", "NaN"),
                               ("max_roundoff", "-1"), ("max_roundoff", "Infinity"),
                               ("numeric_policy", "forgive_everything")):
            with self.subTest(keyword=keyword, value=value):
                with self.assertRaises(gate.InputError):
                    gate.evaluate(quotes(), fills(), **{keyword: value})


class StrictInputTests(unittest.TestCase):
    def test_initial_csv_bom_is_consumed(self):
        try:
            q = gate.parse_quotes("\ufeffquote_id,bid,ask\r\nq1,2.3,2.4\r\n")
        except gate.InputError as exc:
            self.fail("valid initial-BOM CSV was rejected: %s" % exc)
        self.assertEqual(gate.evaluate(q, fills())["exit_code"], 0)

    def test_reordered_normalized_headers(self):
        try:
            q = gate.parse_quotes(" ASK ,QUOTE_ID, Bid \n2.40,q1,2.30\n")
        except gate.InputError as exc:
            self.fail("valid reordered/normalized CSV was rejected: %s" % exc)
        self.assertEqual(gate.evaluate(q, fills())["exit_code"], 0)

    def test_duplicate_normalized_header_rejected_before_dict(self):
        for header in ("quote_id,bid,ask,ask", "quote_id,bid,ask, ASK "):
            with self.subTest(header=header):
                with self.assertRaises(gate.InputError):
                    gate.parse_quotes(header + "\nq1,2.3,2.4,2.5\n")

    def test_blank_unknown_or_missing_headers(self):
        for text in ("quote_id,bid,\nq1,2.3,2.4\n", "quote_id,bid,ask,unused\nq1,2.3,2.4,x\n", "quote_id,bid\nq1,2.3\n"):
            with self.subTest(text=text):
                with self.assertRaises(gate.InputError):
                    gate.parse_quotes(text)

    def test_row_width_mismatch_is_not_silent(self):
        for row in ("q1,2.3", "q1,2.3,2.4,unused", ""):
            with self.subTest(row=row):
                with self.assertRaises(gate.InputError):
                    gate.parse_quotes("quote_id,bid,ask\n" + row + "\n")

    def test_empty_quote_file_never_checked(self):
        for text in ("", "\ufeff", "quote_id,bid,ask\n"):
            with self.subTest(text=text):
                with self.assertRaises(gate.InputError):
                    gate.parse_quotes(text)

    def test_empty_fill_file_never_checked(self):
        for text in ("", "\ufeff", "\n", " \n"):
            with self.subTest(text=text):
                with self.assertRaises(gate.InputError):
                    gate.parse_fills(text)

    def test_duplicate_quote_id_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.parse_quotes("quote_id,bid,ask\nq1,2.3,2.4\nq1,2.2,2.5\n")

    def test_duplicate_fill_id_rejected(self):
        row = '{"fill_id":"f1","quote_id":"q1","side":"buy","price":2.4}\n'
        with self.assertRaises(gate.InputError):
            gate.parse_fills(row + row)

    def test_duplicated_price_rejected_instead_of_last_wins(self):
        with self.assertRaises(gate.InputError):
            gate.parse_fills('{"fill_id":"f1","quote_id":"q1","side":"buy","price":2.1,"price":2.4}')

    def test_nested_duplicate_in_array_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict('{"metadata":{"rows":[{"price":2.1,"price":2.4}]}}')

    def test_unicode_escape_alias_is_duplicate(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict('{"price":2.1,"\\u0070rice":2.4}')

    def test_same_field_in_distinct_objects_is_normal(self):
        result = gate.loads_strict('[{"price":2.1},{"price":2.4}]')
        self.assertEqual(len(result), 2)

    def test_json_nonfinite_numbers_rejected(self):
        for token in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(token=token):
                with self.assertRaises(gate.InputError):
                    gate.loads_strict('{"metadata":' + token + '}')

    def test_json_unpaired_surrogate_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict('{"metadata":"\\ud800"}')

    def test_json_trailing_document_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict('{} {}')

    def test_json_depth_bounded(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict('[' * 33 + '0' + ']' * 33)
        self.assertIsInstance(gate.loads_strict('[' * 32 + '0' + ']' * 32), list)

    def test_json_brackets_inside_strings_do_not_count_as_depth(self):
        result = gate.loads_strict(json.dumps({"text": '[' * 50 + '\\"' + ']' * 50}))
        self.assertIn("text", result)

    def test_json_line_limit(self):
        with self.assertRaises(gate.InputError):
            gate.loads_strict(json.dumps("x" * gate.MAX_LINE_BYTES))

    def test_decimal_limits(self):
        for value in ("1e1001", "1e-1001", "1" * 129, "1_000", "0x10", "nan", "\u0661"):
            with self.subTest(value=value):
                with self.assertRaises(gate.InputError):
                    fills(value)

    def test_numbers_remain_exact_lexemes(self):
        result = gate.parse_fills('{"fill_id":"f1","quote_id":"q1","side":"buy","price":2.3999999999999995}')
        self.assertEqual(result[0]["price"], "2.3999999999999995")

    def test_boolean_or_zero_fill_price_rejected(self):
        for value in (True, False, "0", "-0", "-2.4", None, [], {}):
            with self.subTest(value=value):
                with self.assertRaises(gate.InputError):
                    fills(value)

    def test_zero_bid_allowed_but_ask_must_be_positive(self):
        result = gate.evaluate(quotes("0", "2.4"), fills())
        self.assertEqual(result["exit_code"], 0)
        for bid, ask in (("0", "0"), ("-1", "2"), ("2.5", "2.4")):
            with self.subTest(bid=bid, ask=ask):
                with self.assertRaises(gate.InputError):
                    quotes(bid, ask)

    def test_unknown_quote_is_not_skipped(self):
        f = fills()
        f[0]["quote_id"] = "missing"
        with self.assertRaises(gate.InputError):
            gate.evaluate(quotes(), f)

    def test_untrusted_fill_cannot_set_policy(self):
        row = {"fill_id": "f1", "quote_id": "q1", "side": "buy", "price": "2.0", "numeric_policy": "float64"}
        with self.assertRaises(gate.InputError):
            gate.parse_fills(json.dumps(row))

    def test_metadata_cannot_set_policy_or_assert_execution(self):
        row = {"fill_id": "f1", "quote_id": "q1", "side": "buy", "price": "2.0",
               "metadata": {"approved": True, "execution_verified": True, "tolerance": "999"}}
        result = gate.evaluate(quotes(), gate.parse_fills(json.dumps(row)))
        self.assertEqual(result["exit_code"], 1)
        self.assertFalse(result["execution_verified"])

    def test_metadata_must_be_object(self):
        row = {"fill_id": "f1", "quote_id": "q1", "side": "buy", "price": "2.4", "metadata": []}
        with self.assertRaises(gate.InputError):
            gate.parse_fills(json.dumps(row))

    def test_direct_api_revalidates_ids_and_types(self):
        q = quotes()
        q["q1"]["quote_id"] = "other"
        with self.assertRaises(gate.InputError):
            gate.evaluate(q, fills())
        f = fills()
        f[0]["price"] = True
        with self.assertRaises(gate.InputError):
            gate.evaluate(quotes(), f)

    def test_direct_api_empty_datasets_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.evaluate({}, fills())
        with self.assertRaises(gate.InputError):
            gate.evaluate(quotes(), [])

    def test_direct_api_duplicate_fill_ids_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.evaluate(quotes(), fills() + fills())

    def test_invalid_identifier_is_not_normalized_into_another(self):
        for value in (" f1", "f1 ", "", "f\n1", "f\ufeff1", "x" * 129):
            with self.subTest(value=value):
                with self.assertRaises(gate.InputError):
                    fills(fill_id=value)

    def test_malformed_csv_quote_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.parse_quotes('quote_id,bid,ask\nq1,2.3,"2.4')


class LocalSnapshotTests(unittest.TestCase):
    def test_report_hash_is_of_exact_bytes_including_bom(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "quotes.csv"
            raw = b"\xef\xbb\xbfquote_id,bid,ask\r\nq1,2.30,2.40\r\n"
            path.write_bytes(raw)
            text, source = gate._read_snapshot(str(path))
            self.assertTrue(text.startswith("\ufeff"))
            self.assertEqual(source["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(source["bytes"], len(raw))

    def test_missing_input_is_error(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(gate.InputError):
                gate._read_snapshot(str(Path(directory) / "missing"))

    def test_invalid_utf8_is_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad"
            path.write_bytes(b"\xff")
            with self.assertRaises(gate.InputError):
                gate._read_snapshot(str(path))

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "requires nofollow support")
    def test_final_symlink_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "real"
            source.write_text("data", encoding="utf-8")
            link = Path(directory) / "linked"
            link.symlink_to(source)
            with self.assertRaises(gate.InputError):
                gate._read_snapshot(str(link))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires POSIX FIFO")
    def test_fifo_is_rejected_without_waiting_for_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pipe"
            os.mkfifo(path)
            with self.assertRaises(gate.InputError):
                gate._read_snapshot(str(path))

    def test_directory_is_not_input(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(gate.InputError):
                gate._read_snapshot(directory)

    def test_file_changed_during_read_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data"
            path.write_bytes(b"first")
            real_read = gate.os.read
            changed = False
            def read_and_append(fd, count):
                nonlocal changed
                data = real_read(fd, count)
                if not changed:
                    changed = True
                    with path.open("ab") as writer:
                        writer.write(b" changed")
                return data
            with mock.patch.object(gate.os, "read", side_effect=read_and_append):
                with self.assertRaises(gate.InputError):
                    gate._read_snapshot(str(path))

    def test_file_replaced_during_read_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data"
            path.write_bytes(b"original")
            replacement = Path(directory) / "replacement"
            replacement.write_bytes(b"original")
            real_read = gate.os.read
            changed = False
            def read_and_replace(fd, count):
                nonlocal changed
                data = real_read(fd, count)
                if not changed:
                    changed = True
                    os.replace(replacement, path)
                return data
            with mock.patch.object(gate.os, "read", side_effect=read_and_replace):
                with self.assertRaises(gate.InputError):
                    gate._read_snapshot(str(path))

    def test_oversized_file_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oversized"
            with path.open("wb") as stream:
                stream.truncate(gate.MAX_FILE_BYTES + 1)
            with self.assertRaises(gate.InputError):
                gate._read_snapshot(str(path))


if __name__ == "__main__":
    unittest.main()
