# Job Applier

Finds jobs, scores each one against your CV, writes a tailored CV and cover letter for
every good match using Claude, then opens the application in your browser and fills it in.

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
| **Greenhouse / Lever boards** | `fetch` | List the companies you want in `config.toml`. No key needed |
| **LinkedIn, Indeed, any careers page** | `add <url>` | Reads the page's JobPosting data; falls back to your logged-in browser |

**Why LinkedIn and Indeed are added by URL and not crawled:** both ban bots that crawl
them or mass-apply in their terms, and they detect it. Accounts get restricted, sometimes
for good. So the tool works with the jobs you choose: copy links from LinkedIn/Indeed
searches or job-alert emails into `urls.txt`, then run `jobapplier add --file urls.txt`.
The application step still opens those pages in your own logged-in browser and fills in
Easy Apply and Indeed Apply forms step by step. You press the final submit button.

## Setup

Requires Python 3.11+.

```bash
cd job-applier
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -e .
playwright install chromium            # or keep browser.channel = "chrome" to use installed Chrome

# API keys (Windows PowerShell: $env:ANTHROPIC_API_KEY="sk-...")
export ANTHROPIC_API_KEY=sk-ant-...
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

Run `jobapplier login` once to sign in to LinkedIn and Indeed in the tool's browser profile.

## Daily use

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

**You submit by default.** In `assist` mode the form is filled and left open for you to
check and submit. The tool only submits on its own when **all** of these hold:
* you ran `apply --submit` (or set `mode = "auto"`)
* the form is on a host in `auto_submit_hosts` (Greenhouse, Lever, Ashby, Workable by default; never LinkedIn or Indeed)
* every required question is answered, with no CAPTCHA and no login wall
* no AI-written answers are waiting for review (unless `allow_generated_answers_in_auto = true`)

**Other limits:** a daily cap, a random 30–90 s pause between submissions, duplicate
detection across sources, and CAPTCHAs are always left for you to solve.

## Job statuses

`new → matched | skipped → tailored → approved | rejected → applied | prefilled | needs_manual | failed`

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
