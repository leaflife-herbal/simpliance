"""Date of joining under EPF/ESI, Aadhaar + PAN, EPS at age 58, Labour Welfare Fund:
python -m unittest tests.test_phase1"""
import unittest
from datetime import date

from app.core import payroll_engine as pe, statutory, validators
from app.core.employee_rules import aadhaar_problem, eps_applicable, mask_aadhaar, turning
from app.core.forms import clean_values
from app.core.slip import slip_rows
from app.core.specs import EMPLOYEE_FIELDS

FULL = {"present": 27, "absent": 0, "weekly_off": 4, "paid_leave": 0, "not_employed": 0}
INP = dict(ot_hours=0, advance=0, other_deduction=0)
CO = dict(wage_divisor="Calendar days", hours_per_day=8, pf_wage_ceiling=15000, pf_on_actual=False, esi_threshold=21000,
          pt_slabs=None)


def emp(dob=date(1990, 1, 1), **kw):
    d = dict(salary_type="MONTHLY", basic=10000, da=2000, hra=0, other_allowance=0, pf_applicable=True,
             esi_applicable=False, pt_applicable=False, date_of_birth=dob, eps_applicable="Auto (by age 58)")
    d.update(kw)
    return d


RAW = dict(emp_code="E1", name="Asha Devi", gender="Female", date_of_birth="1990-03-04", date_of_joining="2022-04-01",
           aadhaar_no="2345 6789 0124", pan_no="abcde1234f", shift_in="09:00", shift_out="18:00", weekly_off="Sunday",
           salary_type="MONTHLY", basic="12000", pf_applicable="1", esi_applicable="1", pt_applicable="1",
           lwf_applicable="1", is_active="1")


class Phase1(unittest.TestCase):
    def test_aadhaar_pan_required_and_checked(self):
        c, errs = clean_values(EMPLOYEE_FIELDS, {k: v for k, v in RAW.items() if k not in ("aadhaar_no", "pan_no")})
        self.assertEqual(sorted(errs), ["Aadhaar number (12 digits) is required", "PAN is required"])
        c, errs = clean_values(EMPLOYEE_FIELDS, RAW)
        self.assertEqual(errs, [])
        e, w = validators.employee(c, 1, None)
        self.assertEqual(e, [])
        self.assertEqual((c["aadhaar_no"], c["pan_no"]), ("234567890124", "ABCDE1234F"))      # spaces removed, upper case
        bad, _ = clean_values(EMPLOYEE_FIELDS, {**RAW, "aadhaar_no": "234567890125", "pan_no": "12345"})
        e, _ = validators.employee(bad, 1, None)
        self.assertEqual(len(e), 2)
        self.assertEqual(mask_aadhaar("234567890124"), "XXXX XXXX 0124")
        self.assertIsNotNone(aadhaar_problem("123456789012"))                                  # cannot start with 1

    def test_separate_joining_dates_for_epf_and_esi(self):
        c, _ = clean_values(EMPLOYEE_FIELDS, {**RAW, "doj_epf": "2021-01-15"})
        validators.employee(c, 1, None)
        self.assertEqual((str(c["doj_epf"]), str(c["doj_esi"])), ("2021-01-15", "2022-04-01"))   # ESI defaults to company DOJ
        c, _ = clean_values(EMPLOYEE_FIELDS, {**RAW, "doj_esi": "1980-01-01"})
        e, _ = validators.employee(c, 1, None)
        self.assertTrue(any("ESI" in x for x in e))                                             # before date of birth

    def test_eps_stops_at_58_and_full_employer_share_goes_to_pf(self):
        st = pe.settings_for(CO, headcount=5)
        young = pe.compute_line(emp(date(1990, 1, 1)), FULL, INP, st, 2026, 10)
        old = pe.compute_line(emp(date(1968, 5, 1)), FULL, INP, st, 2026, 10)                  # 58 on 1 May 2026
        self.assertEqual((young["eps_wages"], young["eps_employer"], young["epf_employer"]), (12000, 1000, 440))
        self.assertEqual((old["eps_wages"], old["eps_employer"], old["epf_employer"]), (0, 0, 1440))
        self.assertEqual((young["pf_employee"], old["pf_employee"]), (1440, 1440))             # employee share continues
        self.assertFalse(old["eps_applicable"])
        self.assertTrue(eps_applicable(date(1968, 5, 1), "Yes", date(2026, 10, 31)))           # manual override
        self.assertFalse(eps_applicable(date(1990, 1, 1), "No", date(2026, 10, 31)))
        ecr, _ = statutory.ecr_rows([{**old, "employee_id": 1, "emp_code": "E", "emp_name": "Old Man", "uan": "100257274743"}],
                                    {1: {}}, 15000, False)
        self.assertEqual(ecr[0][4:9], [0, 12000, 1440, 0, 1440])      # EPS wages 0, EDLI 12000, EPF 1440, EPS 0, diff 1440

    def test_dashboard_turning_58(self):
        staff = [dict(emp_code="A", date_of_birth=date(1968, 12, 15)), dict(emp_code="B", date_of_birth=date(1969, 8, 1)),
                 dict(emp_code="C", date_of_birth=date(1990, 1, 1))]
        t = turning(staff, date(2026, 11, 29), 6, 58)
        self.assertEqual([(e["emp_code"], str(d)) for e, d in t], [("A", "2026-12-15")])       # B turns 58 in Aug 2027

    def test_lwf_by_headcount_and_flags(self):
        l = pe.compute_line(emp(), FULL, INP, pe.settings_for(CO, headcount=20), 2026, 10)
        self.assertEqual((l["lwf_employee"], l["lwf_employer"]), (5, 20))
        self.assertEqual(l["net_pay"], l["gross"] - l["total_deductions"])
        self.assertEqual(l["total_deductions"], l["pf_employee"] + 5)
        self.assertEqual(pe.compute_line(emp(), FULL, INP, pe.settings_for(CO, headcount=19), 2026, 10)["lwf_employee"], 0)
        self.assertEqual(pe.compute_line(emp(lwf_applicable=False), FULL, INP, pe.settings_for(CO, 50), 2026, 10)["lwf_employee"], 0)
        self.assertEqual(pe.compute_line(emp(), FULL, INP, pe.settings_for({**CO, "lwf_mode": "Never"}, 50), 2026, 10)["lwf_employee"], 0)
        always = pe.settings_for({**CO, "lwf_mode": "Always", "lwf_employee_amt": 7, "lwf_employer_amt": 30}, 3)
        self.assertEqual(pe.compute_line(emp(), FULL, INP, always, 2026, 10)["lwf_employer"], 30)
        absent_all = {"present": 0, "absent": 31, "weekly_off": 0, "paid_leave": 0, "not_employed": 0}   # no pay at all this month
        self.assertEqual(pe.compute_line(emp(), absent_all, INP, pe.settings_for(CO, 50), 2026, 10)["lwf_employee"], 0)
        e_rows, d_rows = slip_rows(l)
        self.assertIn("Labour Welfare Fund", [n for _, n, _ in d_rows])
        l.update(employee_id=1, emp_code="E1", emp_name="X")
        self.assertEqual(statutory.lwf_rows([l], 2026, 10), [["E1", "X", l["paid_days"], 5, 20, 25]])


if __name__ == "__main__":
    unittest.main()
