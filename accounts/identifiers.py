import re

from django.core.exceptions import ValidationError


def validate_contact_number(value):
    """Validate new contact input; canonical login identifiers remain separate."""
    if not re.fullmatch(r"[0-9]{10}", value or ""):
        raise ValidationError("Enter a 10-digit phone number, without spaces or a country code.")
    return value


def contact_number_for_display(value):
    """Show legacy Indian contacts as local numbers without rewriting stored data."""
    compact = re.sub(r"[\s()-]", "", value or "")
    if re.fullmatch(r"(?:\+91|91|0091)[0-9]{10}", compact):
        return compact[-10:]
    if re.fullmatch(r"[0-9]{10}", compact):
        return compact
    return value or ""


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
