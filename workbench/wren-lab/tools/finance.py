"""General money maths for the Helper — all offline, all plain
arithmetic, nothing live.

What this does: compound interest, loan payments (monthly payment,
total interest), savings goals (how long, or how much per month),
budget planning over a plain budget file the owner writes (income
+ categories — this module totals it, shows what is left, and
flags overspend, and never invents numbers), unit conversion for
money with a rate the owner supplies, and plain-language
explanations of each result.

What this deliberately does NOT do: no income/outgo tracking
in this module — the money maths lives here, the money books
live in tools/ledger.py (Stage 4 S2). No bank connections, no
account logins, no live prices, no exchange-rate lookups:
every rate used here is one the owner typed in, and the
reply says so. No numbers are ever invented — a missing
number is asked for, plainly, instead of guessed.

Every projection is labelled ESTIMATE, in the result and in the
formatted text: interest rates change, and a projection is not a
promise. Money is Decimal throughout (never binary float), rounded
to cents, so 0.1 + 0.2 style drift never shows up in an answer.

Stdlib only. Genderless language throughout; no personal names
anywhere.
"""

from __future__ import annotations

import json
import math
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

CENT = Decimal("0.01")
ESTIMATE_NOTE = ("ESTIMATE — a projection from the numbers given, "
                 "not a promise. Rates change; check the real "
                 "figures before deciding anything.")


# ---------------------------------------------------------------------------
# Money parsing + formatting
# ---------------------------------------------------------------------------

def parse_money(value) -> Decimal | None:
    """Parse a money amount: a number, or text like "$1,200.50",
    "1200", "1,200.50", "-50.25". Returns a Decimal rounded to
    cents, or None when the text is not an amount at all. Never
    raises on user input."""
    if isinstance(value, Decimal):
        return value.quantize(CENT, rounding=ROUND_HALF_UP)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value)).quantize(CENT,
                                                rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError):
            return None
    if isinstance(value, str):
        cleaned = value.strip().replace("$", "").replace(",", "")
        cleaned = re.sub(r"^[£€]", "", cleaned)
        if not cleaned or not re.fullmatch(r"-?\d+(\.\d{1,4})?", cleaned):
            return None
        try:
            return Decimal(cleaned).quantize(CENT, rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError):
            return None
    return None


def fmt_money(amount, currency: str = "$") -> str:
    """Format a Decimal amount as plain money: $1,234.56,
    -$12.34 for a negative. A non-amount formats as "?" — never
    a crash, never a guessed number."""
    dec = parse_money(amount)
    if dec is None:
        return "?"
    sign = "-" if dec < 0 else ""
    whole, _, cents = f"{abs(dec):,.2f}".partition(".")
    return f"{sign}{currency}{whole}.{cents}"


def _ok(**fields) -> dict:
    out = {"ok": True, "estimate": True}
    out.update(fields)
    return out


def _fail(reason: str) -> dict:
    return {"ok": False, "estimate": False, "error": reason}


# ---------------------------------------------------------------------------
# Compound interest
# ---------------------------------------------------------------------------

def compound_interest(principal, annual_rate_pct, years,
                      compounds_per_year: int = 12) -> dict:
    """Compound interest: what a starting amount grows to at a
    fixed yearly rate, compounded N times a year (12 = monthly,
    the default; 1 = yearly; 365 = daily). Returns the final
    amount, the interest earned, and the inputs, or {"ok": False,
    "error": ...} when a number is missing or impossible
    (negative amount, negative rate, negative years, or a
    compounding count below 1)."""
    p = parse_money(principal)
    if p is None:
        return _fail("I need a starting amount to work from — "
                     "for example, compound 1000 at 5% for 10 years.")
    if p < 0:
        return _fail("The starting amount cannot be below zero.")
    try:
        rate = Decimal(str(annual_rate_pct))
        yrs = Decimal(str(years))
        n = int(compounds_per_year)
    except (InvalidOperation, ValueError, TypeError):
        return _fail("The rate, years, or compounding count was not "
                     "a number I could use.")
    if rate < 0:
        return _fail("The yearly rate cannot be below zero.")
    if yrs < 0:
        return _fail("The number of years cannot be below zero.")
    if n < 1:
        return _fail("Compounding has to happen at least once a year.")
    r = rate / Decimal("100")
    final = (p * (1 + r / n) ** (n * yrs)).quantize(
        CENT, rounding=ROUND_HALF_UP)
    interest = (final - p).quantize(CENT, rounding=ROUND_HALF_UP)
    return _ok(kind="compound_interest", principal=p,
               annual_rate_pct=rate, years=yrs,
               compounds_per_year=n, final=final, interest=interest)


def format_compound(result: dict) -> str:
    """Plain-language compound-interest result, labelled ESTIMATE."""
    if not result.get("ok"):
        return result.get("error", "I could not work that out.")
    per = {1: "once a year", 12: "monthly", 365: "daily"}.get(
        result["compounds_per_year"],
        "%d times a year" % result["compounds_per_year"])
    return (
        "Starting with %s at %s%% a year, compounded %s, after %s "
        "year(s) it would be about %s — %s of that is interest. "
        "(%s)"
        % (fmt_money(result["principal"]), result["annual_rate_pct"],
           per, result["years"], fmt_money(result["final"]),
           fmt_money(result["interest"]), ESTIMATE_NOTE))


# ---------------------------------------------------------------------------
# Loans
# ---------------------------------------------------------------------------

def loan_payment(principal, annual_rate_pct, years) -> dict:
    """Loan payments: the monthly payment, how much is paid in
    total, and how much of that is interest, for a fixed-rate
    loan paid monthly. A 0% rate is handled plainly (the amount
    split evenly). Returns {"ok": False, "error": ...} when a
    number is missing or impossible (amount at or below zero,
    negative rate, years at or below zero)."""
    p = parse_money(principal)
    if p is None:
        return _fail("I need the loan amount to work from — for "
                     "example, loan 20000 at 6% for 5 years.")
    if p <= 0:
        return _fail("The loan amount has to be above zero.")
    try:
        rate = Decimal(str(annual_rate_pct))
        yrs = Decimal(str(years))
    except (InvalidOperation, ValueError, TypeError):
        return _fail("The rate or the number of years was not a "
                     "number I could use.")
    if rate < 0:
        return _fail("The yearly rate cannot be below zero.")
    if yrs <= 0:
        return _fail("The loan has to run for more than zero years.")
    months = int(yrs * 12)
    if months < 1:
        return _fail("The loan has to run for at least a month.")
    if rate == 0:
        monthly = (p / months).quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        r = float(rate) / 100.0 / 12.0
        monthly = Decimal(str(p * Decimal(str(
            r / (1 - (1 + r) ** -months))))).quantize(
                CENT, rounding=ROUND_HALF_UP)
    total = (monthly * months).quantize(CENT, rounding=ROUND_HALF_UP)
    interest = (total - p).quantize(CENT, rounding=ROUND_HALF_UP)
    return _ok(kind="loan_payment", principal=p,
               annual_rate_pct=rate, years=yrs, months=months,
               monthly_payment=monthly, total_paid=total,
               total_interest=interest)


def format_loan(result: dict) -> str:
    """Plain-language loan result, labelled ESTIMATE."""
    if not result.get("ok"):
        return result.get("error", "I could not work that out.")
    return (
        "A %s loan at %s%% a year over %s year(s) (%d monthly "
        "payments) would be about %s a month. In total that is "
        "%s, of which %s is interest. (%s)"
        % (fmt_money(result["principal"]), result["annual_rate_pct"],
           result["years"], result["months"],
           fmt_money(result["monthly_payment"]),
           fmt_money(result["total_paid"]),
           fmt_money(result["total_interest"]), ESTIMATE_NOTE))


# ---------------------------------------------------------------------------
# Savings goals
# ---------------------------------------------------------------------------

def savings_goal(target, monthly, annual_rate_pct=0,
                 starting=Decimal("0")) -> dict:
    """How long to reach a savings target, putting aside a fixed
    amount each month (with optional yearly interest on what is
    saved, default 0 — no interest assumed unless the owner says
    so). Returns the months, the total put in, and the interest
    earned, or {"ok": False, "error": ...} when the goal cannot
    be reached (monthly amount at or below zero while the target
    is still ahead) or a number is impossible. A target already
    met returns 0 months, plainly."""
    t = parse_money(target)
    m = parse_money(monthly)
    s = parse_money(starting)
    if t is None:
        return _fail("I need the target amount — for example, save "
                     "200 a month toward 5000.")
    if m is None:
        return _fail("I need the monthly amount you can put aside.")
    if s is None:
        s = Decimal("0")
    try:
        rate = Decimal(str(annual_rate_pct))
    except (InvalidOperation, ValueError, TypeError):
        return _fail("The yearly rate was not a number I could use.")
    if t <= 0:
        return _fail("The target has to be above zero.")
    if rate < 0:
        return _fail("The yearly rate cannot be below zero.")
    if s < 0:
        return _fail("The starting amount cannot be below zero.")
    if s >= t:
        return _ok(kind="savings_goal", target=t, monthly=m,
                   annual_rate_pct=rate, starting=s, months=0,
                   total_put_in=Decimal("0.00"),
                   interest_earned=Decimal("0.00"))
    if m <= 0:
        return _fail("With nothing put aside each month, the target "
                     "never gets reached — I need a monthly amount "
                     "above zero.")
    balance = s
    months = 0
    total_in = Decimal("0.00")
    monthly_rate = rate / Decimal("100") / Decimal("12")
    # Month-by-month simulation, capped: a goal that would take
    # over 100 years is reported as out of reach, not looped over.
    while balance < t and months < 1200:
        balance = (balance * (1 + monthly_rate)).quantize(
            CENT, rounding=ROUND_HALF_UP)
        balance += m
        total_in += m
        months += 1
    if balance < t:
        return _fail("At that monthly amount the target would take "
                     "over 100 years — a bigger monthly amount, or "
                     "a smaller target, would be needed.")
    interest = (balance - s - total_in).quantize(
        CENT, rounding=ROUND_HALF_UP)
    return _ok(kind="savings_goal", target=t, monthly=m,
               annual_rate_pct=rate, starting=s, months=months,
               total_put_in=total_in, interest_earned=interest)


def savings_monthly_needed(target, months, annual_rate_pct=0,
                           starting=Decimal("0")) -> dict:
    """How much per month is needed to reach a target in a given
    number of months (with optional yearly interest, default 0).
    Returns the monthly amount, or {"ok": False, "error": ...}
    when the numbers are impossible."""
    t = parse_money(target)
    s = parse_money(starting)
    if t is None:
        return _fail("I need the target amount — for example, save "
                     "5000 in 12 months.")
    if s is None:
        s = Decimal("0")
    try:
        rate = Decimal(str(annual_rate_pct))
        n = int(months)
    except (InvalidOperation, ValueError, TypeError):
        return _fail("The number of months or the yearly rate was "
                     "not a number I could use.")
    if t <= 0:
        return _fail("The target has to be above zero.")
    if n < 1:
        return _fail("The number of months has to be at least 1.")
    if rate < 0:
        return _fail("The yearly rate cannot be below zero.")
    if s < 0:
        return _fail("The starting amount cannot be below zero.")
    if s >= t:
        return _ok(kind="savings_monthly", target=t, months=n,
                   annual_rate_pct=rate, starting=s,
                   monthly_needed=Decimal("0.00"))
    if rate == 0:
        needed = ((t - s) / n).quantize(CENT, rounding=ROUND_HALF_UP)
    else:
        r = float(rate) / 100.0 / 12.0
        # Future value of the starting amount after n months.
        grown = float(s) * (1 + r) ** n
        remaining = float(t) - grown
        if remaining <= 0:
            needed = Decimal("0.00")
        else:
            # Monthly payment whose future value is `remaining`.
            needed = Decimal(str(remaining * r / ((1 + r) ** n - 1))
                             ).quantize(CENT, rounding=ROUND_HALF_UP)
    return _ok(kind="savings_monthly", target=t, months=n,
               annual_rate_pct=rate, starting=s, monthly_needed=needed)


def format_savings(result: dict) -> str:
    """Plain-language savings-goal result, labelled ESTIMATE."""
    if not result.get("ok"):
        return result.get("error", "I could not work that out.")
    if result["kind"] == "savings_monthly":
        if result["monthly_needed"] == 0:
            return ("The target of %s is already met by the "
                    "starting amount of %s — nothing more is "
                    "needed each month."
                    % (fmt_money(result["target"]),
                       fmt_money(result["starting"])))
        return (
            "To reach %s in %d month(s), put aside about %s a "
            "month%s. (%s)"
            % (fmt_money(result["target"]), result["months"],
               fmt_money(result["monthly_needed"]),
               " (starting from %s already saved)"
               % fmt_money(result["starting"])
               if result["starting"] > 0 else "",
               ESTIMATE_NOTE))
    if result["months"] == 0:
        return ("The target of %s is already met by the starting "
                "amount of %s — nothing more to wait for."
                % (fmt_money(result["target"]),
                   fmt_money(result["starting"])))
    years = result["months"] // 12
    rest = result["months"] % 12
    when = "%d month(s)" % result["months"]
    if years:
        when += " (about %d year(s)%s)" % (
            years, " and %d month(s)" % rest if rest else "")
    return (
        "Putting aside %s a month toward %s would take %s. In "
        "total %s would be put in%s. (%s)"
        % (fmt_money(result["monthly"]), fmt_money(result["target"]),
           when, fmt_money(result["total_put_in"]),
           (", and about %s of interest would be earned"
            % fmt_money(result["interest_earned"]))
           if result["interest_earned"] > 0 else "",
           ESTIMATE_NOTE))


# ---------------------------------------------------------------------------
# Budgets — a plain file the owner writes, never invented numbers
# ---------------------------------------------------------------------------
# Format (either shape):
#   plain text, one "label: amount" line each, with one line
#   "income: 3000" naming the income:
#       income: 3000
#       rent: 1200
#       food: 400
#   or JSON: {"income": 3000, "categories": {"rent": 1200, ...}}
# Lines starting with # are comments. A category amount is what the
# owner plans to spend; the total, what is left, and any overspend
# are worked out here, from those numbers only.

def parse_budget_text(text: str) -> dict:
    """Parse budget text (plain "label: amount" lines, or JSON).
    Returns {"ok": True, "income": Decimal, "categories": {...}}
    or {"ok": False, "error": ...} naming the line that could
    not be read. Nothing is invented: a missing income, or a
    line with no amount, is an error, not a guess."""
    if not text or not text.strip():
        return _fail("The budget is empty — write an income line "
                     "and one line per category, like "
                     "\"income: 3000\" and \"rent: 1200\".")
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            return _fail("That JSON budget could not be read — "
                         "check the brackets and commas.")
        if not isinstance(data, dict):
            return _fail("That JSON budget is not a list of "
                         "labelled amounts.")
        income = parse_money(data.get("income"))
        raw_cats = data.get("categories")
        if income is None:
            return _fail("The JSON budget needs an \"income\" amount.")
        if not isinstance(raw_cats, dict) or not raw_cats:
            return _fail("The JSON budget needs a \"categories\" list "
                         "with at least one category.")
        categories = {}
        for label, amount in raw_cats.items():
            dec = parse_money(amount)
            if dec is None:
                return _fail("The category %r has no amount I could "
                             "read." % str(label))
            categories[str(label)] = dec
        return _ok(income=income, categories=categories)
    income = None
    categories: dict[str, Decimal] = {}
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            return _fail("Line %d has no amount: %r — write it as "
                         "\"label: amount\", for example \"rent: 1200\"."
                         % (lineno, raw_line.strip()))
        label, _, amount_text = line.partition(":")
        label = label.strip()
        amount = parse_money(amount_text.strip())
        if not label:
            return _fail("Line %d has an amount but no label."
                         % lineno)
        if amount is None:
            return _fail("Line %d (%r) has no amount I could read — "
                         "write it as \"label: amount\", for example "
                         "\"rent: 1200\"." % (lineno, label))
        if label.lower() == "income":
            income = amount
        else:
            categories[label] = amount
    if income is None:
        return _fail("The budget needs an \"income: ...\" line — "
                     "without it I cannot say what is left.")
    if not categories:
        return _fail("The budget needs at least one category line "
                     "besides income — for example \"rent: 1200\".")
    return _ok(income=income, categories=categories)


def load_budget(path: str | Path) -> dict:
    """Read a budget file and parse it. A missing or unreadable
    file is a plain error, never an invented budget."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return _fail("No budget file at %s — write one first: an "
                     "\"income: ...\" line and one \"label: amount\" "
                     "line per category." % path)
    except OSError as e:
        return _fail("I could not read the budget file %s (%s)."
                     % (path, e))
    return parse_budget_text(text)


def budget_check(income, categories: dict) -> dict:
    """Total a budget: planned spending, what is left, each
    category's share of income, and whether the plan spends more
    than the income. Every number comes from the inputs — nothing
    is added, nothing is guessed. A category over the income on
    its own is flagged too."""
    inc = parse_money(income)
    if inc is None:
        return _fail("I need the income amount to check a budget.")
    if inc <= 0:
        return _fail("The income has to be above zero to check a "
                     "budget against it.")
    cats: dict[str, Decimal] = {}
    for label, amount in (categories or {}).items():
        dec = parse_money(amount)
        if dec is None:
            return _fail("The category %r has no amount I could "
                         "read." % str(label))
        if dec < 0:
            return _fail("The category %r is below zero — a planned "
                         "amount cannot be negative." % str(label))
        cats[str(label)] = dec
    if not cats:
        return _fail("The budget needs at least one category.")
    total = sum(cats.values(), Decimal("0.00"))
    remaining = (inc - total).quantize(CENT, rounding=ROUND_HALF_UP)
    shares = {label: float((amount / inc * 100).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP))
        for label, amount in cats.items()}
    over = [label for label, amount in cats.items() if amount > inc]
    return _ok(kind="budget", income=inc, categories=cats,
               total_planned=total, remaining=remaining,
               overspend=remaining < 0,
               shares_pct=shares, categories_over_income=over)


def format_budget(result: dict) -> str:
    """Plain-language budget result. Overspend is flagged in
    plain words; a budget that fits says what is left."""
    if not result.get("ok"):
        return result.get("error", "I could not work that out.")
    lines = ["Budget — income %s a month (or pay period, whichever "
             "the numbers are for):" % fmt_money(result["income"])]
    for label, amount in result["categories"].items():
        lines.append("  %s: %s (%s%% of income)"
                     % (label, fmt_money(amount),
                        result["shares_pct"][label]))
    lines.append("Total planned: %s." % fmt_money(result["total_planned"]))
    if result["overspend"]:
        lines.append("That spends %s MORE than the income — the plan "
                     "is over by that much, so something needs to "
                     "come down before it can work."
                     % fmt_money(-result["remaining"]))
    else:
        lines.append("Left over: %s." % fmt_money(result["remaining"]))
    for label in result["categories_over_income"]:
        lines.append("Note: %s on its own (%s) is more than the "
                     "whole income — check that number."
                     % (label, fmt_money(result["categories"][label])))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Money conversion — owner-supplied rate only, never looked up
# ---------------------------------------------------------------------------

def convert_money(amount, rate) -> dict:
    """Convert an amount at a rate the owner supplies (for example,
    1.08 when each unit of the first currency is worth 1.08 of
    the second). The rate is never fetched anywhere — no live
    prices, no lookups. Returns {"ok": False, "error": ...} when
    the amount or rate is missing or impossible."""
    a = parse_money(amount)
    if a is None:
        return _fail("I need an amount to convert — for example, "
                     "convert 100 at 1.08.")
    try:
        r = Decimal(str(rate))
    except (InvalidOperation, ValueError, TypeError):
        return _fail("The conversion rate was not a number I could "
                     "use — give it as a plain number, like 1.08.")
    if r <= 0:
        return _fail("The conversion rate has to be above zero.")
    converted = (a * r).quantize(CENT, rounding=ROUND_HALF_UP)
    return _ok(kind="conversion", amount=a, rate=r,
               converted=converted)


def format_conversion(result: dict) -> str:
    """Plain-language conversion result, naming that the rate was
    supplied, not looked up."""
    if not result.get("ok"):
        return result.get("error", "I could not work that out.")
    return ("%s at the rate given (%s) is %s. That rate was "
            "supplied, not looked up — live rates change, so "
            "check the real rate before deciding anything."
            % (fmt_money(result["amount"]), result["rate"],
               fmt_money(result["converted"])))


# ---------------------------------------------------------------------------
# Plain-language command parsing (CLI / chat front door)
# ---------------------------------------------------------------------------
# Accepted shapes (numbers may carry $ and commas; % is optional):
#   compound 1000 at 5% for 10 years [monthly|yearly|daily]
#   loan 20000 at 6% for 5 years
#   save 200 a month toward 5000 [at 3%]
#   save 5000 in 12 months [at 3%]
#   budget <path to a budget file>
#   convert 100 at 1.08
# Anything else returns {"ok": False, "error": ...} with the
# shapes listed — never a guessed interpretation.

_MONEY = r"\$?([\d,]+(?:\.\d{1,2})?)"
_RATE = r"([\d.]+)\s*%?"
_YEARS = r"([\d.]+)\s*(?:years?|yrs?|y)\b"

_COMPOUND_RE = re.compile(
    r"^\s*compound\s+%s\s+at\s+%s\s+for\s+%s"
    r"(?:\s+(monthly|yearly|daily))?\s*$" % (_MONEY, _RATE, _YEARS),
    re.IGNORECASE)
_LOAN_RE = re.compile(
    r"^\s*loan\s+%s\s+at\s+%s\s+for\s+%s\s*$" % (_MONEY, _RATE, _YEARS),
    re.IGNORECASE)
_SAVE_MONTHLY_RE = re.compile(
    r"^\s*save\s+%s\s+(?:a|per|each)\s+month\s+toward\s+%s"
    r"(?:\s+at\s+%s)?\s*$" % (_MONEY, _MONEY, _RATE),
    re.IGNORECASE)
_SAVE_IN_RE = re.compile(
    r"^\s*save\s+%s\s+in\s+(\d+)\s*months?"
    r"(?:\s+at\s+%s)?\s*$" % (_MONEY, _RATE),
    re.IGNORECASE)
_BUDGET_RE = re.compile(r"^\s*budget\s+(.+?)\s*$", re.IGNORECASE)
_CONVERT_RE = re.compile(
    r"^\s*convert\s+%s\s+at\s+([\d.]+)\s*$" % _MONEY, re.IGNORECASE)

_COMMAND_HELP = (
    "I can work out money sums from numbers you give me:\n"
    "  compound 1000 at 5% for 10 years — interest on savings\n"
    "  loan 20000 at 6% for 5 years — monthly loan payments\n"
    "  save 200 a month toward 5000 — how long to reach a goal\n"
    "  save 5000 in 12 months — how much a month that takes\n"
    "  budget <path to a budget file> — totals a plain budget\n"
    "    (an \"income: ...\" line and one \"label: amount\" line\n"
    "    per category)\n"
    "  convert 100 at 1.08 — convert at a rate you supply\n"
    "Every result is an ESTIMATE from the numbers given. I never\n"
    "look up rates or prices, and I never track spending.")


def command_help() -> str:
    """Plain list of the money sums this module can do."""
    return _COMMAND_HELP


def parse_finance_command(text: str) -> dict:
    """Parse one plain-language money command into a result dict
    (the same shape the calculators return), or {"ok": False,
    "error": ...} with the shapes listed when the text does not
    match one. Never raises on user input; never guesses."""
    if not text or not text.strip():
        return _fail("Say what to work out — " + _COMMAND_HELP)
    stripped = text.strip()
    m = _COMPOUND_RE.match(stripped)
    if m:
        per = {"monthly": 12, "yearly": 1, "daily": 365}.get(
            (m.group(4) or "monthly").lower(), 12)
        return compound_interest(m.group(1), m.group(2), m.group(3),
                                 compounds_per_year=per)
    m = _LOAN_RE.match(stripped)
    if m:
        return loan_payment(m.group(1), m.group(2), m.group(3))
    m = _SAVE_MONTHLY_RE.match(stripped)
    if m:
        return savings_goal(m.group(2), m.group(1),
                            annual_rate_pct=m.group(3) or 0)
    m = _SAVE_IN_RE.match(stripped)
    if m:
        return savings_monthly_needed(m.group(1), m.group(2),
                                      annual_rate_pct=m.group(3) or 0)
    m = _BUDGET_RE.match(stripped)
    if m:
        return budget_check_from_file(m.group(1))
    m = _CONVERT_RE.match(stripped)
    if m:
        return convert_money(m.group(1), m.group(2))
    return _fail("I did not recognise that money sum. " + _COMMAND_HELP)


def budget_check_from_file(path: str | Path) -> dict:
    """Load a budget file and check it. A bad file is a plain
    error, never an invented budget."""
    parsed = load_budget(path)
    if not parsed.get("ok"):
        return parsed
    return budget_check(parsed["income"], parsed["categories"])


def format_result(result: dict) -> str:
    """Format any calculator result in plain language — the one
    function the CLI and GUI call. An error result formats as its
    plain error line."""
    if not result.get("ok"):
        return result.get("error", "I could not work that out.")
    kind = result.get("kind")
    if kind == "compound_interest":
        return format_compound(result)
    if kind == "loan_payment":
        return format_loan(result)
    if kind in ("savings_goal", "savings_monthly"):
        return format_savings(result)
    if kind == "budget":
        return format_budget(result)
    if kind == "conversion":
        return format_conversion(result)
    return "I worked that out, but I have no plain words for this kind of result."
