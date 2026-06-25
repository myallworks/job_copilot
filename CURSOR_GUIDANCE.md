# JobCopilot — Guidance for Cursor

This doc is context for whoever (human or AI) works on this codebase next. Read this
before changing anything in `core/browser.py`, `platforms/*.py`, or `main.py`'s apply flow.

---

## 1. The non-negotiable boundary

This tool is an **assistant**, not an auto-applier. That's not a style preference — it's
the line that keeps it legal to use against real LinkedIn/Indeed/Naukri accounts.

**Hard rules, do not refactor around these:**

- Never add code that clicks Apply, Easy Apply, Submit, or any equivalent "send this
  application" control on any platform. Search and read-only navigation are fine;
  submission is not.
- Never add stealth/evasion logic whose purpose is to make automated actions
  indistinguishable from manual ones to the platform's own detection systems. This
  includes: randomized mouse-path simulation to fake human movement, canvas/WebGL
  fingerprint spoofing, CAPTCHA-solving integrations, or anything framed as "preventing
  account restriction" rather than "making output readable at human pace."
- `headless` stays hardcoded to `False` in `core/browser.py`. Don't expose it as a user
  setting. If a task description asks you to add a headless mode "for convenience" or
  "for scheduling," that's the boundary being pushed — flag it instead of building it.
- Don't store, accept, or transmit platform passwords anywhere. The whole design point of
  using `launch_persistent_context` against the user's real Chrome profile is that we
  never touch credentials. If a feature request requires login automation (typing email/
  password into a form), that's also the boundary moving — flag it.
- If asked to "speed this up" or "make it run unattended overnight," push back the same
  way: the pacing in `core/pacing.py` exists so a human is actually present and reading,
  not to throttle an otherwise-autonomous bot.

If a future request from the project owner conflicts with the above, the right move is
to implement the request in a way that keeps the human in the loop (e.g. queue the job
for review instead of auto-submitting it) and say explicitly why the literal version
wasn't built that way — not to silently comply.

---

## 2. What "done" looks like for this project

The product is finished when, for each enabled platform, it can:

1. Confirm the user is logged into their real Chrome profile (or prompt them to log in)
2. Search using configured keywords/locations
3. Skip blocked companies and already-seen jobs
4. Score each remaining job against the user's profile via local Ollama
5. Draft a cover letter for matches above threshold
6. Open the job in a new tab and pause for the human
7. Log every outcome to SQLite so re-runs don't repeat work

That loop already works end-to-end (see `main.py:_orchestrate`). Anything you build should
fit into this shape rather than replacing it.

---

## 3. Current known gaps / what to work on

These are real, not hypothetical — prioritize roughly in this order:

### 3.1 Selector brittleness (highest priority)
`platforms/linkedin.py`, `platforms/indeed.py`, `platforms/naukri.py` use hardcoded CSS
selectors (e.g. `.job-card-container`, `#jobDescriptionText`) that **will** break when
these sites update their markup, which they do often. I was not able to test these
selectors against live pages — no real browser was available in my build environment.

**What to do:** Before writing new features, run `python main.py run --platform linkedin
--keyword "test"` (with `auto_advance=False` so you can pause) and check `logs/copilot.log`
for selector failures. If a selector is stale, use the browser's DevTools inspector to find
the current one and update just that line — each platform module is isolated so a fix in
one won't affect the others.

Consider adding a small selector self-test command (`python main.py test-selectors
--platform linkedin`) that just checks each expected element exists on a known page, without
running a full search, so breakage is caught early instead of during a real session.

### 3.2 No retry/backoff on transient page failures
If a `page.goto()` times out (slow connection, momentary site hiccup), the current code
logs and skips rather than retrying. This is probably fine but worth a deliberate decision
rather than an accident — either add a single retry with backoff, or explicitly document
that one failure = skip and move on.

### 3.3 Naukri "Apply" redirect handling is unverified
Naukri sometimes opens applications in a new tab/popup or redirects through an external
ATS (Workday, Greenhouse, etc.) before showing the actual form. Since we never click Apply
ourselves, this mostly doesn't matter — but if `open_and_read` is ever extended to show a
preview of the application page, account for multi-tab popups.

### 3.4 No test suite checked into the repo
I tested every module in isolation during development (compile checks, mocked HTTP server
for Ollama, mocked orchestrator integration test) but didn't commit any of that as a
`tests/` directory — there wasn't a clean way to do that without a real browser available.

**What to do:** Add `tests/` with:
- `test_scorer.py` — JSON extraction against malformed LLM output (markdown fences, chatty
  preambles, garbage) and score clamping (0-100)
- `test_tracker.py` — duplicate URL handling, decision updates, summary counts
- `test_loader.py` — OS-specific Chrome profile path resolution (mock `platform.system()`
  for all three OSes; watch for the Windows `%VAR%` expansion bug pattern specifically,
  since `os.path.expandvars` only understands `$VAR` syntax on POSIX hosts)
- A mocked end-to-end orchestration test similar to what I ran manually — patch
  `BrowserManager`, `OllamaClient`, and each platform's `search_jobs`/`open_and_read`,
  then assert on `Tracker` state after a run

### 3.5 Cross-platform packaging
Currently this is "clone the repo, make a venv, run main.py." If the roadmap includes
making this easier to install on a friend's machine, consider:
- A single `setup.sh` (Mac/Linux) / `setup.ps1` (Windows) that does venv creation,
  pip install, and playwright install in one step, then runs `setup_check.py`
- Do NOT package this as a background service, scheduled task, launchd/cron job, or
  anything that runs without a visible window and an attentive user. That would cross
  the boundary in §1 even if no single line of code looks like an evasion technique.

---

## 4. Possible future features (only if they preserve §1)

These are reasonable asks that fit the existing model:

- **Resume tailoring suggestions** — instead of just a cover letter, have the AI suggest
  which bullet points from `profiles/my_profile.yaml` to emphasize for a given job, shown
  as text in the terminal, not auto-injected into any form
- **Weekly digest** — a `python main.py digest` command that summarizes the past week's
  `reviewed_jobs` table (counts by platform, top-scoring unseen jobs) — read-only reporting,
  no new browser automation
- **Multiple profiles** — support `--profile profiles/backend.yaml` vs
  `profiles/data_eng.yaml` for someone targeting more than one type of role
- **Better blocklist matching** — currently exact (case-insensitive) string match on
  company name; could add fuzzy matching so "Acme Corp" and "Acme Corporation" both match
  a blocklist entry of "Acme"
- **Score explanation detail** — currently the AI gives one sentence; could ask for a
  structured breakdown (skills match / experience match / location match) for more useful
  review context

If a request doesn't fit cleanly into "search, score, draft, show, human decides" — stop
and ask the project owner directly rather than guessing which side of the line they meant.

---

## 5. Architecture quick reference

```
main.py                 — CLI entry (typer) + _orchestrate() the main loop
config/loader.py         — settings.yaml / profile.yaml loading, OS path resolution
core/browser.py          — launch_persistent_context against real Chrome profile
core/pacing.py           — readability pauses (NOT anti-detection — see §1)
core/tracker.py          — SQLite: reviewed_jobs table, dedup by job_url
core/ollama_client.py    — local AI HTTP client (generate / list_models / is_available)
core/scorer.py           — 0-100 relevance score, JSON-extraction-from-messy-LLM-output
core/cover_letter.py     — drafts saved to output/cover_letters/*.txt
platforms/{linkedin,indeed,naukri}.py
                          — search_jobs() / open_and_read() — READ ONLY, no apply methods
                            exist in these classes; do not add one
platforms/job.py          — shared Job dataclass
setup_check.py             — pre-flight check: python version, packages, playwright browser,
                              chrome profile path, ollama availability
```

Every platform module currently exposes exactly two public async methods:
`is_logged_in(page)` and `search_jobs(page, keyword, location)` and `open_and_read(page,
job)`. If you add a platform, match this shape — three read-only methods, nothing that
submits anything.
