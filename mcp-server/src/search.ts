/**
 * Pure search logic: which shards to read, which rows to drop and why, how to
 * rank the rest, and how to spot jobs the user already applied to.
 * No Cloudflare APIs here, so it runs the same in tests.
 */

import { hamming, normalizeTitle, SIMHASH_MAX_DISTANCE } from "./fingerprint";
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
	sims: { sh: string; id: number }[];
}

export function emptyAppliedIndex(): AppliedIndex {
	return { byKey: new Map(), byCluster: new Map(), sims: [] };
}

const KEY_REASON: Record<string, string> = {
	url: "same posting link",
	post: "same posting",
	rt: "same recruiter and role",
	ctl: "same company/client, role and city",
};

export function matchApplied(
	target: { keys: string[]; cl?: string | null; sh?: string | null },
	applied: AppliedIndex,
): { application_id: number; reason: string } | null {
	for (const k of target.keys) {
		const id = applied.byKey.get(k);
		if (id !== undefined) return { application_id: id, reason: KEY_REASON[k.split(":", 1)[0]] ?? "same job" };
	}
	if (target.cl) {
		const id = applied.byCluster.get(target.cl);
		if (id !== undefined) return { application_id: id, reason: "same requirement reposted by another vendor" };
	}
	if (target.sh) {
		for (const s of applied.sims) {
			if (hamming(s.sh, target.sh) <= SIMHASH_MAX_DISTANCE) {
				return { application_id: s.id, reason: "near-identical job description" };
			}
		}
	}
	return null;
}

// ---------- filtering and ranking ----------

/** Visa flags (from ingest/jobfinder/text.py visa_flags) that rule a job out for each status. */
const VISA_BLOCKERS: Record<VisaStatus, string[]> = {
	us_citizen: [],
	green_card: [],
	gc_ead: [],
	h4_ead: ["usc_gc_only"],
	h1b: ["no_h1b", "usc_gc_only", "no_sponsorship"],
	opt: ["no_opt_cpt", "usc_gc_only"],
	stem_opt: ["no_opt_cpt", "usc_gc_only"],
	cpt: ["no_opt_cpt", "usc_gc_only"],
	tn: ["usc_gc_only", "no_sponsorship"],
	other: ["usc_gc_only"],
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

function words(s: string): Set<string> {
	return new Set(normalizeTitle(s).split(" ").filter(Boolean));
}

function locationMatches(row: IndexRow, prefs: string[]): boolean {
	const loc = (row.location || "").toLowerCase();
	for (const pref of prefs) {
		const [cityRaw, stateRaw] = pref.split(",").map((p) => p.trim());
		const city = (cityRaw || "").toLowerCase();
		if (city && city.length > 2 && loc.includes(city)) return true;
		const state = (stateRaw || (cityRaw && cityRaw.length === 2 ? cityRaw : "") || "").toUpperCase();
		if (state.length === 2 && new RegExp(`(^|[\\s,(/])${state}($|[\\s,)/])`).test(row.location || "")) return true;
	}
	return false;
}

function isRemote(row: IndexRow): boolean {
	return row.remote === true || /\bremote\b/i.test(row.location || "");
}

function payText(row: IndexRow): string | null {
	if (row.rate) return row.rate[1] ? `$${row.rate[0]}–${row.rate[1]}/hr` : `$${row.rate[0]}/hr`;
	return row.salary;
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
	const cutoff = now.getTime() - opts.days * 86400_000;
	const roleTexts = opts.query ? [opts.query] : profile.target_roles;
	const roleWordSets = roleTexts.map(words).filter((s) => s.size > 0);
	const skills = profile.skills.map((s) => s.toLowerCase()).filter(Boolean);
	const excludes = profile.exclude_keywords.map((s) => s.toLowerCase()).filter(Boolean);
	const blockers = new Set([
		...(profile.visa_status ? VISA_BLOCKERS[profile.visa_status] : []),
		...(profile.has_clearance ? [] : ["clearance_required"]),
	]);
	const wantTypes = new Set(opts.job_types?.length ? opts.job_types : profile.job_types);
	const wantTerms = new Set(profile.contract_terms);

	const seen = new Set<string>();
	const byCluster = new Map<string, ResultRow>();
	const results: ResultRow[] = [];

	for (const row of rows) {
		if (seen.has(row.id)) continue; // a row can sit in several family shards
		seen.add(row.id);

		const posted = Date.parse(row.posted);
		if (!Number.isFinite(posted) || posted < cutoff) { drop("older_than_window"); continue; }
		if (row.us === false) { drop("outside_us"); continue; }
		if (row.type !== "unknown" && wantTypes.size && !wantTypes.has(row.type)) { drop("job_type"); continue; }
		if (row.type === "contract" && wantTerms.size) {
			if (row.terms.includes("no_c2c") && wantTerms.has("c2c") && !wantTerms.has("w2")) { drop("contract_terms"); continue; }
			if (row.terms.length && !row.terms.includes("no_c2c") && !row.terms.some((t) => wantTerms.has(t as never))) {
				drop("contract_terms"); continue;
			}
		}
		const blocked = row.visa.find((f) => blockers.has(f));
		if (blocked) { drop(`visa:${blocked}`); continue; }
		const titleLow = row.title.toLowerCase();
		if (excludes.some((x) => titleLow.includes(x))) { drop("excluded_keyword"); continue; }
		const remote = isRemote(row);
		if (opts.remote_only && !remote) { drop("not_remote"); continue; }
		if (profile.locations.length && !profile.open_to_relocate && !(remote && profile.remote_ok)
			&& !locationMatches(row, profile.locations)) { drop("location"); continue; }
		if (row.rate && profile.min_hourly_rate && (row.rate[1] ?? row.rate[0]) < profile.min_hourly_rate) { drop("pay_below_minimum"); continue; }

		// Title match against target roles (share of the role's words found in the title).
		let titleScore = roleWordSets.length ? 0 : 0.5;
		const tWords = words(row.title);
		for (const rw of roleWordSets) {
			let hit = 0;
			for (const w of rw) if (tWords.has(w)) hit++;
			titleScore = Math.max(titleScore, hit / rw.size);
		}
		if (titleScore < 0.5) { drop("role_mismatch"); continue; }

		const hay = `${titleLow} ${row.sum.toLowerCase()}`;
		const skillHits = skills.filter((s) => new RegExp(`(^|[^a-z0-9])${s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}([^a-z0-9]|$)`).test(hay));
		const daysAgo = Math.max(0, Math.floor((now.getTime() - posted) / 86400_000));
		const visaOk = row.visa.includes("h1b_ok") || row.visa.includes("sponsorship_available");
		const score = Math.round(
			titleScore * 60 + Math.min(skillHits.length, 4) * 5 + Math.max(0, 10 - daysAgo) + (visaOk ? 5 : 0) + (payText(row) ? 5 : 0),
		);
		const why = [
			`title ${Math.round(titleScore * 100)}% match`,
			skillHits.length ? `skills: ${skillHits.slice(0, 4).join(", ")}` : "",
			visaOk ? "visa: H-1B/sponsorship mentioned" : row.visa.length ? `visa notes: ${row.visa.join(", ")}` : "",
			remote ? "remote" : "",
		].filter(Boolean).join("; ");

		const appliedMatch = matchApplied({ keys: row.keys, cl: row.cl, sh: row.sh }, applied);
		if (appliedMatch && !opts.include_applied) { drop("already_applied"); continue; }

		// One result per requirement group; count the other vendors' reposts.
		const existing = row.cl ? byCluster.get(row.cl) : undefined;
		if (existing) { existing.reposts++; drop("repost_of_same_requirement"); continue; }

		const out: ResultRow = {
			id: row.id, title: row.title, company: row.company, client: row.client, location: row.location,
			remote: row.remote, type: row.type, terms: row.terms, visa: row.visa, posted: row.posted.slice(0, 10),
			days_ago: daysAgo, pay: payText(row), recruiter_email: row.email, url: row.url, source: row.source,
			score, why, reposts: 0,
			...(appliedMatch ? { already_applied: appliedMatch } : {}),
		};
		if (row.cl) byCluster.set(row.cl, out);
		results.push(out);
	}

	results.sort((a, b) => b.score - a.score || (a.posted < b.posted ? 1 : -1));
	return { results: results.slice(0, opts.limit), matched: results.length, dropped };
}
