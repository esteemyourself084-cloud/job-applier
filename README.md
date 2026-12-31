# Job Applier

Finds jobs, scores each one against your CV, writes a tailored CV and cover letter for
every good match using an AI model, then opens the application in your browser and fills it in.
The AI runs **free on your own computer with Ollama** (default), or on the Claude API.

```
fetch / add  ──►  match  ──►  tailor  ──►  review  ──►  apply
(job APIs,       (Claude     (CV PDF +     (you        (browser fills the form;
 boards, URLs)    scores      DOCX + cover  approve)    you submit, or auto-submit
                  fit 0-100)  letter)                   on trusted ATS sites)
```

## Where jobs come from

| Source | How | Notes |
|---|---|---|
| **Adzuna API** | `fetch` | Free key. Aggregates most UK boards, including many Indeed/Totaljobs/CV-Library listings |
| **Reed API** | `fetch` | Free key. Full descriptions |
| **Company boards: Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Jobvite** | `fetch` | List the companies you want in `config.toml`, e.g. CDW on Jobvite. No key needed |
| **LinkedIn, Indeed, any careers page** | `add <url>` | Reads the page's JobPosting data; falls back to your logged-in browser |

**Why LinkedIn and Indeed are added by URL and not crawled:** both ban bots that crawl
them or mass-apply in their terms, and they detect it. Accounts get restricted, sometimes
for good. So the tool works with the jobs you choose: copy links from LinkedIn/Indeed
searches or job-alert emails into `urls.txt`, then run `jobapplier add --file urls.txt`.
Their jobs are scored like any other, then go on your `jobapplier todo` list for you to apply
to yourself.

## Setup

Requires Python 3.11+.

```bash
cd job-applier
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -e .
playwright install chromium            # or keep browser.channel = "chrome" to use installed Chrome

# Free local AI: install Ollama from https://ollama.com, then download a model:
ollama pull gemma4:12b                        # see "Choosing a model" below

# Optional job-search API keys (Windows PowerShell: $env:REED_API_KEY="...")
export ADZUNA_APP_ID=... ADZUNA_APP_KEY=...   # optional, https://developer.adzuna.com
export REED_API_KEY=...                       # optional, https://www.reed.co.uk/developers/jobseeker

mkdir ~/jobsearch && cd ~/jobsearch
jobapplier init        # creates config.toml, cv.master.json, answers.json
```

Then fill in three files:

1. **`cv.master.json`**: your *master* CV, with every true role, bullet, project and skill.
   Put more in than fits on one CV. Tailoring picks the most relevant parts for each job.
2. **`answers.json`**: standard form answers (right to work, sponsorship, notice period,
   salary…). Leave a value blank to be asked each time.
3. **`config.toml`**: search terms, location, score threshold, daily cap, apply mode.

Run `jobapplier doctor` to check the AI model and your files are ready, then
`jobapplier login` once to sign in to Reed in the tool's browser profile.

## Choosing a model

Set `[llm]` in `config.toml`. Pick the biggest model your computer's memory can hold
(graphics card memory, or RAM on a Mac or a laptop without a graphics card):

| Memory | Model | Download |
|---|---|---|
| 8 GB | `gemma4:e2b` | ~4–7 GB |
| 12–16 GB | `gemma4:12b` (default) or `qwen3.5:9b` | ~7–8 GB |
| 24 GB+ | `gemma4:31b` (best writing) or `qwen3.6:27b` | ~17–20 GB |

On a laptop without a graphics card, expect a few minutes per job. Leave autopilot running.
If you run out of memory, lower `num_ctx` to 8192. Thinking mode is off (`think = false`)
because it's slower and adds extra text around the JSON the tool needs.

To use Claude instead: `provider = "anthropic"`, `model = "claude-sonnet-5-5"`, and set
`ANTHROPIC_API_KEY`. The writing is better, and it costs roughly $0.10 per application.

## Autopilot (no review)

```bash
jobapplier autopilot --headless
```

This finds new jobs, adds any links you put in `urls.txt`, scores them, writes a CV and
cover letter for every job scoring at least `auto_approve_min_score`, and **submits the
applications with no review**, on any site except those in `hand_only_hosts`. Each run adds to `out/<date>/autopilot_report.md`, which
lists what was submitted and what it couldn't finish.

To run it every morning on your own computer:

* **macOS/Linux** (`crontab -e`):
  `0 8 * * 1-5 cd ~/jobsearch && /path/to/.venv/bin/jobapplier autopilot --headless --clear-urls`
* **Windows** Task Scheduler: Program `C:\path\to\.venv\Scripts\jobapplier.exe`,
  Arguments `autopilot --headless --clear-urls`, Start in `C:\Users\you\jobsearch`.
  Set `ANTHROPIC_API_KEY` as a user environment variable first.

Autopilot still won't do these things, because they would mean sending false or guessed
information under your name. It skips the job and lists it in the report instead:

* claim anything that isn't in your master CV (invented bullets are reverted, and a
  cover letter that still has unverified claims is left out)
* guess a personal or legal answer (right to work, salary, notice period, convictions…)
  that isn't in `answers.json`. Fill that file in fully to get the most applications through
* solve CAPTCHAs or get past a login wall
* go over `daily_cap`

**Sites it leaves to you:** LinkedIn, Indeed, Totaljobs and its sister sites, and CV-Library ban or
block automated applying and can close your account. They're listed in `hand_only_hosts`, so the
tool never fills in their forms. To keep autopilot to company application sites only, set
`auto_submit_hosts = ["boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com", "apply.workable.com"]`.

## Jobs to finish by hand

```bash
jobapplier todo                 # opens a page of the best jobs that need you, best fit first
jobapplier done 1a2b3c4d        # you applied: records it and sends it to your job tracker
jobapplier done 1a2b3c4d --closed   # the job had gone
```

The list holds jobs on `hand_only_hosts`, and jobs where a site asked for a human check, a sign-in
or an answer only you can give. It shows jobs scoring 65 or more that were found in the last 14 days;
change that with `--min-score` and `--days`. These don't count towards `daily_cap`.

## Daily use (with review)

Set `mode = "assist"` in `config.toml` if you want to approve each application yourself.

```bash
jobapplier run                 # fetch + match + tailor
jobapplier add --file urls.txt # + any LinkedIn/Indeed links you picked out
jobapplier match && jobapplier tailor
jobapplier review              # read the fit, gaps and auto-corrections; open the PDFs; approve
jobapplier apply               # fills each approved application in the browser
jobapplier list                # see everything and its status
```

Each job gets a folder `out/<date>/<company>-<title>-<id>/` containing
`Your_Name_CV.pdf`, `Your_Name_CV.docx`, `Your_Name_Cover_Letter.pdf`, `job.txt`,
`tailored.json`, a screenshot of the filled form and `apply_log.json`, which lists every
field and where its answer came from.

## Safety checks

**Tailored to each job.** For every job the model first lists the advert's requirements
(must-haves, then nice-to-haves) and finds the true evidence for each one in your master
CV. It then puts the bullets that prove the must-haves first, reuses the advert's own wording
where your CV supports it, orders your skills to match, picks the most relevant projects, and
writes a summary and cover letter around the top requirements you can prove. `review` shows
how many requirements are covered.

**No invented content.** The model never writes the CV's structure. Employers, job titles,
dates, education and contact details are always copied from `cv.master.json`. Each bullet,
summary and skill the model writes is then checked against the master CV:

* any **number** ("40%", "200 servers") must already appear in the master CV
* any **tool or proper noun** ("Kubernetes", "CI/CD") must already appear there too
* if a bullet fails, the original bullet goes back in; if a skill fails, it is dropped;
  an inflated headline is replaced with yours

Everything that was corrected shows up in `review`. Job requirements you don't meet are
listed as **gaps**, never claimed.

**No guessing on personal questions.** The tool only answers right to work, sponsorship,
salary, notice period, criminal record, clearance and similar questions from
`answers.json`. If the answer isn't there, it asks you. On optional diversity questions it
picks "Prefer not to say" (set `eeo_policy`). Answers the model writes for open questions
("Why do you want to work here?") are labelled `[AI answer]` for you to check.

**When it submits.** In `assist` mode the form is filled and left open for you to
check and submit. The tool only submits on its own when **all** of these hold:
* you ran `autopilot` or `apply --submit` (or set `mode = "auto"`)
* the form is on a host in `auto_submit_hosts` (`"*"` = any site)
* every required question is answered, with no CAPTCHA and no login wall
* no AI-written answers are waiting for review (unless `allow_generated_answers_in_auto = true`)

**Other limits:** a daily cap, a random 30–90 s pause between submissions, duplicate
detection across sources, and CAPTCHAs are always left for you to solve.

## Job tracker (optional)

To record every application in a job tracker web app, set its address in `config.toml`:

```toml
[tracker]
url = "http://192.168.56.11/add"
```

After each successful application the tool sends a form POST with `company` and `role`.
Jobs you finish yourself are sent when you run `jobapplier done <id>`; ones you mark with
`set-status` aren't. If the tracker is off, applications are saved and sent the next time you
apply, run autopilot, or run `jobapplier tracker`.

## Job statuses

`new → matched | skipped → tailored → approved | rejected → applied | prefilled | needs_manual | by_hand | closed | failed`

Use `jobapplier set-status <id> applied` to record something you did by hand.

## Limitations

* Custom JavaScript dropdowns (React-Select style) and Workday's multi-page accounts often
  need a human. Those fields are reported as unanswered and left for you.
* Adzuna search results only include a description snippet. The tool tries to fetch the
  full advert, and if it can't, scoring works from the snippet.
* Every tailored CV and AI-written answer is only as good as your master CV, so read
  them in `review` before approving.

## Tests

```bash
pip install pytest pypdf
pytest -q        # unit tests + a full browser run against a local fake job site
```
