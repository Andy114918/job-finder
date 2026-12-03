/**
 * TypeScript port of ingest/jobfinder/fingerprint.py and the title/company/city
 * helpers in ingest/jobfinder/text.py. The two must produce identical output;
 * test/fingerprint.test.ts checks this against shared/fingerprint_vectors.json.
 */

export const SIMHASH_MAX_DISTANCE = 7;
const MIN_TOKENS_FOR_SIMHASH = 30;
const MAX_TOKENS_FOR_SIMHASH = 2000;

const NAMED_ENTITIES: Record<string, string> = {
	amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ", ndash: "–", mdash: "—",
};

export function unescapeHtml(s: string): string {
	return s.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, code: string) => {
		if (code[0] === "#") {
			const n = code[1] === "x" || code[1] === "X" ? parseInt(code.slice(2), 16) : parseInt(code.slice(1), 10);
			return Number.isFinite(n) ? String.fromCodePoint(n) : m;
		}
		return NAMED_ENTITIES[code.toLowerCase()] ?? m;
	});
}

const TITLE_NOISE = new Set([
	"urgent", "urgently", "need", "needed", "needs", "hiring", "immediate", "hot",
	"requirement", "requirements", "req", "position", "opening", "job", "role",
	"remote", "onsite", "on", "site", "hybrid", "locals", "local", "only", "f2f",
	"c2c", "w2", "1099", "corp", "to", "contract", "contractor", "fulltime", "fte", "cth", "long", "term", "day", "days", "1", "2", "3", "4", "5",
	"usc", "gc", "h1b", "ead", "opt", "cpt", "any", "visa", "with", "and", "the",
	"a", "an", "of", "for", "in", "at", "new", "direct", "client", "must", "in-person",
	"person", "required", "week", "per", "usa", "us",
]);
const ABBREV: Record<string, string> = {
	sr: "senior", jr: "junior", engg: "engineer", eng: "engineer",
	dev: "developer", mgr: "manager", admin: "administrator",
};
const TITLE_SPLIT_RE = /\s(?:::|\|\||\||–|—| - |@)\s|\s-\s|\(|\[|:/;
const NON_ALNUM_RE = /[^a-z0-9+#]+/;

function titleWords(segment: string): string[] {
	const out: string[] = [];
	for (let w of segment.split(NON_ALNUM_RE)) {
		if (!w) continue;
		w = ABBREV[w] ?? w;
		if (TITLE_NOISE.has(w)) continue;
		out.push(w);
	}
	return out;
}

function sortedUnique(words: string[]): string {
	return [...new Set(words)].sort().join(" ");
}

export function normalizeTitle(title: string | null | undefined): string {
	if (!title) return "";
	const t = unescapeHtml(title).toLowerCase();
	for (const segment of (" " + t + " ").split(TITLE_SPLIT_RE)) {
		const words = titleWords(segment ?? "");
		if (words.length) return sortedUnique(words);
	}
	return sortedUnique(titleWords(t));
}

const COMPANY_SUFFIX_RE = /\b(inc|llc|ltd|corp|corporation|co|technologies|technology|tech|solutions|group|the)\b/g;

export function normalizeCompany(name: string | null | undefined): string {
	if (!name) return "";
	let n = unescapeHtml(name).toLowerCase();
	n = n.replace(/[^a-z0-9 ]+/g, " ");
	n = n.replace(COMPANY_SUFFIX_RE, " ");
	return n.split(/\s+/).filter(Boolean).join(" ");
}

const CITY_DROP = new Set(["remote", "hybrid", "onsite", "usa", "us"]);

export function cityKey(location: string | null | undefined): string {
	if (!location) return "";
	let first = location.toLowerCase().split(/[,/;|(]/)[0];
	first = first.replace(/[^a-z ]+/g, " ");
	return first.split(/\s+/).filter((w) => w && !CITY_DROP.has(w)).join(" ").trim();
}

// Click-tracking query parameters. Everything else is kept: many career sites put the
// job id in the query (?gh_jid=8439830). Must match _TRACKING_PARAMS in fingerprint.py.
const TRACKING_PARAMS = new Set(["t", "gh_src", "source", "src", "ref", "referrer", "lever-source", "lever-origin", "trk", "s"]);

export function normalizeUrl(url: string | null | undefined): string {
	if (!url) return "";
	let u: URL;
	try {
		u = new URL(url.trim());
	} catch {
		return "";
	}
	if (!u.host) return "";
	let host = u.host.toLowerCase();
	if (host.startsWith("www.")) host = host.slice(4);
	const path = u.pathname.replace(/\/+$/, "").toLowerCase();
	const params = new Set<string>();
	for (const [k, v] of u.searchParams) {
		const key = k.toLowerCase();
		if (TRACKING_PARAMS.has(key) || key.startsWith("utm_")) continue;
		params.add(`${key}=${v.toLowerCase()}`);
	}
	const query = [...params].sort().join("&");
	return `${host}${path}${query ? "?" + query : ""}`;
}

/**
 * FNV-1a 64-bit over ASCII bytes, kept as four 16-bit limbs (little-endian) so it
 * runs on plain numbers. Prime = 2^40 + 0x1B3.
 */
function fnv1a64Limbs(s: string | Uint8Array): [number, number, number, number] {
	let h0 = 0x2325, h1 = 0x8422, h2 = 0x9ce4, h3 = 0xcbf2; // 0xCBF29CE484222325
	const bytes = typeof s !== "string";
	for (let i = 0; i < s.length; i++) {
		// Shingles are ASCII (tokens are [a-z0-9]), so charCodeAt equals the UTF-8 byte there.
		h0 ^= bytes ? (s as Uint8Array)[i] : (s as string).charCodeAt(i) & 0xff;
		// (h * 0x1B3) + (h << 40), keeping the low 64 bits.
		let r0 = h0 * 0x1b3;
		let r1 = h1 * 0x1b3;
		let r2 = h2 * 0x1b3 + h0 * 0x100;
		let r3 = h3 * 0x1b3 + h1 * 0x100;
		let c = Math.floor(r0 / 0x10000); h0 = r0 & 0xffff;
		r1 += c; c = Math.floor(r1 / 0x10000); h1 = r1 & 0xffff;
		r2 += c; c = Math.floor(r2 / 0x10000); h2 = r2 & 0xffff;
		r3 += c; h3 = r3 & 0xffff;
	}
	return [h0, h1, h2, h3];
}

function tokens(text: string): string[] {
	const found = text.toLowerCase().match(/[a-z0-9]+/g) ?? [];
	return found.filter((t) => t.length >= 2 && !/^\d+$/.test(t));
}

/** 64-bit SimHash over unique 3-word shingles, as 16 hex chars ('' if too short). */
export function simhash(text: string | null | undefined): string {
	if (!text) return "";
	const toks = tokens(text).slice(0, MAX_TOKENS_FOR_SIMHASH);
	if (toks.length < MIN_TOKENS_FOR_SIMHASH) return "";
	const shingles = new Set<string>();
	for (let i = 0; i < toks.length - 2; i++) shingles.add(`${toks[i]} ${toks[i + 1]} ${toks[i + 2]}`);
	const v = new Int32Array(64);
	for (const sh of shingles) {
		const limbs = fnv1a64Limbs(sh);
		for (let bit = 0; bit < 64; bit++) {
			v[bit] += (limbs[bit >> 4] >> (bit & 15)) & 1 ? 1 : -1;
		}
	}
	const out = [0, 0, 0, 0];
	for (let bit = 0; bit < 64; bit++) if (v[bit] > 0) out[bit >> 4] |= 1 << (bit & 15);
	return out.reverse().map((l) => l.toString(16).padStart(4, "0")).join("");
}

function popcount32(x: number): number {
	x = x - ((x >>> 1) & 0x55555555);
	x = (x & 0x33333333) + ((x >>> 2) & 0x33333333);
	return (((x + (x >>> 4)) & 0x0f0f0f0f) * 0x01010101) >>> 24;
}

export function hamming(a: string, b: string): number {
	if (!a || !b) return 64;
	const hi = (parseInt(a.slice(0, 8), 16) ^ parseInt(b.slice(0, 8), 16)) >>> 0;
	const lo = (parseInt(a.slice(8), 16) ^ parseInt(b.slice(8), 16)) >>> 0;
	return popcount32(hi) + popcount32(lo);
}

export interface KeyInput {
	source?: string | null;
	native_id?: string | null;
	url?: string | null;
	title?: string | null;
	company?: string | null;
	client?: string | null;
	location?: string | null;
	recruiter_email?: string | null;
}

export function makeKeys(i: KeyInput): string[] {
	const keys: string[] = [];
	const nurl = normalizeUrl(i.url);
	if (nurl) keys.push(`url:${nurl}`);
	if (i.source && i.native_id) keys.push(`post:${i.source}:${i.native_id}`);
	const ntitle = normalizeTitle(i.title);
	if (ntitle && i.recruiter_email) keys.push(`rt:${i.recruiter_email.trim().toLowerCase()}|${ntitle}`);
	const employer = normalizeCompany(i.client) || normalizeCompany(i.company);
	if (ntitle && employer) keys.push(`ctl:${employer}|${ntitle}|${cityKey(i.location)}`);
	return keys;
}

const encoder = new TextEncoder();

/** Compact index form of a key: "<type letter>:<16 hex FNV-1a 64 of the UTF-8 key>". */
export function keyHash(key: string): string {
	const limbs = fnv1a64Limbs(encoder.encode(key));
	const hex = [limbs[3], limbs[2], limbs[1], limbs[0]].map((l) => l.toString(16).padStart(4, "0")).join("");
	return `${key[0]}:${hex}`;
}
