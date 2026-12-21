#!/usr/bin/env python3
"""Zero-dependency checks of supplied fills against a no-improvement price policy.

This standalone protocol does not authenticate market data or prove execution.
Run the CLI with ``python3 -I fill_gate.py QUOTES.csv FILLS.jsonl --json``.
"""

from __future__ import annotations

import argparse
import csv
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

VERSION = "fill-gate-standalone-1"
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
MAX_RECORDS = 10000
MAX_DEPTH = 32
MAX_NUMBER_CHARS = 128
MAX_EXPONENT = 1000
ROUNDOFF_ULPS = 4
DEFAULT_MAX_ROUNDOFF = "1e-12"
NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")
QUOTE_FIELDS = {"quote_id", "bid", "ask"}
FILL_REQUIRED = {"fill_id", "quote_id", "side", "price"}
FILL_FIELDS = FILL_REQUIRED | {"metadata"}


class InputError(ValueError):
    """Malformed, ambiguous, unsupported or oversized input; never a clean check."""


def _utf8_size(text: str, limit: int, label: str) -> None:
    if type(text) is not str:
        raise InputError(label + " must be text")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError as exc:
        raise InputError(label + " contains invalid Unicode") from exc
    if size > limit:
        raise InputError(label + " exceeds byte limit")


def _number_token(value: object) -> str:
    if type(value) not in (str, int, Decimal):
        raise InputError("number must be a decimal token, integer or Decimal; bool/float are not accepted")
    try:
        token = str(value).strip()
    except (ValueError, InvalidOperation) as exc:
        raise InputError("invalid decimal token") from exc
    if not token or len(token) > MAX_NUMBER_CHARS or NUMBER_RE.fullmatch(token) is None:
        raise InputError("invalid or oversized decimal token")
    try:
        dec = Decimal(token)
    except InvalidOperation as exc:
        raise InputError("invalid decimal token") from exc
    if not dec.is_finite():
        raise InputError("number must be finite")
    if abs(dec.as_tuple().exponent) > MAX_EXPONENT:
        raise InputError("decimal exponent exceeds limit")
    return token


def _number(value: object, *, positive: bool = False) -> Fraction:
    result = Fraction(Decimal(_number_token(value)))
    if result < 0 or (positive and result == 0):
        raise InputError("number must be positive" if positive else "number must be nonnegative")
    return result


def _json_number(token: str) -> Decimal:
    return Decimal(_number_token(token))


def _reject_constant(token: str) -> None:
    raise InputError("non-finite JSON number: " + token)


def _unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError("duplicate JSON field: " + repr(key))
        result[key] = value
    return result


def _json_depth(text: str) -> None:
    # Count containers outside strings before invoking the recursive JSON decoder.
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise InputError("JSON nesting exceeds limit")
        elif char in "]}":
            depth -= 1


def _valid_unicode(value: object) -> None:
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            try:
                item.encode("utf-8")
            except UnicodeError as exc:
                raise InputError("JSON contains an unpaired Unicode surrogate") from exc
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)


def loads_strict(text: str) -> object:
    """Decode one bounded JSON value; reject duplicate decoded keys at every depth."""
    _utf8_size(text, MAX_LINE_BYTES, "JSON record")
    _json_depth(text)
    try:
        value = json.loads(text, object_pairs_hook=_unique_object,
                           parse_float=_json_number, parse_int=_json_number,
                           parse_constant=_reject_constant)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise InputError("malformed JSON: " + str(exc)) from exc
    _valid_unicode(value)
    return value


def _identifier(value: object, label: str) -> str:
    if type(value) is not str or ID_RE.fullmatch(value) is None:
        raise InputError(label + " must be a nonblank ASCII identifier of at most 128 characters")
    return value


def _quote(record: object) -> dict:
    if type(record) is not dict or set(record) != QUOTE_FIELDS:
        raise InputError("quote requires exactly quote_id,bid,ask")
    quote_id = _identifier(record["quote_id"], "quote_id")
    bid = _number(record["bid"])
    ask = _number(record["ask"], positive=True)
    if bid > ask:
        raise InputError("crossed quote: bid is greater than ask")
    return {"quote_id": quote_id, "bid": _number_token(record["bid"]),
            "ask": _number_token(record["ask"])}


def _fill(record: object) -> dict:
    if type(record) is not dict or not FILL_REQUIRED <= set(record) or set(record) - FILL_FIELDS:
        raise InputError("fill requires fill_id,quote_id,side,price; only metadata is optional")
    fill_id = _identifier(record["fill_id"], "fill_id")
    quote_id = _identifier(record["quote_id"], "quote_id")
    if record["side"] not in ("buy", "sell"):
        raise InputError("side must be exactly buy or sell")
    _number(record["price"], positive=True)
    if "metadata" in record and type(record["metadata"]) is not dict:
        raise InputError("metadata must be an object")
    return {"fill_id": fill_id, "quote_id": quote_id, "side": record["side"],
            "price": _number_token(record["price"]), "metadata": record.get("metadata", {})}


def parse_quotes(text: str) -> dict:
    """Read strict CSV, consuming a UTF-8 BOM only at the start of the file."""
    _utf8_size(text, MAX_FILE_BYTES, "quote file")
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        rows = csv.reader(io.StringIO(text, newline=""), strict=True)
        raw_header = next(rows, None)
        if raw_header is None:
            raise InputError("quote file is empty")
        header = [name.strip().lower() for name in raw_header]
        if not header or any(not name for name in header):
            raise InputError("blank CSV header")
        if len(header) != len(set(header)):
            raise InputError("duplicate CSV header after normalization")
        if set(header) != QUOTE_FIELDS:
            raise InputError("CSV columns must be exactly quote_id,bid,ask")
        quotes = {}
        for row_number, row in enumerate(rows, start=2):
            if len(row) != len(header):
                raise InputError("CSV row %d has the wrong field count" % row_number)
            record = _quote(dict(zip(header, row)))
            if record["quote_id"] in quotes:
                raise InputError("duplicate quote_id: " + record["quote_id"])
            quotes[record["quote_id"]] = record
            if len(quotes) > MAX_RECORDS:
                raise InputError("quote record count exceeds limit")
        if not quotes:
            raise InputError("quote file has no records")
        return quotes
    except csv.Error as exc:
        raise InputError("malformed CSV: " + str(exc)) from exc


def parse_fills(text: str) -> list:
    """Read JSONL without accepting missing/blank/overwritten records as success."""
    _utf8_size(text, MAX_FILE_BYTES, "fill file")
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        raise InputError("fill file has no records")
    if len(lines) > MAX_RECORDS:
        raise InputError("fill record count exceeds limit")
    fills, seen = [], set()
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            raise InputError("blank JSONL record at line %d" % line_number)
        try:
            record = _fill(loads_strict(line))
        except InputError as exc:
            raise InputError("fill line %d: %s" % (line_number, exc)) from exc
        if record["fill_id"] in seen:
            raise InputError("duplicate fill_id: " + record["fill_id"])
        seen.add(record["fill_id"])
        fills.append(record)
    return fills


def _decimal_string(value: Fraction) -> str:
    # Decimal's ambient precision must never round a decision or evidence value.
    denominator = value.denominator
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        raise ValueError("non-terminating internal rational")
    places = max(twos, fives)
    numerator = abs(value.numerator) * 2 ** (places - twos) * 5 ** (places - fives)
    digits = str(numerator)
    if places:
        digits = digits.zfill(places + 1)
        digits = (digits[:-places] + "." + digits[-places:]).rstrip("0").rstrip(".")
    return ("-" if value < 0 else "") + digits


def _roundoff_bound(price: Fraction, reference: Fraction, cap: Fraction) -> tuple:
    try:
        binary_price, binary_reference = float(price), float(reference)
    except (OverflowError, ValueError):
        return Fraction(0), "binary64_not_representable"
    if not math.isfinite(binary_price) or not math.isfinite(binary_reference):
        return Fraction(0), "binary64_not_finite"
    # A subnormal ULP can be a large part of the entire price, not harmless noise.
    if binary_price < sys.float_info.min or binary_reference < sys.float_info.min:
        return Fraction(0), "binary64_zero_or_subnormal"
    band = ROUNDOFF_ULPS * max(Fraction(math.ulp(binary_price)),
                               Fraction(math.ulp(binary_reference)))
    if band > cap:
        return Fraction(0), "ulp_band_exceeds_cap"
    return band, "bounded_binary64_heuristic"


def evaluate(quotes: dict, fills: list, *, tolerance: object = "0",
             numeric_policy: str = "classify", max_roundoff: object = DEFAULT_MAX_ROUNDOFF) -> dict:
    """Compare exact input decimals under an explicitly reported numeric policy.

    classify: keep within-band positive improvements unresolved (exit 3).
    strict: exact comparison, with only the caller's explicit tolerance.
    float64: allow the bounded 4-ULP heuristic, preserving the exact difference.
    """
    if numeric_policy not in ("classify", "strict", "float64"):
        raise InputError("unknown numeric policy")
    tol, cap = _number(tolerance), _number(max_roundoff)
    if type(quotes) is not dict or not quotes or len(quotes) > MAX_RECORDS:
        raise InputError("quotes must be a nonempty bounded mapping")
    if type(fills) is not list or not fills or len(fills) > MAX_RECORDS:
        raise InputError("fills must be a nonempty bounded list")
    checked_quotes = {}
    for key, value in quotes.items():
        record = _quote(value)
        if key != record["quote_id"]:
            raise InputError("quote mapping key does not match quote_id")
        checked_quotes[key] = record
    checked_fills, seen = [], set()
    for value in fills:
        record = _fill(value)
        if record["fill_id"] in seen:
            raise InputError("duplicate fill_id: " + record["fill_id"])
        seen.add(record["fill_id"])
        if record["quote_id"] not in checked_quotes:
            raise InputError("unknown quote_id: " + record["quote_id"])
        checked_fills.append(record)
    results = []
    for fill in checked_fills:
        quote = checked_quotes[fill["quote_id"]]
        price = _number(fill["price"], positive=True)
        reference = _number(quote["ask"] if fill["side"] == "buy" else quote["bid"])
        improvement = reference - price if fill["side"] == "buy" else price - reference
        band, reason = (Fraction(0), "strict_policy") if numeric_policy == "strict" else _roundoff_bound(price, reference, cap)
        if improvement <= 0:
            status = "NO_IMPROVEMENT"
        elif improvement <= tol:
            status = "TOLERANCE_ALLOWED"
        elif band > 0 and improvement - tol <= band:
            status = "ROUNDOFF_ALLOWED" if numeric_policy == "float64" else "NUMERIC_AMBIGUITY"
        else:
            status = "PRICE_IMPROVEMENT"
        results.append({"fill_id": fill["fill_id"], "quote_id": fill["quote_id"],
                        "side": fill["side"], "price": _decimal_string(price),
                        "reference": _decimal_string(reference), "status": status,
                        "exact_improvement": _decimal_string(improvement),
                        "tolerance": _decimal_string(tol),
                        "roundoff_bound": _decimal_string(band), "roundoff_reason": reason})
    violations = sum(row["status"] == "PRICE_IMPROVEMENT" for row in results)
    ambiguous = sum(row["status"] == "NUMERIC_AMBIGUITY" for row in results)
    exit_code = 1 if violations else (3 if ambiguous else 0)
    return {"version": VERSION, "scope": "supplied-records/no-price-improvement",
            "status": "VIOLATIONS" if violations else ("NOT_YET_ACCEPTED" if ambiguous else "CHECKED_SCOPED"),
            "exit_code": exit_code, "accepted": exit_code == 0,
            "numeric_policy": numeric_policy, "explicit_tolerance": _decimal_string(tol),
            "max_roundoff": _decimal_string(cap), "roundoff_ulps": ROUNDOFF_ULPS,
            "quote_count": len(checked_quotes), "fill_count": len(checked_fills),
            "violation_count": violations, "ambiguous_count": ambiguous,
            "execution_verified": False, "trace_complete": False,
            "quote_authenticity_verified": False, "execution_acceptance": "NOT YET ACCEPTED",
            "results": results}


def _identity(st: os.stat_result) -> tuple:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _read_snapshot(path: str) -> tuple:
    """Bind a report to bytes actually read, rejecting obvious concurrent changes.

    This is a local regular-file snapshot, not a provenance/OS isolation mechanism.
    Parent-directory aliases and post-read changes are outside this checker.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = None
    try:
        fd = os.open(path, flags)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise InputError("input must be a regular file")
        if before.st_size > MAX_FILE_BYTES:
            raise InputError("input exceeds byte limit")
        data = bytearray()
        while len(data) <= MAX_FILE_BYTES:
            block = os.read(fd, min(65536, MAX_FILE_BYTES + 1 - len(data)))
            if not block:
                break
            data.extend(block)
        if len(data) > MAX_FILE_BYTES:
            raise InputError("input exceeds byte limit")
        after = os.fstat(fd)
        current = os.stat(path, follow_symlinks=False)
        if _identity(before) != _identity(after) or _identity(after) != _identity(current):
            raise InputError("input changed while being read")
        text = bytes(data).decode("utf-8", errors="strict")
        evidence = {"path": str(Path(path).absolute()), "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest()}
        return text, evidence
    except (OSError, UnicodeError) as exc:
        raise InputError("cannot read input: " + str(exc)) from exc
    finally:
        if fd is not None:
            os.close(fd)


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("quotes", help="CSV: quote_id,bid,ask")
    parser.add_argument("fills", help="JSONL: fill_id,quote_id,side,price; optional metadata")
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report")
    parser.add_argument("--tolerance", default="0", help="explicit economic tolerance (default: 0)")
    parser.add_argument("--numeric-policy", choices=("classify", "strict", "float64"), default="classify")
    parser.add_argument("--max-roundoff", default=DEFAULT_MAX_ROUNDOFF,
                        help="maximum permitted entire 4-ULP band (default: 1e-12)")
    args = parser.parse_args(argv)
    try:
        quote_text, quote_source = _read_snapshot(args.quotes)
        fill_text, fill_source = _read_snapshot(args.fills)
        report = evaluate(parse_quotes(quote_text), parse_fills(fill_text), tolerance=args.tolerance,
                          numeric_policy=args.numeric_policy, max_roundoff=args.max_roundoff)
        report["sources"] = {"quotes": quote_source, "fills": fill_source}
    except InputError as exc:
        report = {"version": VERSION, "status": "INPUT_ERROR", "exit_code": 2,
                  "accepted": False, "execution_verified": False, "trace_complete": False,
                  "quote_authenticity_verified": False, "execution_acceptance": "NOT YET ACCEPTED",
                  "error": str(exc), "results": []}
    if args.json:
        print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    else:
        print(report["status"] + " (scope: supplied no-improvement price policy)")
        if "error" in report:
            print(report["error"])
        for row in report["results"]:
            print("%s %s exact_improvement=%s roundoff_bound=%s" %
                  (row["fill_id"], row["status"], row["exact_improvement"], row["roundoff_bound"]))
        print("Actual execution, quote authenticity and trace completeness: NOT YET ACCEPTED")
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
