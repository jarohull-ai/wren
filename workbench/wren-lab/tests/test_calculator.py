"""Tests for tools/calculator.py (Wren: the safe calculator).

Stdlib unittest only. Every figure is hand-computed (see
comments). No network, nothing live — the calculator only ever
does maths, and the safety tests prove it refuses code.
Genderless language throughout; no personal names anywhere.
"""

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import calculator as calc  # noqa: E402

D = Decimal


class ArithmeticTestCase(unittest.TestCase):
    def test_add_and_precedence(self):
        # 2 + 3 * 4 = 2 + 12 = 14 (times before plus).
        r = calc.evaluate("2 + 3 * 4")
        self.assertTrue(r["ok"])
        self.assertEqual(r["value"], D("14"))

    def test_brackets_change_order(self):
        # (2 + 3) * 4 = 5 * 4 = 20.
        self.assertEqual(calc.evaluate("(2 + 3) * 4")["value"], D("20"))

    def test_division_and_decimals_stay_exact(self):
        # 10 / 4 = 2.5; 0.1 + 0.2 = 0.3 exactly (Decimal, not
        # binary float, which would give 0.30000000000000004).
        self.assertEqual(calc.evaluate("10 / 4")["value"], D("2.5"))
        self.assertEqual(calc.evaluate("0.1 + 0.2")["value"], D("0.3"))

    def test_subtraction_and_unary_minus(self):
        self.assertEqual(calc.evaluate("5 - 8")["value"], D("-3"))
        self.assertEqual(calc.evaluate("-5 + 3")["value"], D("-2"))
        self.assertEqual(calc.evaluate("--5")["value"], D("5"))

    def test_modulo_and_floor_division(self):
        # 7 % 3 = 1; 7 // 2 = 3.
        self.assertEqual(calc.evaluate("7 % 3")["value"], D("1"))
        self.assertEqual(calc.evaluate("7 // 2")["value"], D("3"))

    def test_powers(self):
        # 2**10 = 1024; 3**3 = 27; 9**0.5 = 3.
        self.assertEqual(calc.evaluate("2**10")["value"], D("1024"))
        self.assertEqual(calc.evaluate("3**3")["value"], D("27"))
        self.assertEqual(calc.evaluate("9**0.5")["value"], D("3"))

    def test_repeating_decimal_keeps_full_precision(self):
        # 1 / 3 to 28 digits (the Decimal context precision).
        self.assertEqual(calc.evaluate("1 / 3")["value"],
                         D("0.3333333333333333333333333333"))


class FunctionsTestCase(unittest.TestCase):
    def test_sqrt_and_abs(self):
        self.assertEqual(calc.evaluate("sqrt(16)")["value"], D("4"))
        self.assertEqual(calc.evaluate("abs(0 - 7)")["value"], D("7"))

    def test_trig_and_logs(self):
        # sin(0) = 0; log10(100) = 2; log(e) = 1.
        self.assertEqual(calc.evaluate("sin(0)")["value"], D("0"))
        self.assertEqual(calc.evaluate("log10(100)")["value"], D("2"))
        self.assertEqual(calc.evaluate("log(e)")["value"], D("1"))

    def test_floor_ceil_round_min_max(self):
        self.assertEqual(calc.evaluate("floor(2.7)")["value"], D("2"))
        self.assertEqual(calc.evaluate("ceil(2.1)")["value"], D("3"))
        self.assertEqual(calc.evaluate("round(2.567, 2)")["value"],
                         D("2.57"))
        self.assertEqual(calc.evaluate("min(3, 1, 2)")["value"], D("1"))
        self.assertEqual(calc.evaluate("max(3, 1, 2)")["value"], D("3"))

    def test_factorial_and_constants(self):
        # 5! = 120; pi * 5**2 = 3.141592653589793 * 25
        # = 78.539816339744825.
        self.assertEqual(calc.evaluate("factorial(5)")["value"], D("120"))
        self.assertEqual(calc.evaluate("pi * 5**2")["value"],
                         D("78.539816339744825"))

    def test_functions_combine_with_arithmetic(self):
        # sqrt(9) + 1 = 4; 2 * sqrt(25) = 10.
        self.assertEqual(calc.evaluate("sqrt(9) + 1")["value"], D("4"))
        self.assertEqual(calc.evaluate("2 * sqrt(25)")["value"], D("10"))


class SafetyTestCase(unittest.TestCase):
    def test_division_by_zero_is_a_plain_error(self):
        r = calc.evaluate("1 / 0")
        self.assertFalse(r["ok"])
        self.assertIn("zero", r["error"])

    def test_code_is_never_run(self):
        # Imports, attribute access, dunder names, calls to
        # anything but the listed maths functions: all refused.
        for nasty in ("import os", "__import__('os')",
                      "os.system('id')", "open('/etc/passwd')",
                      "(lambda x: x)(1)", "[1, 2][0]",
                      "{'a': 1}['a']", "eval('2+2')",
                      "().__class__.__base__", "exit()"):
            r = calc.evaluate(nasty)
            self.assertFalse(r["ok"], nasty)
            self.assertIn("error", r)

    def test_unknown_names_and_functions_refused(self):
        self.assertFalse(calc.evaluate("foo + 1")["ok"])
        self.assertFalse(calc.evaluate("frobnicate(2)")["ok"])
        self.assertFalse(calc.evaluate("'a' + 'b'")["ok"])

    def test_limits_refused_not_hung(self):
        self.assertFalse(calc.evaluate("2**1001")["ok"])
        self.assertFalse(calc.evaluate("factorial(101)")["ok"])
        self.assertFalse(calc.evaluate("9" * 31)["ok"])
        self.assertFalse(calc.evaluate("1 + " * 101 + "1")["ok"])
        self.assertFalse(calc.evaluate("(" * 60 + "1" + ")" * 60)["ok"])

    def test_broken_sums_are_plain_errors(self):
        for broken in ("2 +", "((2 + 3", "2 + * 3", "", "   "):
            r = calc.evaluate(broken)
            self.assertFalse(r["ok"], broken)

    def test_evaluate_never_raises(self):
        for odd in (None, 123, ["2+2"], {"x": 1}):
            r = calc.evaluate(odd)
            self.assertFalse(r["ok"])


class FormattingTestCase(unittest.TestCase):
    def test_fmt_value(self):
        self.assertEqual(calc.fmt_value(D("2.500")), "2.5")
        self.assertEqual(calc.fmt_value(D("0.3000")), "0.3")
        self.assertEqual(calc.fmt_value(D("14.0")), "14")
        self.assertEqual(calc.fmt_value(D("-3")), "-3")
        self.assertEqual(calc.fmt_value("not a number"), "?")

    def test_format_result(self):
        self.assertEqual(
            calc.format_result(calc.evaluate("2 + 3 * 4")), "2 + 3 * 4 = 14")
        self.assertEqual(
            calc.format_result(calc.evaluate("1 / 0")),
            "That sum divides by zero, which has no answer.")


class PlainLanguageTestCase(unittest.TestCase):
    def test_trigger_phrases(self):
        self.assertEqual(calc.extract_expression("calc 2 + 2"), "2 + 2")
        self.assertEqual(calc.extract_expression("calculate 12 * 8"),
                         "12 * 8")
        self.assertEqual(calc.extract_expression("what is 2 + 2?"), "2 + 2")
        self.assertEqual(calc.extract_expression("what's 10 / 4?"), "10 / 4")
        self.assertEqual(calc.extract_expression("how much is 100 / 4?"),
                         "100 / 4")
        self.assertEqual(calc.extract_expression("2 + 2"), "2 + 2")
        self.assertEqual(calc.extract_expression("(3 * 4) / 2"),
                         "(3 * 4) / 2")
        self.assertEqual(calc.extract_expression("sqrt(16)"), "sqrt(16)")
        self.assertEqual(calc.try_answer("sqrt(16)"), "sqrt(16) = 4")

    def test_word_operators(self):
        self.assertEqual(calc.extract_expression("what is 2 plus 3?"),
                         "2 + 3")
        self.assertEqual(calc.extract_expression("what is 6 times 7?"),
                         "6 * 7")
        self.assertEqual(calc.extract_expression("what is 10 divided by 4?"),
                         "10 / 4")
        self.assertEqual(calc.extract_expression("what is 3 squared?"),
                         "3 **2")
        self.assertEqual(calc.extract_expression(
            "what is the square root of 16?"), "sqrt( 16)")

    def test_ordinary_chat_is_not_a_sum(self):
        for chat in ("what is love", "how are you", "what is the time",
                     "tell me about dogs", "what is 2", "hello",
                     "calculate the meaning of life"):
            self.assertIsNone(calc.extract_expression(chat), chat)
            self.assertFalse(calc.is_calculator_question(chat), chat)
            self.assertIsNone(calc.try_answer(chat), chat)

    def test_try_answer(self):
        self.assertEqual(calc.try_answer("what is 12 * 8?"), "12 * 8 = 96")
        self.assertEqual(calc.try_answer("calc 2**10"), "2**10 = 1024")

    def test_parse_command_help_on_empty_or_unknown(self):
        r = calc.parse_calculator_command("")
        self.assertFalse(r["ok"])
        self.assertIn("Say what to work out", r["error"])
        r = calc.parse_calculator_command("tell me a story")
        self.assertFalse(r["ok"])
        self.assertIn("did not recognise", r["error"])
        self.assertTrue(calc.command_help())


if __name__ == "__main__":
    unittest.main()
