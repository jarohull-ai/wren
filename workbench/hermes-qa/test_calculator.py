"""Tests for calculator arithmetic helpers."""

import pytest

from calculator import add, divide, format_result, subtract


@pytest.mark.parametrize(
    "a, b, expected",
    [
        (1, 2, 3),
        (5, -3, 2),
        (-4, -6, -10),
        (0, 0, 0),
        (0, 7, 7),
        (-7, 0, -7),
        (0.5, 0.25, 0.75),
    ],
)
def test_add(a, b, expected):
    assert add(a, b) == expected


@pytest.mark.parametrize(
    "a, b, expected",
    [
        (5, 3, 2),
        (-3, -6, 3),
        (0, 0, 0),
        (7, 0, 7),
        (0, 7, -7),
        (-2.5, 1.5, -4.0),
    ],
)
def test_subtract(a, b, expected):
    assert subtract(a, b) == expected


@pytest.mark.parametrize(
    "a, b, expected",
    [
        (10, 2, 5.0),
        (7, 2, 3.5),
        (-10, 2, -5.0),
        (10, -2, -5.0),
        (-10, -2, 5.0),
        (-7, 2, -3.5),
        (0, 5, 0.0),
        (5.0, 2, 2.5),
    ],
)
def test_divide(a, b, expected):
    assert divide(a, b) == expected


@pytest.mark.parametrize("a", [0, 1, -1, 7, -7, 2.5])
def test_divide_by_zero_raises(a):
    with pytest.raises(ValueError, match="division by zero"):
        divide(a, 0)


@pytest.mark.parametrize("zero", [0.0, -0.0])
def test_divide_by_zero_float_raises(zero):
    # -0.0 and 0.0 are both zero and must be rejected like integer zero.
    with pytest.raises(ValueError, match="division by zero"):
        divide(1, zero)


@pytest.mark.parametrize(
    "value, expected",
    [
        (0, "0"),
        (1, "1"),
        (42, "42"),
        (-1, "-1"),
        (-100, "-100"),
    ],
)
def test_format_result_integers(value, expected):
    assert format_result(value) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        (0.0, "0.0"),
        (-0.0, "-0.0"),
        (3.5, "3.5"),
        (-3.5, "-3.5"),
        (0.1 + 0.2, "0.30000000000000004"),
        (1e21, "1e+21"),
        (1e-7, "1e-07"),
    ],
)
def test_format_result_floats(value, expected):
    assert format_result(value) == expected


@pytest.mark.parametrize("value", [0, -1, 7, 2.5, -2.5, 0.0, -0.0])
def test_format_result_round_trips_to_same_number(value):
    # The string must be parseable back into an equal number, not just
    # printable, so the helper stays useful for downstream output.
    assert float(format_result(value)) == value


def test_format_result_nan_and_inf():
    assert format_result(float("nan")) == "nan"
    assert format_result(float("inf")) == "inf"
    assert format_result(float("-inf")) == "-inf"


def test_format_result_integrates_with_divide():
    assert format_result(divide(10, 4)) == "2.5"
    assert format_result(divide(-7, 2)) == "-3.5"


@pytest.mark.parametrize("value", [True, False, "1", None, [1]])
def test_format_result_rejects_non_numbers(value):
    with pytest.raises(TypeError, match="expects an int or float"):
        format_result(value)
