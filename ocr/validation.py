"""Hľadanie a validácia slovenských identifikátorov (IČO, IBAN) v texte."""
import re


def is_valid_ico(ico: str) -> bool:
    ico = re.sub(r"\s", "", ico)
    if not re.fullmatch(r"\d{8}", ico):
        return False
    s = sum(int(ico[i]) * (8 - i) for i in range(7))
    return (11 - s % 11) % 10 == int(ico[7])


def is_valid_iban(iban: str) -> bool:
    iban = re.sub(r"\s", "", iban).upper()
    if not re.fullmatch(r"SK\d{22}", iban):
        return False
    rearranged = iban[4:] + iban[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


_ICO_RE = re.compile(r"IČO\s*[:.]?\s*((?:\d\s?){6,8})")
_IBAN_RE = re.compile(r"\bSK\s?\d{2}(?:\s?\d{4}){5}\b")


def find_identifiers(text: str) -> list[dict]:
    found = []
    for m in _ICO_RE.finditer(text):
        value = re.sub(r"\s", "", m.group(1)).zfill(8)
        found.append({"type": "ICO", "value": value, "valid": is_valid_ico(value)})
    for m in _IBAN_RE.finditer(text):
        value = re.sub(r"\s", "", m.group(0))
        found.append({"type": "IBAN", "value": value, "valid": is_valid_iban(value)})
    return found
