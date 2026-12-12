"""Tests for tools/finance.py (Wren V6: general financial ability).

Stdlib unittest only. All maths checked against hand-computed
figures (see comments). No network, no live prices, no accounts —
every rate and amount is supplied in the test. No income/outgo
tracking or transaction log exists to test: that was declined
and is not built.
Genderless language throughout; no personal names anywhere.
"""

import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import finance as fin  # noqa: E402

D = Decimal


class ParseMoneyTestCase(unittest.TestCase):
    def test_plain_and_formatted_amounts(self):
        self.assertEqual(fin.parse_money("1000"), D("1000.00"))
        self.assertEqual(fin.parse_money("$1,200.50"), D("1200.50"))
        self.assertEqual(fin.parse_money(250), D("250.00"))
        self.assertEqual(fin.parse_money(D("12.345")), D("12.35"))

    def test_non_amounts_return_none(self):
        self.assertIsNone(fin.parse_money("abc"))
        self.assertIsNone(fin.parse_money(""))
        self.assertIsNone(fin.parse_money(None))
        self.assertIsNone(fin.parse_money("12.34.56"))

    def test_fmt_money(self):
        self.assertEqual(fin.fmt_money(D("1234.5")), "$1,234.50")
        self.assertEqual(fin.fmt_money(D("-12.34")), "-$12.34")
        self.assertEqual(fin.fmt_money("not money"), "?")


class CompoundTestCase(unittest.TestCase):
    def test_monthly_compound_matches_hand_maths(self):
        # 1000 at 5% compounded monthly for 10 years:
        # 1000 * (1 + 0.05/12)^120 = 1647.01 (rounded to cents).
        r = fin.compound_interest(1000, 5, 10)
        self.assertTrue(r["ok"])
        self.assertEqual(r["final"], D("1647.01"))
        self.assertEqual(r["interest"], D("647.01"))
        self.assertTrue(r["estimate"])

    def test_yearly_compound(self):
        # 1000 at 5% compounded yearly for 2 years: 1000*1.05^2 = 1102.50.
        r = fin.compound_interest(1000, 5, 2, compounds_per_year=1)
        self.assertEqual(r["final"], D("1102.50"))
        self.assertEqual(r["interest"], D("102.50"))

    def test_zero_rate_and_zero_years(self):
        r = fin.compound_interest(1000, 0, 10)
        self.assertEqual(r["final"], D("1000.00"))
        self.assertEqual(r["interest"], D("0.00"))
        r = fin.compound_interest(1000, 5, 0)
        self.assertEqual(r["final"], D("1000.00"))

    def test_bad_inputs_fail_plainly(self):
        for args in ((-100, 5, 10), (1000, -5, 10), (1000, 5, -1),
                     ("abc", 5, 10), (1000, 5, 10)):
            if args == (1000, 5, 10):
                continue
            r = fin.compound_interest(*args)
            self.assertFalse(r["ok"], args)
            self.assertIn("error", r)
        r = fin.compound_interest(1000, 5, 10, compounds_per_year=0)
        self.assertFalse(r["ok"])

    def test_format_labels_estimate(self):
        text = fin.format_compound(fin.compound_interest(1000, 5, 10))
        self.assertIn("$1,647.01", text)
        self.assertIn("ESTIMATE", text)
        self.assertIn("monthly", text)


class LoanTestCase(unittest.TestCase):
    def test_loan_matches_hand_maths(self):
        # 20000 at 6% over 5 years (60 payments):
        # monthly = 20000 * r / (1 - (1+r)^-60), r = 0.005 -> $386.66.
        r = fin.loan_payment(20000, 6, 5)
        self.assertTrue(r["ok"])
        self.assertEqual(r["months"], 60)
        self.assertEqual(r["monthly_payment"], D("386.66"))
        self.assertEqual(r["total_paid"], D("23199.60"))
        self.assertEqual(r["total_interest"], D("3199.60"))

    def test_zero_rate_splits_evenly(self):
        r = fin.loan_payment(12000, 0, 1)
        self.assertEqual(r["monthly_payment"], D("1000.00"))
        self.assertEqual(r["total_interest"], D("0.00"))

    def test_bad_inputs_fail_plainly(self):
        for args in ((0, 6, 5), (-100, 6, 5), (20000, -1, 5),
                     (20000, 6, 0), ("abc", 6, 5)):
            r = fin.loan_payment(*args)
            self.assertFalse(r["ok"], args)

    def test_format_labels_estimate(self):
        text = fin.format_loan(fin.loan_payment(20000, 6, 5))
        self.assertIn("$386.66", text)
        self.assertIn("ESTIMATE", text)


class SavingsTestCase(unittest.TestCase):
    def test_monthly_toward_goal_no_interest(self):
        # 200 a month toward 5000: 25 months exactly.
        r = fin.savings_goal(5000, 200)
        self.assertTrue(r["ok"])
        self.assertEqual(r["months"], 25)
        self.assertEqual(r["total_put_in"], D("5000.00"))
        self.assertEqual(r["interest_earned"], D("0.00"))

    def test_monthly_toward_goal_partial_month(self):
        # 300 a month toward 5000: 17 months (5100 put in).
        r = fin.savings_goal(5000, 300)
        self.assertEqual(r["months"], 17)
        self.assertEqual(r["total_put_in"], D("5100.00"))

    def test_interest_shortens_the_goal(self):
        r_no = fin.savings_goal(5000, 200)
        r_yes = fin.savings_goal(5000, 200, annual_rate_pct=5)
        self.assertLessEqual(r_yes["months"], r_no["months"])
        self.assertGreater(r_yes["interest_earned"], D("0.00"))

    def test_target_already_met(self):
        r = fin.savings_goal(1000, 200, starting=1000)
        self.assertEqual(r["months"], 0)

    def test_zero_monthly_never_reaches(self):
        r = fin.savings_goal(5000, 0)
        self.assertFalse(r["ok"])
        self.assertIn("never", r["error"].lower())

    def test_monthly_needed_no_interest(self):
        # 5000 in 12 months: 5000/12 = 416.67 a month.
        r = fin.savings_monthly_needed(5000, 12)
        self.assertTrue(r["ok"])
        self.assertEqual(r["monthly_needed"], D("416.67"))

    def test_monthly_needed_with_starting_amount(self):
        # 5000 in 10 months with 1000 already saved: 400 a month.
        r = fin.savings_monthly_needed(5000, 10, starting=1000)
        self.assertEqual(r["monthly_needed"], D("400.00"))

    def test_monthly_needed_bad_inputs(self):
        self.assertFalse(fin.savings_monthly_needed(5000, 0)["ok"])
        self.assertFalse(fin.savings_monthly_needed(0, 12)["ok"])
        self.assertFalse(fin.savings_monthly_needed(5000, 12,
                                                     annual_rate_pct=-1)["ok"])

    def test_format_labels_estimate(self):
        text = fin.format_savings(fin.savings_goal(5000, 200))
        self.assertIn("25 month", text)
        self.assertIn("ESTIMATE", text)
        text = fin.format_savings(fin.savings_monthly_needed(5000, 12))
        self.assertIn("$416.67", text)


class BudgetTestCase(unittest.TestCase):
    BUDGET_TEXT = """# monthly plan
income: 3000
rent: 1200
food: 400
transport: 200
"""

    def test_parse_plain_text_budget(self):
        r = fin.parse_budget_text(self.BUDGET_TEXT)
        self.assertTrue(r["ok"])
        self.assertEqual(r["income"], D("3000.00"))
        self.assertEqual(r["categories"]["rent"], D("1200.00"))

    def test_parse_json_budget(self):
        r = fin.parse_budget_text(
            '{"income": 3000, "categories": {"rent": 1200, "food": 400}}')
        self.assertTrue(r["ok"])
        self.assertEqual(r["income"], D("3000.00"))

    def test_parse_missing_income_is_an_error_not_a_guess(self):
        r = fin.parse_budget_text("rent: 1200\nfood: 400\n")
        self.assertFalse(r["ok"])
        self.assertIn("income", r["error"].lower())

    def test_parse_bad_line_names_the_line(self):
        r = fin.parse_budget_text("income: 3000\nrent is 1200\n")
        self.assertFalse(r["ok"])
        self.assertIn("Line 2", r["error"])

    def test_parse_empty_is_an_error(self):
        self.assertFalse(fin.parse_budget_text("")["ok"])
        self.assertFalse(fin.parse_budget_text("   \n")["ok"])

    def test_budget_check_totals_and_remainder(self):
        parsed = fin.parse_budget_text(self.BUDGET_TEXT)
        r = fin.budget_check(parsed["income"], parsed["categories"])
        self.assertTrue(r["ok"])
        self.assertEqual(r["total_planned"], D("1800.00"))
        self.assertEqual(r["remaining"], D("1200.00"))
        self.assertFalse(r["overspend"])
        self.assertAlmostEqual(r["shares_pct"]["rent"], 40.0)

    def test_budget_overspend_is_flagged(self):
        r = fin.budget_check(1000, {"rent": 1200, "food": 400})
        self.assertTrue(r["ok"])
        self.assertTrue(r["overspend"])
        self.assertEqual(r["remaining"], D("-600.00"))
        self.assertEqual(r["categories_over_income"], ["rent"])

    def test_budget_bad_inputs(self):
        self.assertFalse(fin.budget_check(0, {"rent": 100})["ok"])
        self.assertFalse(fin.budget_check(1000, {})["ok"])
        self.assertFalse(fin.budget_check(1000, {"rent": -5})["ok"])

    def test_format_budget_plain_words(self):
        parsed = fin.parse_budget_text(self.BUDGET_TEXT)
        text = fin.format_budget(
            fin.budget_check(parsed["income"], parsed["categories"]))
        self.assertIn("Total planned: $1,800.00", text)
        self.assertIn("Left over: $1,200.00", text)
        over = fin.format_budget(fin.budget_check(1000, {"rent": 1200}))
        self.assertIn("MORE than the income", over)

    def test_load_budget_from_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "budget.txt"
            path.write_text(self.BUDGET_TEXT, encoding="utf-8")
            r = fin.load_budget(path)
        self.assertTrue(r["ok"])
        self.assertEqual(r["income"], D("3000.00"))

    def test_load_missing_budget_file_is_plain_error(self):
        r = fin.load_budget("/nonexistent-dir/no-budget.txt")
        self.assertFalse(r["ok"])
        self.assertIn("No budget file", r["error"])

    def test_budget_check_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "budget.txt"
            path.write_text(self.BUDGET_TEXT, encoding="utf-8")
            r = fin.budget_check_from_file(path)
        self.assertTrue(r["ok"])
        self.assertEqual(r["remaining"], D("1200.00"))


class ConversionTestCase(unittest.TestCase):
    def test_convert_at_supplied_rate(self):
        r = fin.convert_money(100, 1.08)
        self.assertTrue(r["ok"])
        self.assertEqual(r["converted"], D("108.00"))

    def test_convert_bad_inputs(self):
        self.assertFalse(fin.convert_money("abc", 1.08)["ok"])
        self.assertFalse(fin.convert_money(100, 0)["ok"])
        self.assertFalse(fin.convert_money(100, -1)["ok"])

    def test_format_names_supplied_rate(self):
        text = fin.format_conversion(fin.convert_money(100, 1.08))
        self.assertIn("$108.00", text)
        self.assertIn("supplied, not looked up", text)


class CommandParseTestCase(unittest.TestCase):
    def test_compound_command(self):
        r = fin.parse_finance_command("compound 1000 at 5% for 10 years")
        self.assertTrue(r["ok"])
        self.assertEqual(r["kind"], "compound_interest")
        self.assertEqual(r["final"], D("1647.01"))

    def test_compound_yearly(self):
        r = fin.parse_finance_command("compound 1000 at 5% for 2 years yearly")
        self.assertEqual(r["final"], D("1102.50"))

    def test_loan_command(self):
        r = fin.parse_finance_command("loan 20000 at 6% for 5 years")
        self.assertTrue(r["ok"])
        self.assertEqual(r["monthly_payment"], D("386.66"))

    def test_save_monthly_command(self):
        r = fin.parse_finance_command("save 200 a month toward 5000")
        self.assertTrue(r["ok"])
        self.assertEqual(r["months"], 25)

    def test_save_in_command(self):
        r = fin.parse_finance_command("save 5000 in 12 months")
        self.assertTrue(r["ok"])
        self.assertEqual(r["monthly_needed"], D("416.67"))

    def test_convert_command(self):
        r = fin.parse_finance_command("convert 100 at 1.08")
        self.assertTrue(r["ok"])
        self.assertEqual(r["converted"], D("108.00"))

    def test_budget_command_uses_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "budget.txt"
            path.write_text("income: 3000\nrent: 1200\n", encoding="utf-8")
            r = fin.parse_finance_command("budget %s" % path)
        self.assertTrue(r["ok"])
        self.assertEqual(r["remaining"], D("1800.00"))

    def test_unknown_command_lists_the_shapes(self):
        r = fin.parse_finance_command("how much is a house")
        self.assertFalse(r["ok"])
        self.assertIn("compound", r["error"])
        self.assertIn("loan", r["error"])

    def test_empty_command_lists_the_shapes(self):
        r = fin.parse_finance_command("")
        self.assertFalse(r["ok"])
        self.assertIn("compound", r["error"])

    def test_format_result_dispatches(self):
        self.assertIn("$1,647.01", fin.format_result(
            fin.parse_finance_command("compound 1000 at 5% for 10 years")))
        self.assertIn("$386.66", fin.format_result(
            fin.parse_finance_command("loan 20000 at 6% for 5 years")))
        self.assertIn("25 month", fin.format_result(
            fin.parse_finance_command("save 200 a month toward 5000")))
        self.assertIn("$416.67", fin.format_result(
            fin.parse_finance_command("save 5000 in 12 months")))
        self.assertIn("$108.00", fin.format_result(
            fin.parse_finance_command("convert 100 at 1.08")))
        self.assertIn("did not recognise",
                      fin.format_result(fin.parse_finance_command("nonsense")))

    def test_help_lists_all_shapes(self):
        help_text = fin.command_help()
        for word in ("compound", "loan", "save", "budget", "convert",
                     "ESTIMATE"):
            self.assertIn(word, help_text)


if __name__ == "__main__":
    unittest.main()
