import re

from django.core.exceptions import ValidationError


def normalize_mobile_number(value):
    """Return a stable login representation without guessing foreign country codes."""
    compact = re.sub(r"[\s()-]", "", (value or "").strip())
    if compact.startswith("00"):
        compact = f"+{compact[2:]}"
    if compact.startswith("+"):
        digits = compact[1:]
    else:
        digits = compact
    if not digits.isascii() or not digits.isdigit():
        raise ValidationError("Enter a valid mobile number.")

    if len(digits) == 10 and digits[0] in "6789":
        return f"+91{digits}"
    if len(digits) == 12 and digits.startswith("91") and digits[2] in "6789":
        return f"+{digits}"
    if compact.startswith("+") and 7 <= len(digits) <= 15:
        return f"+{digits}"
    if 7 <= len(digits) <= 15:
        return digits
    raise ValidationError("Enter a valid mobile number.")
