"""A safe calculator for the Helper — general arithmetic the brain
can hand off instead of doing sums in its head and getting them
wrong.

What this does: exact arithmetic (+ - * / % // **, parentheses,
unary minus) and a small set of plain maths functions (sqrt, abs,
sin, cos, tan, asin, acos, atan, log, log10, log2, exp, floor,
ceil, round, min, max, pow, factorial) plus the constants pi, e
and tau. Numbers are Decimal throughout, so 0.1 + 0.2 is 0.3,
never 0.30000000000000004.

What this deliberately does NOT do: it never runs code. The
expression is parsed with ``ast`` and only whitelisted node
types are walked — no attribute access, no names other than the
listed functions and constants, no imports, no lambdas, no
calls to anything else. ``eval`` is never used, in any form.
Anything that is not plain maths is refused with a plain error,
never executed and never guessed at.

Limits, so a sum can never hang or blow up the Helper: an
expression is at most 200 characters, a number at most 30
digits, an exponent at most 1000 in size, factorial at most 100,
and the walk is depth-limited. A bad sum is a plain error, never
a crash.

Stdlib only. Genderless language throughout; no personal names
anywhere.
"""

from __future__ import annotations

import ast
import math
import re
from decimal import Decimal, InvalidOperation, getcontext

getcontext().prec = 28

MAX_EXPR_LEN = 200
MAX_NUMBER_DIGITS = 30
MAX_EXPONENT = 1000
MAX_FACTORIAL = 100
MAX_DEPTH = 50

# Functions the calculator may call, each taking numbers and
# returning a number. Nothing else is callable, ever.
_FUNCTIONS = {
    "sqrt": lambda x: Decimal(str(math.sqrt(float(x)))),
    "abs": abs,
    "sin": lambda x: Decimal(str(math.sin(float(x)))),
    "cos": lambda x: Decimal(str(math.cos(float(x)))),
    "tan": lambda x: Decimal(str(math.tan(float(x)))),
    "asin": lambda x: Decimal(str(math.asin(float(x)))),
    "acos": lambda x: Decimal(str(math.acos(float(x)))),
    "atan": lambda x: Decimal(str(math.atan(float(x)))),
    "log": lambda x: Decimal(str(math.log(float(x)))),
    "log10": lambda x: Decimal(str(math.log10(float(x)))),
    "log2": lambda x: Decimal(str(math.log2(float(x)))),
    "exp": lambda x: Decimal(str(math.exp(float(x)))),
    "floor": lambda x: Decimal(math.floor(float(x))),
    "ceil": lambda x: Decimal(math.ceil(float(x))),
    "round": lambda x, nd=None: (
        Decimal(str(round(float(x)))) if nd is None
        else Decimal(str(round(float(x), int(nd))))),
    "min": lambda *xs: min(xs),
    "max": lambda *xs: max(xs),
    "pow": lambda x, y: _power(x, y),
}

# Constants the calculator may use. Nothing else is a name.
_CONSTANTS = {
    "pi": Decimal(str(math.pi)),
    "e": Decimal(str(math.e)),
    "tau": Decimal(str(math.tau)),
}

_BINOPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Mod: lambda a, b: a % b,
    ast.FloorDiv: lambda a, b: a // b,
}

_UNARYOPS = {
    ast.UAdd: lambda a: +a,
    ast.USub: lambda a: -a,
}


def _fail(message: str) -> dict:
    return {"ok": False, "kind": "calculator", "error": message}


def _power(base, exp):
    """Power with Decimal where it is exact, float where the
    exponent is not whole. Raises on overflow or a bad value,
    which the caller turns into a plain error."""
    if exp == int(exp) and abs(exp) <= MAX_EXPONENT:
        return base ** int(exp)
    if abs(exp) > MAX_EXPONENT:
        raise ValueError("exponent too big")
    return Decimal(str(float(base) ** float(exp)))


def _factorial(n):
    if n != int(n) or n < 0 or n > MAX_FACTORIAL:
        raise ValueError("factorial needs a whole number from 0 to 100")
    return Decimal(math.factorial(int(n)))


_FUNCTIONS["factorial"] = _factorial


# ---------------------------------------------------------------------------
# Safe evaluation: walk a parsed tree, whitelisted nodes only
# ---------------------------------------------------------------------------

def _eval_node(node, depth: int):
    """Evaluate one parsed node. Anything not on the whitelist
    raises ValueError — it is refused, never run."""
    if depth > MAX_DEPTH:
        raise ValueError("that sum is nested too deeply")
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, depth + 1)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(
                node.value, (int, float)):
            raise ValueError("only plain numbers go in a sum")
        text = str(node.value)
        digits = re.sub(r"\D", "", text)
        if len(digits) > MAX_NUMBER_DIGITS:
            raise ValueError("that number is too long")
        return Decimal(text)
    if isinstance(node, ast.Name):
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        raise ValueError("I do not know the name %r" % node.id)
    if isinstance(node, ast.BinOp):
        op = _BINOPS.get(type(node.op))
        if op is None:
            if isinstance(node.op, ast.Pow):
                left = _eval_node(node.left, depth + 1)
                right = _eval_node(node.right, depth + 1)
                if abs(right) > MAX_EXPONENT:
                    raise ValueError("that exponent is too big")
                return _power(left, right)
            raise ValueError("that operation is not maths I can do")
        return op(_eval_node(node.left, depth + 1),
                  _eval_node(node.right, depth + 1))
    if isinstance(node, ast.UnaryOp):
        op = _UNARYOPS.get(type(node.op))
        if op is None:
            raise ValueError("that operation is not maths I can do")
        return op(_eval_node(node.operand, depth + 1))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ValueError("only plain maths functions can be called")
        fn = _FUNCTIONS.get(node.func.id)
        if fn is None:
            raise ValueError("I do not know the function %r" % node.func.id)
        if node.keywords:
            raise ValueError("named arguments are not maths I can do")
        args = [_eval_node(a, depth + 1) for a in node.args]
        return fn(*args)
    raise ValueError("that is not a sum I can work out")


def evaluate(expression) -> dict:
    """Evaluate one maths expression string. Returns
    {"ok": True, "kind": "calculator", "expression": ...,
    "value": Decimal} or {"ok": False, "kind": "calculator",
    "error": ...}. Never raises on user input; never runs code."""
    if not isinstance(expression, str) or not expression.strip():
        return _fail("Write a sum to work out — for example: 2 + 3 * 4")
    expr = expression.strip()
    if len(expr) > MAX_EXPR_LEN:
        return _fail("That sum is too long — keep it under 200 characters.")
    depth = 0
    for ch in expr:
        if ch == "(":
            depth += 1
            if depth > 20:
                return _fail("That sum is nested too deeply.")
        elif ch == ")":
            depth -= 1
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return _fail("I could not read that sum — check the brackets "
                     "and symbols and try again.")
    try:
        value = _eval_node(tree, 0)
    except ZeroDivisionError:
        return _fail("That sum divides by zero, which has no answer.")
    except (InvalidOperation, ValueError, OverflowError,
            ArithmeticError) as exc:
        return _fail("I could not work that out (%s)." % exc)
    except Exception:
        return _fail("I could not work that out.")
    if not isinstance(value, Decimal):
        try:
            value = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return _fail("I could not work that out.")
    return {"ok": True, "kind": "calculator", "expression": expr,
            "value": value}


def fmt_value(value) -> str:
    """Format a Decimal answer plainly: 2.5 stays 2.5, 0.3000
    shows as 0.3, a whole answer shows with no decimal point.
    Never scientific notation for ordinary answers."""
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return "?"
    if dec == dec.to_integral_value():
        return str(int(dec))
    return format(dec.normalize(), "f")


# ---------------------------------------------------------------------------
# Plain-language commands: "calc ...", "calculate ...", chat turns
# ---------------------------------------------------------------------------

_TRIGGER_RE = re.compile(
    r"^\s*(?:calc(?:ulate|ulator)?|work out|what(?:'s| is)|how much is|"
    r"how many is)\b[ :]*",
    re.IGNORECASE)

_WORD_OPS = [
    (re.compile(r"\bsquare root of\b", re.IGNORECASE), "sqrt("),
    (re.compile(r"\bsquared\b", re.IGNORECASE), "**2"),
    (re.compile(r"\bcubed\b", re.IGNORECASE), "**3"),
    (re.compile(r"\bto the power of\b", re.IGNORECASE), "**"),
    (re.compile(r"\bmultiplied by\b", re.IGNORECASE), "*"),
    (re.compile(r"\bdivided by\b", re.IGNORECASE), "/"),
    (re.compile(r"\bplus\b", re.IGNORECASE), "+"),
    (re.compile(r"\bminus\b", re.IGNORECASE), "-"),
    (re.compile(r"\btimes\b", re.IGNORECASE), "*"),
    (re.compile(r"\bover\b", re.IGNORECASE), "/"),
    (re.compile(r"\bx\b", re.IGNORECASE), "*"),
]

# After the words are translated, a sum may only hold these.
_SUM_CHARS_RE = re.compile(r"^[0-9+\-*/%^().,\s_a-zA-Z]+$")


def extract_expression(text: str):
    """Pull the maths out of a turn, or return None when the turn
    is not a sum at all. Never raises. A turn is a sum when, after
    stripping a trigger phrase and translating plain words
    (plus, times, divided by...), what is left is only maths
    characters and it parses. Ordinary chat falls through."""
    if not text or not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped:
        return None
    candidate = _TRIGGER_RE.sub("", stripped)
    if not candidate.strip():
        return None
    candidate = re.sub(r"^the\s+", "", candidate, flags=re.IGNORECASE)
    # A bare sum with no trigger words: "2 + 2", "(3*4)/2",
    # "sqrt(16)". Letters are allowed so a bare function call
    # works — the digit + operator checks below, and the real
    # evaluation in the caller, are what keep ordinary chat out.
    if candidate == stripped and not _SUM_CHARS_RE.match(candidate):
        return None
    # Close an opened "square root of (..." — the word form opens
    # a bracket that plain words never close.
    for pattern, replacement in _WORD_OPS:
        candidate = pattern.sub(replacement, candidate)
    candidate = candidate.strip().rstrip("?.!").strip()
    if candidate.count("sqrt(") > candidate.count(")"):
        candidate += ")" * (candidate.count("sqrt(")
                            - candidate.count(")"))
    if not candidate or not _SUM_CHARS_RE.match(candidate):
        return None
    if not re.search(r"\d", candidate):
        return None
    if not re.search(r"[+\-*/%^()]", candidate):
        return None
    return candidate


def is_calculator_question(text: str) -> bool:
    """True when the turn is a sum the calculator should answer.
    The expression must actually evaluate — \"what is love\" is
    not a sum, and it falls through to ordinary chat."""
    expr = extract_expression(text)
    if expr is None:
        return False
    return evaluate(expr).get("ok", False)


def try_answer(text: str):
    """Answer a calculator turn, or return None when the turn is
    not a sum. The one call the chat-turn branches use."""
    expr = extract_expression(text)
    if expr is None:
        return None
    result = evaluate(expr)
    if not result.get("ok"):
        return None
    return format_result(result)


def parse_calculator_command(text: str) -> dict:
    """Parse one calculator command into a result dict, or
    {"ok": False, "error": ...} with the help text when the text
    is not a sum. Never raises on user input; never guesses."""
    if not text or not text.strip():
        return _fail("Say what to work out — " + _COMMAND_HELP)
    expr = extract_expression(text)
    if expr is None:
        return _fail("I did not recognise that sum. " + _COMMAND_HELP)
    return evaluate(expr)


_COMMAND_HELP = (
    "I can work out any sum with real code, exactly:\n"
    "  calc 2 + 3 * 4 — arithmetic, brackets, powers (2**10)\n"
    "  calc (100 - 25) / 3 — decimals stay exact: 0.1 + 0.2 is 0.3\n"
    "  calc sqrt(16) — also sin, cos, tan, log, log10, exp,\n"
    "    floor, ceil, round, min, max, pow, factorial, abs\n"
    "  calc pi * 5**2 — pi, e and tau are known\n"
    "  what is 12 * 8? — ask in plain words, or just type the sum\n"
    "It only ever does maths — it never runs code, and anything\n"
    "that is not a sum is refused, never guessed at.")


def command_help() -> str:
    """Plain list of the sums this module can do."""
    return _COMMAND_HELP


def format_result(result: dict) -> str:
    """Format a calculator result in plain language — the one
    function the CLI, GUI and chat turns call. An error result
    formats as its plain error line."""
    if not result.get("ok"):
        return result.get("error", "I could not work that out.")
    return "%s = %s" % (result.get("expression", "?"),
                        fmt_value(result.get("value")))
