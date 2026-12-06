"""Allowance master and deduction master (per company). The employee salary structure, the monthly inputs and the
pay-slip headers are all generated from these rows."""
import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from . import services
from .core.payroll_engine import DEFAULT_HEADS, SYSTEM_DEDUCTIONS
from .models import Company, Employee, EmployeeHeadValue, SalaryHead
from .services import Denied, Invalid

STATUTORY_ONLY = set(SYSTEM_DEDUCTIONS)          # name + applicable only
FIXED_SHAPE = {"BASIC"}                            # must stay applicable, fixed amount
LEGACY = {"BASIC": "basic", "DA": "da", "HRA": "hra", "OTHER": "other_allowance"}


def _require_manager(db: Session, actor, cid):
    co = db.get(Company, cid)
    if not co:
        raise Invalid(["Company not found"])
    services.require_manager(actor, co.organisation_id)
    return co


def seed_defaults(db: Session, cid):
    if db.scalar(select(func.count()).select_from(SalaryHead).where(SalaryHead.company_id == cid)):
        return
    for h in DEFAULT_HEADS:
        db.add(SalaryHead(company_id=cid, kind=h["kind"], code=h["code"], name=h["name"], calc=h["calc"],
                          pct_base=h["pct_base"], nature=h["nature"], applicable=True, in_pf=h["in_pf"],
                          in_esi=h["in_esi"], is_system=True, sort=h["sort"]))
    db.flush()
    migrate_legacy(db, cid)


def migrate_legacy(db: Session, cid):
    """Older employee rows held Basic / DA / HRA / Other in fixed columns: copy them into head values once."""
    cols = {c["name"] for c in inspect(db.get_bind()).get_columns("employees")}
    legacy = [c for c in LEGACY.values() if c in cols]
    if not legacy:
        return
    heads = {h.code: h for h in db.scalars(select(SalaryHead).where(SalaryHead.company_id == cid))}
    have = {r for r in db.execute(select(EmployeeHeadValue.employee_id, EmployeeHeadValue.head_id)
                                  .where(EmployeeHeadValue.company_id == cid)).all()}
    rows = db.execute(text("SELECT id, " + ", ".join(legacy) + " FROM employees WHERE company_id = :c"), {"c": cid}).all()
    for r in rows:
        for code, col in LEGACY.items():
            if col in legacy and heads.get(code) and r._mapping[col] is not None and (r.id, heads[code].id) not in have:
                db.add(EmployeeHeadValue(company_id=cid, employee_id=r.id, head_id=heads[code].id, value=r._mapping[col]))
    db.flush()


def ensure(db: Session, cid):
    seed_defaults(db, cid)


def list_heads(db: Session, cid, kind=None):
    ensure(db, cid)
    q = select(SalaryHead).where(SalaryHead.company_id == cid)
    if kind:
        q = q.where(SalaryHead.kind == kind)
    return list(db.scalars(q.order_by(SalaryHead.sort, SalaryHead.id)))


def head_dicts(db: Session, cid):
    return [{c.name: getattr(h, c.name) for c in h.__table__.columns} for h in list_heads(db, cid)]


def _slug(name):
    s = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:24]
    return s or "HEAD"


def save_head(db: Session, actor, cid, raw, head_id=None, ip=None):
    _require_manager(db, actor, cid)
    ensure(db, cid)
    h = db.get(SalaryHead, head_id) if head_id else None
    if head_id and (not h or h.company_id != cid):
        raise Invalid(["Head not found"])
    errors = []
    name = (raw.get("name") or "").strip()
    if not name:
        errors.append("Name is required")
    kind = h.kind if h else (raw.get("kind") or "")
    if kind not in ("EARNING", "DEDUCTION"):
        errors.append("Choose Allowance or Deduction")
    code = h.code if h else ""
    system = bool(h and h.is_system)
    locked = system and h.code in STATUTORY_ONLY | {"ADV", "ODED"}
    calc = (raw.get("calc") or "AMOUNT") if not locked else h.calc
    base = (raw.get("pct_base") or "BASIC") if not locked else h.pct_base
    nature = (raw.get("nature") or "FIXED") if not locked else h.nature
    applicable = bool(raw.get("applicable")) if h is None or h.code != "BASIC" else True
    in_pf = bool(raw.get("in_pf")) and kind == "EARNING"
    in_esi = bool(raw.get("in_esi")) and kind == "EARNING"
    if locked:
        in_pf = in_esi = False
    if calc not in ("AMOUNT", "PERCENT"):
        errors.append("Type must be Amount or Percentage")
    if nature not in ("FIXED", "VARIABLE"):
        errors.append("Nature must be Fixed or Variable")
    allowed_base = ("BASIC", "BASIC_DA") if kind == "EARNING" else ("BASIC", "BASIC_DA", "GROSS")
    if calc == "PERCENT":
        if base not in allowed_base:
            errors.append("Percentage base is not valid for this head")
        if nature == "VARIABLE":
            errors.append("A variable head is entered every month as an amount; choose Fixed for a percentage")
        if h and h.code == "BASIC":
            errors.append("Basic must be an amount")
        if h and h.code == "DA" and base == "BASIC_DA":
            errors.append("DA percentage can only be a percentage of Basic")
    if h and h.code == "BASIC" and (nature != "FIXED"):
        errors.append("Basic must be a fixed head")
    try:
        sort = int(raw.get("sort") or (h.sort if h else 0))
    except ValueError:
        sort = h.sort if h else 0
        errors.append("Order must be a whole number")
    if errors:
        raise Invalid(errors)
    if h is None:
        used = {x for x in db.scalars(select(SalaryHead.code).where(SalaryHead.company_id == cid))}
        code, n = _slug(name), 1
        while code in used:
            n += 1
            code = f"{_slug(name)[:20]}_{n}"
        if not sort:
            top = db.scalar(select(func.max(SalaryHead.sort)).where(SalaryHead.company_id == cid, SalaryHead.kind == kind))
            sort = (top or (40 if kind == "EARNING" else 220)) + 10
        h = SalaryHead(company_id=cid, kind=kind, code=code, is_system=False)
    h.name, h.calc, h.pct_base, h.nature, h.applicable = name[:80], calc, base, nature, applicable
    h.in_pf, h.in_esi, h.sort = in_pf, in_esi, sort
    db.add(h)
    db.flush()
    services.audit(db, actor, "UPDATE" if head_id else "CREATE", "salary_heads", h.id, {"code": h.code, "name": h.name}, ip, cid)
    return h


def copy_heads(db: Session, actor, from_cid, to_cid, ip=None):
    """Copy the heads of another company of the same organisation (existing codes are updated, new ones added)."""
    src, dst = _require_manager(db, actor, from_cid), _require_manager(db, actor, to_cid)
    if src.organisation_id != dst.organisation_id:
        raise Denied("Heads can only be copied between companies of the same organisation.")
    ensure(db, to_cid)
    have = {h.code: h for h in list_heads(db, to_cid)}
    n = 0
    for s in list_heads(db, from_cid):
        d = have.get(s.code) or SalaryHead(company_id=to_cid, code=s.code, kind=s.kind, is_system=s.is_system)
        d.name, d.calc, d.pct_base, d.nature, d.applicable = s.name, s.calc, s.pct_base, s.nature, s.applicable
        d.in_pf, d.in_esi, d.sort = s.in_pf, s.in_esi, s.sort
        db.add(d)
        n += 1
    db.flush()
    services.audit(db, actor, "COPY_HEADS", "salary_heads", None, {"from": from_cid, "to": to_cid, "count": n}, ip, to_cid)
    return n
