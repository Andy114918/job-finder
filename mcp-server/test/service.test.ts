/**
 * End-to-end: search the feed the Python pipeline built from the test fixtures
 * (shared/fixture-site) with a real local D1 database from wrangler.
 */
import { readFile } from "node:fs/promises";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { getPlatformProxy } from "wrangler";
import { JobFeed, type FeedSource } from "../src/feed";
import { JobFinderService, UNTRUSTED_NOTICE } from "../src/service";

const SITE = new URL("../../shared/fixture-site/", import.meta.url);
const NOW = new Date("2026-12-04T00:00:00Z");

class DirFeed implements FeedSource {
	reads: string[] = [];
	async getJson<T>(path: string): Promise<T | null> {
		this.reads.push(path);
		try {
			return JSON.parse(await readFile(new URL(path, SITE), "utf-8")) as T;
		} catch {
			return null;
		}
	}
}

let proxy: Awaited<ReturnType<typeof getPlatformProxy<Env>>>;
let svc: JobFinderService;
let feed: DirFeed;

beforeAll(async () => {
	proxy = await getPlatformProxy<Env>({ configPath: "wrangler.jsonc", persist: false });
	feed = new DirFeed();
	svc = new JobFinderService(proxy.env.DB, new JobFeed(feed), () => NOW);
});
afterAll(async () => proxy?.dispose());

describe("job finder service", () => {
	it("asks for a profile before searching", async () => {
		const res = (await svc.search({})) as { error?: string };
		expect(res.error).toMatch(/save a profile/i);
	});

	it("saves a profile and hides the resume text by default", async () => {
		await svc.saveProfile({
			target_roles: ["Data Engineer", "AI Engineer"],
			skills: ["Snowflake", "Airflow", "Python", "SQL", "dbt"],
			job_types: ["full_time", "contract"],
			contract_terms: ["c2c", "w2"],
			visa_status: "h1b",
			locations: ["Chicago, IL"],
			remote_ok: true,
			resume_text: "Anon Engineer - Data Engineer with Snowflake and Airflow ...",
		});
		const p = (await svc.getProfile(false)) as { resume_text: string; configured: boolean };
		expect(p.configured).toBe(true);
		expect(p.resume_text).toMatch(/^\[saved, \d+ characters/);
		const full = (await svc.getProfile(true)) as { resume_text: string };
		expect(full.resume_text).toContain("Snowflake and Airflow");
	});

	it("searches only the shards it needs and applies the profile", async () => {
		feed.reads = [];
		const res = (await svc.search({ days: 10 })) as any;
		// data + ai_ml families only: the cloud_devops shard is never downloaded.
		expect(feed.reads.some((r) => r.includes("cloud_devops"))).toBe(false);
		const ids = res.results.map((r: any) => r.id);
		// The two vendors' posts of the same requirement collapse into one result.
		expect(ids.filter((id: string) => id === "c2cx:1001" || id === "c2cx:1002")).toHaveLength(1);
		const c2c = res.results.find((r: any) => r.id === "c2cx:1002" || r.id === "c2cx:1001");
		expect(c2c.reposts).toBe(1);
		// Greenhouse role says "will not sponsor" -> hidden for an H-1B profile.
		expect(ids).not.toContain("greenhouse:acme:111");
		expect(res.filtered_out["visa:no_sponsorship"]).toBe(1);
		// Lever AI Engineer in Chicago matches by location; Ashby remote contract matches too.
		expect(ids).toContain("lever:beta:lv-1");
		expect(ids).toContain("ashby:gamma:as-1");
		expect(res.searched.role_families.sort()).toEqual(["ai_ml", "data"]);
	});

	it("returns full details wrapped as untrusted text", async () => {
		const d = (await svc.jobDetails("c2cx:1002")) as any;
		expect(d.recruiter_email).toBe("jobs@beta-consulting.example");
		expect(d.notice).toBe(UNTRUSTED_NOTICE);
		expect(d.job_posting).toContain("Snowflake");
		expect(d.keys).toBeUndefined();
	});

	it("logs an application and then hides every repost of that requirement", async () => {
		const logged = (await svc.logApplication({ job_id: "c2cx:1001", channel: "email" })) as any;
		expect(logged.logged).toBe(true);

		const again = (await svc.logApplication({ job_id: "c2cx:1002" })) as any;
		expect(again.logged).toBe(false);
		expect(again.reason).toMatch(/reposted|description/);

		const res = (await svc.search({ days: 10 })) as any;
		const ids = res.results.map((r: any) => r.id);
		expect(ids).not.toContain("c2cx:1001");
		expect(ids).not.toContain("c2cx:1002");
		expect(res.filtered_out.already_applied).toBeGreaterThanOrEqual(1);
	});

	it("catches a job found elsewhere (e.g. Indeed) by its description", async () => {
		const detail = (await svc.jobDetails("c2cx:1001")) as any;
		const check = (await svc.checkAlreadyApplied({
			title: "Data Engineer (Healthcare)",
			company: "Some Other Vendor",
			description: "Posted on another board. " + detail.job_posting,
		})) as any;
		expect(check.already_applied).toBe(true);
		expect(check.advice).toMatch(/double submission/);
	});

	it("imports a tracker, skips duplicates, and lists follow-ups", async () => {
		const imp = (await svc.importApplications([
			{ company: "Acme", title: "Senior Data Engineer, Platform", location: "Remote, United States", applied_at: "2026-11-20T10:00:00Z" },
			{ company: "Acme", title: "Senior Data Engineer, Platform", location: "Remote, United States" },
			{ notes: "no title or company" },
		])) as any;
		expect(imp.imported).toBe(1);
		expect(imp.skipped_as_duplicates_or_incomplete).toBe(2);
		const due = (await svc.followupsDue(4)) as any;
		expect(due.applications.map((a: any) => a.company)).toContain("Acme");
		const list = (await svc.listApplications({ limit: 10 })) as any;
		expect(list.total_tracked).toBe(2);
		const upd = (await svc.updateApplication(list.applications[0].id, { status: "interviewing" })) as any;
		expect(upd.application.status).toBe("interviewing");
	});

	it("reports feed status", async () => {
		const s = (await svc.feedStatus()) as any;
		expect(s.total_jobs).toBe(6);
		expect(s.families.data).toMatch(/3 days/);
	});
});
