"""Caller identity is application configuration or verified token context, never tool input."""

from dataclasses import dataclass
import re


class ToolFailure(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class Principal:
    id: str
    role: str

    def __post_init__(self):
        if self.role not in {"customer", "claims_executive", "claims_manager"}:
            raise ValueError("Unsupported caller role")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", self.id):
            raise ValueError("Invalid caller ID")


def redact(value, principal: Principal):
    """Mask contacts and full Aadhaar-like IDs, including in evidence/free text."""
    if principal.role == "claims_manager":
        return value
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key.lower() in {"phone", "mobile", "aadhaar", "aadhaar_number", "email"} and item:
                result[key] = "****" + str(item)[-4:]
            else:
                result[key] = redact(item, principal)
        return result
    if isinstance(value, list):
        return [redact(v, principal) for v in value]
    if not isinstance(value, str):
        return value
    value = re.sub(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        lambda m: "****" + m.group()[-4:], value,
    )
    # Restrict matches to contiguous phone/ID groups, not dates or claim identifiers.
    value = re.sub(r"(?<![\w-])(?:\+91[ -]?)?(?:\d[ -]?){9,11}\d(?![\w-])",
                   lambda m: "********" + re.sub(r"\D", "", m.group())[-4:], value)
    return value
