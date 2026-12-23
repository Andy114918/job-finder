import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { getPlatformProxy } from "wrangler";
import { JobFeed } from "../src/feed";
import { checkUrl, extractPosting, htmlToText, readJobPage, robotsAllows, type Fetcher } from "../src/jobpage";
import { JobFinderService } from "../src/service";

const HOST = "https://acme.wd5.myworkdayjobs.com";
const JOB = `${HOST}/Careers/job/US-IL-Chicago/Senior-Data-Engineer_JR1005`;
const posting = {
	"@context": "http://schema.org", "@type": "JobPosting", title: "Senior Data Engineer", datePosted: "2026-12-02",
	employmentType: "FULL_TIME", description: "&lt;p&gt;Build Snowflake pipelines.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python &amp;amp; SQL&lt;/li&gt;&lt;/ul&gt;",
	hiringOrganization: { name: "Acme" },
	jobLocation: { address: { addressLocality: "Chicago", addressRegion: "IL", addressCountry: "US" } },
	baseSalary: { currency: "USD", value: { minValue: 120000, maxValue: 150000, unitText: "YEAR" } },
};
const page = (jp: object) => `<html><title>x</title><script type="application/ld+json">${JSON.stringify(jp)}</script></html>`;

function web(pages: Record<string, string | Response>) {
	const calls: string[] = [];
	const fetcher: Fetcher = async (url) => {
		calls.push(url);
		const p = pages[url];
		if (p instanceof Response) return p.clone();
		return p === undefined ? new Response("", { status: 404 }) : new Response(p, { headers: { "content-type": "text/html" } });
	};
	return { calls, fetcher };
}
const redirect = (to: string) => new Response(null, { status: 302, headers: { location: to } });

describe("readJobPage", () => {
	it("reads the structured posting", async () => {
		const { fetcher, calls } = web({ [`${HOST}/robots.txt`]: "User-agent: *\nAllow: /Careers/", [JOB]: page(posting) });
		expect(await readJobPage(JOB + "#apply", fetcher)).toMatchObject({
			structured: true, title: "Senior Data Engineer", company: "Acme", location: "Chicago, IL, US",
			pay: "USD 120000–150000 (year)", employment_type: "full_time", description: "Build Snowflake pipelines.\n\nPython & SQL",
		});
		expect(calls).toEqual([`${HOST}/robots.txt`, JOB]);
	});

	it("falls back to page text, and says so when there is none", async () => {
		const body = `<html><title>Data Engineer &amp; more</title><nav>Menu</nav><p>${"Real job text. ".repeat(40)}</p></html>`;
		const r = await readJobPage("https://jobs.example.com/1", web({ "https://jobs.example.com/1": body }).fetcher);
		expect(r).toMatchObject({ structured: false, title: "Data Engineer & more" });
		expect(r.description).not.toContain("Menu");
		await expect(readJobPage("https://jobs.example.com/1", web({ "https://jobs.example.com/1": "<div id=root></div>" }).fetcher)).rejects.toThrow(/paste/);
	});

	it("does not open the page when robots.txt forbids it or can't be read", async () => {
		for (const robots of ["User-agent: *\nDisallow: /", new Response("", { status: 403 }), new Response("", { status: 503 })]) {
			const { fetcher, calls } = web({ [`${HOST}/robots.txt`]: robots, [JOB]: page(posting) });
			await expect(readJobPage(JOB, fetcher)).rejects.toThrow(/paste/);
			expect(calls).not.toContain(JOB);
		}
	});

	it("re-checks redirects: internal targets and forbidden sites are refused", async () => {
		for (const to of ["http://169.254.169.254/latest", "https://localhost/x", "https://www.linkedin.com/jobs/view/1"]) {
			const { fetcher, calls } = web({ [JOB]: redirect(to) });
			await expect(readJobPage(JOB, fetcher)).rejects.toThrow();
			expect(calls).not.toContain(to);
		}
		const other = "https://careers.example.com/closed/1";
		const { fetcher, calls } = web({ [JOB]: redirect(other), "https://careers.example.com/robots.txt": "User-agent: *\nDisallow: /closed", [other]: page(posting) });
		await expect(readJobPage(JOB, fetcher)).rejects.toThrow(/doesn't allow/);
		expect(calls).not.toContain(other);
	});

	it("reports a closed posting", async () => {
		await expect(readJobPage(JOB, web({}).fetcher)).rejects.toThrow(/closed/);
	});
});

describe("helpers", () => {
	it("accepts only public https links", () => {
		expect(checkUrl("http://jobs.example.com/1").href).toBe("https://jobs.example.com/1");
		for (const bad of ["nope", "file:///etc/passwd", "https://127.0.0.1/", "https://[::1]/", "https://2130706433/", "https://intranet/",
			"https://a.internal/", "https://user:pw@x.com/", "https://x.com:8443/", "https://uk.linkedin.com/jobs/1"]) {
			expect(() => checkUrl(bad), bad).toThrow();
		}
		expect(checkUrl("https://notlinkedin.com/").hostname).toBe("notlinkedin.com");
	});
	it("follows robots.txt precedence like the Python crawler", () => {
		const r = "User-agent: a\nUser-agent: *\nDisallow: /jobs\nAllow: /jobs/open\nDisallow: /*.pdf$";
		expect(robotsAllows(r, "/jobs/open/1")).toBe(true);
		expect(robotsAllows(r, "/jobs/1")).toBe(false);
		expect(robotsAllows(r, "/a/b.pdf")).toBe(false);
		expect(robotsAllows(r, "/a/b.pdf?x=1")).toBe(true);
		expect(robotsAllows("User-agent: *\nDisallow: /\n\nUser-agent: job-finder-mcp\nDisallow:", "/x")).toBe(true);
	});
	it("handles @graph, broken JSON and raw line breaks", () => {
		expect(extractPosting('<script type=application/ld+json>{bad</script><script type="application/ld+json">{"@graph":[{"@type":["JobPosting"],"title":"X\ny"}]}</script>')?.title).toBe("X y");
		expect(htmlToText("a<script>evil()</script><br>b &amp; c")).toBe("a \nb & c".replace(" \n", "\n"));
	});
});

describe("service.readJobPage", () => {
	let proxy: Awaited<ReturnType<typeof getPlatformProxy<Env>>>;
	beforeAll(async () => { proxy = await getPlatformProxy<Env>({ configPath: "wrangler.jsonc", persist: false }); });
	afterAll(async () => { await proxy?.dispose(); });

	it("labels the text as untrusted and flags a job already applied to", async () => {
		const { fetcher } = web({ [JOB]: page(posting) });
		const svc = new JobFinderService(proxy.env.DB, new JobFeed({ getJson: async () => null }), () => new Date("2026-12-04T00:00:00Z"), fetcher);
		const first = await svc.readJobPage(JOB);
		expect(first.already_applied).toBe(false);
		expect(first.notice).toMatch(/third-party text/);
		expect(first.job_posting).toContain("Snowflake");
		await svc.logApplication({ url: JOB, title: first.title, company: first.company });
		expect(await svc.readJobPage(JOB)).toMatchObject({ already_applied: { already_applied: true } });
	});
});
