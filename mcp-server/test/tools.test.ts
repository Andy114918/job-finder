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
			"import_applications", "list_applications", "log_application", "remember_skills", "save_profile", "search_jobs",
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
