---
name: audit-orchestrator
description: Audit any website for the problems that stop AI assistants finding, citing, and correctly describing a brand, and for the on-site problems that make arriving visitors leave. Runs the crawl-access, render-extractability, structured-data-entity, freshness-corroboration and engagement sub-skills, then composes one prioritized audit report of findings with evidence, severity and fixes. Use this whenever someone asks why a brand is missing, outdated or misrepresented in ChatGPT, Gemini, Claude, Perplexity or Copilot, why their site is not cited by AI, whether a site is AI-ready or LLM-ready, or why AI referral traffic bounces. This is the entrypoint of the marketplace, so start here rather than calling sub-skills directly.
license: MIT
allowed-tools: Bash, Read, Write
metadata:
  version: "1.0.0"
  role: entrypoint
---

# Brand AI-Readiness Audit — Orchestrator

Audit a site read-only, then emit one report. Never modify the audited site, never touch authenticated areas, never submit forms.

## Why this decomposition

Discovery is a funnel, not a switch. A page must exist, then be reachable, then be readable, then be understood, then be trusted enough to be selected as a source, then survive into the answer. A break at any stage makes every later stage irrelevant. Each sub-skill owns exactly one stage, which is why a fix at stage 4 is worthless while stage 1 is broken — and why this report orders findings by stage rather than by raw severity alone.

| Sub-skill | Funnel stage | Question it answers |
|---|---|---|
| `crawl-access-audit` | reachable | Can an AI crawler get in? |
| `render-extractability-audit` | readable | Can a machine read the facts once in? |
| `structured-data-entity-audit` | understood | Does a machine know what the facts mean and whose they are? |
| `freshness-corroboration-audit` | trusted | Will a machine prefer these facts to older or competing ones? |
| `engagement-audit` | post-click | Does the arriving visitor orient and stay? |

## Inputs

- `url` (required) — any URL on the target site. Normalize to scheme + registrable domain for `site`.
- `max_pages` (optional, default 25) — hard sample cap. Keeps the run inside the 5-minute budget.
- `timeout` (optional, default 10) — per-request seconds.

## Procedure

### 1. Reachability gate

Fetch the start URL once with a normal browser user-agent. If it does not resolve or returns 5xx twice, stop and emit a report with zero findings, an empty summary, and a single `inconclusive` entry explaining the site was unreachable. Never infer findings from a site you could not load — an unreachable site produces confident nonsense otherwise.

### 2. Classify the site type

Before any check runs, decide the site type: `ecommerce`, `editorial`, `saas`, `local-business`, `brochure`, or `unknown`. Use the homepage plus up to 5 sampled internal URLs. Signals: cart/checkout/product paths and price strings point to ecommerce; dated article URLs and author bylines point to editorial; pricing/docs/signup paths point to saas; address, opening hours and map embeds point to local-business.

This step is the single most important defence against false positives. Flagging a missing `Product` schema on a documentation site is a wrong answer, not a strict one. Pass `site_type` down to every sub-skill and let each suppress checks marked not applicable for that type. When classification is genuinely ambiguous, use `unknown` — sub-skills then run only their type-independent checks.

### 3. Pass site_type to all sub-skills

`crawl-access-audit` outputs the detected `site_type` in its JSON at
`target.site_type`. After running it, read that value:

```bash
python skills/crawl-access-audit/scripts/check_access.py \
  --url <url> --out run/crawl-access.json
```

Then extract:
```bash
site_type=$(python -c "import json; print(json.load(open('run/crawl-access.json'))['target']['site_type'])")
```

Pass this as `--site-type $site_type` to every subsequent sub-skill invocation.
Do not ask the user for site_type and do not default to `unknown` — it is
determined automatically by `crawl-access-audit`. If `target.site_type` is
missing or the file could not be read, fall back to `unknown`.

### 4. Build one shared crawl sample

Discover URLs once and reuse the sample across all sub-skills. Re-crawling per skill wastes the time budget and hits the site harder than necessary.

`crawl-access-audit` builds this sample as a side effect of its own checks and
writes it to `run.sample_urls` in its JSON. Every other sub-skill accepts
`--urls-file` pointing at that JSON and audits exactly those pages.

Source order: `Sitemap:` entries in robots.txt, then `/sitemap.xml`, then homepage links. Stratify the sample so it spans page templates rather than 25 near-identical product pages — take homepage, a category or index page, several detail pages, and any about/contact/pricing page. Findings generalize only if the sample does.

Respect robots.txt for every fetch. Reading and reporting on robots.txt itself is always permitted; obeying its `Disallow` rules while crawling is mandatory.

### 5. Run the sub-skills

Run all five. `crawl-access-audit` must run first, since it produces both
`site_type` and the shared sample. Pass **both** to the remaining four:

```bash
python skills/<skill>/scripts/<script>.py \
  --url <url> --site-type $site_type \
  --urls-file run/crawl-access.json \
  --max-pages 25 --timeout 10 --out run/<skill>.json
```

Omitting `--urls-file` is a correctness bug, not a shortcut: the skill then
audits only the start URL and reports its result as though it described the
whole site, which manufactures false positives at exactly the checks that
matter most. A homepage with no `Article` schema is not an editorial site
missing `Article` schema.

Each emits the shared contract in `schemas/check-output.schema.json`. If a sub-skill fails outright, record its checks as `inconclusive` and continue — one broken skill must never abort the audit.

### 6. Assign severity

Sub-skills report `impact` and `scope`; they never assign severity themselves. Derive it from the matrix in `references/severity-rules.md` so two skills reporting comparable damage always produce the same severity. Read that file before composing.

### 7. Dedupe and merge

Different stages often observe one underlying cause. Merge when the root cause is the same, keeping the upstream finding and folding the downstream evidence into it. Common cases:

- Bot-blocked at the CDN *and* zero structured data detected — the second is a consequence of the first, not a separate problem. Report the block; note that downstream checks could not be verified.
- Client-side rendering *and* missing prices in raw HTML — one finding about the render gap, with the price evidence attached.

Merging matters because a leader who sees 14 findings that are really 4 problems cannot prioritize.

### 8. Order findings

Sort by funnel stage first (`accessible`, `readable`, `understood`, `trusted`, `post-click`), then by severity within stage. Upstream breaks first, because fixing them is what makes downstream work pay off.

### 9. Add proactive recommendations

Read `references/proactive-recommendations.md` and include the ones that apply and are not already covered by a finding. The brief asks for improvements beyond detected defects and scores them separately. Two to five relevant ones beat a dump of everything.

### 10. Attach a monitoring plan

For each category of finding, state the metric, how to sample it, and the cadence. A fix nobody can verify is not finished.

### 11. Emit the report

Validate against `schemas/audit-report.schema.json`. Write JSON to `audit-report.json`. Also render a short Markdown summary — the brief requires a non-expert to be able to act on it, and raw JSON is not that.

## Composition helper

`scripts/compose_report.py` does the mechanical part: reads sub-skill outputs from a directory, applies the severity matrix, dedupes by declared root cause, assigns sequential `F-001` ids, and validates the result.

```bash
python scripts/compose_report.py --checks-dir ./run --site example.com --out audit-report.json
```

## Output rules

- Every finding carries `id`, `title`, `severity`, `evidence`, `suggested_action`. No exceptions.
- `evidence` is a literal observation with a stated sample size: `0/12 product pages contain JSON-LD`. Never `product pages seem to lack markup`.
- Every `suggested_action` carries a `mechanism` naming the funnel stage it repairs.
- Anything unverified goes in `inconclusive`, never in `findings`.
- Nothing in the report suggests changes were applied. This marketplace recommends; it does not edit.
