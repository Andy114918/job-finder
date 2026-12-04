import { describe, expect, it } from "vitest";
import { emptyAppliedIndex, searchRows } from "../src/search";
import { DEFAULT_PROFILE, type IndexRow } from "../src/types";
import { normalizeTitle } from "../src/fingerprint";

const NOW = new Date("2026-12-04T00:00:00Z");
function row(id: string, title: string, sk: string[] = [], extra: Partial<IndexRow> = {}): IndexRow {
	return {
		id, title, nt: normalizeTitle(title), company: "Co", client: null, location: "Remote", remote: true, us: true,
		type: "contract", terms: [], visa: [], posted: "2026-12-03T00:00:00+00:00", url: `https://x/${id}`, email: null,
		rate: null, salary: null, source: "t", fam: ["data"], cl: id, kh: [], sh: "", sk, ...extra,
	};
}
const profile = { ...DEFAULT_PROFILE, target_roles: ["Data Engineer"], skills: ["snowflake", "airflow", "python", "sql"] };
const run = (rows: IndexRow[], p = profile) =>
	searchRows(rows, p, { days: 10, limit: 20, include_applied: false }, emptyAppliedIndex(), NOW).results.map((r) => r.id);

describe("title matching", () => {
	it("keeps full matches regardless of seniority and synonyms", () => {
		expect(run([row("a", "Sr. Data Engineer - Remote"), row("b", "Lead Data Developer"), row("c", "Principal Data Engineer II")]))
			.toEqual(expect.arrayContaining(["a", "b", "c"]));
	});
	it("keeps same-role-type partial matches backed by two skills", () => {
		expect(run([
			row("a", "Analytics Engineer", ["snowflake", "airflow"]),
			row("b", "Databricks Engineer", ["python", "sql"]),
			row("c", "Analytics Engineer", ["snowflake"]),
		]).sort()).toEqual(["a", "b"]);
	});
	it("needs three skills when only the domain matches", () => {
		expect(run([row("a", "Data Analyst", ["sql", "python"]), row("b", "Data Analyst", ["sql", "python", "snowflake"])])).toEqual(["b"]);
	});
	it("drops unrelated roles", () => {
		expect(run([row("a", "Account Executive", ["sql", "python", "snowflake"]), row("b", "Java Developer", ["sql"])])).toEqual([]);
	});
	it("filters by visa, contract terms and pay", () => {
		const p = { ...profile, visa_status: "h1b" as const, contract_terms: ["c2c" as const], min_hourly_rate: 70 };
		const rows = [
			row("ok", "Data Engineer", [], { terms: ["c2c"], rate: [75, null] }),
			row("noh1b", "Data Engineer", [], { visa: ["no_h1b"] }),
			row("w2only", "Data Engineer", [], { terms: ["no_c2c", "w2"] }),
			row("cheap", "Data Engineer", [], { rate: [55, 60] }),
		];
		const res = searchRows(rows, p, { days: 10, limit: 20, include_applied: false }, emptyAppliedIndex(), NOW);
		expect(res.results.map((r) => r.id)).toEqual(["ok"]);
		expect(res.dropped).toMatchObject({ "visa:no_h1b": 1, contract_terms: 1, pay_below_minimum: 1 });
	});
	it("keeps no-sponsorship and citizen/GC-only jobs for citizens and green card holders only", () => {
		const rows = [
			row("open", "Data Engineer", []),
			row("nosp", "Data Engineer", [], { visa: ["no_sponsorship"] }),
			row("uscgc", "Data Engineer", [], { visa: ["usc_gc_only"] }),
		];
		for (const status of ["us_citizen", "green_card"] as const) {
			expect(run(rows, { ...profile, visa_status: status }).sort()).toEqual(["nosp", "open", "uscgc"]);
		}
		for (const status of ["gc_ead", "h4_ead", "h1b", "opt", "stem_opt", "cpt", "tn", "other"] as const) {
			expect(run(rows, { ...profile, visa_status: status })).toEqual(["open"]);
		}
	});
	it("respects on-site locations unless the job is remote", () => {
		const p = { ...profile, locations: ["Chicago, IL"], remote_ok: true };
		const rows = [
			row("chi", "Data Engineer", [], { location: "Chicago, IL", remote: null }),
			row("il", "Data Engineer", [], { location: "Naperville, IL", remote: null }),
			row("tx", "Data Engineer", [], { location: "Dallas, TX", remote: null }),
			row("rem", "Data Engineer", [], { location: "Remote", remote: true }),
		];
		expect(run(rows, p).sort()).toEqual(["chi", "il", "rem"]);
	});
});

describe("already-applied matching", () => {
	it("treats two openings on one company board as different jobs, but catches vendor reposts", async () => {
		const { addSim, matchApplied } = await import("../src/search");
		const applied = emptyAppliedIndex();
		applied.byKey.set("c:same-company-title-city", 1);
		applied.jobOf.set(1, "greenhouse:reddit:100");
		addSim(applied, "0123456789abcdef", 1);
		// Another opening on Reddit's own board with the same title/city/template: not a duplicate.
		expect(matchApplied({ id: "greenhouse:reddit:200", kh: ["c:same-company-title-city"], sh: "0123456789abcdee" }, applied)).toBeNull();
		// The same opening, or a vendor's repost of it: duplicate.
		expect(matchApplied({ id: "greenhouse:reddit:100", kh: ["c:same-company-title-city"] }, applied)?.application_id).toBe(1);
		expect(matchApplied({ id: "corptocorp:9", kh: ["c:same-company-title-city"] }, applied)?.reason).toMatch(/same company/);
		expect(matchApplied({ id: "corptocorp:9", kh: [], sh: "0123456789abcdee" }, applied)?.reason).toMatch(/description/);
	});
});

describe("synonyms count once", () => {
	it("does not give 'Developer Infrastructure' engineer roles a full AI Engineer match", () => {
		const p = { ...profile, target_roles: ["AI Engineer"] };
		expect(run([row("x", "Senior Software Engineer, Developer Infrastructure", ["python", "spark"])], p)).toEqual([]);
	});
});
