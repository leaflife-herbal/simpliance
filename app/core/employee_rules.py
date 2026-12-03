"""Aadhaar / PAN validation and age rules (EPS stops at 58)."""
import re
from datetime import date

_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
      [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
      [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
      [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
      [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
      [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def verhoeff_ok(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def clean_aadhaar(v):
    return re.sub(r"\D", "", str(v or ""))


def aadhaar_problem(v):
    n = clean_aadhaar(v)
    if len(n) != 12:
        return "Aadhaar number must have 12 digits"
    if n[0] in "01":
        return "Aadhaar number cannot start with 0 or 1"
    if not verhoeff_ok(n):
        return "Aadhaar number is not valid (check the digits)"
    return None


def mask_aadhaar(v):
    n = clean_aadhaar(v)
    return f"XXXX XXXX {n[-4:]}" if len(n) == 12 else ("" if not n else "XXXX")


def clean_pan(v):
    return re.sub(r"\s", "", str(v or "")).upper()


def pan_problem(v):
    return None if re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", clean_pan(v)) else "PAN must look like ABCDE1234F"


def age_on(dob: date, on: date) -> int:
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def eps_applicable(dob, flag, on: date, limit=58) -> bool:
    """flag: 'Yes' / 'No' / 'Auto (by age 58)' / None. Auto: EPS applies while the member is below the age limit
    on the last day of the salary month; with no date of birth it is assumed to apply."""
    if flag == "Yes":
        return True
    if flag == "No":
        return False
    if not dob:
        return True
    return age_on(dob, on) < limit


def birthday(dob: date, years: int) -> date:
    try:
        return date(dob.year + years, dob.month, dob.day)
    except ValueError:               # 29 February
        return date(dob.year + years, 3, 1)


def turning(emps, today: date, months=6, years=58):
    """Employees reaching `years` within the next `months` months: [(emp, date)] sorted by date."""
    end_m = today.month - 1 + months
    end = date(today.year + end_m // 12, end_m % 12 + 1, 1)      # first day after the window
    out = []
    for e in emps:
        if not e.get("date_of_birth"):
            continue
        b = birthday(e["date_of_birth"], years)
        if today <= b < end:
            out.append((e, b))
    return sorted(out, key=lambda x: x[1])


def already_over(emps, today: date, years=58) -> int:
    return sum(1 for e in emps if e.get("date_of_birth") and age_on(e["date_of_birth"], today) >= years)
