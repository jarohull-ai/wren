"""Small arithmetic helpers."""

import math


def add(a, b):
    """Return the sum of a and b."""
    return a + b


def subtract(a, b):
    """Return the difference of a and b."""
    return a - b


def divide(a, b):
    """Return the quotient of a divided by b.

    Raises:
        ValueError: if b is zero.
    """
    if b == 0:
        raise ValueError("division by zero is not allowed")
    return a / b


def format_result(value):
    """Return a stable, human-readable string for a numeric result.

    Integers are printed as plain decimal (including negative values and
    zero). Floats use the shortest representation that round-trips to the
    same float, so whole floats keep a trailing ".0" and values such as
    0.1 + 0.2 are not rounded. NaN and infinities print as "nan", "inf",
    and "-inf".

    Raises:
        TypeError: if value is not an int or float (booleans are rejected
            even though bool is a subclass of int).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(
            f"format_result expects an int or float, got {type(value).__name__}"
        )
    if isinstance(value, int):
        return str(value)
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return str(value)
