/**
 * Reads one job posting from a link the user gives, without a paid scraper.
 * robots.txt is checked first; then the page's schema.org JobPosting data is used,
 * or its plain text when it has none. Mirrors ingest/jobfinder/{robots,jobposting}.py.
 */

import { unescapeHtml } from "./fingerprint";

export type Fetcher = (url: string, init?: RequestInit) => Promise<Response>;

const AGENT = "job-finder-mcp";
const USER_AGENT = `${AGENT}/0.1 (+https://github.com/Andy114918/job-finder)`;
/** Keeps parsing inside the free plan's CPU budget. */
const MAX_BYTES = 1_000_000;
const TIMEOUT_MS = 12_000;
const MAX_REDIRECTS = 4;
const PASTE = "Ask the user to paste the job description instead.";
/** Sites whose terms forbid automated reading. */
const OFF_LIMITS = /(^|\.)(linkedin\.com|glassdoor\.com|indeed\.com)$/;

export class PageError extends Error {}

/** Only public https pages: no IP addresses, ports, logins or internal names. */
export function checkUrl(raw: string): URL {
	let u: URL;
	try {
		u = new URL(raw.trim());
	} catch {
		throw new PageError("That is not a valid link.");
	}
	if (u.protocol === "http:") u.protocol = "https:";
	const host = u.hostname.toLowerCase().replace(/\.$/, "");
	if (u.protocol !== "https:" || u.port || u.username || u.password) throw new PageError("Only ordinary https:// links can be read.");
	if (!/^[a-z0-9.-]+\.[a-z][a-z0-9-]*$/.test(host) || /(^|\.)(localhost|local|internal|lan|home|arpa|test)$/.test(host)) {
		throw new PageError("Only public websites can be read.");
	}
	if (OFF_LIMITS.test(host)) throw new PageError(`${host} doesn't allow automated reading. ${PASTE}`);
	u.hash = "";
	return u;
}

function ruleMatches(pattern: string, path: string): boolean {
	const end = pattern.endsWith("$");
	const parts = (end ? pattern.slice(0, -1) : pattern).split(/\*+/);
	if (!path.startsWith(parts[0])) return false;
	let at = parts[0].length;
	for (let i = 1; i < parts.length; i++) {
		// The last piece of a "$" rule must sit at the very end.
		const found = end && i === parts.length - 1
			? (path.length - parts[i].length >= at && path.endsWith(parts[i]) ? path.length - parts[i].length : -1)
			: path.indexOf(parts[i], at);
		if (found < 0) return false;
		at = found + parts[i].length;
	}
	return !end || at === path.length;
}

/** RFC 9309: our own group if there is one, else "*"; longest rule wins, Allow wins ties. */
export function robotsAllows(text: string, path: string, agent = AGENT): boolean {
	const groups = new Map<string, [boolean, string][]>();
	let current: string[] = [];
	let inRules = false;
	for (const raw of text.split(/\r?\n/)) {
		const m = /^\s*([a-z-]+)\s*:\s*(.*?)\s*$/i.exec(raw.split("#", 1)[0]);
		if (!m) continue;
		const name = m[1].toLowerCase();
		if (name === "user-agent") {
			if (inRules) { current = []; inRules = false; }
			current.push(m[2].toLowerCase());
			if (!groups.has(m[2].toLowerCase())) groups.set(m[2].toLowerCase(), []);
		} else if (name === "allow" || name === "disallow") {
			inRules = true;
			if (m[2]) for (const ua of current) groups.get(ua)!.push([name === "allow", m[2]]);
		}
	}
	let best = -1, allowed = true;
	for (const [allow, pattern] of groups.get(agent) ?? groups.get("*") ?? []) {
		if (ruleMatches(pattern, path) && (pattern.length > best || (pattern.length === best && allow))) {
			best = pattern.length;
			allowed = allow;
		}
	}
	return allowed;
}

async function readText(res: Response): Promise<string> {
	if (!res.body) return "";
	const reader = res.body.getReader();
	const decoder = new TextDecoder();
	let out = "", size = 0;
	for (;;) {
		const { done, value } = await reader.read();
		if (done) break;
		size += value.byteLength;
		out += decoder.decode(value, { stream: true });
		if (size >= MAX_BYTES) { void reader.cancel(); break; }
	}
	return out;
}

/** GET that re-checks every redirect, so a public link can't lead to an internal one. */
async function get(fetcher: Fetcher, start: URL, beforeEach?: (u: URL) => Promise<void>): Promise<{ res: Response; url: URL }> {
	let url = start;
	for (let i = 0; i <= MAX_REDIRECTS; i++) {
		await beforeEach?.(url);
		let res: Response;
		try {
			res = await fetcher(url.href, {
				redirect: "manual",
				headers: { "User-Agent": USER_AGENT, Accept: "text/html,text/plain;q=0.9,*/*;q=0.5" },
				signal: AbortSignal.timeout(TIMEOUT_MS),
			});
		} catch {
			throw new PageError(`${url.hostname} could not be reached. ${PASTE}`);
		}
		const next = res.status >= 300 && res.status < 400 ? res.headers.get("location") : null;
		if (!next) return { res, url };
		void res.body?.cancel();
		url = checkUrl(new URL(next, url).href);
	}
	throw new PageError(`That link redirects too many times. ${PASTE}`);
}

async function checkRobots(fetcher: Fetcher, page: URL): Promise<void> {
	const { res } = await get(fetcher, new URL("/robots.txt", page));
	if (res.status === 404 || res.status === 410) { void res.body?.cancel(); return; }
	if (!res.ok) {
		void res.body?.cancel();
		throw new PageError(`${page.hostname} refused to share its crawling rules, so the page was not opened. ${PASTE}`);
	}
	if (!robotsAllows(await readText(res), page.pathname + page.search)) {
		throw new PageError(`${page.hostname} doesn't allow automated reading of this page. ${PASTE}`);
	}
}

type Json = Record<string, unknown>;
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : v == null ? [] : [v]);
const str = (v: unknown): string => {
	const x = v && typeof v === "object" && !Array.isArray(v) ? (v as Json).name ?? (v as Json).value : v;
	return typeof x === "string" || typeof x === "number" ? unescapeHtml(String(x)).trim() : "";
};

function findPosting(v: unknown, depth = 0): Json | null {
	if (!v || typeof v !== "object" || depth > 8) return null;
	if (!Array.isArray(v) && list((v as Json)["@type"]).includes("JobPosting")) return v as Json;
	for (const child of Object.values(v)) {
		const hit = findPosting(child, depth + 1);
		if (hit) return hit;
	}
	return null;
}

export function extractPosting(html: string): Json | null {
	for (const m of html.matchAll(/<script\b[^>]{0,300}application\/ld\+json[^>]{0,300}>([\s\S]*?)<\/script>/gi)) {
		try {
			// Some sites leave raw line breaks inside strings, which strict JSON rejects.
			const hit = findPosting(JSON.parse(m[1].replace(/[\u0000-\u001f]+/g, " ")));
			if (hit) return hit;
		} catch { /* not valid JSON: try the next block */ }
	}
	return null;
}

export function htmlToText(raw: string): string {
	let t = raw;
	if (/&lt;\/?[a-z]/i.test(t)) t = unescapeHtml(t);
	t = t.replace(/<!--[\s\S]*?-->/g, " ")
		.replace(/<(script|style|noscript|svg|nav|header|footer)\b[\s\S]*?<\/\1>/gi, " ")
		.replace(/<\/?(p|br|li|ul|ol|div|h[1-6]|tr|section)\b[^>]*>/gi, "\n")
		.replace(/<[^>]+>/g, " ");
	return unescapeHtml(t).replace(/[^\S\n]+/g, " ").replace(/ ?\n ?/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
}

function place(p: unknown): string {
	const addr = (p as Json | null)?.address;
	if (addr && typeof addr === "object") {
		const a = addr as Json;
		return [...new Set([a.addressLocality, a.addressRegion, a.addressCountry].map(str).filter(Boolean))].join(", ");
	}
	return str(addr) || str(p);
}

function pay(jp: Json): string | null {
	const base = jp.baseSalary as Json | undefined;
	if (!base || typeof base !== "object") return null;
	const v = base.value && typeof base.value === "object" ? (base.value as Json) : { value: base.value } as Json;
	const lo = str(v.minValue ?? v.value), hi = str(v.maxValue);
	if (!lo || lo === "0") return null;
	const unit = str(v.unitText ?? base.unitText).toLowerCase();
	return `${str(base.currency) || "USD"} ${lo}${hi && hi !== lo ? `–${hi}` : ""}${unit ? ` (${unit})` : ""}`;
}

export interface JobPage {
	url: string;
	structured: boolean;
	title: string;
	company: string;
	location: string;
	remote: boolean;
	posted_at: string | null;
	closes_at: string | null;
	employment_type: string | null;
	pay: string | null;
	description: string;
}

export async function readJobPage(link: string, fetcher: Fetcher): Promise<JobPage> {
	const cleared = new Set<string>();
	const { res, url } = await get(fetcher, checkUrl(link), async (u) => {
		if (cleared.has(u.href)) return;
		await checkRobots(fetcher, u);
		cleared.add(u.href);
	});
	if (res.status === 404 || res.status === 410) throw new PageError("That posting is gone (page not found). It has probably closed.");
	if (!res.ok) throw new PageError(`${url.hostname} refused the request (HTTP ${res.status}). ${PASTE}`);
	const type = res.headers.get("content-type") ?? "";
	if (type && !/html|text\/plain/i.test(type)) throw new PageError(`That link is not a web page (${type.split(";")[0]}).`);
	const html = await readText(res);

	const jp = extractPosting(html);
	if (jp) {
		return {
			url: url.href, structured: true,
			title: str(jp.title) || str(jp.name),
			company: str(jp.hiringOrganization),
			location: list(jp.jobLocation).map(place).filter(Boolean).slice(0, 5).join("; "),
			remote: list(jp.jobLocationType).some((t) => str(t).toUpperCase() === "TELECOMMUTE"),
			posted_at: str(jp.datePosted) || null,
			closes_at: str(jp.validThrough) || null,
			employment_type: list(jp.employmentType).map(str).join(", ").toLowerCase() || null,
			pay: pay(jp),
			description: htmlToText(str(jp.description)),
		};
	}
	const text = htmlToText(html);
	if (text.length < 300) throw new PageError(`That page builds its text with scripts, so there was nothing to read. ${PASTE}`);
	return {
		url: url.href, structured: false,
		title: unescapeHtml(/<title[^>]*>([^<]*)/i.exec(html)?.[1] ?? "").trim(),
		company: "", location: "", remote: false, posted_at: null, closes_at: null, employment_type: null, pay: null,
		description: text,
	};
}
