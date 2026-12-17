"""Compare observed editor values only within a supported display format."""
from decimal import Decimal
import re


NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
GROUPED_DECIMAL = re.compile(r"[+-]?[0-9]{1,3}(?:,[0-9]{3})+\.[0-9]+")
GROUPED_INTEGER = re.compile(r"[+-]?[0-9]{1,3}(?:,[0-9]{3})+")
DATE = re.compile(r"[0-9]{1,4}([./-])[0-9]{1,2}\1[0-9]{1,4}(?: [0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?)?")
DURATION = re.compile(r"([0-9]{1,8})h\s+([0-5]?[0-9])m", re.IGNORECASE)
# A grid cell shows a duration as hours and minutes: "01:30".
CLOCK_DURATION = re.compile(r"([0-9]{1,8}):([0-5][0-9])")


def equivalent(observed, expected, editor):
    if observed == expected:
        return True
    if not isinstance(observed, str) or not isinstance(expected, str):
        return False
    if editor in {"number", "qp-number-editor"} and GROUPED_DECIMAL.fullmatch(observed) and GROUPED_INTEGER.fullmatch(expected):
        # The display proves comma grouping with a point decimal, so a grouped integer request is unambiguous.
        expected = expected.replace(",", "")
    if editor in {"number", "qp-number-editor"} and NUMBER.fullmatch(expected):
        number = observed.replace(",", "") if GROUPED_DECIMAL.fullmatch(observed) else observed
        return bool(NUMBER.fullmatch(number) and Decimal(number) == Decimal(expected))
    if editor in {"date_time", "qp-datetime-edit", "qp-datetime-edit-utc", "date", "datetime-local"}:
        # A masked date editor shows "_" in place of an omitted leading digit: "_1/_1/2020".
        observed = re.sub(r"_(?=[0-9])", "", observed)
        if DATE.fullmatch(observed) and DATE.fullmatch(expected):
            return re.sub(r"[0-9]+", lambda match: str(int(match[0])), observed) == re.sub(
                r"[0-9]+", lambda match: str(int(match[0])), expected)
    if editor in {"qp-time-span", "duration"}:
        first, second = (DURATION.fullmatch(text) or CLOCK_DURATION.fullmatch(text) for text in (observed, expected))
        return bool(first and second and tuple(map(int, first.groups())) == tuple(map(int, second.groups())))
    return False
