"""Allowance / deduction masters, salary structure from heads, PF rates and challan:  python -m unittest tests.test_phase2"""
import copy
import unittest
from datetime import date

from app.core import payroll_engine as pe, statutory
from app.core.payroll_engine import DEFAULT_HEADS, fixed_rates, structure_heads

FULL = {"present": 27, "absent": 0, "weekly_off": 4, "paid_leave": 0, "not_employed": 0}
CO = dict(wage_divisor="Calendar days", hours_per_day=8, pf_wage_ceiling=15000, pf_on_actual=False, esi_threshold=21000, pt_slabs=None)
ST = pe.settings_for(CO, headcount=5)


def heads(**changes):
    hs = copy.deepcopy(DEFAULT_HEADS)
    for h in hs:
        h.update(changes.get(h["code"], {}))
    return hs


def custom(code, name, kind="EARNING", **kw):
    h = dict(code=code, name=name, kind=kind, calc="AMOUNT", pct_base="BASIC", nature="FIXED", applicable=True, in_pf=False,
             in_esi=False, is_system=False, sort=50 if kind == "EARNING" else 300)
    h.update(kw)
    return h


def emp(struct, **kw):
    d = dict(salary_type="MONTHLY", pf_applicable=True, esi_applicable=False, pt_applicable=False, date_of_birth=date(1990, 1, 1),
             eps_applicable="Auto (by age 58)", struct=struct)
    d.update(kw)
    return d


def run(e, hs, inp=None, st=ST, summ=FULL):
    return pe.compute_line_v2(e, hs, summ, inp or {"ot_hours": 0, "vars": {}}, st, 2026, 10)


class Phase2(unittest.TestCase):
    def test_percentage_allowances_and_ordering(self):
        hs = heads(DA={"calc": "PERCENT", "pct_base": "BASIC"}, HRA={"calc": "PERCENT", "pct_base": "BASIC_DA"})
        r = fixed_rates([h for h in hs if h["kind"] == "EARNING"], {"BASIC": 10000, "DA": 20, "HRA": 10})
        self.assertEqual((float(r["BASIC"]), float(r["DA"]), float(r["HRA"])), (10000, 2000, 1200))   # HRA 10% of Basic + DA
        l = run(emp({"BASIC": 10000, "DA": 20, "HRA": 10, "OTHER": 0}), hs)
        self.assertEqual((l["earned_basic"], l["earned_da"], l["earned_hra"], l["gross"]), (10000, 2000, 1200, 13200))
        self.assertEqual(l["pf_wages"], 12000)                      # HRA is not in PF wages by default
        self.assertEqual([e["code"] for e in l["earnings_json"]], ["BASIC", "DA", "HRA", "OTHER"])

    def test_variable_allowance_not_prorated_and_flags(self):
        hs = heads() + [custom("CONV", "Conveyance", nature="VARIABLE", in_esi=True), custom("INC", "Incentive", in_pf=True)]
        e = emp({"BASIC": 10000, "DA": 0, "HRA": 0, "OTHER": 0, "INC": 500})
        absent3 = {"present": 24, "absent": 3, "weekly_off": 4, "paid_leave": 0, "not_employed": 0}
        l = run(e, hs, {"ot_hours": 0, "vars": {"CONV": 800}}, summ=absent3)
        by = {x["code"]: x["amount"] for x in l["earnings_json"]}
        self.assertEqual(by["CONV"], 800)                           # typed amount is paid in full
        self.assertEqual(by["BASIC"], 9032)                         # 10000 x 28/31
        self.assertEqual(by["INC"], 452)                            # fixed allowance is prorated like Basic
        self.assertEqual(l["pf_wages"], 9032 + 452)                 # Incentive is marked as part of PF wages
        self.assertEqual(l["gross"], 9032 + 452 + 800)

    def test_not_applicable_heads_and_custom_deductions(self):
        hs = heads(HRA={"applicable": False}, PT={"applicable": False}) + [
            custom("CANTEEN", "Canteen", "DEDUCTION"), custom("UNION", "Union fee", "DEDUCTION", calc="PERCENT", pct_base="BASIC"),
            custom("FINE", "Fine", "DEDUCTION", nature="VARIABLE")]
        e = emp({"BASIC": 10000, "DA": 2000, "HRA": 9999, "OTHER": 0, "CANTEEN": 300, "UNION": 2}, pt_applicable=True)
        l = run(e, hs, {"ot_hours": 0, "vars": {"FINE": 50}}, st=pe.settings_for({**CO, "pt_slabs": "0-*:200"}, 5))
        self.assertNotIn("HRA", [x["code"] for x in l["earnings_json"]])                   # head switched off
        self.assertEqual(l["gross"], 12000)
        d = {x["code"]: x["amount"] for x in l["deductions_json"]}
        self.assertEqual((d["CANTEEN"], d["UNION"], d["FINE"], d["PF"]), (300, 200, 50, 1440))   # union fee = 2% of Basic
        self.assertNotIn("PT", d)                                                          # Professional Tax switched off
        self.assertEqual(l["total_deductions"], 300 + 200 + 50 + 1440)
        self.assertEqual(l["net_pay"], 12000 - 1990)

    def test_pf_rates_split_and_accounts(self):
        co = {**CO, "epf_er_rate": "3.67", "eps_rate": "8.33", "edli_rate": "0.5", "epf_ee_rate": 12}
        l = run(emp({"BASIC": 30000, "DA": 5000, "HRA": 0, "OTHER": 0}), heads(), st=pe.settings_for(co, 5))
        self.assertEqual((l["epf_wages"], l["eps_wages"], l["edli_wages"]), (15000, 15000, 15000))
        self.assertEqual((l["pf_employee"], l["eps_employer"], l["epf_employer"], l["edli_employer"]), (1800, 1250, 550, 75))
        lo = run(emp({"BASIC": 10000, "DA": 0, "HRA": 0, "OTHER": 0}), heads(),
                 st=pe.settings_for({**co, "eps_rate": "10", "epf_er_rate": "2"}, 5))
        self.assertEqual((lo["eps_employer"], lo["epf_employer"]), (1000, 200))             # rates are company settings

    def test_pf_challan_summary(self):
        lines = []
        for i, basic in enumerate((10000, 30000), 1):
            l = run(emp({"BASIC": basic, "DA": 0, "HRA": 0, "OTHER": 0}), heads())
            l.update(employee_id=i, emp_code=f"E{i}", emp_name=f"W{i}")
            lines.append(l)
        rows, total, members = statutory.pf_challan(lines, {"admin_rate": 0.5, "admin_min": 500, "edli_admin_rate": 0})
        by = {(r[0], r[1]): r[4] for r in rows}
        self.assertEqual(members, 2)
        self.assertEqual(by[("A/c 1", "Provident Fund - employee share")], 1200 + 1800)
        self.assertEqual(by[("A/c 1", "Provident Fund - employer share (EPF)")], (1200 - 833) + 550)
        self.assertEqual(by[("A/c 10", "Family Pension (EPS) - employer")], 833 + 1250)
        self.assertEqual(by[("A/c 2", "EPF administration charges")], 500)                  # 0.5% of 25,000 = 125 -> minimum 500
        self.assertEqual(by[("A/c 21", "Insurance fund (EDLI) - employer")], 50 + 75)
        self.assertEqual(total, sum(r[4] for r in rows))

    def test_structure_columns_follow_masters(self):
        hs = heads(HRA={"applicable": False}) + [custom("CONV", "Conveyance", nature="VARIABLE"), custom("INC", "Incentive")]
        self.assertEqual([h["code"] for h in structure_heads(hs)], ["BASIC", "DA", "OTHER", "INC"])


if __name__ == "__main__":
    unittest.main()
