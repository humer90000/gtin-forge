# GTIN / barcode validation and normalisation
from __future__ import annotations

import re
from dataclasses import dataclass

_SCI = re.compile(r"^\d+(?:\.\d+)?[eE][+-]?\d+$")
_FLOAT0 = re.compile(r"^(\d+)\.0+$")

# 3-digit GS1 prefix ranges -> issuing organisation (coarse, enough for diagnostics).
_PREFIXES = [
    (0, 139, "US/CA"), (300, 379, "FR"), (380, 380, "BG"), (383, 383, "SI"), (385, 385, "HR"),
    (387, 387, "BA"), (389, 389, "ME"), (400, 440, "DE"), (450, 459, "JP"), (460, 469, "RU"),
    (470, 470, "KG"), (471, 471, "TW"), (474, 474, "EE"), (475, 475, "LV"), (476, 476, "AZ"),
    (477, 477, "LT"), (478, 478, "UZ"), (479, 479, "LK"), (480, 480, "PH"), (481, 481, "BY"),
    (482, 482, "UA"), (483, 483, "TM"), (484, 484, "MD"), (485, 485, "AM"), (486, 486, "GE"),
    (487, 487, "KZ"), (488, 488, "TJ"), (489, 489, "HK"), (490, 499, "JP"), (500, 509, "GB"),
    (520, 521, "GR"), (528, 528, "LB"), (529, 529, "CY"), (530, 530, "AL"), (531, 531, "MK"),
    (535, 535, "MT"), (539, 539, "IE"), (540, 549, "BE/LU"), (560, 560, "PT"), (569, 569, "IS"),
    (570, 579, "DK"), (590, 590, "PL"), (594, 594, "RO"), (599, 599, "HU"), (600, 601, "ZA"),
    (608, 608, "BH"), (611, 611, "MA"), (619, 619, "TN"), (622, 622, "EG"), (625, 625, "JO"),
    (626, 626, "IR"), (628, 628, "SA"), (629, 629, "AE"), (640, 649, "FI"), (690, 699, "CN"),
    (700, 709, "NO"), (729, 729, "IL"), (730, 739, "SE"), (750, 750, "MX"), (754, 755, "CA"),
    (759, 759, "VE"), (760, 769, "CH"), (770, 771, "CO"), (773, 773, "UY"), (775, 775, "PE"),
    (777, 777, "BO"), (778, 779, "AR"), (780, 780, "CL"), (784, 784, "PY"), (786, 786, "EC"),
    (789, 790, "BR"), (800, 839, "IT"), (840, 849, "ES"), (850, 850, "CU"), (858, 858, "SK"),
    (859, 859, "CZ"), (860, 860, "RS"), (865, 865, "MN"), (868, 869, "TR"), (870, 879, "NL"),
    (880, 880, "KR"), (884, 884, "KH"), (885, 885, "TH"), (888, 888, "SG"), (890, 890, "IN"),
    (893, 893, "VN"), (896, 896, "PK"), (899, 899, "ID"), (900, 919, "AT"), (930, 939, "AU"),
    (940, 949, "NZ"), (950, 950, "GS1"), (955, 955, "MY"), (958, 958, "MO"),
    (977, 977, "ISSN"), (978, 979, "ISBN"),
]
# Prefix ranges that are never globally unique products (in-store / variable-measure / coupons).
_RESTRICTED = [(20, 29), (40, 49), (200, 299), (981, 984), (990, 999)]


def check_digit(body: str) -> int:
    # GS1 check digit for a digit string *without* its check digit
    total = 0
    for i, ch in enumerate(reversed(body)):
        total += int(ch) * (3 if i % 2 == 0 else 1)
    return (10 - total % 10) % 10


def checksum_ok(code: str) -> bool:
    return len(code) >= 2 and code.isdigit() and check_digit(code[:-1]) == int(code[-1])


@dataclass(frozen=True)
class Gtin:
    ok: bool
    raw: str
    value: str = ""        # canonical 14-digit key (zero padded)
    form: int = 0          # natural length: 8, 12, 13 or 14
    reason: str = ""       # why invalid / what was repaired
    restricted: bool = False
    country: str = ""

    @property
    def display(self) -> str:
        return self.value[-self.form:] if self.ok and self.form else self.raw

    @property
    def kind(self) -> str:
        return {8: "EAN-8", 12: "UPC-A", 13: "EAN-13", 14: "GTIN-14"}.get(self.form, "")


def country_of(code13: str) -> str:
    p = int(code13[:3])
    for lo, hi, name in _PREFIXES:
        if lo <= p <= hi:
            return name
    return ""


def is_restricted(code13: str) -> bool:
    p = int(code13[:3])
    return any(lo <= p <= hi for lo, hi in _RESTRICTED)


def parse(raw: object) -> Gtin:
    # normalise anything that looks like a barcode into a canonical :class:`Gtin`
    s = "" if raw is None else str(raw).strip()
    if not s:
        return Gtin(False, s, reason="empty")
    if _SCI.match(s):
        return Gtin(False, s, reason="excel_scientific")
    m = _FLOAT0.match(s)
    if m:
        s = m.group(1)
    s = re.sub(r"[\s\-'’`_]", "", s)
    if not s.isdigit():
        return Gtin(False, s, reason="non_numeric")
    if len(s) > 14:
        return Gtin(False, s, reason="too_long")
    repaired = ""
    candidates = [(len(s), s)] if len(s) in (8, 12, 13, 14) else []
    for target in (8, 12, 13, 14):  # leading zeros eaten by a spreadsheet
        if target > len(s):
            candidates.append((target, s.zfill(target)))
    for form, code in candidates:
        if checksum_ok(code):
            if form != len(s):
                repaired = "zero_padded"
            v = code.zfill(14)
            c13 = v[1:]
            return Gtin(True, s, value=v, form=form, reason=repaired,
                        restricted=is_restricted(c13), country=country_of(c13))
    return Gtin(False, s, reason="bad_checksum" if len(s) in (8, 12, 13, 14) else "bad_length")
