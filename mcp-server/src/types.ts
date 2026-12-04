/** Shapes shared by the feed (written by ingest/jobfinder/publish.py) and the server. */

export type EmploymentType = "full_time" | "contract" | "part_time" | "internship" | "unknown";

/** One compact row in index/<family>/<day>.json. Mirrors Job.index_row() in Python. */
export interface IndexRow {
	id: string;
	title: string;
	/** normalize_title(title), precomputed by the pipeline so search doesn't redo it per row. */
	nt?: string;
	company: string;
	client: string | null;
	location: string;
	remote: boolean | null;
	us: boolean | null;
	type: EmploymentType;
	terms: string[];
	visa: string[];
	posted: string;
	url: string;
	email: string | null;
	rate: [number, number | null] | null;
	salary: string | null;
	source: string;
	fam: string[];
	cl: string;
	/** Hashed fingerprint keys, "<type letter>:<16 hex>" (see keyHash). */
	kh: string[];
	sh: string;
	/** Tech terms found in the full description (lowercase). */
	sk: string[];
}

/** Full record in jobs/<bucket>.json. Mirrors the Python Job dataclass. */
export interface JobDetail {
	id: string;
	source: string;
	source_kind: string;
	native_id: string;
	title: string;
	company: string;
	location: string;
	url: string;
	posted_at: string;
	description: string;
	apply_url: string;
	client: string | null;
	employment_type: EmploymentType;
	contract_terms: string[];
	visa_flags: string[];
	remote: boolean | null;
	us: boolean | null;
	recruiter_email: string | null;
	email_subject: string | null;
	rate_min: number | null;
	rate_max: number | null;
	salary: string | null;
	families: string[];
	keys: string[];
	simhash: string;
	cluster_id: string;
	summary: string;
}

export interface FeedMeta {
	schema: number;
	generated_at: string;
	window_days: number;
	total_jobs: number;
	clusters: number;
	by_source: Record<string, number>;
	by_type: Record<string, number>;
	sources_fetched: Record<string, number>;
	shards: Record<string, string[]>;
}

export const VISA_STATUSES = [
	"us_citizen", "green_card", "gc_ead", "h4_ead", "h1b", "opt", "stem_opt", "cpt", "tn", "other",
] as const;
export type VisaStatus = (typeof VISA_STATUSES)[number];

/** Where the user's main resume lives. Asked once during setup; used to read the master and save results. */
export interface ResumeLocation {
	/** "folder": a folder on the user's computer. "google_drive": a Google Drive folder. */
	storage: "folder" | "google_drive";
	/** Folder path on the computer, or the Google Drive folder id. Tailored PDFs are saved here. */
	folder: string;
	/** Display name of the folder (Drive folders), for messages to the user. */
	folder_name?: string;
	/** The master resume: file name (folder) or Drive file id. */
	master: string;
	/** File name of the master, for messages and to detect a replaced master. */
	master_name?: string;
	/** Word copy made from a PDF master (file name in the same folder, or Drive file id). */
	word_copy?: string;
	/** Last-modified time of the master when the Word copy was made, to know when to rebuild it. */
	master_modified?: string;
	/** Page count of the master. Tailored resumes must match it. */
	pages?: number;
	/** The email log (.xlsx) in the "Job Emails" folder next to the master: file path, or Drive file id. */
	email_log?: string;
	/** The "Job Emails" folder: path, or Drive folder id. */
	email_folder?: string;
}

/** Extra details the user chose to share during setup; emails and cover letters use only these. */
export interface ContactInfo {
	email?: string;
	phone?: string;
	city?: string;
}

export interface ProfileLink {
	label: string;
	url: string;
}

export interface Profile {
	name?: string;
	target_roles: string[];
	skills: string[];
	exclude_keywords: string[];
	job_types: Exclude<EmploymentType, "unknown">[];
	contract_terms: ("c2c" | "w2" | "1099")[];
	visa_status?: VisaStatus;
	has_clearance: boolean;
	locations: string[];
	remote_ok: boolean;
	open_to_relocate: boolean;
	min_hourly_rate?: number;
	min_annual_salary?: number;
	years_experience?: number;
	search_days: number;
	resume_text?: string;
	resume_location?: ResumeLocation;
	/** Skills the user confirmed they have (beyond the resume): never ask about these again. */
	confirmed_skills: string[];
	/** Skills the user said they don't have: never ask or add these. */
	declined_skills: string[];
	/** Contact details for email signatures (asked during setup). */
	contact?: ContactInfo;
	/** Portfolio, LinkedIn, GitHub and other links the user wants in emails. */
	links: ProfileLink[];
	/** Short one-line descriptions, as the user gave them. */
	papers: string[];
	patents: string[];
	projects: string[];
	notes?: string;
}

export const DEFAULT_PROFILE: Profile = {
	target_roles: [],
	skills: [],
	exclude_keywords: [],
	job_types: ["full_time", "contract"],
	contract_terms: [],
	has_clearance: false,
	locations: [],
	remote_ok: true,
	open_to_relocate: false,
	search_days: 10,
	confirmed_skills: [],
	declined_skills: [],
	links: [],
	papers: [],
	patents: [],
	projects: [],
};

export const APPLICATION_STATUSES = [
	"applied", "emailed", "interviewing", "offer", "rejected", "no_response", "withdrawn",
] as const;
export type ApplicationStatus = (typeof APPLICATION_STATUSES)[number];

export interface Application {
	id: number;
	applied_at: string;
	company: string | null;
	title: string | null;
	location: string | null;
	url: string | null;
	recruiter_email: string | null;
	channel: string | null;
	status: ApplicationStatus;
	notes: string | null;
	job_id: string | null;
	cluster_id: string | null;
	simhash: string | null;
	source: string | null;
	contact_name: string | null;
	subject: string | null;
	follow_up_at: string | null;
	updated_at: string;
}
