/** D1 storage for the owner's profile and application tracker. */

import { addSim, emptyAppliedIndex, type AppliedIndex } from "./search";
import { DEFAULT_PROFILE, type Application, type ApplicationStatus, type Profile } from "./types";

const SCHEMA = [
	`CREATE TABLE IF NOT EXISTS profile (
		id INTEGER PRIMARY KEY CHECK (id = 1),
		data TEXT NOT NULL,
		updated_at TEXT NOT NULL
	)`,
	`CREATE TABLE IF NOT EXISTS applications (
		id INTEGER PRIMARY KEY AUTOINCREMENT,
		applied_at TEXT NOT NULL,
		company TEXT, title TEXT, location TEXT, url TEXT, recruiter_email TEXT,
		channel TEXT, status TEXT NOT NULL DEFAULT 'applied', notes TEXT,
		job_id TEXT, cluster_id TEXT, simhash TEXT, source TEXT,
		contact_name TEXT, subject TEXT, follow_up_at TEXT,
		updated_at TEXT NOT NULL
	)`,
	`CREATE TABLE IF NOT EXISTS app_keys (
		key TEXT NOT NULL,
		app_id INTEGER NOT NULL,
		PRIMARY KEY (key, app_id)
	)`,
	`CREATE INDEX IF NOT EXISTS idx_apps_cluster ON applications(cluster_id)`,
	`CREATE INDEX IF NOT EXISTS idx_apps_applied_at ON applications(applied_at)`,
];

const ready = new WeakMap<D1Database, Promise<void>>();

/** Create tables on first use, so a fresh Deploy-button install needs no migration step. */
export function ensureSchema(db: D1Database): Promise<void> {
	let p = ready.get(db);
	if (!p) {
		p = db.batch(SCHEMA.map((s) => db.prepare(s))).then(() => migrate(db));
		p.catch(() => ready.delete(db));
		ready.set(db, p);
	}
	return p;
}

/** Columns added after the first release. Older databases get them on first use. */
const ADDED_COLUMNS: Record<string, string> = { contact_name: "TEXT", subject: "TEXT", follow_up_at: "TEXT" };

export async function migrate(db: D1Database): Promise<void> {
	const cols = await db.prepare("PRAGMA table_info(applications)").all<{ name: string }>();
	const have = new Set(cols.results.map((c) => c.name));
	for (const [name, type] of Object.entries(ADDED_COLUMNS)) {
		if (have.has(name)) continue;
		try {
			await db.prepare(`ALTER TABLE applications ADD COLUMN ${name} ${type}`).run();
		} catch (e) {
			// Two requests can upgrade at the same moment; the other one already added it.
			if (!/duplicate column/i.test(String((e as Error)?.message ?? e))) throw e;
		}
	}
}

export async function getProfile(db: D1Database): Promise<Profile> {
	const row = await db.prepare("SELECT data FROM profile WHERE id = 1").first<{ data: string }>();
	return row ? { ...DEFAULT_PROFILE, ...JSON.parse(row.data) } : { ...DEFAULT_PROFILE };
}

export async function saveProfile(db: D1Database, patch: Partial<Profile>, now: Date): Promise<Profile> {
	const merged = { ...(await getProfile(db)), ...patch };
	await db
		.prepare("INSERT INTO profile (id, data, updated_at) VALUES (1, ?1, ?2) ON CONFLICT(id) DO UPDATE SET data = ?1, updated_at = ?2")
		.bind(JSON.stringify(merged), now.toISOString())
		.run();
	return merged;
}

export async function loadAppliedIndex(db: D1Database): Promise<AppliedIndex> {
	const idx = emptyAppliedIndex();
	const [keys, apps] = await db.batch([
		db.prepare("SELECT k.key AS key, k.app_id AS id FROM app_keys k JOIN applications a ON a.id = k.app_id WHERE a.status != 'withdrawn'"),
		db.prepare("SELECT id, cluster_id, simhash, job_id FROM applications WHERE status != 'withdrawn'"),
	]);
	for (const r of keys.results as { key: string; id: number }[]) idx.byKey.set(r.key, r.id);
	for (const r of apps.results as { id: number; cluster_id: string | null; simhash: string | null; job_id: string | null }[]) {
		if (r.job_id) idx.jobOf.set(r.id, r.job_id);
		if (r.cluster_id) idx.byCluster.set(r.cluster_id, r.id);
		if (r.simhash) addSim(idx, r.simhash, r.id);
	}
	return idx;
}

export interface NewApplication {
	applied_at: string;
	company?: string | null;
	title?: string | null;
	location?: string | null;
	url?: string | null;
	recruiter_email?: string | null;
	channel?: string | null;
	status: ApplicationStatus;
	notes?: string | null;
	job_id?: string | null;
	cluster_id?: string | null;
	simhash?: string | null;
	source?: string | null;
	contact_name?: string | null;
	subject?: string | null;
	follow_up_at?: string | null;
	/** Hashed fingerprint keys (keyHash), same form as the index's `kh`. */
	keys: string[];
}

export async function insertApplication(db: D1Database, a: NewApplication, now: Date): Promise<number> {
	const res = await db
		.prepare(
			`INSERT INTO applications (applied_at, company, title, location, url, recruiter_email, channel, status, notes,
			 job_id, cluster_id, simhash, source, updated_at, contact_name, subject, follow_up_at)
			 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17)
			 RETURNING id`,
		)
		.bind(
			a.applied_at, a.company ?? null, a.title ?? null, a.location ?? null, a.url ?? null,
			a.recruiter_email?.toLowerCase() ?? null, a.channel ?? null, a.status, a.notes ?? null,
			a.job_id ?? null, a.cluster_id ?? null, a.simhash || null, a.source ?? null, now.toISOString(),
			a.contact_name ?? null, a.subject ?? null, a.follow_up_at ?? null,
		)
		.first<{ id: number }>();
	const id = res!.id;
	if (a.keys.length) {
		await db.batch(
			a.keys.map((k) => db.prepare("INSERT OR IGNORE INTO app_keys (key, app_id) VALUES (?1, ?2)").bind(k, id)),
		);
	}
	return id;
}

export async function updateApplication(
	db: D1Database, id: number,
	fields: { status?: ApplicationStatus; notes?: string; subject?: string; follow_up_at?: string | null },
	now: Date,
): Promise<Application | null> {
	const current = await getApplication(db, id);
	if (!current) return null;
	const followUp = fields.follow_up_at === undefined ? current.follow_up_at : fields.follow_up_at;
	await db
		.prepare("UPDATE applications SET status = ?1, notes = ?2, subject = ?3, follow_up_at = ?4, updated_at = ?5 WHERE id = ?6")
		.bind(fields.status ?? current.status, fields.notes ?? current.notes, fields.subject ?? current.subject,
			followUp, now.toISOString(), id)
		.run();
	return getApplication(db, id);
}

export async function getApplication(db: D1Database, id: number): Promise<Application | null> {
	return db.prepare("SELECT * FROM applications WHERE id = ?1").bind(id).first<Application>();
}

export async function listApplications(
	db: D1Database, f: { status?: string; since?: string; company?: string; limit: number },
): Promise<Application[]> {
	const where: string[] = [];
	const args: unknown[] = [];
	if (f.status) { args.push(f.status); where.push(`status = ?${args.length}`); }
	if (f.since) { args.push(f.since); where.push(`applied_at >= ?${args.length}`); }
	if (f.company) { args.push(`%${f.company.toLowerCase()}%`); where.push(`lower(company) LIKE ?${args.length}`); }
	args.push(f.limit);
	const sql = `SELECT * FROM applications ${where.length ? "WHERE " + where.join(" AND ") : ""}
		ORDER BY applied_at DESC, id DESC LIMIT ?${args.length}`;
	const res = await db.prepare(sql).bind(...args).all<Application>();
	return res.results;
}

export async function countApplications(db: D1Database): Promise<number> {
	const r = await db.prepare("SELECT COUNT(*) AS n FROM applications").first<{ n: number }>();
	return r?.n ?? 0;
}

/** Remember skills the user confirmed or denied. Case-insensitive; a newer answer replaces an older one. */
export async function rememberSkills(db: D1Database, have: string[], dontHave: string[], now: Date): Promise<Profile> {
	const p = await getProfile(db);
	const key = (s: string) => s.trim().toLowerCase();
	const clean = (xs: string[]) => xs.map((s) => s.trim()).filter(Boolean);
	const haveSet = new Set(clean(have).map(key));
	const dontSet = new Set(clean(dontHave).map(key));
	const confirmed = [
		...(p.confirmed_skills ?? []).filter((s) => !dontSet.has(key(s)) && !haveSet.has(key(s))),
		...clean(have),
	];
	const declined = [
		...(p.declined_skills ?? []).filter((s) => !haveSet.has(key(s)) && !dontSet.has(key(s))),
		...clean(dontHave),
	];
	return saveProfile(db, { confirmed_skills: confirmed, declined_skills: declined }, now);
}
