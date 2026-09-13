# brand-ai-readiness-audit

An Agent Skill Marketplace that audits any website for the problems keeping a brand from being found, cited and correctly described by AI assistants, and for the on-site problems that lose the visitor after they arrive.

**Recommend-only.** Nothing here modifies a live site. Every skill is read-only, issues GET requests only, respects `robots.txt`, and never touches authenticated areas or submits forms.

## Why six skills

Discovery is a funnel, not a switch:

```
exists → discovered → accessible → readable → understood → trusted → selected → in the answer
                                                                                      ↓
                                                                            visitor clicks through
                                                                                      ↓
                                                                          oriented → engaged → acts
```

A break at any stage makes every later stage irrelevant. The decomposition follows the funnel, one skill per stage, because that is where the seams genuinely are — not because six sounded better than one.

| Skill | Stage | What it does |
|---|---|---|
| `audit-orchestrator` **(entrypoint)** | — | Classifies the site, builds the shared page sample, delegates to the five below, then dedupes, assigns severity and emits one prioritized report |
| `crawl-access-audit` | accessible | Can an AI crawler get in? Checks `robots.txt` against named AI crawlers, per-UA responses, sitemaps, status codes and `noindex` |
| `render-extractability-audit` | readable | Can a machine read the facts once in? Checks whether headings, answers and navigation exist in raw HTML rather than only after JavaScript |
| `structured-data-entity-audit` | understood | Does it know what the facts mean and whose they are? Checks JSON-LD types, entity identity and name ambiguity |
| `freshness-corroboration-audit` | trusted | Will it prefer these facts to older ones? Checks date signals, a canonical facts page and off-site corroboration |
| `engagement-audit` | post-click | Does the arriving visitor orient and stay? Checks deep-link citability, breadcrumbs and related-content affordances |

The practical consequence: findings are ordered by funnel stage before severity. A missing `Product` schema is worth nothing while the CDN is returning 403 to every crawler, and the report says so rather than presenting five equal criticals.

## How the entrypoint composes

Each sub-skill emits one contract — `schemas/check-output.schema.json` — reporting `status`, a literal `evidence` string, and `impact` + `scope`. None assigns its own severity.

The orchestrator then:

1. Classifies the site type **first**, and passes it down so each skill suppresses checks that do not apply. This is the main defence against false positives.
2. Builds **one shared page sample**, stratified across templates, and reuses it everywhere. Re-crawling per skill would blow the runtime budget and hit the site harder than necessary.
3. Derives severity from the single matrix in `skills/audit-orchestrator/references/severity-rules.md`, so two skills reporting comparable damage always produce comparable severity.
4. Dedupes findings sharing a root cause, folding consequences into the cause.
5. Orders by funnel stage, then severity.
6. Adds proactive recommendations from `references/proactive-recommendations.md`.
7. Emits JSON against `schemas/audit-report.schema.json` plus a short Markdown summary.

Sub-skills know nothing about each other. Adding a seventh means writing one folder and one manifest line.

## Installation

No dependencies. Python 3.9+ standard library only — there is nothing to `pip install`.

```bash
cd brand-ai-readiness-audit
python validate_marketplace.py
```

`render-extractability-audit` detects client-side rendering by comparing raw HTML against the fact classes a page claims to present, rather than by driving a headless browser. That keeps the marketplace installable anywhere and keeps a run inside the time budget, at the cost of not executing JavaScript: a fact that only exists after hydration is reported as absent from raw HTML, which is precisely what an AI crawler that does not render would also see.

## Agent usage

This marketplace is installed into an agent harness. The agent is given the marketplace and a free-form prompt like "audit https://example.com for brand visibility issues".

The agent's entrypoint is `audit-orchestrator`, declared in `marketplace.json` as `"entrypoint": true`. Its `SKILL.md` is the interface — it tells the agent to classify the site, build the shared sample, delegate to the sub-skills and compose the report. No CLI invocation is needed.

> "Use the brand-ai-readiness-audit marketplace to audit https://airbnb.com and tell me the top 3 things hurting its AI visibility."

## Running it locally

`run_audit.py` runs the whole pipeline against one or more sites and prints a comparison table:

```bash
python run_audit.py https://example.com
python run_audit.py https://site-a.com https://site-b.com --max-pages 25 --timeout 12
```

It runs `crawl-access-audit` first, reads the site type and shared page sample it produced, passes both to the other four skills, and composes the report. Output lands in `run/<domain>/` as `audit-report.json` + `audit-report.md`.

To run a skill on its own, `crawl-access-audit` must go first — it produces both the `site_type` and the shared sample the others consume:

```bash
python skills/crawl-access-audit/scripts/check_access.py \
  --url https://example.com --out run/crawl-access.json

python skills/render-extractability-audit/scripts/check_render.py \
  --url https://example.com --site-type editorial \
  --urls-file run/crawl-access.json --out run/render-extractability.json

python skills/audit-orchestrator/scripts/compose_report.py \
  --checks-dir ./run --site example.com --out audit-report.json
```

The other three sub-skills take the same arguments as `check_render.py`.

| Argument | Description |
|---|---|
| `--url` | Start URL to audit (required) |
| `--out` | Output JSON path (required) |
| `--site-type` | `ecommerce`, `editorial`, `saas`, `local-business`, `brochure`, `unknown`. Auto-detected by `crawl-access-audit`, which emits it at `target.site_type` |
| `--urls-file` | The `crawl-access` JSON holding the shared sample. Not accepted by `crawl-access-audit`, which produces it. Omitting it makes a skill audit only the start URL while reporting as though it described the whole site |
| `--max-pages` | Pages to sample (default 25) |
| `--timeout` | Per-request timeout in seconds (default 10) |
| `--budget` | Wall-clock fetch seconds, keeping a run inside the 5-minute ceiling |

## What the pipeline needs to run correctly

Four preconditions. `run_audit.py` and the orchestrator `SKILL.md` satisfy all of them; they matter when driving the skills directly.

1. **Python 3.9+ and outbound HTTPS.** No packages to install. The audit measures a live site, so with no network every check is `inconclusive` — correctly, but the run tells you nothing.
2. **`crawl-access-audit` runs first.** It is the only skill that produces the `site_type` and the shared page sample. Nothing downstream is meaningful without it.
3. **The other four get `--urls-file` *and* `--site-type` from that output.** Read `target.site_type` and pass `--urls-file` pointing at the crawl-access JSON. Do not guess the type and do not omit the sample file.
4. **All five JSONs land in one directory** for `compose_report.py --checks-dir`. It reads every `*.json` there and ignores anything that is not a check output, so a leftover `audit-report.json` from a previous run is harmless.

A healthy run leaves five check files plus `audit-report.json` and `audit-report.md`. Two symptoms mean the wiring is wrong rather than the site being at fault:

- **Every finding says `0/1 pages` or `1-page sample`** — a skill ran without `--urls-file` and audited only the start URL while reporting as though it described the whole site.
- **Findings that contradict the site type** — for example missing `Product` schema on a docs site — means `--site-type` was guessed instead of read from crawl-access.

A run that is mostly `inconclusive` with `CA-00`, `CA-07` or `CA-09` present is the opposite: the pipeline worked and the site refused the auditor. That is a reported observation, not a failure to fix.

## Output

Each sub-skill emits `schemas/check-output.schema.json`: a `checks` array of `check_id`, `title`, `status` (`pass` / `fail` / `inconclusive`), a literal `evidence` string, and `impact` + `scope` for the orchestrator to turn into severity.

The orchestrator combines them into `audit-report.json` (`schemas/audit-report.schema.json`) — `summary`, `findings`, `inconclusive`, `proactive_recommendations`, `monitoring_plan` — plus `audit-report.md` for humans.

## Design principles

**Scripts measure, SKILL.md interprets.** All fetching and parsing happens in deterministic scripts that emit JSON. Instructions turn measurements into findings. Evidence is always a literal observation — a status code, a `robots.txt` line number, a count over a stated sample — never an impression.

**Inconclusive is a first-class status.** Anything unverified goes to a separate report array, never to `findings`. Absence of evidence is not evidence, and a suspicion reported as a problem is exactly the false positive that makes an audit untrustworthy. A site that refuses the auditor is reported as unmeasured, not as broken.

**Degrade, never crash.** A skill that cannot fetch reports reduced coverage honestly. Any single skill can fail without aborting the audit.

**Every fix carries its mechanism.** Each suggested action names the funnel stage it repairs, because a fix that cannot explain why it works cannot be prioritized against another.

## Layout

```
brand-ai-readiness-audit/
  marketplace.json              Manifest: six skills, exactly one entrypoint
  README.md                     This file
  validate_marketplace.py       Spec compliance checker
  run_audit.py                  Local multi-site test runner
  schemas/                      check-output + audit-report contracts
  skills/<skill>/
    SKILL.md                    Instructions: how to interpret the measurements
    scripts/                    Deterministic measurement, stdlib only
    references/                 Progressive-disclosure detail
```

`python validate_marketplace.py` checks that every skill has a `SKILL.md` with valid frontmatter, that `name` matches its folder, that only spec-allowed frontmatter keys are used, that descriptions stay within 1024 characters, and that the manifest declares exactly one entrypoint.

## Guardrails

Read-only. GET and HEAD only. No authenticated areas, no form submission, no writes, no destructive operations. Obeys `Disallow` while crawling — reading and reporting on `robots.txt` itself is permitted, since that is the point of the access check. One retry per request. Identifies itself as a read-only diagnostic in the User-Agent. Page-sample caps and per-request timeouts keep a typical run inside five minutes.
