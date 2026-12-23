/**
 * Pure search logic: which shards to read, which rows to drop and why, how to
 * rank the rest, and how to spot jobs the user already applied to.
 * No Cloudflare APIs here, so it runs the same in tests.
 */

import { normalizeTitle, SIMHASH_MAX_DISTANCE } from "./fingerprint";
import type { FeedMeta, IndexRow, Profile, VisaStatus } from "./types";

// Same role families as ingest/jobfinder/models.py FAMILIES.
const FAMILIES: Record<string, RegExp> = {
	data: /\b(data|etl|elt|warehouse|lakehouse|big ?data|analytics|databricks|snowflake|spark|hadoop|informatica|dba|database|sql|power ?bi|tableau|bi developer|data model(l)?er)\b/i,
	ai_ml: /\b(ai|a\.i\.|ml|machine learning|gen ?ai|generative|llm|data scientist|nlp|computer vision|mlops|deep learning|prompt engineer|agentic|rag)\b/i,
	software: /\b(developer|software|full ?stack|back ?end|front ?end|java|python|\.net|c#|react|angular|node(\.js)?|golang|mobile|ios|android|programmer|application engineer|salesforce|servicenow)\b/i,
	cloud_devops: /\b(devops|dev ops|sre|site reliability|cloud|aws|azure|gcp|kubernetes|platform engineer|infrastructure|network|systems? engineer|linux|terraform)\b/i,
	security: /\b(security|cyber|iam|soc analyst|identity|pki|sailpoint|okta)\b/i,
	qa: /\b(qa|quality assurance|test(er|ing)?|sdet|automation engineer)\b/i,
	pm_ba: /\b(business analyst|project manager|program manager|scrum master|product manager|product owner|delivery manager)\b/i,
};

export function familiesFor(text: string): string[] {
	const fams = Object.entries(FAMILIES).filter(([, re]) => re.test(text)).map(([f]) => f);
	return fams.length ? fams : ["other"];
}

/** Max index shards one search may read: Workers' free plan allows 50 subrequests. */
export const MAX_SHARDS = 40;

export function planShards(
	meta: FeedMeta,
	roleTexts: string[],
	days: number,
	now: Date,
): { shards: { fam: string; day: string }[]; families: string[]; truncated: boolean } {
	const fams = new Set<string>();
	for (const r of roleTexts) for (const f of familiesFor(r)) fams.add(f);
	if (fams.size === 0) for (const f of Object.keys(meta.shards)) fams.add(f);
	const cutoff = isoDay(new Date(now.getTime() - days * 86400_000));
	const shards: { fam: string; day: string }[] = [];
	for (const fam of fams) {
		for (const day of meta.shards[fam] ?? []) if (day >= cutoff) shards.push({ fam, day });
	}
	shards.sort((a, b) => (a.day < b.day ? 1 : a.day > b.day ? -1 : 0));
	return { shards: shards.slice(0, MAX_SHARDS), families: [...fams], truncated: shards.length > MAX_SHARDS };
}

export function isoDay(d: Date): string {
	return d.toISOString().slice(0, 10);
}

// ---------- already-applied matching ----------

export interface AppliedIndex {
	byKey: Map<string, number>;
	byCluster: Map<string, number>;
	/** SimHashes of past applications, pre-split into two 32-bit halves. */
	sims: { hi: number; lo: number; id: number }[];
	/** (band * 256 + byte) -> indexes into sims. With 8 bands of 8 bits, two hashes within
	 * 7 bits must share a whole band, so 8 lookups find every near match. */
	bands: Map<number, number[]>;
	/** application id -> the job id it was logged with (when it came from the feed). */
	jobOf: Map<number, string>;
}

export function emptyAppliedIndex(): AppliedIndex {
	return { byKey: new Map(), byCluster: new Map(), sims: [], bands: new Map(), jobOf: new Map() };
}

/** "greenhouse:stripe" for company-board job ids ("greenhouse:stripe:123"), else null. */
export function atsBoard(jobId: string | null | undefined): string | null {
	if (!jobId) return null;
	const parts = jobId.split(":");
	return parts.length >= 3 && (parts[0] === "greenhouse" || parts[0] === "lever" || parts[0] === "ashby" || parts[0] === "careers")
		? `${parts[0]}:${parts[1]}`
		: null;
}

function splitHash(sh: string): [number, number] | null {
	if (!sh || sh.length !== 16) return null;
	const hi = parseInt(sh.slice(0, 8), 16);
	const lo = parseInt(sh.slice(8), 16);
	return Number.isFinite(hi) && Number.isFinite(lo) ? [hi >>> 0, lo >>> 0] : null;
}

/** Band b (0 = most significant byte of the hex string) of a split hash. */
function bandByte(hi: number, lo: number, b: number): number {
	return b < 4 ? (hi >>> (24 - 8 * b)) & 0xff : (lo >>> (24 - 8 * (b - 4))) & 0xff;
}

export function addSim(idx: AppliedIndex, sh: string, id: number): void {
	const parts = splitHash(sh);
	if (!parts) return;
	const [hi, lo] = parts;
	const i = idx.sims.push({ hi, lo, id }) - 1;
	for (let b = 0; b < 8; b++) {
		const k = b * 256 + bandByte(hi, lo, b);
		const list = idx.bands.get(k);
		if (list) list.push(i);
		else idx.bands.set(k, [i]);
	}
}

function popcount32(x: number): number {
	x = x - ((x >>> 1) & 0x55555555);
	x = (x & 0x33333333) + ((x >>> 2) & 0x33333333);
	return (((x + (x >>> 4)) & 0x0f0f0f0f) * 0x01010101) >>> 24;
}

const KEY_REASON: Record<string, string> = {
	u: "same posting link",
	p: "same posting",
	r: "same recruiter and role",
	c: "same company/client, role and city",
};

export function matchApplied(
	target: { id?: string | null; kh: string[]; cl?: string | null; sh?: string | null },
	applied: AppliedIndex,
): { application_id: number; reason: string } | null {
	// Two different postings on the same company board are separate openings: only an exact
	// match (same link / same post) counts between them, never title, city or description.
	const board = atsBoard(target.id);
	const separate = (appId: number) => {
		if (!board) return false;
		const other = applied.jobOf.get(appId);
		return !!other && other !== target.id && atsBoard(other) === board;
	};
	for (const k of target.kh) {
		const id = applied.byKey.get(k);
		if (id === undefined) continue;
		const exact = k[0] === "u" || k[0] === "p";
		if (!exact && separate(id)) continue;
		return { application_id: id, reason: KEY_REASON[k[0]] ?? "same job" };
	}
	if (target.cl) {
		const id = applied.byCluster.get(target.cl);
		if (id !== undefined && !separate(id)) return { application_id: id, reason: "same requirement reposted by another vendor" };
	}
	if (target.sh && applied.sims.length) {
		const parts = splitHash(target.sh);
		if (parts) {
			const [hi, lo] = parts;
			for (let b = 0; b < 8; b++) {
				const bucket = applied.bands.get(b * 256 + bandByte(hi, lo, b));
				if (!bucket) continue;
				for (const i of bucket) {
					const s = applied.sims[i];
					if (popcount32((s.hi ^ hi) >>> 0) + popcount32((s.lo ^ lo) >>> 0) <= SIMHASH_MAX_DISTANCE && !separate(s.id)) {
						return { application_id: s.id, reason: "near-identical job description" };
					}
				}
			}
		}
	}
	return null;
}

// ---------- filtering and ranking ----------

/**
 * Visa flags (from ingest/jobfinder/text.py visa_flags) that rule a job out for each status.
 * "No sponsorship" and "USC/GC only" postings are open only to US citizens and green card holders,
 * so every other status (including GC EAD, H4 EAD, OPT, TN and other) skips them.
 */
const CITIZEN_GC_ONLY = ["usc_gc_only", "no_sponsorship"];
const VISA_BLOCKERS: Record<VisaStatus, string[]> = {
	us_citizen: [],
	green_card: [],
	gc_ead: [...CITIZEN_GC_ONLY],
	h4_ead: [...CITIZEN_GC_ONLY],
	h1b: ["no_h1b", ...CITIZEN_GC_ONLY],
	opt: ["no_opt_cpt", ...CITIZEN_GC_ONLY],
	stem_opt: ["no_opt_cpt", ...CITIZEN_GC_ONLY],
	cpt: ["no_opt_cpt", ...CITIZEN_GC_ONLY],
	tn: [...CITIZEN_GC_ONLY],
	other: [...CITIZEN_GC_ONLY],
};

export interface SearchOptions {
	days: number;
	query?: string;
	limit: number;
	include_applied: boolean;
	remote_only?: boolean;
	job_types?: string[];
}

export interface ResultRow {
	id: string;
	title: string;
	company: string;
	client: string | null;
	location: string;
	remote: boolean | null;
	type: string;
	terms: string[];
	visa: string[];
	posted: string;
	days_ago: number;
	pay: string | null;
	recruiter_email: string | null;
	url: string;
	source: string;
	score: number;
	why: string;
	reposts: number;
	already_applied?: { application_id: number; reason: string };
}

export interface SearchResult {
	results: ResultRow[];
	matched: number;
	dropped: Record<string, number>;
}

// Title words that don't change what the job is, and words that mean the same role.
const SENIORITY = new Set(["senior", "junior", "lead", "principal", "staff", "ii", "iii", "iv", "i", "level", "mid", "associate"]);
const SYNONYM: Record<string, string> = { developer: "engineer", programmer: "engineer", engineering: "engineer", ml: "machine-learning" };

function roleWords(normalized: string): string[] {
	const out: string[] = [];
	for (const w of normalized.split(" ")) {
		if (!w || SENIORITY.has(w)) continue;
		out.push(SYNONYM[w] ?? w);
	}
	return out;
}

function words(s: string): Set<string> {
	return new Set(roleWords(normalizeTitle(s)));
}

/** Share of a role's words needed to count as a title match without help from skills. */
const STRONG_TITLE_MATCH = 0.67;

type LocationMatcher = { city: string; state: RegExp | null };

function compileLocations(prefs: string[]): LocationMatcher[] {
	return prefs.map((pref) => {
		const [cityRaw, stateRaw] = pref.split(",").map((p) => p.trim());
		const city = (cityRaw || "").toLowerCase();
		const state = (stateRaw || (cityRaw && cityRaw.length === 2 ? cityRaw : "") || "").toUpperCase();
		return {
			city: city.length > 2 ? city : "",
			state: /^[A-Z]{2}$/.test(state) ? new RegExp(`(^|[\\s,(/])${state}($|[\\s,)/])`) : null,
		};
	});
}

function locationMatches(row: IndexRow, matchers: LocationMatcher[]): boolean {
	const raw = row.location || "";
	const loc = raw.toLowerCase();
	for (const m of matchers) {
		if (m.city && loc.includes(m.city)) return true;
		if (m.state && m.state.test(raw)) return true;
	}
	return false;
}

function escapeRe(s: string): string {
	return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function isRemote(row: IndexRow): boolean {
	return row.remote === true || /\bremote\b/i.test(row.location || "");
}

function payText(row: IndexRow): string | null {
	if (row.rate) return row.rate[1] ? `$${row.rate[0]}–${row.rate[1]}/hr` : `$${row.rate[0]}/hr`;
	return row.salary;
}

interface Candidate {
	row: IndexRow;
	score: number;
	titleScore: number;
	skillHits: string[];
	daysAgo: number;
	visaOk: boolean;
	remote: boolean;
	applied: { application_id: number; reason: string } | null;
	reposts: number;
}

export function searchRows(
	rows: IndexRow[],
	profile: Profile,
	opts: SearchOptions,
	applied: AppliedIndex,
	now: Date,
): SearchResult {
	const dropped: Record<string, number> = {};
	const drop = (r: string) => (dropped[r] = (dropped[r] ?? 0) + 1);
	const nowMs = now.getTime();
	const cutoff = nowMs - opts.days * 86400_000;
	const roleTexts = opts.query ? [opts.query] : profile.target_roles;
	const roleWordSets = roleTexts.map(words).filter((s) => s.size > 0);
	// The last word of a role is its type: "engineer", "analyst", "scientist", "architect"...
	const roleHeads = new Set(roleTexts.map((r) => roleWords(normalizeTitle(r.split(/[,(/]/)[0])).pop()).filter(Boolean) as string[]);
	const skills = profile.skills.map((s) => s.toLowerCase()).filter(Boolean)
		.map((s) => ({ name: s, re: new RegExp(`(^|[^a-z0-9])${escapeRe(s)}([^a-z0-9]|$)`) }));
	const locMatchers = compileLocations(profile.locations);
	const excludes = profile.exclude_keywords.map((s) => s.toLowerCase()).filter(Boolean);
	const blockers = new Set([
		...(profile.visa_status ? VISA_BLOCKERS[profile.visa_status] : []),
		...(profile.has_clearance ? [] : ["clearance_required"]),
	]);
	const wantTypes = new Set(opts.job_types?.length ? opts.job_types : profile.job_types);
	const wantTerms = new Set<string>(profile.contract_terms);

	const seen = new Set<string>();
	const byCluster = new Map<string, Candidate>();
	const cands: Candidate[] = [];

	for (const row of rows) {
		if (seen.has(row.id)) continue; // a row can sit in several family shards
		seen.add(row.id);

		const posted = Date.parse(row.posted);
		if (!(posted >= cutoff)) { drop("older_than_window"); continue; }
		if (row.us === false) { drop("outside_us"); continue; }
		if (row.type !== "unknown" && wantTypes.size && !wantTypes.has(row.type)) { drop("job_type"); continue; }
		if (row.type === "contract" && wantTerms.size && row.terms.length) {
			if (row.terms.includes("no_c2c")) {
				if (wantTerms.has("c2c") && !wantTerms.has("w2")) { drop("contract_terms"); continue; }
			} else if (!row.terms.some((t) => wantTerms.has(t))) { drop("contract_terms"); continue; }
		}
		let blocked: string | undefined;
		for (const f of row.visa) if (blockers.has(f)) { blocked = f; break; }
		if (blocked) { drop(`visa:${blocked}`); continue; }
		const titleLow = row.title.toLowerCase();
		if (excludes.length && excludes.some((x) => titleLow.includes(x))) { drop("excluded_keyword"); continue; }

		// Title match: share of a target role's words found in the title.
		let titleScore = roleWordSets.length ? 0 : 0.5;
		let sameRoleType = false;
		if (roleWordSets.length) {
			// A Set: "Developer" and "Engineer" both map to "engineer" and must count once.
			const tWords = [...new Set(roleWords(row.nt ?? normalizeTitle(row.title)))];
			sameRoleType = tWords.some((w) => roleHeads.has(w));
			for (const rw of roleWordSets) {
				let hit = 0;
				for (const w of tWords) if (rw.has(w)) hit++;
				if (hit / rw.size > titleScore) titleScore = Math.min(1, hit / rw.size);
			}
		}
		if (titleScore < 0.5) { drop("role_mismatch"); continue; }
		// A partial title match needs skill evidence: two of the user's skills when the role type
		// matches ("Analytics Engineer" for "Data Engineer"), three when only the domain does ("Data Analyst").
		const skillHits: string[] = [];
		if (skills.length) {
			const sk = row.sk ?? [];
			for (const s of skills) if (sk.includes(s.name) || (titleLow.includes(s.name) && s.re.test(titleLow))) skillHits.push(s.name);
		}
		if (titleScore < STRONG_TITLE_MATCH && skillHits.length < (sameRoleType ? 2 : 3)) { drop("role_mismatch"); continue; }

		const remote = isRemote(row);
		if (opts.remote_only && !remote) { drop("not_remote"); continue; }
		if (locMatchers.length && !profile.open_to_relocate && !(remote && profile.remote_ok)
			&& !locationMatches(row, locMatchers)) { drop("location"); continue; }
		if (row.rate && profile.min_hourly_rate && (row.rate[1] ?? row.rate[0]) < profile.min_hourly_rate) { drop("pay_below_minimum"); continue; }

		const appliedMatch = matchApplied(row, applied);
		if (appliedMatch && !opts.include_applied) { drop("already_applied"); continue; }

		// One result per requirement group; count the other vendors' reposts.
		const existing = row.cl ? byCluster.get(row.cl) : undefined;
		if (existing) { existing.reposts++; drop("repost_of_same_requirement"); continue; }

		const daysAgo = Math.max(0, Math.floor((nowMs - posted) / 86400_000));
		const visaOk = row.visa.includes("h1b_ok") || row.visa.includes("sponsorship_available");
		const score = Math.round(
			titleScore * 60 + Math.min(skillHits.length, 4) * 5 + Math.max(0, 10 - daysAgo) + (visaOk ? 5 : 0)
			+ (row.rate || row.salary ? 5 : 0),
		);
		const c: Candidate = { row, score, titleScore, skillHits, daysAgo, visaOk, remote, applied: appliedMatch, reposts: 0 };
		if (row.cl) byCluster.set(row.cl, c);
		cands.push(c);
	}

	cands.sort((a, b) => b.score - a.score || (a.row.posted < b.row.posted ? 1 : -1));
	const results = cands.slice(0, opts.limit).map(toResult);
	return { results, matched: cands.length, dropped };
}

function toResult(c: Candidate): ResultRow {
	const r = c.row;
	const why = [
		`title ${Math.round(c.titleScore * 100)}% match`,
		c.skillHits.length ? `skills: ${c.skillHits.slice(0, 4).join(", ")}` : "",
		c.visaOk ? "visa: H-1B/sponsorship mentioned" : r.visa.length ? `visa notes: ${r.visa.join(", ")}` : "",
		c.remote ? "remote" : "",
	].filter(Boolean).join("; ");
	return {
		id: r.id, title: r.title, company: r.company, client: r.client, location: r.location,
		remote: r.remote, type: r.type, terms: r.terms, visa: r.visa, posted: r.posted.slice(0, 10),
		days_ago: c.daysAgo, pay: payText(r), recruiter_email: r.email, url: r.url, source: r.source,
		score: c.score, why, reposts: c.reposts,
		...(c.applied ? { already_applied: c.applied } : {}),
	};
}
