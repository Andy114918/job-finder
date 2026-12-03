import json
from pathlib import Path

from conftest import FIX
from jobfinder import text as T
from jobfinder import vectors
from jobfinder.fingerprint import SIMHASH_MAX_DISTANCE, hamming, make_keys, normalize_url, simhash
from jobfinder.sources.c2c_wp import parse_post_page


def test_normalize_title_strips_vendor_noise():
    a = T.normalize_title("Senior Data Engineer- Remote (Healthcare domain must)")
    b = T.normalize_title("Urgent Need: Sr. Data Engineer (Healthcare) :: Remote :: C2C")
    assert a == b == "data engineer senior"


def test_normalize_title_keeps_meaningful_words():
    assert T.normalize_title("Full-stack Developer || C2C || Chicago") == "developer full stack"
    assert T.normalize_title("AI Lead / Developer") == "ai developer lead"


def test_html_to_text_handles_double_escaped_greenhouse_html():
    assert T.html_to_text("&lt;p&gt;Hello&amp;nbsp;world&lt;/p&gt;&lt;p&gt;Next&lt;/p&gt;") == "Hello world\n\nNext"


def test_us_location():
    assert T.us_location("Palo Alto, CA") is True
    assert T.us_location("Remote, United States") is True
    assert T.us_location("Toronto, Canada") is False
    assert T.us_location("Remote") is None
    assert T.us_location("London", "GB") is False
    assert T.us_location("Anywhere", "US") is True


def test_visa_flags():
    assert "no_h1b" in T.visa_flags("Required visa: Any visa (Except H1B and CPT)")
    assert "h1b_ok" not in T.visa_flags("Any visa (Except H1B and CPT)")
    assert T.visa_flags("Visa: USC / GC Preferred; H1B Accepted") == ["h1b_ok"]
    assert "usc_gc_only" in T.visa_flags("USC/GC only, no third parties")
    assert "no_sponsorship" in T.visa_flags("We will not sponsor visas for this position.")
    assert "no_sponsorship" in T.visa_flags("Must be authorized to work without sponsorship")


def test_contract_terms_and_rate():
    assert T.contract_terms("Rate: $70/hr on C2C") == ["c2c"]
    assert T.contract_terms("W2 only, no C2C.") == ["no_c2c", "w2"]
    assert T.hourly_rate("Advertised rate: $84/hr") == (84.0, None)
    assert T.hourly_rate("$80 - $95 per hour") == (80.0, 95.0)


def test_simhash_groups_reposts_and_separates_different_jobs():
    p1 = parse_post_page((FIX / "c2c_post_1001.html").read_text())
    p2 = parse_post_page((FIX / "c2c_post_1002.html").read_text())
    p3 = parse_post_page((FIX / "c2c_post_1003.html").read_text())
    h1, h2, h3 = simhash(p1["description"]), simhash(p2["description"]), simhash(p3["description"])
    assert hamming(h1, h2) <= SIMHASH_MAX_DISTANCE
    assert hamming(h1, h3) > 20
    assert simhash("too short") == ""


def test_make_keys():
    keys = make_keys(url="https://www.x.org/job/a/?utm=1", title="Sr. Data Engineer - Remote",
                     company="Alpha Staffing LLC", location="Remote", recruiter_email="R@Alpha.example",
                     source="x", native_id="9")
    assert keys == [
        "url:x.org/job/a",
        "post:x:9",
        "rt:r@alpha.example|data engineer senior",
        "ctl:alpha staffing|data engineer senior|",
    ]
    assert normalize_url("not a url") == ""


def test_shared_vectors_are_current():
    """shared/fingerprint_vectors.json must match the Python implementation.

    If this fails after an intentional change, regenerate with:
      python -m jobfinder.vectors > ../shared/fingerprint_vectors.json
    """
    path = Path(__file__).resolve().parents[2] / "shared" / "fingerprint_vectors.json"
    assert json.loads(path.read_text(encoding="utf-8")) == json.loads(json.dumps(vectors.build()))


def test_tech_terms_scan_whole_description():
    terms = T.tech_terms("Build ELT in dbt + Snowflake; orchestrate with Airflow. Nice to have: Node.js, C#, SQL Server.")
    assert terms == ["sql", "snowflake", "airflow", "dbt", "node.js", "c#", "sql server", "elt"]
    assert T.tech_terms("Javascript only") == ["javascript"]  # "java" must not match inside "javascript"


def test_key_hash_keeps_type_letter():
    from jobfinder.fingerprint import key_hash

    h = key_hash("rt:recruiter@x.example|data engineer")
    assert h.startswith("r:") and len(h) == 18
    assert key_hash("rt:recruiter@x.example|data engineer") == h
