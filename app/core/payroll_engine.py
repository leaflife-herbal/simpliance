"""Salary calculation. All money is computed with Decimal and rounded to whole rupees
(ROUND_HALF_UP) per component. ESI contributions are rounded UP to the next rupee, as ESIC requires.

Stated assumptions
------------------
MONTHLY employees
  LOP days    = Absent days + 0.5 x Half days          (weekly offs and paid leave are paid)
  Paid days   = max(0, min(Divisor, Days employed in month) - LOP)
  Each component earned = monthly rate x Paid days / Divisor
  Divisor = calendar days of the month, or fixed 30 / 26 as set on the company.
DAILY employees
  Each component earned = daily rate x (Present days + Paid leave + Paid holidays); weekly offs are unpaid.
Overtime (Sec. 59): hours x ordinary hourly rate x 2, where the ordinary rate is
  (basic + DA + HRA + other allowance) / (Divisor x normal hours)  [daily: / normal hours].
Provident Fund: employee 12% of (earned basic + DA), limited to the wage ceiling unless the company
  pays on actual wages. Employer 12% is shown for information.
ESI: applies if the employee is flagged, and fixed monthly gross <= threshold (Rs.21,000 default).
  ESI wages exclude overtime. Employee 0.75%, employer 3.25%, rounded up.
  (The ESIC 'contribution period' rule that keeps an employee covered after crossing the threshold
  mid-period is not modelled - untick 'ESI applicable' / adjust manually if that applies.)
Professional Tax: looked up from the company's slab table against the month's gross; nil if no slabs.
"""
import re
from datetime import date
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP

from .employee_rules import eps_applicable
from .util import days_in_month

PF_RATE = D("0.12")
ESI_EE = D("0.0075")
ESI_ER = D("0.0325")


def r0(x) -> int:
    return int(D(x).quantize(D("1"), rounding=ROUND_HALF_UP))


def ceil0(x) -> int:
    return int(D(x).to_integral_value(rounding=ROUND_CEILING))


def dec(x) -> D:
    return D(str(x if x is not None else 0))


def parse_pt_slabs(text):
    """'from-to:amount' per line; 'to' may be '*' or blank for open-ended. Returns [(lo, hi|None, amt)]."""
    slabs = []
    for n, line in enumerate((text or "").splitlines(), 1):
        if not line.strip():
            continue
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?|\*)?\s*:\s*(\d+(?:\.\d+)?)\s*", line)
        if not m:
            raise ValueError(f"Professional Tax slab line {n} is not in the form from-to:amount")
        lo, hi, amt = D(m.group(1)), (None if m.group(2) in (None, "*") else D(m.group(2))), D(m.group(3))
        if hi is not None and hi < lo:
            raise ValueError(f"Professional Tax slab line {n}: 'to' is below 'from'")
        slabs.append((lo, hi, amt))
    return slabs


def pt_for(slabs, gross):
    for lo, hi, amt in slabs:
        if gross >= lo and (hi is None or gross <= hi):
            return r0(amt)
    return 0


SYSTEM_DEDUCTIONS = ("PF", "ESI", "PT", "LWF")
LWF_MODES = ["Automatic (by number of employees)", "Always", "Never"]


def _h(code, name, kind, calc="AMOUNT", base="BASIC", nature="FIXED", pf=False, esi=False, sort=0):
    return dict(code=code, name=name, kind=kind, calc=calc, pct_base=base, nature=nature, applicable=True,
                in_pf=pf, in_esi=esi, is_system=True, sort=sort)


DEFAULT_HEADS = [
    _h("BASIC", "Basic", "EARNING", pf=True, esi=True, sort=10),
    _h("DA", "Dearness allowance", "EARNING", pf=True, esi=True, sort=20),
    _h("HRA", "House rent allowance", "EARNING", esi=True, sort=30),
    _h("OTHER", "Other allowance", "EARNING", esi=True, sort=40),
    _h("PF", "Provident Fund", "DEDUCTION", sort=110),
    _h("ESI", "ESI", "DEDUCTION", sort=120),
    _h("PT", "Professional Tax", "DEDUCTION", sort=130),
    _h("LWF", "Labour Welfare Fund", "DEDUCTION", sort=140),
    _h("ADV", "Advance", "DEDUCTION", nature="VARIABLE", sort=210),
    _h("ODED", "Other deduction", "DEDUCTION", nature="VARIABLE", sort=220),
]


def _co(company, key, default):
    try:
        v = company[key]
    except (KeyError, TypeError):
        v = None
    return default if v is None else v


def settings_for(company, headcount=None):
    """Company row/dict -> calculation settings. headcount: active employees (for the automatic LWF rule)."""
    mode = _co(company, "lwf_mode", LWF_MODES[0])
    lwf_on = mode == "Always" or (mode == LWF_MODES[0] and headcount is not None
                                  and headcount >= int(_co(company, "lwf_min_employees", 20)))
    return {"divisor_mode": company["wage_divisor"], "hours_per_day": dec(company["hours_per_day"]),
            "pf_ceiling": dec(company["pf_wage_ceiling"]), "pf_on_actual": bool(company["pf_on_actual"]),
            "esi_threshold": dec(company["esi_threshold"]), "pt_slabs": parse_pt_slabs(company["pt_slabs"]),
            "ee_rate": dec(_co(company, "epf_ee_rate", 12)), "eps_rate": dec(_co(company, "eps_rate", "8.33")),
            "epf_er_rate": dec(_co(company, "epf_er_rate", "3.67")), "eps_cap": dec(_co(company, "eps_wage_cap", 15000)),
            "edli_rate": dec(_co(company, "edli_rate", "0.5")), "edli_cap": dec(_co(company, "edli_wage_cap", 15000)),
            "eps_age": int(_co(company, "eps_age_limit", 58)),
            "lwf_on": lwf_on, "lwf_ee": r0(dec(_co(company, "lwf_employee_amt", 5))),
            "lwf_er": r0(dec(_co(company, "lwf_employer_amt", 20)))}


def structure_heads(heads):
    """Heads that need a value on the employee master: fixed earnings, and custom fixed deductions."""
    return [h for h in sorted(heads, key=lambda h: h.get("sort", 0))
            if h["applicable"] and h["nature"] == "FIXED" and (h["kind"] == "EARNING" or h["code"] not in SYSTEM_DEDUCTIONS)]


def head_label(h):
    return f"{h['name']} ({'%' if h['calc'] == 'PERCENT' else 'Rs'})"


def fixed_rates(fixed_heads, struct):
    """Monthly (or daily) rate of every fixed earning head. Percentage heads work on Basic or Basic + DA."""
    rates = {}
    for h in fixed_heads:
        if h["calc"] == "AMOUNT":
            rates[h["code"]] = dec(struct.get(h["code"]))
    for base in ("BASIC", "BASIC_DA"):
        for h in fixed_heads:
            if h["calc"] == "PERCENT" and (h.get("pct_base") or "BASIC") == base:
                b = rates.get("BASIC", D(0)) + (rates.get("DA", D(0)) if base == "BASIC_DA" else D(0))
                rates[h["code"]] = b * dec(struct.get(h["code"])) / D(100)
    return rates


def compute_line_v2(emp, heads, summ, inp, st, year, month):
    """One employee's month, driven by the company's allowance / deduction masters.
    emp: salary_type, pf/esi/pt/lwf_applicable, date_of_birth, eps_applicable, struct {head code: value}.
    heads: master rows (dicts). inp: {'ot_hours': .., 'vars': {head code: amount}} for variable heads."""
    dim = days_in_month(year, month)
    divisor = {"Calendar days": dim, "30 days": 30, "26 days": 26}[st["divisor_mode"]]
    hpd = st["hours_per_day"]
    struct, var_in = emp.get("struct") or {}, inp.get("vars") or {}
    live = sorted((h for h in heads if h["applicable"]), key=lambda h: h.get("sort", 0))
    earn = [h for h in live if h["kind"] == "EARNING"]
    fixed = [h for h in earn if h["nature"] == "FIXED"]
    rates = fixed_rates(fixed, struct)
    rate_sum = sum(rates.values(), D(0))
    present, lop = dec(summ["present"]), dec(summ["absent"])
    pl, ph, ne = dec(summ["paid_leave"]), dec(summ.get("paid_holiday", 0)), summ["not_employed"]
    monthly = emp["salary_type"] == "MONTHLY"
    if monthly:
        paid_days = max(D(0), min(D(divisor), dec(dim - ne)) - lop)
        factor = paid_days / D(divisor)
        hourly = rate_sum / (D(divisor) * hpd)
        prorate = lambda rate: r0(rate * factor)
    else:
        paid_days = present + pl + ph
        hourly = rate_sum / hpd
        prorate = lambda rate: r0(rate * paid_days)
    earnings = []
    for h in earn:
        amt = prorate(rates[h["code"]]) if h["nature"] == "FIXED" else r0(dec(var_in.get(h["code"])))
        earnings.append({"code": h["code"], "name": h["name"], "amount": amt, "in_pf": h["in_pf"], "in_esi": h["in_esi"]})
    amount_of = {e["code"]: e["amount"] for e in earnings}
    ot_hours = dec(inp.get("ot_hours"))
    ot_amount = r0(ot_hours * hourly * 2)
    earned_total = sum(e["amount"] for e in earnings)
    gross = earned_total + ot_amount
    pf_wages = sum(e["amount"] for e in earnings if e["in_pf"])
    esi_wages = sum(e["amount"] for e in earnings if e["in_esi"])
    esi_fixed = sum((rates[h["code"]] for h in fixed if h["in_esi"]), D(0)) * (1 if monthly else 26)

    on = {h["code"] for h in live if h["kind"] == "DEDUCTION"}
    def sys_on(code):
        return code in on or not any(h["code"] == code for h in heads)

    month_end = date(year, month, dim)
    pf_ee = er_total = eps_er = epf_er = edli_er = 0
    pf_base = eps_wages = edli_wages = 0
    eps_app = False
    if emp.get("pf_applicable", True) and sys_on("PF"):
        pf_base = D(pf_wages) if st["pf_on_actual"] else min(D(pf_wages), st["pf_ceiling"])
        pf_ee = r0(pf_base * st.get("ee_rate", D(12)) / 100)
        er_total = r0(pf_base * (st.get("epf_er_rate", D("3.67")) + st.get("eps_rate", D("8.33"))) / 100)
        eps_app = eps_applicable(emp.get("date_of_birth"), emp.get("eps_applicable"), month_end, st.get("eps_age", 58))
        eps_wages = int(min(pf_base, st.get("eps_cap", D(15000)))) if eps_app else 0
        eps_er = r0(D(eps_wages) * st.get("eps_rate", D("8.33")) / 100)
        epf_er = er_total - eps_er           # when EPS does not apply the full employer share goes to EPF
        edli_wages = int(min(pf_base, st.get("edli_cap", D(15000))))
        edli_er = r0(D(edli_wages) * st.get("edli_rate", D("0.5")) / 100)
    esi_ok = bool(emp.get("esi_applicable", True)) and sys_on("ESI") and esi_fixed <= st["esi_threshold"] and esi_wages > 0
    esi_ee = ceil0(D(esi_wages) * ESI_EE) if esi_ok else 0
    esi_er = ceil0(D(esi_wages) * ESI_ER) if esi_ok else 0
    pt = pt_for(st["pt_slabs"], D(gross)) if emp.get("pt_applicable", True) and sys_on("PT") and gross > 0 else 0
    lwf_ok = st.get("lwf_on") and emp.get("lwf_applicable", True) and sys_on("LWF") and paid_days > 0
    lwf_ee, lwf_er = (st["lwf_ee"], st["lwf_er"]) if lwf_ok else (0, 0)

    deductions = []
    for h in live:
        if h["kind"] != "DEDUCTION":
            continue
        code = h["code"]
        if code in SYSTEM_DEDUCTIONS:
            amt = {"PF": pf_ee, "ESI": esi_ee, "PT": pt, "LWF": lwf_ee}[code]
        elif h["nature"] == "VARIABLE":
            amt = r0(dec(var_in.get(code)))
        elif h["calc"] == "PERCENT":
            base = {"BASIC": amount_of.get("BASIC", 0), "BASIC_DA": amount_of.get("BASIC", 0) + amount_of.get("DA", 0),
                    "GROSS": gross}.get(h.get("pct_base") or "BASIC", 0)
            amt = r0(D(base) * dec(struct.get(code)) / 100)
        else:
            amt = r0(dec(struct.get(code)))
        deductions.append({"code": code, "name": h["name"], "amount": amt})
    ded_of = {d["code"]: d["amount"] for d in deductions}
    total_ded = sum(ded_of.values())
    net = gross - total_ded
    return {
        "days_in_month": dim, "divisor": divisor,
        "present_days": float(summ["present"]), "paid_leave": float(summ["paid_leave"]),
        "weekly_offs": float(summ["weekly_off"] + summ.get("paid_holiday", 0)), "absent_days": float(summ["absent"]),
        "paid_days": float(paid_days), "ot_hours": float(ot_hours),
        "rate_basic": float(rates.get("BASIC", 0)), "rate_da": float(rates.get("DA", 0)),
        "rate_hra": float(rates.get("HRA", 0)), "rate_other": float(rates.get("OTHER", 0)),
        "earned_basic": amount_of.get("BASIC", 0), "earned_da": amount_of.get("DA", 0),
        "earned_hra": amount_of.get("HRA", 0), "earned_other": amount_of.get("OTHER", 0),
        "ot_amount": ot_amount, "gross": gross,
        "pf_employee": pf_ee, "esi_employee": esi_ee, "prof_tax": pt, "lwf_employee": lwf_ee,
        "advance": ded_of.get("ADV", 0), "other_deduction": ded_of.get("ODED", 0),
        "total_deductions": total_ded, "net_pay": net,
        "pf_employer": er_total, "eps_employer": eps_er, "epf_employer": epf_er, "edli_employer": edli_er,
        "esi_employer": esi_er, "lwf_employer": lwf_er,
        "pf_wages": pf_wages, "epf_wages": int(pf_base), "eps_wages": eps_wages, "edli_wages": edli_wages,
        "esi_wages": esi_wages, "eps_applicable": bool(eps_app),
        "earnings_json": [{"code": e["code"], "name": e["name"], "amount": e["amount"]} for e in earnings],
        "deductions_json": [d for d in deductions if d["amount"]],
        "warning": "Deductions exceed earnings - net pay is negative" if net < 0 else None,
    }


def compute_line(emp, summ, inp, st, year, month):
    """Compatibility wrapper: the four classic heads (Basic, DA, HRA, Other) held on the employee row."""
    e = dict(emp)
    e["struct"] = {"BASIC": emp.get("basic"), "DA": emp.get("da"), "HRA": emp.get("hra"), "OTHER": emp.get("other_allowance")}
    return compute_line_v2(e, DEFAULT_HEADS, summ, {"ot_hours": inp.get("ot_hours", 0), "vars": {
        "ADV": inp.get("advance", 0), "ODED": inp.get("other_deduction", 0)}}, st, year, month)


LINE_COLS = ["days_in_month", "divisor", "present_days", "paid_leave", "weekly_offs", "absent_days", "paid_days",
             "ot_hours", "rate_basic", "rate_da", "rate_hra", "rate_other", "earned_basic", "earned_da",
             "earned_hra", "earned_other", "ot_amount", "gross", "pf_employee", "esi_employee", "prof_tax",
             "advance", "other_deduction", "total_deductions", "net_pay", "pf_employer", "esi_employer", "warning",
             "lwf_employee", "lwf_employer", "eps_employer", "epf_employer", "edli_employer", "pf_wages", "epf_wages",
             "eps_wages", "edli_wages", "esi_wages", "eps_applicable", "earnings_json", "deductions_json"]
