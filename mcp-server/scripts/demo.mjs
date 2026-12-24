/**
 * Try the server without any accounts: runs the real search, tracking and duplicate
 * checks on the sample postings in shared/fixture-site, with a temporary local database.
 *
 *   npm run demo
 */
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";

process.env.WRANGLER_LOG ??= "error"; // hide warnings about sign-in secrets, which the demo doesn't need
const { getPlatformProxy } = await import("wrangler");

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const SITE = new URL("../../shared/fixture-site/", import.meta.url);
const NOW = new Date("2026-12-04T00:00:00Z"); // the sample postings are from early December 2026

const tmp = await mkdtemp(join(ROOT, ".demo-"));
let proxy;
try {
	const outfile = join(tmp, "service.mjs");
	await build({
		stdin: { contents: 'export * from "./src/feed"; export * from "./src/service";', resolveDir: ROOT, loader: "ts" },
		bundle: true, format: "esm", platform: "node", outfile, logLevel: "error",
	});
	const { JobFeed, JobFinderService } = await import(pathToFileURL(outfile).href);
	proxy = await getPlatformProxy({ configPath: join(ROOT, "wrangler.jsonc"), persist: false });
	const feed = new JobFeed({
		getJson: async (path) => {
			try { return JSON.parse(await readFile(new URL(path, SITE), "utf-8")); } catch { return null; }
		},
	});
	const jobs = new JobFinderService(proxy.env.DB, feed, () => NOW);

	const show = (res) => {
		for (const r of res.results) {
			console.log(`  ${r.title} | ${r.company ?? "recruiter post"} | ${r.location ?? "location not given"}${r.reposts ? ` | +${r.reposts} repost` : ""}`);
		}
		console.log(`  hidden: ${JSON.stringify(res.filtered_out)}\n`);
	};

	await jobs.saveProfile({
		target_roles: ["Data Engineer", "AI Engineer"],
		skills: ["Snowflake", "Airflow", "Python", "SQL", "dbt"],
		job_types: ["full_time", "contract"], contract_terms: ["c2c", "w2"],
		visa_status: "h1b", locations: ["Chicago, IL"], remote_ok: true,
	});
	console.log("1. Search: data and AI engineer jobs, last 10 days, needs sponsorship (sample data)");
	const first = await jobs.search({ days: 10 });
	show(first);

	const pick = first.results.find((r) => r.reposts) ?? first.results[0];
	await jobs.logApplication({ job_id: pick.id, channel: "email" });
	console.log(`2. Apply to "${pick.title}", then search again: its reposts are gone too`);
	show(await jobs.search({ days: 10 }));

	const { job_posting } = await jobs.jobDetails(pick.id);
	const check = await jobs.checkAlreadyApplied({ title: "Data Engineer (Healthcare)", company: "Some Other Vendor", description: job_posting });
	console.log("3. Another vendor sends the same job under a new title");
	console.log(`  already applied: ${check.already_applied}\n  ${check.advice ?? ""}`);
} finally {
	await proxy?.dispose();
	await rm(tmp, { recursive: true, force: true });
}
