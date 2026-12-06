"""Service tests on SQLite (CI):  APP_ENV=development python -m pytest tests -q"""
import os
os.environ.setdefault("APP_ENV", "development")
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import heads, hr, models, services
from app.db import Base
from tests.test_services import CO


def _aadhaar(code):
    """A valid (checksum-correct) Aadhaar number that differs for every employee code."""
    from app.core.employee_rules import verhoeff_ok
    n = sum(ord(ch) * (i + 1) for i, ch in enumerate(code)) % 1000
    base = "23456789" + f"{n:03d}"
    return next(base + str(d) for d in range(10) if verhoeff_ok(base + str(d)))


def emp(code, **kw):
    d = dict(emp_code=code, name="Worker " + code, gender="Male", date_of_birth="1990-01-01",
             date_of_joining="2020-01-01", shift_in="09:00", shift_out="18:00", weekly_off="Sunday",
             salary_type="MONTHLY", is_active="1", pf_applicable="1", esi_applicable="1", pt_applicable="1",
             lwf_applicable="1", aadhaar_no=_aadhaar(code), pan_no="ABCDE1234F")
    d.update(kw)
    return d


def S(basic="10000", da="2000", **more):
    return {"BASIC": basic, "DA": da, "HRA": "0", "OTHER": "0", **more}


@pytest.fixture()
def w():
    eng = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    with sessionmaker(eng)() as db:
        sa = services.create_super_admin(db, "boss", "Boss", "Passw0rd-long1")
        org = services.save_organisation(db, sa, "Org", 3, 8, "", True)
        c1 = services.save_company(db, sa, org.id, CO)
        c2 = services.save_company(db, sa, org.id, {**CO, "name": "Second", "short_code": "S2"})
        op = services.create_user(db, sa, org.id, "oper1", "Op", "Secret1", "OPERATOR", True, [c1.id])
        viewer = services.create_user(db, sa, org.id, "view1", "V", "Secret1", "VIEWER", False, [c1.id])
        yield db, sa, op, viewer, c1, c2


def inp(e, days, ot="0", **vars_):
    return dict(employee_id=e.id, days_worked=days, ot_hours=ot, vars=vars_)


def test_month_flow_and_numbers(w):
    db, sa, op, viewer, c1, c2 = w
    e1 = hr.save_employee(db, op, c1.id, emp("E1"), struct=S())
    e2 = hr.save_employee(db, op, c1.id, emp("E2"), struct=S("8000", "1000"))
    hr.save_inputs(db, op, c1.id, 2026, 10, [inp(e1, "27"), inp(e2, "24", "10", ADV="500")])
    assert hr.generate_attendance(db, op, c1.id, 2026, 10) == []
    hr.calculate_salary(db, op, c1.id, 2026, 10)
    L = {l["emp_code"]: l for l in hr.get_lines(db, c1.id, 2026, 10)}
    assert L["E1"]["gross"] == 12000 and L["E1"]["pf_employee"] == 1440 and L["E1"]["esi_employee"] == 90
    assert L["E2"]["earned_basic"] == 7226 and L["E2"]["ot_amount"] == 726 and L["E2"]["esi_employee"] == 61
    assert L["E2"]["advance"] == 500 and L["E2"]["net_pay"] == L["E2"]["gross"] - L["E2"]["total_deductions"]
    hr.finalise(db, op, c1.id, 2026, 10)
    with pytest.raises(services.Invalid):
        hr.generate_attendance(db, op, c1.id, 2026, 10)
    hr.unlock(db, op, c1.id, 2026, 10)


def test_permissions_and_tenancy(w):
    db, sa, op, viewer, c1, c2 = w
    with pytest.raises(services.Denied):
        hr.save_employee(db, viewer, c1.id, emp("E9"), struct=S())
    with pytest.raises(services.Denied):
        hr.save_employee(db, sa, c1.id, emp("E9"), struct=S())          # Super Admin is read-only on data
    e = hr.save_employee(db, op, c1.id, emp("E1"), struct=S())
    assert hr.get_employee(db, c2.id, e.id) is None
    assert hr.list_employees(db, c2.id) == []
    with pytest.raises(services.Invalid):                               # duplicate code
        hr.save_employee(db, op, c1.id, emp("e1", aadhaar_no=_aadhaar("zz")), struct=S())
    with pytest.raises(hr.Warn):                                        # zero basic -> warning
        hr.save_employee(db, op, c1.id, emp("E5"), struct=S("0", "0"))


def test_aadhaar_duplicate_doj_flags(w):
    from datetime import date
    db, sa, op, viewer, c1, c2 = w
    a = hr.save_employee(db, op, c1.id, emp("E1"), struct=S())
    with pytest.raises(services.Invalid):
        hr.save_employee(db, op, c1.id, emp("E2", aadhaar_no=a.aadhaar_no), struct=S())
    with pytest.raises(services.Invalid):                               # Aadhaar and PAN are required
        hr.save_employee(db, op, c1.id, {k: v for k, v in emp("E3").items() if k not in ("aadhaar_no", "pan_no")}, struct=S())
    blank = hr.save_employee(db, op, c1.id, emp("E5"), struct=S())
    assert blank.doj_epf == date(2020, 1, 1) and blank.doj_esi == date(2020, 1, 1)
