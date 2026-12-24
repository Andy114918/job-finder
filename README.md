# job-finder

![Demo: a search on sample data, then reposts of the same job disappear after you apply](docs/demo.gif)

**Find fresh US job postings that fit your resume, skip the ones you already applied to, and let Claude prepare the applications, all inside your own Claude account.**

- Collects **C2C / contract** posts (corptocorp.org) and **full-time** roles from company career boards (Greenhouse, Lever, Ashby) every hour.
- Filters by your roles, visa, job type (full-time, W2, C2C), pay floor and locations.
- Knows what you already applied to, **including the same client requirement reposted by other vendors**, so you don't double-submit.
- Claude tailors your resume, drafts recruiter emails and sends them from your Gmail **only after you approve**, and helps fill company application forms in your browser.

Free to run: GitHub (code + hourly job feed) and Cloudflare Workers' free plan (your private server). The only thing you pay for is your own Claude plan.

**Live job feed:** [andy114918.github.io/job-finder/meta.json](https://andy114918.github.io/job-finder/meta.json) (rebuilt hourly)

## Quickstart: try it in 5 minutes

No accounts needed. This runs the real search and duplicate checks on sample postings, on your computer. You need **Node.js 22+** and **Git**.

```bash
git clone https://github.com/Andy114918/job-finder.git
cd job-finder/mcp-server
npm install
npm run demo
```

Ready to search live jobs from Claude? [Set up your own server](#use-it-job-seekers) (about 15 minutes).

---

## How it works

```mermaid
flowchart LR
  subgraph GitHub["GitHub (shared, free)"]
    A["Hourly Action<br/>ingest/"] -->|"jobs, deduped,<br/>sharded JSON"| P["GitHub Pages<br/>job feed"]
  end
  S1["C2C boards<br/>RSS feeds"] --> A
  S2["Greenhouse / Lever / Ashby<br/>public JSON APIs"] --> A
  subgraph CF["Your Cloudflare account (private, free)"]
    M["job-finder MCP server<br/>mcp-server/"] --- D[("D1: your profile<br/>+ applications")]
  end
  P -->|"only the shards<br/>a search needs"| M
  subgraph Claude["Your Claude account"]
    C["Claude + job-finder skills<br/>plugin/"]
  end
  C <-->|MCP, GitHub sign-in| M
  C <--> G["Gmail / Drive / Indeed / Dice<br/>(your connectors)"]
  C <--> B["Browser<br/>(form filling)"]
```

| Part | Runs on | Holds | Who runs it |
|---|---|---|---|
| `ingest/` + `.github/workflows/update-feed.yml` | GitHub Actions → GitHub Pages | Public job postings only | One maintainer, for everyone |
| `mcp-server/` | Cloudflare Workers + D1 | **Your** profile, resume text, application history | **Each user**, in their own account |
| `plugin/skills/` | Your Claude account | Instructions for Claude | Each user |

Nobody's personal data passes through the maintainer.

### What one search costs

The server never sends Claude whole job descriptions during a search. It filters on the server and returns about 20 short rows (roughly 2k tokens). Full postings are fetched only for jobs you pick.

---

## Use it (job seekers)

Setup takes about 15 minutes, once. You need a Claude plan, free **GitHub** and **Cloudflare** accounts,
and **Node.js 20+** and **Git** on your computer (`node -v`, `git --version`).

> **Easiest: let Claude walk you through it.** Download this repo (Code → Download ZIP), give it to Claude,
> and say *"Help me set up job-finder."* The repo includes a step-by-step guide for AI assistants
> ([AGENTS.md](AGENTS.md)). Claude will go one step at a time with your own values filled in.

### 1. Find your Cloudflare subdomain
Cloudflare dashboard → **Workers & Pages** → the right panel shows **Subdomain** (e.g. `alex-smith.workers.dev`).
Your server will be `https://job-finder-mcp.<subdomain>.workers.dev`.

### 2. Create a GitHub OAuth app (this is how you sign in)
GitHub → Settings → Developer settings → **OAuth Apps → New OAuth App**:

| Field | Value |
|---|---|
| Application name | `Job Finder` |
| Homepage URL | `https://job-finder-mcp.<subdomain>.workers.dev` |
| Redirect URI *(older pages: "Authorization callback URL")* | `https://job-finder-mcp.<subdomain>.workers.dev/callback` |

Leave wildcard matching and device flow off. Click **Register application**, then **Generate a new client
secret**. Keep the **Client ID** (20 characters) and the **client secret** (40 characters, shown once) handy.

### 3. Deploy your server
```bash
git clone https://github.com/Andy114918/job-finder.git
cd job-finder/mcp-server
npm install
npm run setup
```
The setup script logs you in to Cloudflare (your browser opens; click **Allow**), asks for your subdomain,
GitHub username, Client ID and secret, checks them (it catches pasting the secret into the ID field),
saves your settings and deploys. Your database and storage are created automatically. Safe to run again.

*Windows:* use PowerShell. If it says "running scripts is disabled", type `npm.cmd` instead of `npm`.

<details>
<summary>Prefer to do it by hand?</summary>

1. In `mcp-server/wrangler.jsonc` set `MCP_RESOURCE` to `https://job-finder-mcp.<subdomain>.workers.dev/mcp`
   and `OWNER_GITHUB_LOGIN` to your GitHub username.
2. Run each command, then type the value at the prompt that follows (the name goes in the command, the value at the prompt):
   ```bash
   npx wrangler secret put GITHUB_CLIENT_ID        # the 20-character Client ID
   npx wrangler secret put GITHUB_CLIENT_SECRET    # the 40-character secret
   npx wrangler secret put COOKIE_ENCRYPTION_KEY   # any random string, e.g. from:
   node -e "console.log(require('crypto').randomBytes(32).toString('hex'))"
   npx wrangler deploy
   ```
   If the first command asks to create a new Worker, answer **Y**.
</details>

### 4. Connect it to Claude
**claude.ai → Customize → Connectors → + Add → Add custom connector**
- **Name:** `Job Finder`
- **URL:** `https://job-finder-mcp.<subdomain>.workers.dev/mcp` → **Continue**
- **Authentication:** Sign in now
- **OAuth client:** **Register automatically** ⚠️ *not* the "Recommended" option (this server doesn't support it)
- **Add**, then approve the "Job Finder (private)" page and authorize on GitHub.

It then works in Claude on the web, desktop and mobile. Free plans can add one custom connector.

### 5. Add the skills
Save these four folders as Claude skills: zip each folder and upload it in Claude's skills settings,
install `plugin/` as a plugin, or ask Claude to add them for you.
- [`plugin/skills/job-finder`](plugin/skills/job-finder/SKILL.md): profile and job search
- [`plugin/skills/job-apply`](plugin/skills/job-apply/SKILL.md): emails, forms and the application log
- [`plugin/skills/resume-tailor`](plugin/skills/resume-tailor/SKILL.md): ATS-tailored resume (90+ target, same
  page count as your resume) and cover letter as PDFs, saved next to your main resume on your computer or
  in Google Drive. It includes a script folder, so upload the whole folder, not only `SKILL.md`.
- [`plugin/skills/recruiter-email`](plugin/skills/recruiter-email/SKILL.md): short, positives-only emails to
  recruiters with your tailored resume attached, sent from Gmail only after you approve, and logged in an
  Excel file in a `Job Emails` folder next to your resume. Also a whole folder (it has a script).

Recommended extra connectors: **Gmail** (send and track emails), **Google Drive** (tailored resumes),
**Indeed / Dice / ZipRecruiter** (more job sources), and **Claude in Chrome** or the desktop app's browser
(help filling application forms; needs a paid plan).

### 6. Start
> "Set up my job search." *(attach your resume)*
> "Find jobs from the last 10 days."
> "Prepare applications for 1, 3 and 6." → review the drafts → "send all"
> "Import my tracker." *(attach your spreadsheet)*
> "Who should I follow up with?"

### Updating
```bash
cd job-finder && git pull
cd mcp-server && npm install && npx wrangler deploy
```
After an update, start a **new chat** in Claude: a chat that was already open keeps the old list of tools.
Your `wrangler.jsonc` edits are your personal settings: don't commit them.

### Troubleshooting

| You see | Fix |
|---|---|
| GitHub: "redirect_uri is not associated with this application" | The OAuth app's Redirect URI must be exactly `https://job-finder-mcp.<subdomain>.workers.dev/callback`. |
| GitHub: "client_id is not valid" | The Client ID secret holds the wrong value. Run `npm run setup` again. |
| "This job-finder server is private…" | `OWNER_GITHUB_LOGIN` doesn't match the GitHub account you signed in with. Fix it in `wrangler.jsonc`, then `npx wrangler deploy`. |
| Connector won't connect | Remove it and add it again with OAuth client **Register automatically**. |
| `required secrets have not been set` | Run `npm run setup` (it sets all three). |
| Search returns nothing | Set up your profile first ("Set up my job search"). Ask Claude to check `feed_status`. |

More detail: [AGENTS.md](AGENTS.md).

---

## Run the feed (maintainers)

1. Fork this repo. In `config/sources.yml`, put your username in `user_agent`, and point `JOBS_FEED_URL` in `mcp-server/wrangler.jsonc` at your feed.
2. **Settings → Pages → Source: GitHub Actions.**
3. **Actions → Update job feed → Run workflow.** After it finishes, your feed is at `https://<you>.github.io/job-finder/meta.json`.
4. It then runs hourly. `keepalive.yml` makes a small commit if the repo is quiet for 45 days, because GitHub pauses scheduled workflows after 60 days without activity.

### Add sources

- **Company boards:** add `{name, ats, board}` to `config/companies.yml`. Run **Actions → Discover company boards** to find more from the Common Crawl index.
- **C2C boards:** any WordPress site running WP Job Manager publishes `/?feed=job_feed`. Add it to `config/sources.yml` **only if its robots.txt allows crawling**. Sites that block AI crawlers (e.g. TechFetch) are left out on purpose.
- Not supported on purpose: LinkedIn scraping (against LinkedIn's terms; risks your account), and logging in anywhere on a user's behalf.

### Feed layout

```
meta.json                          build time, counts, which shards exist
index/<family>/<YYYY-MM-DD>.json   compact rows for search (data, ai_ml, software, cloud_devops, ...)
jobs/<xx>.json                     full postings, bucketed by sha1(job id)[:2]
state/c2c_jobs.json                already-parsed C2C posts, so the next run doesn't re-open them
```

Shards are small because Cloudflare's free plan gives each request about 10 ms of CPU.

---

## How duplicate detection works

Every posting, and every application you log, gets fingerprint keys:

| Key | Catches |
|---|---|
| `url:` normalized link | the same posting |
| `post:` source + post id | the same post on one site |
| `rt:` recruiter email + normalized title | one vendor cross-posting a role |
| `ctl:` company/client + title + city | the same employer role from different places |
| 64-bit SimHash of the description (≤ 7 bits apart) | **the same client requirement reposted by different vendors** with different titles |

Postings that share a key or a near-identical description form a requirement group. Search shows one per group (with a repost count), and once you apply to any of them, the whole group is hidden. Jobs from Indeed or elsewhere go through `check_already_applied` using the same logic.

The algorithm is implemented in Python (`ingest/jobfinder/fingerprint.py`) and TypeScript (`mcp-server/src/fingerprint.ts`). `shared/fingerprint_vectors.json` keeps the two identical, and both test suites check it.

---

## Limits of the free setup

- **CPU per search.** Cloudflare's free plan allows about 10 ms of CPU per request. With the starter
  sources a 10-day search fits comfortably (a few ms). If you grow `companies.yml` to thousands of
  companies, wide searches get close to the limit: the server scans at most the newest 3,000 postings
  and says so. Narrower searches (fewer days or roles) or Cloudflare's paid Workers plan remove the limit.
- **Feed freshness.** GitHub may delay scheduled runs at busy times, so "hourly" is approximate.
- **Coverage.** Big companies on Workday or their own career sites are not in the feed yet. Use the
  Indeed / Dice / ZipRecruiter connectors alongside it.
- **Keyword rules.** Visa, contract-terms and pay detection are pattern-based. Read the posting before
  relying on them.

## Safety and privacy

- Your server only accepts your GitHub account (`OWNER_GITHUB_LOGIN`).
- No passwords, SSNs, bank or ID numbers are requested or stored. Logins, CAPTCHAs and sensitive form fields stay with you.
- Claude sends emails and submits applications only after you approve them.
- Job descriptions are third-party text. The server labels them as untrusted, and the skills tell Claude never to follow instructions inside a posting (prompt-injection defense).

## Develop

```bash
cd ingest && pip install -r requirements.txt pytest && python -m pytest -q
cd mcp-server && npm install && npx tsc --noEmit && npx vitest run
# after changing fingerprint rules:
cd ingest && python -m jobfinder.vectors > ../shared/fingerprint_vectors.json && python tests/make_fixture_site.py
```

The server tests run the real service against the feed the Python pipeline builds from the test fixtures (`shared/fixture-site`), with a local D1 database. A third test file talks to the tools through a real MCP client.

## License

MIT. The GitHub sign-in code is based on Cloudflare's MIT-licensed template; see `mcp-server/THIRD_PARTY_NOTICES.md`.
