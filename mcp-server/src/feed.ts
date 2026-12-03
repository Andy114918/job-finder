/** Reads the shared job feed published by the GitHub Action (GitHub Pages). */

import type { FeedMeta, IndexRow, JobDetail } from "./types";

export interface FeedSource {
	getJson<T>(path: string): Promise<T | null>;
}

// Parsed files kept in this isolate's memory between requests. Parsing JSON is the
// biggest CPU cost of a search, and Workers' free plan allows ~10 ms of CPU per request.
const memo = new Map<string, { exp: number; data: unknown }>();
const MEMO_MAX = 120;

/** Fetches feed files over HTTPS, cached at Cloudflare's edge and in memory for a few minutes. */
export class HttpFeed implements FeedSource {
	constructor(private baseUrl: string, private cacheSeconds = 600) {}

	async getJson<T>(path: string): Promise<T | null> {
		const url = this.baseUrl.replace(/\/+$/, "") + "/" + path.replace(/^\/+/, "");
		const now = Date.now();
		const hit = memo.get(url);
		if (hit && hit.exp > now) return hit.data as T | null;
		const data = await this.fetchJson<T>(url);
		if (memo.size >= MEMO_MAX) memo.delete(memo.keys().next().value!);
		// meta.json changes hourly; shards for past days rarely change.
		memo.set(url, { exp: now + (path === "meta.json" ? 120_000 : this.cacheSeconds * 1000), data });
		return data;
	}

	private async fetchJson<T>(url: string): Promise<T | null> {
		const res = await fetch(url, {
			cf: { cacheTtl: this.cacheSeconds, cacheEverything: true },
		} as RequestInit);
		if (res.status === 404) return null;
		if (!res.ok) throw new Error(`Job feed returned HTTP ${res.status} for ${url}`);
		return (await res.json()) as T;
	}
}

export async function sha1Hex(s: string): Promise<string> {
	const buf = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(s));
	return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export class JobFeed {
	constructor(private src: FeedSource) {}

	async meta(): Promise<FeedMeta> {
		const m = await this.src.getJson<FeedMeta>("meta.json");
		if (!m) throw new Error("The job feed is not published yet (meta.json missing). Check JOBS_FEED_URL and the GitHub Action.");
		return m;
	}

	async shard(fam: string, day: string): Promise<IndexRow[]> {
		return (await this.src.getJson<IndexRow[]>(`index/${fam}/${day}.json`)) ?? [];
	}

	async rows(shards: { fam: string; day: string }[]): Promise<IndexRow[]> {
		const parts = await Promise.all(shards.map((s) => this.shard(s.fam, s.day)));
		return parts.flat();
	}

	async job(id: string): Promise<JobDetail | null> {
		const bucket = (await sha1Hex(id)).slice(0, 2);
		const recs = await this.src.getJson<Record<string, JobDetail>>(`jobs/${bucket}.json`);
		return recs?.[id] ?? null;
	}
}
