import json
from datetime import timedelta

import pytest
from conftest import NOW
from jobfinder.jobposting import extract_jobposting, posting_fields
from jobfinder.publish import write_site
from jobfinder.robots import parse_robots
from jobfinder.run import crawl_career_sites, load_career_state
from jobfinder.sources.career_site import CareerSite, title_from_url, worth_opening

HOST = "https://acme.wd5.myworkdayjobs.com"
SITE = f"{HOST}/Careers"
ROBOTS = f"Sitemap: {SITE}/siteMap.xml\n\nUser-agent: *\nAllow: /Careers/\nDisallow: /CareersInternal/\nDisallow: /refreshFacet/\n"


def page(title="Senior Data Engineer", posted="2026-12-02", country="United States of America",
         city="US, IL, Chicago", **extra):
    """Same shape as a real Workday page (checked against NVIDIA's site, 2026-12-23)."""
    jp = {"@context": "http://schema.org", "@type": "JobPosting", "title": title, "datePosted": posted,
          "employmentType": "FULL_TIME", "description": "Build Snowflake and Python pipelines. " * 5,
          "hiringOrganization": {"@type": "Organization", "name": "2100 ACME USA"},
          "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress", "addressCountry": country,
                                                          "addressLocality": city}}, **extra}
    return f'<html><script type="application/ld+json">{json.dumps(jp)}</script></html>'


def sitemap(*links):
    return ('<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<url><loc>{u}</loc></url>" for u in links) + "</urlset>")


class Web:
    def __init__(self, pages):
        self.pages, self.calls, self.delays = pages, [], {}

    def fetch(self, url):
        self.calls.append(url)
        p = self.pages.get(url, (404, ""))
        return p if isinstance(p, tuple) else (200, p)

    def slow_down(self, url, seconds):
        self.delays[url] = seconds

    def opened(self):
        return [u for u in self.calls if "/job/" in u]


DE = f"{SITE}/job/US-IL-Chicago/Senior-Data-Engineer_JR1005"
OLD = f"{SITE}/job/US-IL-Chicago/Data-Analyst_JR1001"
IN_ = f"{SITE}/job/India-Bengaluru/Data-Engineer_JR1006"
NURSE = f"{SITE}/job/US-IL-Chicago/Registered-Nurse_JR1007"
SECRET = f"{HOST}/CareersInternal/job/US-IL-Chicago/Data-Engineer_JR1008"
ELSEWHERE = "https://evil.example/job/US-IL-Chicago/Data-Engineer_JR1009"


def web(**over):
    pages = {f"{HOST}/robots.txt": ROBOTS, f"{SITE}/siteMap.xml": sitemap(OLD, DE, IN_, NURSE, SECRET, ELSEWHERE),
             DE: page(), OLD: page("Data Analyst", posted="2026-08-01")}
    pages.update(over.get("pages", {}))
    return Web(pages)


def crawl(site, w, now=NOW, max_pages=40):
    return site.crawl(w, now=now, since=now - timedelta(days=30), max_pages=max_pages, recheck_days=3)


def new_site(state=None):
    return CareerSite({"name": "Acme", "url": SITE}, "job-finder-feed", state)


def test_opens_only_allowed_us_tech_links_and_keeps_recent_ones():
    w, site = web(), new_site()
    stats = crawl(site, w)
    assert w.opened() == [DE, OLD]  # newest first; India, nurse, disallowed and other-host links never opened
    assert stats == {"new": 1, "opened": 2, "closed": 0, "waiting": 0}
    (job,) = site.jobs.values()
    assert (job.title, job.company, job.location) == ("Senior Data Engineer", "Acme", "Chicago, IL")
    assert job.us is True and job.employment_type == "full_time" and job.families == ["data"]
    assert job.id.startswith("careers:acme:")


def test_second_run_opens_nothing_new():
    site = new_site()
    crawl(site, web())
    state = json.loads(json.dumps(site.state()))
    w = web()
    again = new_site(state)
    stats = crawl(again, w, now=NOW + timedelta(hours=1))
    assert w.opened() == [] and stats["opened"] == 0
    assert list(again.jobs) == [DE]


def test_closed_job_is_dropped_on_recheck_but_outage_and_missing_from_sitemap_are_not():
    site = new_site()
    crawl(site, web())
    state = json.dumps(site.state())
    later = NOW + timedelta(days=4)

    # Some Workday sitemaps list only the newest 100 jobs: not listed does not mean closed.
    s = new_site(json.loads(state))
    crawl(s, web(pages={f"{SITE}/siteMap.xml": sitemap()}), now=later)
    assert list(s.jobs) == [DE]
    s = new_site(json.loads(state))
    crawl(s, web(pages={DE: (503, "")}), now=later)
    assert list(s.jobs) == [DE]
    for gone in ((404, ""), "<html>This job is no longer available</html>"):
        s = new_site(json.loads(state))
        assert crawl(s, web(pages={DE: gone}), now=later)["closed"] == 1
        assert not s.jobs


def test_page_limit_spreads_a_backlog_over_runs_and_still_rechecks():
    links = [f"{SITE}/job/US-IL-Chicago/Data-Engineer_JR{n}" for n in range(2000, 2010)]
    w = Web({f"{HOST}/robots.txt": ROBOTS, f"{SITE}/siteMap.xml": sitemap(*links), **{u: page() for u in links}})
    site = new_site()
    assert crawl(site, w, max_pages=4) == {"new": 4, "opened": 4, "closed": 0, "waiting": 6}
    assert w.opened() == links[:5:-1]  # highest requisition numbers first
    w.calls.clear()
    stats = crawl(site, w, now=NOW + timedelta(days=4), max_pages=4)
    assert stats["opened"] == 4 and stats["new"] == 3  # one slot kept for a re-check


def test_failed_pages_are_retried_a_few_times_only():
    site, w = new_site(), web(pages={DE: (500, ""), OLD: (500, "")})
    for h in range(5):
        crawl(site, w, now=NOW + timedelta(hours=h))
    assert w.opened().count(DE) == 3


@pytest.mark.parametrize("robots", [(503, ""), (403, ""), "User-agent: *\nDisallow: /\n",
                                    "User-agent: *\nAllow: /\n\nUser-agent: job-finder-feed\nDisallow: /\n"])
def test_never_crawls_when_robots_says_no_or_is_unavailable(robots):
    w = web(pages={f"{HOST}/robots.txt": robots})
    crawl(new_site(), w)
    assert w.calls == [f"{HOST}/robots.txt"]


def test_stops_when_the_site_starts_refusing():
    w = web(pages={DE: (403, "")})
    crawl(new_site(), w)
    assert w.opened() == [DE]


def test_robots_longest_match_wildcards_and_groups():
    r = parse_robots("User-agent: a\nUser-agent: *\nDisallow: /jobs\nAllow: /jobs/open\nDisallow: /*.pdf$\nCrawl-delay: 2\n", "x")
    assert r.allows("https://h/jobs/open/1") and not r.allows("https://h/jobs/1")
    assert not r.allows("https://h/a/b.pdf") and r.allows("https://h/a/b.pdf?x=1")
    assert r.crawl_delay == 2 and r.allows("https://h/")
    assert parse_robots("User-agent: *\nDisallow:\n", "x").allows("https://h/a")


def test_link_filters():
    assert title_from_url(DE) == "Senior Data Engineer"
    assert title_from_url("https://h/job/12345") == ""
    assert worth_opening("https://h/job/12345", True)  # no words in the link: open it to find out
    assert worth_opening(f"{SITE}/job/United-States--Madison--650-Forward-Dr/Data-Engineer_311-1", True)
    assert worth_opening(f"{SITE}/job/MA---Haverhill/Data-Engineer_R1", True)
    assert not worth_opening("https://h/about/data-engineering-blog", True)


def test_posting_fields_for_remote_pay_and_multiple_places():
    f = posting_fields(extract_jobposting(page(
        jobLocationType="TELECOMMUTE", applicantLocationRequirements={"@type": "Country", "name": "USA"},
        baseSalary={"currency": "USD", "value": {"minValue": 60, "maxValue": 75.5, "unitText": "HOUR"}},
        jobLocation=[{"address": {"addressLocality": "London", "addressCountry": "GB"}},
                     {"address": {"addressLocality": "Austin", "addressRegion": "TX", "addressCountry": "US"}}])))
    assert (f["location"], f["us"], f["remote"]) == ("Remote, Austin, TX", True, True)
    assert (f["rate_min"], f["rate_max"]) == (60, 75.5)
    graph = '<script type=application/ld+json>{"@graph":[{"@type":"WebPage"},{"@type":["JobPosting"],"title":"X\ny"}]}</script>'
    assert extract_jobposting(graph)["title"] == "X\ny"
    assert extract_jobposting('<script type="application/ld+json">{broken</script>') is None


def test_expired_posting_is_skipped():
    site = new_site()
    crawl(site, web(pages={DE: page(validThrough="2026-12-01")}))
    assert not site.jobs


def test_state_round_trips_through_the_published_feed(tmp_path):
    (tmp_path / "sites.yml").write_text(f'- {{name: Acme, url: "{SITE}"}}\n')
    config = {"career_sites_file": "sites.yml", "_config_dir": str(tmp_path), "user_agent": "job-finder-feed/0.1"}
    jobs, stats, state = crawl_career_sites(config, web(), now=NOW, state={})
    assert stats == {"careers/acme": 1}
    out = tmp_path / "site"
    write_site(jobs, out, window_days=30, sources_ok=stats, career_state=state)
    saved = load_career_state(None, None, out / "state" / "c2c_jobs.json")
    w = web()
    jobs2, _, _ = crawl_career_sites(config, w, now=NOW, state=saved)
    assert [j.id for j in jobs2] == [j.id for j in jobs] and w.opened() == []
