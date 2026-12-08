"""Organisation Admin panel: the organisation's own companies, their statutory settings, and the allowance and
deduction masters. The Super Admin can use the same pages for any organisation (?org_id=)."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import heads as heads_svc, services
from ..core.specs import COMPANY_FIELDS
from ..db import get_db
from ..deps import client_ip, csrf_protect, flash, form_values, manager_user, render
from ..models import Company, Organisation, SalaryHead

router = APIRouter(prefix="/org")
MU = Depends(manager_user)
CSRF = Depends(csrf_protect)


def _org(db, user, org_id=0):
    oid = user.organisation_id if user.is_org_admin else (org_id or None)
    org = db.get(Organisation, oid) if oid else None
    if not org:
        raise HTTPException(404, "Choose an organisation first (Super Admin: Organisations page).")
    return org


def _company(db, user, cid):
    c = db.get(Company, cid)
    if not c:
        raise HTTPException(404, "Company not found")
    services.require_manager(user, c.organisation_id)
    return c


@router.get("")
def home(request: Request, org_id: int = 0, user=MU, db: Session = Depends(get_db)):
    org = _org(db, user, org_id)
    cos = list(db.scalars(select(Company).where(Company.organisation_id == org.id).order_by(Company.name)))
    active = sum(1 for c in cos if c.is_active)
    return render(request, "org/org_home.html", user, org=org, companies=cos, active=active)


def _form(request, user, db, org, company=None, values=None, errors=None):
    return render(request, "admin/company_form.html", user, fields=COMPANY_FIELDS, company=company, orgs=[org],
                  org_id=org.id, values=values or form_values(company, COMPANY_FIELDS), errors=errors or [],
                  base="/org/companies", back=f"/org?org_id={org.id}")


@router.get("/companies/new")
def company_new(request: Request, org_id: int = 0, user=MU, db: Session = Depends(get_db)):
    return _form(request, user, db, _org(db, user, org_id))


@router.get("/companies/{cid}")
def company_edit(cid: int, request: Request, user=MU, db: Session = Depends(get_db)):
    c = _company(db, user, cid)
    return _form(request, user, db, db.get(Organisation, c.organisation_id), c)


async def _save(request, user, db, cid):
    raw = dict(await request.form())
    org_id = int(raw.get("organisation_id") or 0)
    org = _org(db, user, org_id)
    try:
        c = services.save_company(db, user, org.id, raw, cid, client_ip(request))
    except services.Invalid as e:
        return _form(request, user, db, org, db.get(Company, cid) if cid else None, raw, e.errors)
    flash(request, f"Company '{c.name}' saved.")
    return RedirectResponse(f"/org?org_id={org.id}", 303)


@router.post("/companies/new", dependencies=[CSRF])
async def company_create(request: Request, user=MU, db: Session = Depends(get_db)):
    return await _save(request, user, db, None)


@router.post("/companies/{cid}", dependencies=[CSRF])
async def company_update(cid: int, request: Request, user=MU, db: Session = Depends(get_db)):
    _company(db, user, cid)
    return await _save(request, user, db, cid)


@router.post("/companies/{cid}/toggle", dependencies=[CSRF])
def company_toggle(cid: int, request: Request, user=MU, db: Session = Depends(get_db)):
    c = _company(db, user, cid)
    try:
        services.set_company_active(db, user, cid, not c.is_active, client_ip(request))
        flash(request, "Company activated." if c.is_active else "Company deactivated.")
    except services.Invalid as e:
        flash(request, e.errors[0], "err")
    return RedirectResponse(f"/org?org_id={c.organisation_id}", 303)


# ------------------------------------------------------------ allowance and deduction masters
@router.get("/companies/{cid}/heads")
def heads(cid: int, request: Request, user=MU, db: Session = Depends(get_db)):
    c = _company(db, user, cid)
    hs = heads_svc.list_heads(db, cid)
    others = list(db.scalars(select(Company).where(Company.organisation_id == c.organisation_id, Company.id != cid)
                             .order_by(Company.name)))
    return render(request, "org/org_heads.html", user, company=c, earnings=[h for h in hs if h.kind == "EARNING"],
                  deductions=[h for h in hs if h.kind == "DEDUCTION"], others=others)


def _head_form(request, user, c, head=None, kind="EARNING", values=None, errors=None):
    if values:                                   # re-display what was typed (unticked boxes are simply absent)
        v = {"name": values.get("name", ""), "calc": values.get("calc", "AMOUNT"), "pct_base": values.get("pct_base", "BASIC"),
             "nature": values.get("nature", "FIXED"), "applicable": bool(values.get("applicable")),
             "in_pf": bool(values.get("in_pf")), "in_esi": bool(values.get("in_esi")), "sort": values.get("sort", "")}
    elif head:
        v = {"name": head.name, "calc": head.calc, "pct_base": head.pct_base, "nature": head.nature,
             "applicable": head.applicable, "in_pf": head.in_pf, "in_esi": head.in_esi, "sort": head.sort}
    else:
        v = {"name": "", "calc": "AMOUNT", "pct_base": "BASIC", "nature": "FIXED", "applicable": True,
             "in_pf": False, "in_esi": kind == "EARNING", "sort": ""}
    locked = bool(head and head.is_system and head.code in ("PF", "ESI", "PT", "LWF", "ADV", "ODED"))
    return render(request, "org/org_head_form.html", user, company=c, head=head, kind=head.kind if head else kind,
                  v=v, errors=errors or [], locked=locked, is_basic=bool(head and head.code == "BASIC"))


@router.get("/companies/{cid}/heads/new")
def head_new(cid: int, request: Request, kind: str = "EARNING", user=MU, db: Session = Depends(get_db)):
    c = _company(db, user, cid)
    return _head_form(request, user, c, None, "DEDUCTION" if kind == "DEDUCTION" else "EARNING")


@router.get("/companies/{cid}/heads/{hid}")
def head_edit(cid: int, hid: int, request: Request, user=MU, db: Session = Depends(get_db)):
    c = _company(db, user, cid)
    h = db.get(SalaryHead, hid)
    if not h or h.company_id != cid:
        raise HTTPException(404)
    return _head_form(request, user, c, h)


async def _head_save(request, user, db, cid, hid):
    c = _company(db, user, cid)
    form = await request.form()
    raw = dict(form)
    try:
        h = heads_svc.save_head(db, user, cid, raw, hid, client_ip(request))
    except services.Invalid as e:
        head = db.get(SalaryHead, hid) if hid else None
        return _head_form(request, user, c, head, raw.get("kind", "EARNING"), raw, e.errors)
    flash(request, f"'{h.name}' saved.")
    return RedirectResponse(f"/org/companies/{cid}/heads", 303)


@router.post("/companies/{cid}/heads/new", dependencies=[CSRF])
async def head_create(cid: int, request: Request, user=MU, db: Session = Depends(get_db)):
    return await _head_save(request, user, db, cid, None)


@router.post("/companies/{cid}/heads/copy", dependencies=[CSRF])
def head_copy(cid: int, request: Request, from_id: int = Form(0), user=MU, db: Session = Depends(get_db)):
    _company(db, user, cid)
    try:
        n = heads_svc.copy_heads(db, user, from_id, cid, client_ip(request))
        flash(request, f"{n} head(s) copied.")
    except (services.Invalid, services.Denied) as e:
        flash(request, str(e), "err")
    return RedirectResponse(f"/org/companies/{cid}/heads", 303)


@router.post("/companies/{cid}/heads/{hid}", dependencies=[CSRF])
async def head_update(cid: int, hid: int, request: Request, user=MU, db: Session = Depends(get_db)):
    return await _head_save(request, user, db, cid, hid)
