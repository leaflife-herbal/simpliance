"""Render the new pages with sample data (no web framework needed):  python -m unittest tests.test_phase2_templates"""
import datetime
import unittest
from types import SimpleNamespace as NS

from jinja2 import Environment, FileSystemLoader

from app.core import i18n
from app.core.payroll_engine import DEFAULT_HEADS, structure_heads
from app.core.specs import COMPANY_FIELDS, EMPLOYEE_FIELDS
from app.core.util import MONTHS, fmt_date, inr, num


class Templates(unittest.TestCase):
    def setUp(self):
        self.env = Environment(loader=FileSystemLoader("app/templates"), autoescape=True)
        self.env.filters.update(dmy=fmt_date, inr=inr, num=num)
        self.env.globals.update(APP_NAME="X", ROLE_LABELS={"ORG_ADMIN": "Org Admin", "OPERATOR": "Operator"}, MONTHS=MONTHS,
                                bi=i18n.bi, bi_day=i18n.bi_day, bi_head=i18n.bi_head, LANG_NAMES=i18n.LANG_NAMES)
        self.admin = NS(full_name="Owner", role="ORG_ADMIN", is_super=False, is_org_admin=True, can_manage=True,
                        can_view_salary=True, can_write_salary=False, must_change_password=False)
        self.op = NS(full_name="Op", role="OPERATOR", is_super=False, is_org_admin=False, can_manage=False,
                     can_view_salary=True, can_write_salary=True, must_change_password=False)
        self.co = NS(id=1, name="Acme", short_code="AC", city="Ludhiana", factory_licence_no="L1", is_active=True,
                     organisation_id=1)
        self.base = dict(csrf="t", flash=[["ok", "saved"]], errors=[])

    def r(self, name, **kw):
        return self.env.get_template(name).render(**{**self.base, **kw})

    def test_org_pages(self):
        org = NS(id=1, name="Sharma Group", max_companies=3, max_users=10, valid_until=datetime.date(2027, 6, 30))
        out = self.r("org/org_home.html", user=self.admin, org=org, companies=[self.co], active=1)
        self.assertIn("Allowances &amp; deductions", out)
        self.assertIn("1 of 3 company slot", out)
        hs = [NS(id=i, sort=h["sort"], name=h["name"], code=h["code"], kind=h["kind"], calc=h["calc"], pct_base=h["pct_base"],
                 nature=h["nature"], applicable=h["code"] != "HRA", in_pf=h["in_pf"], in_esi=h["in_esi"], is_system=True)
              for i, h in enumerate(DEFAULT_HEADS, 1)]
        out = self.r("org/org_heads.html", user=self.admin, company=self.co, earnings=[h for h in hs if h.kind == "EARNING"],
                     deductions=[h for h in hs if h.kind == "DEDUCTION"], others=[NS(id=2, name="Unit 2")])
        self.assertIn("Calculated by law", out)
        self.assertIn("Copy the masters", out)
        self.assertIn('class="off"', out)                                     # HRA marked not applicable is greyed
        v = dict(name="Conveyance", calc="AMOUNT", pct_base="BASIC", nature="VARIABLE", applicable=True, in_pf=False,
                 in_esi=True, sort="")
        for head, kind, locked, basic in ((None, "EARNING", False, False), (hs[4], "DEDUCTION", True, False), (hs[0], "EARNING", False, True)):
            out = self.r("org/org_head_form.html", user=self.admin, company=self.co, head=head, kind=kind, v=v, locked=locked,
                         is_basic=basic)
            self.assertIn("Applicable", out)
        self.assertIn("only its name", self.r("org/org_head_form.html", user=self.admin, company=self.co, head=hs[4],
                                              kind="DEDUCTION", v=v, locked=True, is_basic=False))

    def test_company_form_has_rate_fields(self):
        vals = {f.key: ("" if f.default is None else f.default) for f in COMPANY_FIELDS}
        out = self.r("admin/company_form.html", user=self.admin, fields=COMPANY_FIELDS, company=self.co, orgs=[NS(id=1, name="O")],
                     org_id=1, values=vals, base="/org/companies", back="/org")
        for text in ("Family Pension A/c 10", "Insurance fund A/c 21", "Admin charges A/c 2", "Labour Welfare Fund"):
            self.assertIn(text, out)
        self.assertIn('action="/org/companies/1"', out)

    def test_employee_and_monthly_pages(self):
        c = NS(company=self.co, can_edit=True, cid=1)
        hs = structure_heads(DEFAULT_HEADS)
        vals = {f.key: "" for f in EMPLOYEE_FIELDS}
        out = self.r("employee_form.html", user=self.op, c=c, emp=None, fields=EMPLOYEE_FIELDS, values=vals, warnings=[],
                     struct_heads=hs + [NS(**{**DEFAULT_HEADS[0], "code": "INC", "name": "Incentive", "calc": "PERCENT"})] if False else
                     [dict(h) for h in hs], struct={"BASIC": 12000})
        self.assertIn('name="struct_BASIC"', out)
        self.assertIn("Dearness allowance", out)
        self.assertIn("Aadhaar number", out)
        self.assertIn("Date of joining under EPF", out)
        self.assertIn("Family pension (EPS) applicable", out)
        vh = [dict(code="CONV", name="Conveyance", kind="EARNING"), dict(code="FINE", name="Fine", kind="DEDUCTION")]
        item = dict(employee_id=3, emp_code="E1", name="Ramesh", days_worked=26, ot_hours=0, vars={"CONV": 800, "FINE": 0}, remarks="")
        out = self.r("monthly.html", user=self.op, c=c, y=2026, m=10, items=[item], vheads=vh, have_att=False, run=None, final=False)
        self.assertIn('name="var_CONV_3"', out)
        self.assertIn("Fine (Rs.)", out)

    def test_user_form_offers_org_admin(self):
        out = self.r("admin/user_form.html", user=NS(full_name="S", role="SUPER_ADMIN", is_super=True, is_org_admin=False, can_manage=True,
                                                      can_view_salary=True, must_change_password=False),
                     target=None, orgs=[NS(id=1, name="O")], org_id=1, cos=[self.co], selected=set(), values={},
                     roles=[("ORG_ADMIN", "Organisation Admin"), ("OPERATOR", "Operator")])
        self.assertIn("Organisation Admin", out)
        self.assertIn("sees every company", out)

    def test_salary_page_links(self):
        c = NS(company=self.co, can_edit=True, cid=1)
        line = dict(emp_code="E1", emp_name="R", paid_days=31, gross=100, pf_employee=1, esi_employee=0, prof_tax=0, advance=0,
                    other_deduction=0, net_pay=99, warning=None, employee_id=1)
        out = self.r("salary.html", user=self.op, c=c, y=2026, m=10, lines=[line], run=NS(status="DRAFT"))
        self.assertIn("pfchallan.pdf", out)
        self.assertIn("lwf.xlsx", out)


if __name__ == "__main__":
    unittest.main()
