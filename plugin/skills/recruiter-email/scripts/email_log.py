#!/usr/bin/env python3
"""recruiter-email helper: the email log (.xlsx) and a final check of each email.

  email_log.py init  LOG.xlsx                       create the log with its 11 columns (no-op if it exists)
  email_log.py add   LOG.xlsx row.json              append one row; prints the row number
  email_log.py update LOG.xlsx --row N [--status S] [--followup YYYY-MM-DD|none] [--subject S] [--notes TEXT]
  email_log.py find  LOG.xlsx [--email E] [--company C]   earlier rows for this contact / company
  email_log.py due   LOG.xlsx [--today YYYY-MM-DD]  rows whose follow-up date has come and no reply yet
  email_log.py rebuild LOG.xlsx applications.json  rewrite the log from the server's list_applications output
  email_log.py check-email email.txt [--format tailored|reintro|intro] [--extra-banned WORD ...]

Needs openpyxl (pip install openpyxl). Prints JSON. Exit 0 = ok, 1 = error, 2 = check failed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

COLUMNS = [
    "Date Applied", "Company", "Role", "Contact Name", "Contact Email", "Source / Job Link",
    "Location", "Subject Line Used", "Status", "Follow-up Date", "Notes",
]
KEYS = ["date", "company", "role", "contact_name", "contact_email", "source", "location",
        "subject", "status", "follow_up", "notes"]
WIDTHS = [12, 22, 30, 20, 30, 40, 18, 40, 14, 13, 40]
NO_REPLY = {"emailed", "re-intro sent", "intro sent", "applied"}


def out(obj, code: int = 0):
    print(json.dumps(obj, indent=1, ensure_ascii=False, default=str))
    sys.exit(code)


def fail(msg: str, code: int = 1, **extra):
    out({"ok": False, "error": msg, **extra}, code)


def _wb(path: Path):
    try:
        import openpyxl
    except ImportError:
        fail("openpyxl is not installed. Run: pip install openpyxl")
    if not path.exists():
        fail(f"{path} does not exist. Run init first.")
    wb = openpyxl.load_workbook(path)
    ws = wb.active
    header = [c.value for c in ws[1]][: len(COLUMNS)]
    if header != COLUMNS:
        fail("This file does not have the email-log columns.", found=header, expected=COLUMNS)
    return wb, ws


def _rows(ws):
    rows = []
    for i, r in enumerate(ws.iter_rows(min_row=2, max_col=len(COLUMNS), values_only=True), start=2):
        if not any(v not in (None, "") for v in r):
            continue
        rec = {k: (v.strftime("%Y-%m-%d") if isinstance(v, (dt.date, dt.datetime)) else v) for k, v in zip(KEYS, r)}
        rec["row"] = i
        rows.append(rec)
    return rows


def _date(value, field: str) -> str:
    if value in (None, ""):
        return ""
    try:
        return dt.date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        fail(f"{field} must be a date like 2026-12-04", value=value)


def cmd_init(a):
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    path = Path(a.log)
    if path.exists():
        _wb(path)  # validates the columns
        out({"ok": True, "log": str(path), "created": False})
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Emails"
    ws.append(COLUMNS)
    for i, w in enumerate(WIDTHS, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{openpyxl.utils.get_column_letter(len(COLUMNS))}1"
    wb.save(path)
    out({"ok": True, "log": str(path), "created": True})


def cmd_add(a):
    path = Path(a.log)
    wb, ws = _wb(path)
    rec = json.loads(Path(a.row).read_text(encoding="utf-8"))
    unknown = set(rec) - set(KEYS)
    if unknown:
        fail(f"Unknown fields: {sorted(unknown)}", allowed=KEYS)
    for need in ("date", "company", "contact_email", "status"):
        if not rec.get(need):
            fail(f"Missing {need}")
    rec["date"] = _date(rec.get("date"), "date")
    rec["follow_up"] = _date(rec.get("follow_up"), "follow_up")
    ws.append([rec.get(k) or None for k in KEYS])
    n = ws.max_row
    wb.save(path)
    out({"ok": True, "log": str(path), "row": n})


def cmd_update(a):
    path = Path(a.log)
    wb, ws = _wb(path)
    if a.row < 2 or a.row > ws.max_row:
        fail(f"No row {a.row}")
    changed = {}
    if a.status:
        ws.cell(a.row, KEYS.index("status") + 1, a.status); changed["status"] = a.status
    if a.followup:
        v = None if a.followup.lower() == "none" else _date(a.followup, "followup")
        ws.cell(a.row, KEYS.index("follow_up") + 1, v); changed["follow_up"] = v
    if a.subject:
        ws.cell(a.row, KEYS.index("subject") + 1, a.subject); changed["subject"] = a.subject
    if a.notes is not None:
        ws.cell(a.row, KEYS.index("notes") + 1, a.notes); changed["notes"] = a.notes
    wb.save(path)
    out({"ok": True, "row": a.row, "changed": changed})


def cmd_find(a):
    _, ws = _wb(Path(a.log))
    rows = _rows(ws)
    email = (a.email or "").strip().lower()
    company = re.sub(r"[^a-z0-9]", "", (a.company or "").lower())
    same_email = [r for r in rows if email and str(r.get("contact_email") or "").strip().lower() == email]
    same_company = [r for r in rows if company and company in re.sub(r"[^a-z0-9]", "", str(r.get("company") or "").lower())
                    and r not in same_email]
    last = max((r["date"] for r in same_email if r.get("date")), default=None)
    days = (dt.date.today() - dt.date.fromisoformat(last)).days if last else None
    out({"ok": True, "same_email": same_email, "same_company": same_company,
         "last_contact": last, "days_since_last_contact": days, "first_empty_row": ws.max_row + 1})


def cmd_due(a):
    _, ws = _wb(Path(a.log))
    today = a.today or dt.date.today().isoformat()
    due = [r for r in _rows(ws) if r.get("follow_up") and str(r["follow_up"]) <= today
           and str(r.get("status") or "").strip().lower() in NO_REPLY]
    out({"ok": True, "today": today, "due": due})


def cmd_rebuild(a):
    """Rewrite the log from list_applications output (server = source of truth)."""
    data = json.loads(Path(a.apps).read_text(encoding="utf-8"))
    apps = data.get("applications", data) if isinstance(data, dict) else data
    path = Path(a.log)
    if path.exists():
        path.unlink()
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()):
        try:
            cmd_init(argparse.Namespace(log=str(path)))
        except SystemExit:
            pass
    wb, ws = _wb(path)
    status_names = {"emailed": "Emailed", "applied": "Applied", "interviewing": "Interviewing", "offer": "Offer",
                    "rejected": "Rejected", "no_response": "No response", "withdrawn": "Withdrawn"}
    for ap in sorted(apps, key=lambda x: x.get("applied_at") or ""):
        ws.append([
            (ap.get("applied_at") or "")[:10], ap.get("company"), ap.get("title"), ap.get("contact_name"),
            ap.get("recruiter_email"), ap.get("url") or ap.get("source"), ap.get("location"), ap.get("subject"),
            status_names.get(ap.get("status"), ap.get("status")), (ap.get("follow_up_at") or "")[:10] or None,
            ap.get("notes"),
        ])
    wb.save(path)
    out({"ok": True, "log": str(path), "rows": len(apps)})


# ---------------------------------------------------------------- email check

PLACEHOLDERS = [
    r"\[[^\]\n]{0,60}\]", r"\{[^}\n]{0,60}\}", r"<[^>\n]{1,40}>", r"\b(TBD|TODO|XXX+)\b",
    r"(?<![A-Za-z0-9])[XN]{1,3}\s?%", r"\$\s?[XN]{1,3}\b",
    r"\b(Your Name|Company Name|Hiring Manager Name|First name)\b",
]
# Wording that works against the candidate, or that the user asked never to mention.
NEGATIVE = [
    r"\b(although|though|while)\s+I\s+(do\s+not|don't|haven't|have\s+not|lack)",
    r"\bI\s+(do\s+not|don't|haven't|have\s+not|lack|am\s+not|'m\s+not)\b",
    r"\b(no|limited|little|some)\s+(direct\s+)?(experience|exposure)\b",
    r"\b(ramp(ing)?\s+up|learn(ing)?\s+quickly|quick\s+learner|eager\s+to\s+learn|willing\s+to\s+learn)\b",
    r"\b(not\s+an?\s+exact|not\s+a\s+perfect|may\s+not\s+(meet|match|have))\b",
    r"\b(years?\s+(short|less)|fewer\s+years|more\s+years\s+than)\b",
    r"\b(sorry|apolog|unfortunately|despite)\w*",
    r"\b(humbly|honou?red|utili[sz]e)\w*",
    r"\b(c2c|corp[- ]to[- ]corp|w-?2|1099|contract\s+(role|position|basis)|looking\s+for\s+(a\s+)?contract)\b",
    r"\b(need|require)s?\s+(visa\s+)?sponsorship\b",
]
FORMATTING = [r"\*\*", r"^\s*[-*•]\s", r"^#+\s", r"—"]


def cmd_check_email(a):
    text = Path(a.file).read_text(encoding="utf-8")
    body = re.split(r"\n(Best regards|Regards|Thanks|Thank you|Sincerely),?\s*\n", text, maxsplit=1)[0]
    body = re.sub(r"^(To|Subject|Cc):.*$", "", body, flags=re.M).strip()
    problems = []
    for pat in PLACEHOLDERS:
        for m in re.finditer(pat, text):
            problems.append({"type": "placeholder", "text": m.group(0)})
    for pat in NEGATIVE + [re.escape(w) for w in (a.extra_banned or [])]:
        for m in re.finditer(pat, body, flags=re.I | re.M):
            problems.append({"type": "not positive / not allowed", "text": m.group(0)})
    for pat in FORMATTING:
        for m in re.finditer(pat, body, flags=re.M):
            problems.append({"type": "formatting (plain text only)", "text": m.group(0).strip()})
    words = len(re.findall(r"[A-Za-z0-9][\w'%.+/-]*", body))
    limits = {"tailored": (120, 190), "reintro": (130, 210), "intro": (60, 190)}
    lo, hi = limits.get(a.format, (60, 210))
    if not lo <= words <= hi:
        problems.append({"type": "length", "text": f"{words} words in the body; aim for {lo}-{hi}"})
    out({"ok": not problems, "words": words, "problems": problems}, 0 if not problems else 2)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init"); s.add_argument("log"); s.set_defaults(fn=cmd_init)
    s = sub.add_parser("add"); s.add_argument("log"); s.add_argument("row"); s.set_defaults(fn=cmd_add)
    s = sub.add_parser("update"); s.add_argument("log"); s.add_argument("--row", type=int, required=True)
    s.add_argument("--status"); s.add_argument("--followup"); s.add_argument("--subject"); s.add_argument("--notes")
    s.set_defaults(fn=cmd_update)
    s = sub.add_parser("find"); s.add_argument("log"); s.add_argument("--email"); s.add_argument("--company")
    s.set_defaults(fn=cmd_find)
    s = sub.add_parser("due"); s.add_argument("log"); s.add_argument("--today"); s.set_defaults(fn=cmd_due)
    s = sub.add_parser("rebuild"); s.add_argument("log"); s.add_argument("apps"); s.set_defaults(fn=cmd_rebuild)
    s = sub.add_parser("check-email"); s.add_argument("file")
    s.add_argument("--format", choices=["tailored", "reintro", "intro"], default="tailored")
    s.add_argument("--extra-banned", nargs="*"); s.set_defaults(fn=cmd_check_email)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
