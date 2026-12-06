"""Masters and Organisation Admin (CI, SQLite):  APP_ENV=development python -m pytest tests -q"""
import os
os.environ.setdefault("APP_ENV", "development")
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import heads, hr, models, services
from app.db import Base
from tests.test_hr import S, emp, inp
from tests.test_services import CO


@pytest.fixture()
def w():
    eng = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    with sessionmaker(eng)() as db:
        sa = services.create_super_admin(db, "boss", "Boss", "Passw0rd-long1")
        a = services.save_organisation(db, sa, "Org A", 3, 8, "", True)
        b = services.save_organisation(db, sa, "Org B", 2, 4, "", True)
        c1 = services.save_company(db, sa, a.id, CO)
        c2 = services.save_company(db, sa, a.id, {**CO, "name": "Second", "short_code": "S2"})
        cb = services.save_company(db, sa, b.id, {**CO, "name": "Other", "short_code": "OT"})
        admin = services.create_user(db, sa, a.id, "owner1", "Owner A", "Secret1", "ORG_ADMIN", False, [])
        admin_b = services.create_user(db, sa, b.id, "owner2", "Owner B", "Secret1", "ORG_ADMIN", False, [])
        op = services.create_user(db, sa, a.id, "oper1", "Op", "Secret1", "OPERATOR", True, [c1.id])
        yield db, sa, a, b, c1, c2, cb, admin, admin_b, op


def test_default_heads_seeded_for_a_new_company(w):
    db, sa, a, b, c1, c2, cb, admin, admin_b, op = w
    codes = {h.code for h in heads.list_heads(db, c1.id)}
    assert {"BASIC", "DA", "HRA", "OTHER", "PF", "ESI", "PT", "LWF", "ADV", "ODED"} <= codes


def test_org_admin_manages_only_own_organisation(w):
    db, sa, a, b, c1, c2, cb, admin, admin_b, op = w
    assert {c.id for c in services.companies_for(db, admin)} == {c1.id, c2.id}
    new = services.save_company(db, admin, a.id, {**CO, "name": "Third", "short_code": "T3"})      # own organisation: allowed
    assert new.organisation_id == a.id
    with pytest.raises(services.Denied):                                                          # another organisation
        services.save_company(db, admin, b.id, {**CO, "name": "X", "short_code": "XX"})
    with pytest.raises(services.Denied):
        heads.save_head(db, admin, cb.id, {"name": "Bonus", "kind": "EARNING"})
    with pytest.raises(services.Denied):                                                          # operators cannot
        heads.save_head(db, op, c1.id, {"name": "Bonus", "kind": "EARNING"})
    with pytest.raises(services.Invalid):                                                         # licence: 3 companies max
        services.save_company(db, admin, a.id, {**CO, "name": "Fourth", "short_code": "T4"})
    with pytest.raises(services.Denied):                                                          # only Super Admin creates users
        services.create_user(db, admin, a.id, "newbie", "N", "Secret1", "OPERATOR", False, [c1.id])


def test_head_rules(w):
    db, sa, a, b, c1, c2, cb, admin, admin_b, op = w
    h = heads.save_head(db, admin, c1.id, {"name": "Incentive", "kind": "EARNING", "calc": "PERCENT", "pct_base": "BASIC_DA",
                                           "nature": "FIXED", "applicable": "1", "in_esi": "1"})
    assert h.code == "INCENTIVE" and h.calc == "PERCENT" and not h.is_system
    with pytest.raises(services.Invalid):                       # a variable head cannot be a percentage
        heads.save_head(db, admin, c1.id, {"name": "Bad", "kind": "EARNING", "calc": "PERCENT", "nature": "VARIABLE", "applicable": "1"})
    basic = next(x for x in heads.list_heads(db, c1.id) if x.code == "BASIC")
    with pytest.raises(services.Invalid):
        heads.save_head(db, admin, c1.id, {"name": "Basic", "calc": "PERCENT", "nature": "FIXED", "applicable": "1"}, basic.id)
    pf = next(x for x in heads.list_heads(db, c1.id) if x.code == "PF")
    heads.save_head(db, admin, c1.id, {"name": "Provident Fund", "calc": "PERCENT", "nature": "VARIABLE"}, pf.id)   # shape locked
    db.refresh(pf)
    assert pf.calc == "AMOUNT" and pf.nature == "FIXED" and pf.applicable is False         # only name / applicable changed
    assert heads.copy_heads(db, admin, c1.id, c2.id) >= 10
    with pytest.raises(services.Denied):
        heads.copy_heads(db, sa, c1.id, cb.id)                  # different organisations


def test_salary_follows_the_masters(w):
    db, sa, a, b, c1, c2, cb, admin, admin_b, op = w
    heads.save_head(db, admin, c1.id, {"name": "Conveyance", "kind": "EARNING", "calc": "AMOUNT", "nature": "VARIABLE",
                                       "applicable": "1", "in_esi": "1"})
    heads.save_head(db, admin, c1.id, {"name": "Canteen", "kind": "DEDUCTION", "calc": "AMOUNT", "nature": "FIXED", "applicable": "1"})
    hra = next(x for x in heads.list_heads(db, c1.id) if x.code == "HRA")
    heads.save_head(db, admin, c1.id, {"name": "House rent allowance", "calc": "PERCENT", "pct_base": "BASIC", "nature": "FIXED",
                                       "applicable": "1", "in_esi": "1"}, hra.id)
    e = hr.save_employee(db, op, c1.id, emp("E1", esi_applicable=""), struct=S("10000", "2000", HRA="10", CANTEEN="300"))
    hr.save_inputs(db, op, c1.id, 2026, 10, [inp(e, "27", "0", CONVEYANCE="800")])
    assert hr.generate_attendance(db, op, c1.id, 2026, 10) == []
    hr.calculate_salary(db, op, c1.id, 2026, 10)
    l = hr.get_lines(db, c1.id, 2026, 10)[0]
    by = {x["code"]: x["amount"] for x in l["earnings_json"]}
    assert by["HRA"] == 1000 and by["CONVEYANCE"] == 800 and l["gross"] == 10000 + 2000 + 1000 + 800
    assert {d["code"]: d["amount"] for d in l["deductions_json"]}["CANTEEN"] == 300
    heads.save_head(db, admin, c1.id, {"name": "Conveyance", "kind": "EARNING", "nature": "VARIABLE"},
                    next(x for x in heads.list_heads(db, c1.id) if x.code == "CONVEYANCE").id)    # applicable box unticked
    assert "CONVEYANCE" not in [h["code"] for h in hr.variable_heads(heads.head_dicts(db, c1.id))]
