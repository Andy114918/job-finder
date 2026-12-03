import json

from conftest import CONFIG, FIX, NOW, FakeHttp, ROUTES
from jobfinder.cluster import assign_clusters
from jobfinder.publish import detail_bucket, write_site
from jobfinder.run import collect, load_previous_c2c
from jobfinder.sources.c2c_wp import parse_feed, parse_post_page


def test_parse_feed_reads_job_listing_fields():
    items = parse_feed((FIX / "c2c_feed.xml").read_text())
    assert [i["post_id"] for i in items] == ["1001", "1002", "1003", "900"]
    assert items[1]["company"] == "Beta Consulting LLC"
    assert items[1]["location"] == "Remote, USA"
    assert items[0]["job_type"] == "Contract"


def test_parse_post_page_gets_email_subject_and_description():
    out = parse_post_page((FIX / "c2c_post_1001.html").read_text())
    assert out["email"] == "recruiter@alpha-staffing.example"
    assert out["email_subject"] == "Application via Senior Data Engineer"
    assert out["company"] == "Alpha Staffing"
    assert out["description"].startswith("Senior Data Engineer.")
    assert "<" not in out["description"]


def test_collect_filters_and_enriches(http):
    jobs, stats = collect(CONFIG, http, now=NOW, previous=[])
    by_id = {j.id: j for j in jobs}

    # C2C: three recent posts kept, the October one dropped by the 30-day window.
    assert stats["c2cx"] == 3
    assert "c2cx:900" not in by_id
    repost = by_id["c2cx:1002"]
    assert repost.recruiter_email == "jobs@beta-consulting.example"
    assert repost.contract_terms == ["c2c"]
    assert repost.visa_flags == ["h1b_ok"]
    assert repost.rate_min == 70.0
    assert repost.employment_type == "contract"
    assert "data" in repost.families

    # Greenhouse: only the recent US tech role survives (Canada, sales and old roles dropped).
    gh = [j for j in jobs if j.source == "greenhouse"]
    assert [j.native_id for j in gh] == ["acme:111"]
    assert gh[0].visa_flags == ["no_sponsorship"]
    assert gh[0].employment_type == "full_time"

    # Lever: US role kept with salary; London role dropped.
    lv = [j for j in jobs if j.source == "lever"]
    assert [j.title for j in lv] == ["AI Engineer, LLM Applications"]
    assert "ai_ml" in lv[0].families and lv[0].salary.startswith("USD 150,000")

    # Ashby: Canada primary location but US secondary location -> kept.
    ab = [j for j in jobs if j.source == "ashby"]
    assert len(ab) == 1 and ab[0].employment_type == "contract" and "no_c2c" in ab[0].contract_terms

    # A board that does not exist is skipped, not fatal.
    assert stats["lever/gone-company"] == 0


def test_reposts_cluster_together_and_site_is_sharded(tmp_path, http):
    jobs, stats = collect(CONFIG, http, now=NOW, previous=[])
    assign_clusters(jobs)
    by_id = {j.id: j for j in jobs}
    assert by_id["c2cx:1001"].cluster_id == by_id["c2cx:1002"].cluster_id
    assert by_id["c2cx:1001"].cluster_id != by_id["c2cx:1003"].cluster_id

    meta = write_site(jobs, tmp_path, window_days=30, sources_ok=stats)
    assert meta["total_jobs"] == len(jobs)
    assert "2026-12-03" in meta["shards"]["data"]
    rows = json.loads((tmp_path / "index" / "data" / "2026-12-03.json").read_text())
    assert rows[0]["id"] == "c2cx:1002" and rows[0]["email"] == "jobs@beta-consulting.example"
    assert "description" not in rows[0]  # index rows stay small
    detail = json.loads((tmp_path / "jobs" / f"{detail_bucket('c2cx:1002')}.json").read_text())
    assert detail["c2cx:1002"]["description"].startswith("Hi, hope you are doing well.")
    assert (tmp_path / "state" / "c2c_jobs.json").exists()


def test_next_run_reuses_parsed_posts_without_refetching(tmp_path, http):
    jobs, stats = collect(CONFIG, http, now=NOW, previous=[])
    assign_clusters(jobs)
    write_site(jobs, tmp_path, window_days=30, sources_ok=stats)

    http2 = FakeHttp(dict(ROUTES))
    previous = load_previous_c2c(http2, None, tmp_path / "state" / "c2c_jobs.json")
    assert len(previous) == 3
    jobs2, stats2 = collect(CONFIG, http2, now=NOW, previous=previous)
    assert stats2["c2cx"] == 0
    assert not [u for u in http2.calls if "/job/" in u], "post pages must not be fetched again"
    assert {j.id for j in jobs2} == {j.id for j in jobs}


def test_same_company_board_postings_are_never_merged():
    from jobfinder.models import Job

    def gh(native, title="Senior Software Engineer", desc="x " * 10):
        return Job(id=f"greenhouse:{native}", source="greenhouse", source_kind="ats", native_id=native, title=title,
                   company="Reddit", location="New York City, NY", url=f"https://boards.example/jobs/{native}",
                   posted_at="2026-12-02T00:00:00+00:00", description=desc).enrich()

    template = ("Reddit is a community of communities. We are hiring engineers to build the platform. "
                "You will design services, write code, review designs and mentor others. ") * 3
    a, b = gh("reddit:1", desc=template), gh("reddit:2", desc=template + " Ads team.")
    other = Job(id="corptocorp:9", source="corptocorp", source_kind="c2c_board", native_id="9",
                title="Senior Software Engineer", company="Reddit", location="New York City, NY",
                url="https://c2c.example/job/9", posted_at="2026-12-02T00:00:00+00:00", description=template).enrich()
    assign_clusters([a, b, other])
    assert a.cluster_id != b.cluster_id  # two openings on Reddit's own board
    assert other.cluster_id in (a.cluster_id, b.cluster_id)  # a vendor repost still joins one of them


def test_company_board_jobs_have_no_recruiter_email_and_must_be_us(http):
    jobs, _ = collect(CONFIG, http, now=NOW, previous=[])
    for j in jobs:
        if j.source_kind == "ats":
            assert j.recruiter_email is None
            assert j.us is not False


def test_entity_encoded_recruiter_email_is_decoded():
    page = ('<div class="job_application application"><a class="job_application_email" '
            'href="mailto:k&#114;ish&#064;&#116;&#101;ch&#114;&#105;dge.n&#101;t?subject=Hi">k&#114;ish</a></div>')
    assert parse_post_page(page)["email"] == "krish@techridge.net"


def test_previously_saved_encoded_email_is_cleaned_on_reload():
    from jobfinder.models import Job

    j = Job(id="c:1", source="c", source_kind="c2c_board", native_id="1", title="Data Engineer", company="X",
            location="Remote", url="https://c.example/1", posted_at="2026-12-02T00:00:00+00:00",
            recruiter_email="k&#114;ish&#064;x.example").enrich()
    assert j.recruiter_email == "krish@x.example"
