import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import rt  # noqa: E402


def test_role_short():
    cases = {
        "Senior Data Engineer": "Sr.DE",
        "Artificial Intelligence Engineer": "AIE",
        "Data Engineer": "DE",
        "senior data engineering": "Sr.DE",
        "Machine Learning Engineer": "MLE",
        "Sr. Data Engineer - Healthcare (Remote)": "Sr.DE",
        "Staff Software Engineer": "Staff.SWE",
        "Staff Data Engineer": "Staff.DE",
        "Head of Artificial Intelligence Engineering": "Head.AIE",
        "Head of Data Engineering": "Head.DE",
        "Azure Data Engineer": "AzureDE",
        "Software Engineer III, Data Platform": "SWE",
    }
    for title, short in cases.items():
        assert rt.role_short(title) == short, title


def test_company_short():
    assert rt.company_short("Instacart, Inc.") == "Instacart"
    assert rt.company_short("Kanini Software Solutions") == "Kanini"
    assert rt.company_short("The Home Depot") == "HomeDepot"
    assert rt.company_short("IBM") == "IBM"


def test_placeholders():
    bad = ["Improved speed by X%", "Saved $X per year", "Led [Company] migration", "TBD", "with N+ years of",
           "Dear Hiring Manager Name"]
    for text in bad:
        assert rt.placeholders(text), text
    good = "Reduced latency by 80% with Python 3.12 on AWS (S3, EMR); CI/CD with GitHub."
    assert rt.placeholders(good) == []


def test_score():
    k = {"title": "Senior Data Engineer", "required": ["Python", "SQL", "dbt"], "preferred": ["Kubernetes|K8s"]}
    s = rt.score_text("Data Engineer using Python and SQL on k8s", k)
    assert s["missing_required"] == ["dbt"]
    assert s["preferred_pct"] == 100
    assert s["score"] == round(100 * (0.7 * 2 / 3 + 0.2 + 0.1 * 2 / 3))
    assert rt.score_text("PostgreSQL only", {"required": ["SQL"]})["missing_required"] == ["SQL"]
