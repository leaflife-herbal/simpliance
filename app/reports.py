"""Report objects and byte-stream exports (PDF / XLSX built in memory - Render's disk is not persistent)."""
from calendar import monthrange
from io import BytesIO

from .core import attendance_engine as ae
from .core.specs import EMPLOYEE_FIELDS
from .core.util import MONTHS, fmt_date, inr, num
from .export import excel, pdf
from .export.common import Report


def _val(f, v):
    if v is None:
        return ""
    if f.type == "date":
        return fmt_date(v)
    if f.type == "bool":
        return "Yes" if v else "No"
    if f.type == "int":
        return int(v)
    if f.type == "number":
        return float(v)
    return v


def employee_report(emps):
    keys = ("emp_code", "name", "father_name", "gender", "date_of_birth", "designation", "department",
            "date_of_joining", "shift_in", "shift_out", "weekly_off", "uan", "esic_no", "salary_type")
    cols = [f for f in EMPLOYEE_FIELDS if f.key in keys]
    return Report("Employee Master", [f.label for f in cols], [[_val(f, e[f.key]) for f in cols] for e in emps],
                  "", [1] * len(cols), True, 7.5)


def attendance_blocks(emps, att, only=None):
    out = []
    for e in emps:
        if only and e["id"] != only:
            continue
        rows = att.get(e["id"], [])
        if rows:
            out.append((e, rows, ae.summarise(rows)))
    return out


def muster_report(emps, att, y, m):
    n = monthrange(y, m)[1]
    code = {"P": "P", "A": "A", "WO": "WO", "HD": "HD", "PL": "PL", "NE": "-", "PH": "PH"}
    rows = []
    for e in emps:
        recs = att.get(e["id"], [])
        s = ae.summarise(recs) if recs else None
        rows.append([e["emp_code"], e["name"]] + [code[r["status"]] for r in recs] + [""] * (n - len(recs)) +
                    ([num(s["present"]), num(s["absent"]), s["weekly_off"]] if s else ["", "", ""]))
    headers = ["Code", "Name"] + [str(d) for d in range(1, n + 1)] + ["Present", "Absent", "WO"]
    return Report("Attendance Muster Roll", headers, rows,
                  f"{MONTHS[m - 1]} {y}   (P present, A absent, WO weekly off, PH paid holiday, HD half day, PL paid leave, - not employed)",
                  [1.3, 3] + [0.7] * n + [1, 1, 0.8], True, 6.5)


def salary_register(lines, y, m):
    from .core.slip import line_deductions, line_earnings
    e_names, d_names = [], []
    for l in lines:
        for _, n, _a in line_earnings(l):
            if n not in e_names:
                e_names.append(n)
        for _, n, _a in line_deductions(l):
            if n not in d_names:
                d_names.append(n)
    headers = ["Code", "Name", "Days paid"] + e_names + ["OT", "Gross"] + d_names + ["Total ded.", "Net pay"]
    rows = []
    for l in lines:
        e = {n: a for _, n, a in line_earnings(l)}
        d = {n: a for _, n, a in line_deductions(l)}
        rows.append([l["emp_code"], l["emp_name"], l["paid_days"]] + [e.get(n, 0) for n in e_names] + [l["ot_amount"], l["gross"]]
                    + [d.get(n, 0) for n in d_names] + [l["total_deductions"], l["net_pay"]])
    tot = ["", "TOTAL", ""] + [sum(r[i] for r in rows) for i in range(3, len(headers))]
    n = len(headers)
    widths = [1, 3, 1] + [1.2] * (n - 3)
    return Report("Salary Register", headers, rows, f"{MONTHS[m - 1]} {y}", widths, True, 7.5 if n < 17 else 6.5, [tot])


def _buf(fn, *a):
    b = BytesIO()
    fn(b, *a)
    return b.getvalue()


def report_pdf(company, rep):
    return _buf(pdf.report_pdf, company, rep)


def report_xlsx(company, rep):
    return _buf(excel.report_xlsx, company, rep)


def slips_pdf(company, y, m, lines):
    return _buf(pdf.salary_slips_pdf, company, y, m, lines)


def slips_xlsx(company, y, m, lines):
    return _buf(excel.salary_slips_xlsx, company, y, m, lines)


def attendance_pdf(company, y, m, blocks):
    return _buf(pdf.attendance_pdf, company, y, m, blocks)


def attendance_xlsx(company, y, m, blocks, muster):
    return _buf(excel.attendance_xlsx, company, y, m, blocks, muster)


def register_report(spec, rows, date_from="", date_to=""):
    """rows: list of dicts. Columns are the fields flagged list_col in the spec."""
    cols = [f for f in spec.fields if f.list_col]
    headers = ["Sl."] + [f.label.replace(" (auto)", "") for f in cols]
    data = [[i] + [_val(f, r.get(f.key)) for f in cols] for i, r in enumerate(rows, 1)]
    sub = ""
    if date_from or date_to:
        sub = f"Period: {fmt_date(date_from) or 'start'} to {fmt_date(date_to) or 'date'}"
    widths = [0.4] + [3 if f.type == "multiline" else 1.5 if f.type in ("text", "choice") else 1.1 for f in cols]
    return Report(spec.title, headers, data, sub, widths)


def register_detail(spec, row):
    rows = [[f.label.replace(" (auto)", ""), _val(f, row.get(f.key))] for f in spec.fields]
    return Report(spec.title + " - entry", ["Field", "Value"], rows, "", [1, 3], landscape=False, font_size=9)


def display_rows(rep):
    """Cell text for HTML tables (Indian digit grouping for whole numbers)."""
    out = []
    for r in rep.rows:
        out.append([inr(v) if isinstance(v, int) and not isinstance(v, bool) else num(v) if isinstance(v, float) else v
                    for v in r])
    return out


def pf_statement(lines, ceiling, y, m):
    """Provident Fund contribution statement (reference copy; file returns on the EPFO portal in its own format)."""
    from .core.payroll_engine import r0
    from decimal import Decimal as D
    rows = []
    for l in lines:
        if not l["pf_employee"]:
            continue
        if l.get("epf_wages") is not None and l.get("eps_employer") is not None:
            pf_wages, epf_w, eps_wages, eps, epf_d = l["pf_wages"], l["epf_wages"], l["eps_wages"], l["eps_employer"], l["epf_employer"]
        else:
            pf_wages = l["earned_basic"] + l["earned_da"]
            epf_w, eps_wages = min(pf_wages, int(ceiling)), min(pf_wages, 15000)
            eps = r0(D(eps_wages) * D("0.0833"))
            epf_d = l["pf_employer"] - eps
        rows.append([l["emp_code"], l["emp_name"], l["uan"] or "", l["gross"], pf_wages, epf_w,
                     eps_wages, l["pf_employee"], eps, epf_d, round(l["days_in_month"] - l["paid_days"], 1)])
    tot = ["", "TOTAL", ""] + [sum(r[i] for r in rows) for i in range(3, 10)] + [""]
    headers = ["Code", "Name", "UAN", "Gross wages", "PF wages (Basic+DA)", "Wages for EPF", "Wages for EPS",
               "Employee 12%", "Employer EPS 8.33%", "Employer EPF 3.67%", "Non-contributing days"]
    return Report("Provident Fund Contribution Statement", headers, rows,
                  f"{MONTHS[m - 1]} {y} - reference statement; employer 3.67% share shown is total employer 12% less EPS",
                  [1, 3, 2, 1.3, 1.4, 1.3, 1.3, 1.2, 1.3, 1.3, 1.2], True, 7.5, [tot])


def esi_statement(lines, y, m):
    rows = []
    for l in lines:
        if not l["esi_employee"]:
            continue
        wages = l["gross"] - l["ot_amount"]          # ESI wages exclude overtime
        rows.append([l["emp_code"], l["emp_name"], l["esic_no"] or "", l["paid_days"], wages, l["esi_employee"],
                     l["esi_employer"], l["esi_employee"] + l["esi_employer"]])
    tot = ["", "TOTAL", "", ""] + [sum(r[i] for r in rows) for i in range(4, 8)]
    headers = ["Code", "Name", "ESIC IP No.", "Days paid", "ESI wages", "Employee 0.75%", "Employer 3.25%", "Total"]
    return Report("ESI Contribution Statement", headers, rows,
                  f"{MONTHS[m - 1]} {y} - reference statement for the ESIC portal",
                  [1, 3, 2, 1, 1.4, 1.3, 1.3, 1.2], True, 8, [tot])


def leave_report(rows, year, n):
    headers = ["Code", "Name", "Opening", "Days worked", "Accrued", "Taken (PL)", "Balance"]
    data = [[r["emp_code"], r["name"], r["opening"], r["days_worked"], r["accrued"], r["taken"], r["balance"]]
            for r in rows]
    return Report("Earned Leave Register", headers, data,
                  f"Year {year} - 1 day for every {n} days worked; half a day or more rounds up",
                  [1, 3, 1, 1.2, 1, 1.2, 1], False, 9)


# ------------------------------------------------------------------ files for the EPFO / ESIC portals
def ecr_text_bytes(rows):
    from .core.statutory import ecr_text
    return ecr_text(rows).encode("ascii", "replace")


def _bold_header(ws):
    from openpyxl.styles import Font
    for c in ws[1]:
        c.font = Font(bold=True)


def ecr_xlsx(rows, warns):
    from openpyxl import Workbook
    from .core.statutory import ECR_HEADERS
    wb = Workbook()
    ws = wb.active
    ws.title = "ECR"
    ws.append(ECR_HEADERS)
    for r in rows:
        ws.append([str(r[0])] + list(r[1:]))        # UAN kept as text
    _bold_header(ws)
    for i in range(1, 12):
        ws.column_dimensions[chr(64 + i)].width = 22
    note = wb.create_sheet("Notes")
    note.append(["EPFO ECR 2.0: the portal needs a TEXT file with these 11 fields separated by #~# (no header row)."])
    note.append(["Use 'EPFO ECR text file' on the Salary page for that file. This sheet is for checking and editing."])
    note.append(["Check these before uploading:"])
    for w in warns:
        note.append([w])
    note.column_dimensions["A"].width = 120
    b = BytesIO()
    wb.save(b)
    return b.getvalue()


def esic_xlsx(rows, warns):
    """Every cell is text, as the ESIC portal's template requires."""
    from openpyxl import Workbook
    from .core.statutory import ESIC_HEADERS, ESIC_REASONS
    wb = Workbook()
    ws = wb.active
    ws.title = "MC"
    ws.append(ESIC_HEADERS)
    for r in rows:
        ws.append([str(v) for v in r])
    for row in ws.iter_rows(min_row=1, max_row=max(2, len(rows) + 1)):
        for c in row:
            c.number_format = "@"
    _bold_header(ws)
    for col, w in zip("ABCDEF", (16, 34, 26, 20, 28, 24)):
        ws.column_dimensions[col].width = w
    note = wb.create_sheet("Notes")
    note.append(["Upload to ESIC: Monthly Contribution > File Monthly Contribution > Upload Excel (employer login)."])
    note.append(["If the portal rejects this file, paste columns A-F into the template downloaded from the portal (save as .xls if it asks)."])
    note.append(["Last working day is needed only when days = 0 and the reason is left service, retired, out of coverage, expired or retrenchment."])
    note.append(["Reason codes (check against the portal's own template):"])
    for k, v in ESIC_REASONS.items():
        note.append([f"{k} = {v}"])
    note.append(["Check before uploading:"])
    for w in warns:
        note.append([w])
    note.column_dimensions["A"].width = 120
    b = BytesIO()
    wb.save(b)
    return b.getvalue()


def pf_challan_report(rows, total, members, y, m):
    return Report("PF Challan Summary (account-wise)", ["Account", "Particulars", "Wages (Rs.)", "Rate", "Amount (Rs.)"],
                  rows, f"{MONTHS[m - 1]} {y} - {members} member(s); reference summary, confirm on the EPFO portal "
                  "(admin charge is the minimum when there are few members)",
                  [0.8, 3.2, 1.4, 2.2, 1.3], False, 9, [["", "TOTAL PAYABLE", "", "", total]])


def lwf_report(rows, y, m):
    tot = ["", "TOTAL", "", sum(r[3] for r in rows), sum(r[4] for r in rows), sum(r[5] for r in rows)]
    return Report("Labour Welfare Fund Statement", ["Code", "Name", "Days paid", "Employee share", "Employer share", "Total"],
                  rows, f"{MONTHS[m - 1]} {y}", [1, 3, 1, 1.3, 1.3, 1.3], False, 9, [tot])
