"""Public-API boundary regressions added for the observed N17 mutation survivor.

The first campaign showed that parser tests did not exercise native Python float
inputs to evaluate(). These cases check the declared exact-decimal interface;
they do not change or relax the implementation to fit mutation expectations.
"""

from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import sys
import types
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "fill_gate.py"
gate = types.ModuleType("_fill_gate_public_input_boundary")
gate.__file__ = str(SOURCE)
sys.modules[gate.__name__] = gate
exec(compile(SOURCE.read_bytes(), str(SOURCE), "exec"), gate.__dict__)


class ExplicitNumericInputTests(unittest.TestCase):
    def setUp(self):
        self.quotes = {"q1": {"quote_id": "q1", "bid": "2.30", "ask": "2.40"}}
        self.fills = [{"fill_id": "f1", "quote_id": "q1", "side": "buy", "price": "2.40"}]

    def test_native_binary_float_quote_values_are_rejected(self):
        for field in ("bid", "ask"):
            quotes = deepcopy(self.quotes)
            quotes["q1"][field] = float(quotes["q1"][field])
            with self.subTest(field=field), self.assertRaises(gate.InputError):
                gate.evaluate(quotes, self.fills)

    def test_native_binary_float_fill_value_is_rejected(self):
        for value in (2.4, 2.3999999999999995):
            fills = deepcopy(self.fills)
            fills[0]["price"] = value
            with self.subTest(value=value), self.assertRaises(gate.InputError):
                gate.evaluate(self.quotes, fills)

    def test_native_binary_float_tolerance_is_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.evaluate(self.quotes, self.fills, tolerance=0.0001)

    def test_native_binary_float_roundoff_cap_is_rejected(self):
        with self.assertRaises(gate.InputError):
            gate.evaluate(self.quotes, self.fills, max_roundoff=1e-12)

    def test_strings_integers_and_decimals_remain_supported(self):
        for value in ("2", 2, Decimal("2.00")):
            quotes = {"q1": {"quote_id": "q1", "bid": 1, "ask": value}}
            fills = [{"fill_id": "f1", "quote_id": "q1", "side": "buy", "price": value}]
            with self.subTest(type=type(value).__name__):
                try:
                    report = gate.evaluate(quotes, fills, tolerance=Decimal("0"), max_roundoff="1e-12")
                except gate.InputError as exc:
                    self.fail("documented exact numeric input was rejected: " + str(exc))
                self.assertEqual(report["exit_code"], 0, report)
                self.assertIs(report["accepted"], True, report)
                self.assertEqual(report["results"][0]["exact_improvement"], "0")
                self.assertIs(report["execution_verified"], False)
                self.assertIs(report["trace_complete"], False)


if __name__ == "__main__":
    unittest.main()
