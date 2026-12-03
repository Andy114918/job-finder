#!/usr/bin/env node
/**
 * Guided setup for your private job-finder MCP server.
 *
 *   cd mcp-server
 *   npm install
 *   npm run setup            (add -- --dry-run to see what it would do without deploying)
 *
 * It asks for a few values, checks them, writes your settings into wrangler.jsonc,
 * and deploys with all three secrets in one step (no copy-paste prompts to mix up).
 * Nothing you type is sent anywhere except to your own Cloudflare account.
 */

import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { readFileSync, rmSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import readline from "node:readline";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const CONFIG = join(ROOT, "wrangler.jsonc");
const DRY_RUN = process.argv.includes("--dry-run");
const isWindows = process.platform === "win32";

const bold = (s) => `\x1b[1m${s}\x1b[0m`;
const green = (s) => `\x1b[32m${s}\x1b[0m`;
const yellow = (s) => `\x1b[33m${s}\x1b[0m`;
const red = (s) => `\x1b[31m${s}\x1b[0m`;

// ---------- validation (exported for tests) ----------

/** "alex-smith", "alex-smith.workers.dev" or a full worker URL -> "alex-smith". */
export function cleanSubdomain(input) {
	const host = String(input || "")
		.trim()
		.toLowerCase()
		.replace(/^https?:\/\//, "")
		.replace(/\/.*$/, "")
		.replace(/\.workers\.dev$/, "");
	// A full worker host is "<worker>.<subdomain>": the subdomain is the last part.
	return host.split(".").pop() || "";
}

export function validSubdomain(s) {
	return /^[a-z0-9][a-z0-9-]{0,62}$/.test(s);
}

export function validGithubLogin(s) {
	return /^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$/.test(s);
}

/** GitHub OAuth app client IDs are 20 characters (e.g. Ov23li...). Secrets are 40 hex characters. */
export function checkClientId(s) {
	if (/^[0-9a-f]{40}$/i.test(s)) return "That looks like the client SECRET (40 characters). Paste the Client ID (20 characters) here.";
	if (!/^[A-Za-z0-9._-]{20}$/.test(s)) return "A GitHub OAuth Client ID is 20 characters, like Ov23litcmkn2vAfvR7U6.";
	return null;
}

export function checkClientSecret(s, clientId) {
	if (s === clientId) return "That is the Client ID again. Paste the client SECRET (40 characters).";
	if (/^[A-Za-z0-9._-]{20}$/.test(s)) return "That looks like a Client ID (20 characters). Paste the client SECRET (40 characters).";
	if (!/^[0-9a-f]{40}$/i.test(s)) return "A GitHub OAuth client secret is 40 characters of 0-9 and a-f. Generate one on the OAuth app page.";
	return null;
}

/** Replace one string var in wrangler.jsonc, keeping comments and everything else. */
export function setVar(text, name, value) {
	const re = new RegExp(`("${name}"\\s*:\\s*)"[^"]*"`);
	if (!re.test(text)) throw new Error(`Could not find "${name}" in wrangler.jsonc`);
	return text.replace(re, `$1${JSON.stringify(value)}`);
}

export function readVar(text, name) {
	const m = text.match(new RegExp(`"${name}"\\s*:\\s*"([^"]*)"`));
	return m ? m[1] : "";
}

// ---------- prompts ----------

// One reader for the whole run, so typed or piped answers are read in order.
let rl;
let muted = false;
const pending = [];
const waiting = [];

function reader() {
	if (rl) return rl;
	rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: !!process.stdin.isTTY });
	// While a secret is typed, show * instead of the characters.
	const write = rl._writeToOutput?.bind(rl);
	if (write) rl._writeToOutput = (s) => write(muted ? s.replace(/[^\r\n]/g, "*") : s);
	rl.on("line", (line) => (waiting.length ? waiting.shift()(line) : pending.push(line)));
	rl.on("close", () => { while (waiting.length) waiting.shift()(""); });
	return rl;
}

function ask(question, { hidden = false } = {}) {
	const r = reader();
	process.stdout.write(question);
	muted = hidden && !!process.stdin.isTTY;
	return new Promise((resolve) => {
		const done = (line) => {
			muted = false;
			if (!process.stdin.isTTY) process.stdout.write("\n");
			resolve(String(line).trim());
		};
		if (pending.length) done(pending.shift());
		else waiting.push(done);
		void r;
	});
}

async function askValid(question, check, opts) {
	for (;;) {
		const v = await ask(question, opts);
		const problem = check(v);
		if (!problem) return v;
		console.log(red("  " + problem));
		if (!process.stdin.isTTY) process.exit(1);
	}
}

function run(args, { capture = false } = {}) {
	const shown = `npx ${args.join(" ")}`;
	if (DRY_RUN) {
		console.log(yellow(`  [dry run] would run: ${shown}`));
		return { status: 0, stdout: "" };
	}
	const res = spawnSync("npx", args, {
		cwd: ROOT,
		stdio: capture ? ["inherit", "pipe", "pipe"] : "inherit",
		shell: isWindows,
		encoding: "utf-8",
	});
	return { status: res.status ?? 1, stdout: (res.stdout || "") + (res.stderr || "") };
}

// ---------- main ----------

async function main() {
	console.log(bold("\njob-finder: set up your private MCP server\n"));
	const major = Number(process.versions.node.split(".")[0]);
	if (major < 20) {
		console.log(red(`Node.js 20 or newer is needed (you have ${process.versions.node}). Install the LTS from nodejs.org.`));
		process.exit(1);
	}

	console.log(bold("1. Cloudflare login"));
	const who = run(["wrangler", "whoami"], { capture: true });
	if (!DRY_RUN && /not authenticated|You are not logged in/i.test(who.stdout)) {
		console.log("  Opening your browser to log in to Cloudflare. Click Allow, then come back here.");
		if (run(["wrangler", "login"]).status !== 0) process.exit(1);
	} else {
		console.log(green("  Logged in."));
	}

	const text0 = readFileSync(CONFIG, "utf-8");
	const workerName = (text0.match(/"name"\s*:\s*"([^"]+)"/) || [])[1] || "job-finder-mcp";

	console.log(bold("\n2. Your details"));
	console.log("  Your workers.dev subdomain is on the Cloudflare dashboard: Workers & Pages, right side,");
	console.log('  "Subdomain", e.g. alex-smith.workers.dev. (If there is none yet, it asks you to pick one.)');
	const sub = await askValid("  workers.dev subdomain: ", (v) => {
		const s = cleanSubdomain(v);
		return validSubdomain(s) ? null : "Type just the part before .workers.dev, e.g. alex-smith";
	});
	const subdomain = cleanSubdomain(sub);
	const login = await askValid("  Your GitHub username (only this account will be able to sign in): ", (v) =>
		validGithubLogin(v) ? null : "That doesn't look like a GitHub username.",
	);

	const base = `https://${workerName}.${subdomain}.workers.dev`;
	console.log(bold("\n3. Create a GitHub OAuth app"));
	console.log("  Open https://github.com/settings/developers -> OAuth Apps -> New OAuth App, and enter:");
	console.log(`    Application name:  Job Finder`);
	console.log(`    Homepage URL:      ${green(base)}`);
	console.log(`    Redirect URI:      ${green(base + "/callback")}   (older GitHub pages call it "Authorization callback URL")`);
	console.log("  Leave wildcard matching and device flow off. Click Register application,");
	console.log("  then 'Generate a new client secret'.");
	await ask("  Press Enter when the app is created... ");

	const clientId = await askValid("  Client ID (20 characters): ", checkClientId);
	const clientSecret = await askValid("  Client secret (40 characters, hidden): ", (v) => checkClientSecret(v, clientId), { hidden: true });

	const feedDefault = readVar(text0, "JOBS_FEED_URL");
	const feedIn = await ask(`  Job feed URL [${feedDefault}] (Enter to keep): `);
	const feed = feedIn || feedDefault;

	console.log(bold("\n4. Save settings and deploy"));
	let text = text0;
	text = setVar(text, "MCP_RESOURCE", `${base}/mcp`);
	text = setVar(text, "OWNER_GITHUB_LOGIN", login);
	text = setVar(text, "JOBS_FEED_URL", feed);
	if (DRY_RUN) console.log(yellow("  [dry run] would update wrangler.jsonc"));
	else writeFileSync(CONFIG, text);
	console.log(green("  wrangler.jsonc updated (keep these edits local; don't commit them)."));

	// Secrets go to Cloudflare through a temporary file that is deleted right after.
	const dir = mkdtempSync(join(tmpdir(), "job-finder-"));
	const secretsFile = join(dir, "secrets.json");
	writeFileSync(secretsFile, JSON.stringify({
		GITHUB_CLIENT_ID: clientId,
		GITHUB_CLIENT_SECRET: clientSecret,
		COOKIE_ENCRYPTION_KEY: randomBytes(32).toString("hex"),
	}), { mode: 0o600 });
	let status;
	try {
		status = run(["wrangler", "deploy", "--secrets-file", secretsFile]).status;
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
	if (status !== 0) {
		console.log(red("\nDeploy failed. Fix the error above and run `npm run setup` again (it is safe to repeat)."));
		process.exit(status);
	}

	console.log(bold(green(DRY_RUN ? "\nDry run finished. Nothing was changed or deployed." : "\nDone! Your server is live.")));
	console.log(bold("\n5. Connect it to Claude"));
	console.log("  Open https://claude.ai/customize/connectors -> + Add -> Add custom connector");
	console.log(`    Name: Job Finder`);
	console.log(`    URL:  ${green(base + "/mcp")}`);
	console.log("  Continue -> Authentication: Sign in now");
	console.log(`  OAuth client: ${bold("Register automatically")}  (not the "Recommended" option)`);
	console.log("  Add -> approve the Job Finder page -> authorize on GitHub.");
	console.log(bold("\n6. Add the skills"));
	console.log("  Save plugin/skills/job-finder and plugin/skills/job-apply as Claude skills (see README).");
	console.log('  Then tell Claude: "Set up my job search" and attach your resume.\n');
	rl?.close();
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
	main().catch((err) => {
		console.error(red(err?.message || String(err)));
		process.exit(1);
	});
}
