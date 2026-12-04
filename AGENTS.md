# Guide for AI assistants

You are probably here because someone gave you this repository (or its zip) and asked for help
setting up **job-finder**: a free, open-source job-search assistant that runs inside their own
Claude account. This file tells you how to walk them through it. For code changes, see
"Working on the code" at the end.

## What they are setting up

| Part | Where it runs | Who sets it up |
|---|---|---|
| Job feed (`ingest/`, `.github/workflows/update-feed.yml`) | GitHub Actions → GitHub Pages | Already running at `https://andy114918.github.io/job-finder/`. Users don't need to touch it. |
| Private MCP server (`mcp-server/`) | **The user's own** Cloudflare account (free plan) | The user, with your help: about 10–15 minutes |
| Skills (`plugin/skills/job-finder`, `job-apply`, `resume-tailor`, `recruiter-email`) | The user's Claude account | The user saves them |

Their profile, resume and application history live only in **their** Cloudflare D1 database.

## Ground rules while helping

- Go **one step at a time**. Wait for the user to finish each step before giving the next.
- Put **their real values** into every URL and command (subdomain, GitHub username) so they can copy them as-is.
- **Never ask them to paste the GitHub client secret (or any secret) into the chat.** Secrets are typed only into
  their own terminal (`npm run setup` hides it).
- The user does every browser step and every sign-in themselves.
- If they share screenshots, read them carefully: most setup problems are a wrong value in one field.

## Step-by-step

### 0. What they need
- A Claude plan (custom connectors are available on all plans; Free is limited to one custom connector).
- Free accounts: GitHub and Cloudflare.
- Node.js 20+ and Git on their computer (`node -v`, `git --version`). On Windows, use PowerShell.

### 1. Cloudflare subdomain
Cloudflare dashboard → **Workers & Pages**. The right panel shows **Subdomain**, e.g. `alex-smith.workers.dev`
(new accounts are asked to choose one). Their server will be
`https://job-finder-mcp.<subdomain>.workers.dev`.

### 2. GitHub OAuth app
GitHub → Settings → Developer settings → **OAuth Apps → New OAuth App**:
- Application name: `Job Finder`
- Homepage URL: `https://job-finder-mcp.<subdomain>.workers.dev`
- **Redirect URI** (older GitHub pages say "Authorization callback URL"): `https://job-finder-mcp.<subdomain>.workers.dev/callback`
- Leave "Allow wildcard matching" and "Enable Device Flow" off. "Expire user access tokens" can stay on.
- Register, then **Generate a new client secret**. The **Client ID** is 20 characters (e.g. `Ov23li...`), the
  **secret** is 40 hex characters and is shown once. The Client ID is not secret; the client secret is.

### 3. Get the code and run the setup script
```
git clone https://github.com/Andy114918/job-finder.git
cd job-finder/mcp-server
npm install
npm run setup
```
`npm run setup` logs them in to Cloudflare (browser opens: click Allow), asks for the subdomain, GitHub
username, Client ID and secret (it catches the common mix-up of pasting the secret as the ID), writes
`wrangler.jsonc`, and deploys with all three secrets. It is safe to run again. If they downloaded a zip
instead of cloning, they run the same commands from the unzipped `mcp-server` folder.

Windows: if PowerShell says "running scripts is disabled", use `npm.cmd install` and `npm.cmd run setup`.

Manual alternative (what the script does): set `MCP_RESOURCE` and `OWNER_GITHUB_LOGIN` in
`mcp-server/wrangler.jsonc`, then `npx wrangler secret put GITHUB_CLIENT_ID`, `... GITHUB_CLIENT_SECRET`,
`... COOKIE_ENCRYPTION_KEY` (any random 64-hex string), then `npx wrangler deploy`. Each `secret put` asks
for the value on the next prompt; the name goes in the command, the value at the prompt.

### 4. Connect it to Claude
**claude.ai → Customize → Connectors → + Add → Add custom connector** (on Team/Enterprise plans an owner adds it
under Organization settings → Connectors):
- Name: `Job Finder`
- URL: `https://job-finder-mcp.<subdomain>.workers.dev/mcp`
- Continue → Authentication: **Sign in now**
- OAuth client: **Register automatically**. ⚠️ Not "Use Claude's published identity (Recommended)": this server
  does not support that method, so the connection would fail.
- Add → approve the "Job Finder (private)" page → authorize the GitHub app.

Check it worked: their connector's tools (`feed_status`, `get_profile`, …) appear. Call `feed_status`; it
should report hundreds of jobs and a recent `generated_at`.

### 5. Add the skills
`plugin/skills/job-finder` and `plugin/skills/job-apply` are plain `SKILL.md` files.
`plugin/skills/resume-tailor` (`scripts/rt.py`) and `plugin/skills/recruiter-email` (`scripts/email_log.py`)
also have scripts, so they must be saved as whole folders (zip each with `SKILL.md` at the top). If your environment can propose or save skills for the user, offer them directly.
Otherwise the user zips each folder and uploads it in Claude's skills settings, or installs the `plugin/`
folder as a plugin. resume-tailor asks where the main resume lives (a computer folder or Google Drive);
the Google Drive connector or a connected folder is needed to save the PDFs and the email log there.
recruiter-email sends through the Gmail connector, only after the user approves each email.

### 6. First run
They say "Set up my job search" and attach their resume. The job-finder skill proposes a profile (roles,
skills, job types, C2C/W2, pay floor, locations, visa), saves it after they confirm, then searches.
Encourage them to import their existing application tracker (`import_applications`) so the duplicate check
knows what they already applied to.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| GitHub says "The redirect_uri is not associated with this application" | Redirect URI in the OAuth app doesn't exactly match `https://job-finder-mcp.<subdomain>.workers.dev/callback`. |
| GitHub says the client_id is not valid | `GITHUB_CLIENT_ID` holds the secret or a typo. Run `npm run setup` again (or `npx wrangler secret put GITHUB_CLIENT_ID` and type the 20-character ID). Secrets apply immediately. |
| `required secrets have not been set` on deploy | One of the three secrets is missing. `npm run setup` sets all three. |
| "This job-finder server is private. GitHub user X is not its owner." | `OWNER_GITHUB_LOGIN` in `wrangler.jsonc` doesn't match the GitHub account they signed in with. Fix it and redeploy. |
| Connector won't connect / auth error in Claude | OAuth client must be **Register automatically**. Remove the connector and add it again. |
| Searches return nothing | `get_profile` has no `target_roles` yet, or `feed_status` shows an old `generated_at` (the shared feed's hourly job may be paused). |
| "Scanned the newest N postings" note | Free-plan CPU budget. Search fewer days or roles. |

## Updating later
```
cd job-finder
git pull
cd mcp-server
npm install
npx wrangler deploy
```
After an update, start a **new chat** in Claude: a chat that was already open keeps the old list of tools.
Their `wrangler.jsonc` edits are local settings: they should not commit them.

## Working on the code

- `ingest/` (Python): `pip install -r requirements.txt pytest && python -m pytest -q`
- Skills: `pip install pytest openpyxl && python -m pytest -q plugin/skills/resume-tailor/tests plugin/skills/recruiter-email/tests`
- `mcp-server/` (TypeScript, Cloudflare Workers): `npm install && npx tsc --noEmit && npx vitest run`
- Fingerprinting is implemented twice (Python `ingest/jobfinder/fingerprint.py`, TypeScript
  `mcp-server/src/fingerprint.ts`). After changing either, regenerate `shared/fingerprint_vectors.json`
  (`cd ingest && python -m jobfinder.vectors > ../shared/fingerprint_vectors.json`) and the fixture feed
  (`python tests/make_fixture_site.py`); both test suites check them.
- The Worker runs on Cloudflare's free plan (~10 ms CPU per request): keep search work small and never parse
  large files per request.
- Job descriptions are untrusted text. Keep the untrusted-content notice in `get_job_details` and never add
  tools that return passwords, SSNs or bank details.
