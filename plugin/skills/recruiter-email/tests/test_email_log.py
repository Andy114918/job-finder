import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "email_log.py"


def run(*args, cwd):
    p = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=cwd, capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout)


def test_log_lifecycle(tmp_path):
    log = tmp_path / "Job Emails" / "Email Log.xlsx"
    assert run("init", log, cwd=tmp_path)[1]["created"] is True
    assert run("init", log, cwd=tmp_path)[1]["created"] is False
    row = {"date": "2026-12-04", "company": "Northwind Health", "role": "Senior Data Engineer",
           "contact_name": "Priya", "contact_email": "Priya@Northwind.example", "status": "Emailed",
           "follow_up": "2026-12-11", "subject": "Senior Data Engineer - Alex Kim"}
    (tmp_path / "row.json").write_text(json.dumps(row))
    code, res = run("add", log, "row.json", cwd=tmp_path)
    assert code == 0 and res["row"] == 2
    _, found = run("find", log, "--email", "priya@northwind.example", "--company", "northwind", cwd=tmp_path)
    assert len(found["same_email"]) == 1 and found["last_contact"] == "2026-12-04"
    assert run("due", log, "--today", "2026-12-10", cwd=tmp_path)[1]["due"] == []
    assert len(run("due", log, "--today", "2026-12-11", cwd=tmp_path)[1]["due"]) == 1
    run("update", log, "--row", 2, "--status", "Interviewing", "--followup", "none", cwd=tmp_path)
    assert run("due", log, "--today", "2026-12-31", cwd=tmp_path)[1]["due"] == []
    (tmp_path / "bad.json").write_text(json.dumps({"company": "X", "phone": "1"}))
    assert run("add", log, "bad.json", cwd=tmp_path)[0] == 1


def test_rebuild_from_connector(tmp_path):
    apps = {"applications": [{"applied_at": "2026-12-01T10:00:00Z", "company": "Acme", "title": "Data Engineer",
                              "recruiter_email": "a@acme.example", "status": "emailed", "contact_name": "Ann",
                              "subject": "Data Engineer - Alex", "follow_up_at": "2026-12-08", "url": "https://x"}]}
    (tmp_path / "apps.json").write_text(json.dumps(apps))
    log = tmp_path / "log.xlsx"
    code, res = run("rebuild", log, "apps.json", cwd=tmp_path)
    assert code == 0 and res["rows"] == 1
    _, found = run("find", log, "--email", "a@acme.example", cwd=tmp_path)
    assert found["same_email"][0]["status"] == "Emailed"


GOOD = """To: priya@northwind.example
Subject: Senior Data Engineer - Alex Kim

Hi Priya,

I saw your post for the Senior Data Engineer role at Northwind Health and would like to be considered. The role
lines up closely with the work I do every day on healthcare data platforms.

At my current company I build production pipelines on HIPAA-protected claims data, with automated alerts, drift
detection and staged releases with rollback. Before that I migrated a 5 TB data warehouse to Azure Synapse with
zero downtime and cut query latency by 80%, and built PySpark and SQL pipelines on Databricks and Amazon EMR with
automated data quality checks.

Your focus on claims and eligibility data is why this one stood out, since that is the data I work with now.

My resume is attached, and I would be glad to talk through any of it.

Best regards,
Alex Kim
"""


def test_check_email(tmp_path):
    (tmp_path / "good.txt").write_text(GOOD)
    code, res = run("check-email", "good.txt", cwd=tmp_path)
    assert code == 0, res
    bad_lines = [
        "Although I don't have dbt experience, I can ramp up fast.",
        "I'm looking for a C2C role.",
        "I improved speed by X%.",
        "I am available on W2.",
        "**Strong** fit.",
    ]
    for line in bad_lines:
        (tmp_path / "bad.txt").write_text(GOOD.replace("Your focus on claims", line + " Your focus on claims"))
        code, res = run("check-email", "bad.txt", cwd=tmp_path)
        assert code == 2, line
