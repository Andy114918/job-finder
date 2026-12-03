# job-finder

**Find fresh US job postings that fit your resume, skip the ones you already applied to, and let Claude prepare the applications, all inside your own Claude account.**

- Collects **C2C / contract** posts (corptocorp.org, recruut.com) and **full-time** roles from company career boards (Greenhouse, Lever, Ashby) every hour.
- Filters by your roles, visa, job type (full-time, W2, C2C), pay floor and locations.
- Knows what you already applied to, **including the same client requirement reposted by other vendors**, so you don't double-submit.
- Claude tailors your resume, drafts recruiter emails and sends them from your Gmail **only after you approve**, and helps fill company application forms in your browser.

Free to run: GitHub (code + hourly job feed) and Cloudflare Workers' free plan (your private server). The only thing you pay for is your own Claude plan.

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

You need: a Claude plan, a free [Cloudflare](https://dash.cloudflare.com/sign-up) account, a free GitHub account, and Node.js 20+ on your computer for the one-time deploy.

### 1. Deploy your private server (about 10 minutes)

```bash
git clone https://github.com/Andy114918/job-finder.git
cd job-finder/mcp-server
npm install
npx wrangler login
```

1. Find your workers.dev subdomain: Cloudflare dashboard → **Workers & Pages** (shown as `<subdomain>.workers.dev`). Your server URL will be `https://job-finder-mcp.<subdomain>.workers.dev`.
2. Create a **GitHub OAuth App** (GitHub → Settings → Developer settings → OAuth Apps → New):
   - Homepage URL: `https://job-finder-mcp.<subdomain>.workers.dev`
   - Authorization callback URL: `https://job-finder-mcp.<subdomain>.workers.dev/callback`
   - Copy the Client ID and generate a Client secret.
3. Edit `mcp-server/wrangler.jsonc` → `vars`:
   - `MCP_RESOURCE`: `https://job-finder-mcp.<subdomain>.workers.dev/mcp`
   - `OWNER_GITHUB_LOGIN`: your GitHub username (only this account can sign in)
   - `JOBS_FEED_URL`: the shared feed: `https://andy114918.github.io/job-finder/` (already set; change it only if you run your own feed)
4. Add the secrets and deploy:
   ```bash
   npx wrangler secret put GITHUB_CLIENT_ID
   npx wrangler secret put GITHUB_CLIENT_SECRET
   npx wrangler secret put COOKIE_ENCRYPTION_KEY   # any random string, e.g. `openssl rand -hex 32`
   npx wrangler deploy
   ```
   The first deploy creates the KV namespace and D1 database for you. Tables are created on first use.

### 2. Connect it to Claude

In Claude, open **Settings → Connectors**, add a **custom connector**, and paste
`https://job-finder-mcp.<subdomain>.workers.dev/mcp`. Sign in with GitHub when asked.
Custom connectors and their availability depend on your Claude plan, so check Claude's help center if you don't see the option.

### 3. Add the skills

Add the two skills in `plugin/skills/` (`job-finder` and `job-apply`) to Claude. You can install `plugin/` as a plugin, or zip each skill folder and upload it under your Claude skills settings.

Optional but recommended connectors: **Gmail** (send and track emails), **Google Drive** (save tailored resumes), **Indeed / Dice / ZipRecruiter** (more job sources), and **Claude in Chrome** or the desktop app's browser (form filling, which needs a paid plan).

### 4. Use it

> "Set up my job search." *(attach your resume)*
> "Find data engineer jobs from the last 10 days. C2C or W2, H-1B, $75/hr minimum, remote or Chicago."
> "Prepare applications for 1, 3 and 6." → review the drafts → "send all"
> "Import my tracker." *(attach your spreadsheet)*
> "Who should I follow up with?"

Works from the Claude mobile app too. Only form filling needs your computer on.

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
