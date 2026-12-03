"""Generate shared/fingerprint_vectors.json: expected outputs that the TypeScript
port in mcp-server/src/fingerprint.ts must reproduce exactly.

  python -m jobfinder.vectors > ../shared/fingerprint_vectors.json
"""

from __future__ import annotations

import json
import sys

from .fingerprint import key_hash, make_keys, normalize_url, simhash
from .text import city_key, normalize_company, normalize_title

TITLES = [
    "Senior Data Engineer- Remote (Healthcare domain must)",
    "Urgent Need: Sr. Data Engineer (Healthcare) :: Remote :: C2C",
    "Network Engineer with Devops :: Palo Alto CA (in person required )",
    "AI Lead / Developer",
    "Data Engineer Type : Contract Location: Charlotte, NC",
    "Lead Data Engineer – Databricks & AWS",
    "Sr. Full Stack Developer",
    ".NET Payment Engineer : Lisle, Illinois – Day 1 Onsite at customer location",
    "Full-stack Developer || C2C || Chicago",
    "",
]
COMPANIES = ["Han IT Staffing", "Robotics Technologies LLC", "The Acme Corporation", "Stripe, Inc.", ""]
LOCATIONS = ["Palo Alto, CA", "Remote", "Remote, United States", "New York, NY (Hybrid)", "Atlanta, GA / Frisco, TX", ""]
URLS = [
    "https://www.corptocorp.org/job/abc/?utm_source=google_jobs_apply",
    "https://job-boards.greenhouse.io/gitlab/jobs/8771512002",
    "HTTPS://Jobs.Lever.co/Palantir/abc-123/",
    "not a url",
    "https://instacart.careers/job/?gh_jid=8439830",
    "https://jobs.elastic.co/jobs?gh_jid=8438486&gh_jid=8438486",
    "https://boards.greenhouse.io/robinhood/jobs/8406591?t=gh_src=&gh_jid=8406591&utm_source=x",
    "https://jobs.dropbox.com/listing/8427989?gh_jid=8427989&Source=LinkedIn",
]
TEXTS = [
    "short text",
    "We are seeking an experienced senior data engineer with strong expertise in data warehousing, ETL and ELT "
    "pipeline development, and cloud data platforms. You will work with large healthcare claims datasets and "
    "translate business requirements into scalable data models using Python, SQL, Snowflake and Airflow.",
    "Café résumé — naïve façade: build Terraform modules for multi-cloud networking across AWS, Azure, GCP and OCI, "
    "automate IPAM, DNS and firewall changes with Python, and run GitHub Actions pipelines for infrastructure as code "
    "with peer reviews, testing and staged rollouts every single week.",
]


def build() -> dict:
    return {
        "normalize_title": [{"in": t, "out": normalize_title(t)} for t in TITLES],
        "normalize_company": [{"in": c, "out": normalize_company(c)} for c in COMPANIES],
        "city_key": [{"in": loc, "out": city_key(loc)} for loc in LOCATIONS],
        "normalize_url": [{"in": u, "out": normalize_url(u)} for u in URLS],
        "simhash": [{"in": t, "out": simhash(t)} for t in TEXTS],
        "key_hash": [
            {"in": k, "out": key_hash(k)}
            for k in ["url:corptocorp.org/job/abc", "rt:recruiter@han.example|data engineer senior",
                      "ctl:café|engineer|são paulo", "post:x:1"]
        ],
        "make_keys": [
            {
                "in": args,
                "out": make_keys(**args),
            }
            for args in [
                {"url": URLS[0], "title": TITLES[0], "company": COMPANIES[0], "location": LOCATIONS[1],
                 "recruiter_email": "Recruiter@Han.example", "source": "corptocorp", "native_id": "577945"},
                {"title": TITLES[2], "company": COMPANIES[0], "client": "Rubrik", "location": LOCATIONS[0]},
                {"url": URLS[1], "title": "Backend Engineer, GitLab Orbit", "company": "GitLab",
                 "location": "Remote, United States"},
                {"title": "", "company": "Acme"},
            ]
        ],
    }


if __name__ == "__main__":
    json.dump(build(), sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
