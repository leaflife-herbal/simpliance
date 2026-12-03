"""Earnings / deductions rows of a salary line (works for new lines with head details and for older lines)."""


def line_earnings(l):
    """[(code, name, amount)] - the fixed and variable earning heads (overtime is separate: l['ot_amount'])."""
    if l.get("earnings_json"):
        return [(e["code"], e["name"], e["amount"]) for e in l["earnings_json"]]
    return [("BASIC", "Basic", l["earned_basic"]), ("DA", "Dearness allowance", l["earned_da"]),
            ("HRA", "House rent allowance", l["earned_hra"]), ("OTHER", "Other allowance", l["earned_other"])]


def line_deductions(l):
    """[(code, name, amount)] of deductions that are not zero (older lines list the classic five)."""
    if l.get("deductions_json") is not None:
        return [(d["code"], d["name"], d["amount"]) for d in l["deductions_json"]]
    return [("PF", "Provident Fund", l["pf_employee"]), ("ESI", "ESI", l["esi_employee"]),
            ("PT", "Professional Tax", l["prof_tax"]), ("ADV", "Advance", l["advance"]),
            ("ODED", "Other deduction", l["other_deduction"])]


def slip_rows(l):
    """Rows for a printed slip: earnings (with overtime when any) and deductions, as (code, name, amount)."""
    e = line_earnings(l)
    if l.get("ot_amount"):
        e = e + [("OT", "Overtime", l["ot_amount"])]
    return e, line_deductions(l)
