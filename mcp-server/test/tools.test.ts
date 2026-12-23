/** The tools as Claude sees them: list over a real MCP client, then call a few. */
import { readFile } from "node:fs/promises";
import { Client } from "@modelcontextprotocol/client";
import { InMemoryTransport, McpServer } from "@modelcontextprotocol/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { getPlatformProxy } from "wrangler";
import { JobFeed, type FeedSource } from "../src/feed";
import { isAllowedLogin, ownerLogins } from "../src/owner";
import { JobFinderService } from "../src/service";
import { registerTools } from "../src/tools";

const SITE = new URL("../../shared/fixture-site/", import.meta.url);
const feed: FeedSource = {
	async getJson<T>(path: string) {
		try {
			return JSON.parse(await readFile(new URL(path, SITE), "utf-8")) as T;
		} catch {
			return null;
		}
	},
};

let proxy: Awaited<ReturnType<typeof getPlatformProxy<Env>>>;
let client: Client;

function parse(res: any) {
	return JSON.parse(res.content[0].text);
}

beforeAll(async () => {
	proxy = await getPlatformProxy<Env>({ configPath: "wrangler.jsonc", persist: false });
	const svc = new JobFinderService(proxy.env.DB, new JobFeed(feed), () => new Date("2026-12-04T00:00:00Z"));
	const server = new McpServer({ name: "job-finder", version: "test" });
	registerTools(server, svc);
	const [a, b] = InMemoryTransport.createLinkedPair();
	await server.connect(a);
	client = new Client({ name: "test-client", version: "1" });
	await client.connect(b);
});
afterAll(async () => {
	await client?.close();
	await proxy?.dispose();
});

describe("MCP tools", () => {
	it("lists every tool with a JSON schema and annotations", async () => {
		const { tools } = await client.listTools();
		expect(tools.map((t) => t.name).sort()).toEqual([
			"check_already_applied", "feed_status", "followups_due", "get_job_details", "get_profile",
			"import_applications", "list_applications", "log_application", "read_job_page", "remember_skills", "save_profile", "search_jobs",
			"update_application",
		]);
		const search = tools.find((t) => t.name === "search_jobs")!;
		expect(search.inputSchema.type).toBe("object");
		expect(Object.keys(search.inputSchema.properties ?? {})).toContain("days");
		expect(search.annotations?.readOnlyHint).toBe(true);
	});

	it("runs a save -> search -> details -> log flow through MCP", async () => {
		await client.callTool({
			name: "save_profile",
			arguments: { target_roles: ["Data Engineer"], visa_status: "h1b", job_types: ["contract"], contract_terms: ["c2c"] },
		});
		const search = parse(await client.callTool({ name: "search_jobs", arguments: { days: 10 } }));
		expect(search.results.length).toBeGreaterThan(0);
		const first = search.results[0];
		const details = parse(await client.callTool({ name: "get_job_details", arguments: { job_id: first.id } }));
		expect(details.notice).toMatch(/third-party text/);
		const logged = parse(await client.callTool({ name: "log_application", arguments: { job_id: first.id, channel: "email" } }));
		expect(logged.logged).toBe(true);
	});

	it("saves the resume location and remembers skills across answers", async () => {
		await client.callTool({
			name: "save_profile",
			arguments: { resume_location: { storage: "google_drive", folder: "folder123", folder_name: "Resumes", master: "file456", master_name: "Resume.pdf", pages: 1 } },
		});
		await client.callTool({ name: "remember_skills", arguments: { have: ["Airflow", "dbt"], dont_have: ["Kubernetes"] } });
		const second = parse(await client.callTool({ name: "remember_skills", arguments: { have: ["kubernetes"], dont_have: ["DBT"] } }));
		expect(second.confirmed_skills).toEqual(["Airflow", "kubernetes"]);
		expect(second.declined_skills).toEqual(["DBT"]);
		const profile = parse(await client.callTool({ name: "get_profile", arguments: {} }));
		expect(profile.resume_location).toMatchObject({ storage: "google_drive", folder: "folder123", pages: 1 });
		const bad: any = await client.callTool({ name: "save_profile", arguments: { resume_location: { storage: "dropbox", folder: "x", master: "y" } } });
		expect(bad.isError).toBe(true);
	});

	it("saves contact details, links, papers, patents and projects for emails", async () => {
		await client.callTool({
			name: "save_profile",
			arguments: {
				contact: { email: "alex@example.com", phone: "+1 555-010-0100", city: "Chicago, IL" },
				links: [{ label: "LinkedIn", url: "https://www.linkedin.com/in/alex" }, { label: "Portfolio", url: "https://alex.dev" }],
				papers: ["Federated learning for imaging, IEEE 2024"],
				projects: ["Open-source job finder (MCP server on Cloudflare)"],
				resume_location: { storage: "folder", folder: "C:/Resumes", master: "Resume.pdf", email_folder: "C:/Resumes/Job Emails", email_log: "C:/Resumes/Job Emails/Email Log.xlsx" },
			},
		});
		const p = parse(await client.callTool({ name: "get_profile", arguments: {} }));
		expect(p.contact.phone).toBe("+1 555-010-0100");
		expect(p.links).toHaveLength(2);
		expect(p.patents).toEqual([]);
		expect(p.resume_location.email_log).toContain("Email Log.xlsx");
		const bad: any = await client.callTool({ name: "save_profile", arguments: { links: [{ label: "x", url: "not a url" }] } });
		expect(bad.isError).toBe(true);
	});

	it("keeps the email-log columns with each application and uses the follow-up date", async () => {
		const logged = parse(await client.callTool({
			name: "log_application",
			arguments: {
				title: "Senior Data Engineer", company: "Northwind Health", recruiter_email: "priya@northwind.example",
				contact_name: "Priya Raman", subject: "Senior Data Engineer - Alex Kim", follow_up_date: "2026-12-03",
				channel: "email", status: "emailed",
			},
		}));
		expect(logged.logged).toBe(true);
		const list = parse(await client.callTool({ name: "list_applications", arguments: { company: "northwind" } }));
		expect(list.applications[0]).toMatchObject({ contact_name: "Priya Raman", follow_up_at: "2026-12-03" });
		// Follow-up date (Dec 3) is before "today" (Dec 4) even though it was applied today.
		const due = parse(await client.callTool({ name: "followups_due", arguments: { after_days: 7 } }));
		expect(due.applications.map((a: any) => a.contact_name)).toContain("Priya Raman");
		const id = logged.application_id;
		await client.callTool({ name: "update_application", arguments: { application_id: id, status: "interviewing", follow_up_date: null } });
		const after = parse(await client.callTool({ name: "list_applications", arguments: { company: "northwind" } }));
		expect(after.applications[0]).toMatchObject({ status: "interviewing", follow_up_at: null, subject: "Senior Data Engineer - Alex Kim" });
	});

	it("adds the new columns to a database created by an older version", async () => {
		const db = proxy.env.DB;
		const { migrate } = await import("../src/db");
		await db.batch([
			db.prepare("ALTER TABLE applications RENAME TO applications_current"),
			db.prepare(`CREATE TABLE applications (id INTEGER PRIMARY KEY AUTOINCREMENT, applied_at TEXT NOT NULL,
				company TEXT, title TEXT, location TEXT, url TEXT, recruiter_email TEXT, channel TEXT,
				status TEXT NOT NULL DEFAULT 'applied', notes TEXT, job_id TEXT, cluster_id TEXT, simhash TEXT,
				source TEXT, updated_at TEXT NOT NULL)`),
			db.prepare("INSERT INTO applications (applied_at, company, updated_at) VALUES ('2026-11-01', 'OldCo', '2026-11-01')"),
		]);
		try {
			// Two requests upgrading at the same moment must both succeed.
			await Promise.all([migrate(db), migrate(db)]);
			await migrate(db);
			const cols = await db.prepare("PRAGMA table_info(applications)").all<{ name: string }>();
			expect(cols.results.map((c) => c.name)).toEqual(expect.arrayContaining(["contact_name", "subject", "follow_up_at"]));
			const row = await db.prepare("SELECT company, contact_name FROM applications").first();
			expect(row).toEqual({ company: "OldCo", contact_name: null });
		} finally {
			await db.batch([
				db.prepare("DROP TABLE applications"),
				db.prepare("ALTER TABLE applications_current RENAME TO applications"),
			]);
		}
	});

	it("rejects bad input with a validation error instead of crashing", async () => {
		const res: any = await client.callTool({ name: "search_jobs", arguments: { days: 500 } });
		expect(res.isError).toBe(true);
	});
});

describe("owner check", () => {
	it("only allows the configured GitHub logins", () => {
		expect(ownerLogins(" Alice, bob ,")).toEqual(new Set(["alice", "bob"]));
		expect(isAllowedLogin("alice", "ALICE")).toBe(true);
		expect(isAllowedLogin("alice", "mallory")).toBe(false);
		expect(isAllowedLogin("", "alice")).toBe(false);
		expect(isAllowedLogin("alice", undefined)).toBe(false);
	});
});
