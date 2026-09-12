# brand-ai-readiness-audit

An Agent Skill Marketplace that audits any website for the problems keeping a brand from being found, cited and correctly described by AI assistants, and for the on-site problems that lose the visitor after they arrive.

**Recommend-only.** Nothing here modifies a live site. Every skill is read-only, issues GET requests only, respects `robots.txt`, and never touches authenticated areas or submits forms.

## Installation

No dependencies. Python 3.9+ standard library only — there is nothing to `pip install`.

```bash
cd brand-ai-readiness-audit
python validate_marketplace.py
```

`render-extractability-audit` detects client-side rendering by comparing raw HTML against the fact classes a page claims to present, rather than by driving a headless browser. That keeps the marketplace installable anywhere and keeps a run inside the time budget, at the cost of not executing JavaScript: a fact that only exists after hydration is reported as absent from raw HTML, which is precisely what an AI crawler that does not render would also see.

## Agent Usage

This marketplace is installed into an agent harness. The agent is given the marketplace and a free-form prompt like "audit https://example.com for brand visibility issues".

The agent's entrypoint is the `audit-orchestrator` skill (declared in `marketplace.json` as `"entrypoint": true`). The orchestrator SKILL.md tells the agent what to do: classify the site, build a shared page sample, delegate to sub-skills, compose the report.

No CLI invocation is needed from the agent — the SKILL.md instructions are the interface.

**Example prompt an evaluator might use:**

> "Use the brand-ai-readiness-audit marketplace to audit https://airbnb.com and tell me the top 3 things hurting its AI visibility."

The agent reads the orchestrator SKILL.md, follows its instructions to run each sub-skill in sequence, and synthesizes the final report according to the orchestrator's composition logic.

## Quick Start (Recommended)

`run_audit.py` runs the whole pipeline against one or more sites and prints a comparison table:

```bash
python run_audit.py https://example.com
python run_audit.py https://site-a.com https://site-b.com --max-pages 25 --timeout 12
```

It runs `crawl-access-audit` first, reads the site type and shared page sample it produced, passes both to the other four skills, and composes the report. Output lands in `run/<domain>/` as `audit-report.json` + `audit-report.md`.

## Manual Testing (CLI)

Each sub-skill can also be run directly. **Order matters:** `crawl-access-audit` must run first, because it produces two things the others need — the detected `site_type` and the shared page sample.

### 1. Create Output Directory

```bash
mkdir -p run
```

### 2. Run Crawl Access Audit First

```bash
python skills/crawl-access-audit/scripts/check_access.py \
  --url https://example.com \
  --max-pages 25 \
  --timeout 10 \
  --out run/crawl-access.json
```

This writes the detected type to `target.site_type` and the shared page sample to `run.sample_urls`. Read the type back out:

```bash
site_type=$(python -c "import json; print(json.load(open('run/crawl-access.json'))['target']['site_type'])")
```

### 3. Run the Remaining Four

Each takes `--site-type` from step 2 and `--urls-file` pointing at the crawl-access output:

```bash
# Render Extractability Audit
python skills/render-extractability-audit/scripts/check_render.py \
  --url https://example.com \
  --site-type "$site_type" \
  --urls-file run/crawl-access.json \
  --max-pages 25 \
  --timeout 10 \
  --out run/render-extractability.json

# Structured Data & Entity Audit
python skills/structured-data-entity-audit/scripts/check_structured_data.py \
  --url https://example.com \
  --site-type "$site_type" \
  --urls-file run/crawl-access.json \
  --max-pages 25 \
  --timeout 10 \
  --out run/structured-data.json

# Freshness & Corroboration Audit
python skills/freshness-corroboration-audit/scripts/check_freshness.py \
  --url https://example.com \
  --site-type "$site_type" \
  --urls-file run/crawl-access.json \
  --max-pages 25 \
  --timeout 10 \
  --out run/freshness-corroboration.json

# Engagement Audit
python skills/engagement-audit/scripts/check_engagement.py \
  --url https://example.com \
  --site-type "$site_type" \
  --urls-file run/crawl-access.json \
  --max-pages 25 \
  --timeout 10 \
  --out run/engagement.json
```

Omitting `--urls-file` makes a skill audit only the start URL while reporting as though it described the whole site — see Troubleshooting.

### 4. Compose Final Report

Combine all sub-skill outputs into a single prioritized audit report:

```bash
python skills/audit-orchestrator/scripts/compose_report.py \
  --checks-dir ./run \
  --site example.com \
  --out audit-report.json
```

This generates:
- **`audit-report.json`** — Complete structured report with findings, recommendations, and monitoring plan
- **`audit-report.md`** — Human-readable Markdown summary

## Script Arguments

### Common Arguments (All Sub-Skills)

| Argument | Required | Description | Example |
|---|---|---|---|
| `--url` | Yes | Start URL to audit | `https://example.com` |
| `--out` | Yes | Output JSON file path | `run/check.json` |
| `--site-type` | Yes* | Site classification | `ecommerce`, `editorial`, `saas`, `local-business`, `brochure`, `unknown` |
| `--urls-file` | No† | crawl-access JSON holding the shared page sample | `run/crawl-access.json` |
| `--max-pages` | No | Maximum pages to sample (default: 25) | `50` |
| `--timeout` | No | Request timeout in seconds (default: 10) | `15` |

*Not required for `crawl-access-audit` — it auto-detects the site type and emits it at `target.site_type` for the others to consume.

†Not accepted by `crawl-access-audit`, which *produces* the sample at `run.sample_urls`. Optional for the other four only in the sense that they degrade rather than crash without it: they fall back to auditing the start URL alone. Always pass it for a real audit.

### Site Type Guide

| Type | Use For | Examples |
|---|---|---|
| `ecommerce` | Online stores, product catalogs | Shopify sites, product marketplaces |
| `editorial` | News, blogs, magazines | News sites, content publishers |
| `saas` | Software services, web apps | B2B platforms, cloud services |
| `local-business` | Physical locations | Restaurants, retail stores, services |
| `brochure` | Company info sites | Corporate websites, portfolios |
| `unknown` | Unclear or mixed-purpose | Use this when uncertain |

### Orchestrator Arguments

| Argument | Required | Description |
|---|---|---|
| `--checks-dir` | Yes | Directory containing sub-skill JSON outputs |
| `--site` | Yes | Site name (for report headline) |
| `--out` | No | Output JSON file path (default: `audit-report.json`) |

## Example: Complete Audit Workflow

This is what `run_audit.py` does; it is spelled out here so the wiring is visible.

```bash
#!/bin/bash
set -e

SITE_URL="https://example.com"
MAX_PAGES=25
TIMEOUT=10

mkdir -p run

# 1. Crawl access runs first: it detects the site type AND builds the shared
#    page sample that every other skill reuses.
echo "Running crawl access audit..."
python skills/crawl-access-audit/scripts/check_access.py \
  --url "$SITE_URL" --max-pages $MAX_PAGES --timeout $TIMEOUT \
  --out run/crawl-access.json

# 2. Read back what it detected. Never hardcode the site type -- auditing a
#    docs site as "ecommerce" flags missing Product schema, a false positive.
SITE_TYPE=$(python -c "import json; print(json.load(open('run/crawl-access.json'))['target']['site_type'])")
echo "Detected site type: $SITE_TYPE"

# 3. Remaining four inherit both the type and the sample.
for skill in \
  "render-extractability-audit:check_render:render-extractability" \
  "structured-data-entity-audit:check_structured_data:structured-data" \
  "freshness-corroboration-audit:check_freshness:freshness-corroboration" \
  "engagement-audit:check_engagement:engagement"
do
  dir="${skill%%:*}"; rest="${skill#*:}"; script="${rest%%:*}"; out="${rest#*:}"
  echo "Running $dir..."
  python "skills/$dir/scripts/$script.py" \
    --url "$SITE_URL" --site-type "$SITE_TYPE" \
    --urls-file run/crawl-access.json \
    --max-pages $MAX_PAGES --timeout $TIMEOUT \
    --out "run/$out.json"
done

echo "Composing final report..."
python skills/audit-orchestrator/scripts/compose_report.py \
  --checks-dir ./run \
  --site "example.com" \
  --out audit-report.json

echo "Done! Reports generated:"
echo "  - audit-report.json (structured data)"
echo "  - audit-report.md (human-readable)"
```

## Why six skills

Discovery is a funnel, not a switch:

```
exists → discovered → accessible → readable → understood → trusted → selected → in the answer
                                                                                      ↓
                                                                            visitor clicks through
                                                                                      ↓
                                                                          oriented → engaged → acts
```

A break at any stage makes every later stage irrelevant. The decomposition follows the funnel, one skill per stage, because that is where the seams genuinely are — not because five sounded better than one.

| Skill | Stage | Question |
|---|---|---|
| `audit-orchestrator` **(entrypoint)** | — | Composes everything into one prioritized report |
| `crawl-access-audit` | accessible | Can an AI crawler get in? |
| `render-extractability-audit` | readable | Can a machine read the facts once in? |
| `structured-data-entity-audit` | understood | Does it know what the facts mean and whose they are? |
| `freshness-corroboration-audit` | trusted | Will it prefer these facts to older ones? |
| `engagement-audit` | post-click | Does the arriving visitor orient and stay? |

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

## Design principles

**Scripts measure, SKILL.md interprets.** All fetching and parsing happens in deterministic scripts that emit JSON. Instructions turn measurements into findings. Evidence is always a literal observation — a status code, a robots.txt line number, a count over a stated sample — never an impression.

**Inconclusive is a first-class status.** Anything unverified goes to a separate report array, never to `findings`. Absence of evidence is not evidence, and a suspicion reported as a problem is exactly the false positive that makes an audit untrustworthy.

**Degrade, never crash.** Optional dependencies missing means reduced coverage honestly reported, not a failed run. Any single skill can fail without aborting the audit.

**Every fix carries its mechanism.** Each suggested action names the funnel stage it repairs, because a fix that cannot explain why it works cannot be prioritized against another.

## Project Layout

```
brand-ai-readiness-audit/
  marketplace.json              Manifest: six skills, exactly one entrypoint
  README.md                     This file
  validate_marketplace.py       Spec compliance checker
  run_audit.py                  Local multi-site test runner
  severity-rules.md             Severity matrix (mirrored under the orchestrator)

  schemas/
    check-output.schema.json    Contract all sub-skills emit
    audit-report.schema.json    Final report structure
  
  skills/
    audit-orchestrator/
      SKILL.md
      scripts/compose_report.py
      references/
        severity-rules.md
        proactive-recommendations.md
    
    crawl-access-audit/
      SKILL.md
      scripts/check_access.py
      references/ai-crawler-agents.md
    
    render-extractability-audit/
      SKILL.md
      scripts/check_render.py
      references/fact-class-definitions.md
    
    structured-data-entity-audit/
      SKILL.md
      scripts/check_structured_data.py
      references/schema-type-mapping.md
    
    freshness-corroboration-audit/
      SKILL.md
      scripts/check_freshness.py
      references/staleness-taxonomy.md
    
    engagement-audit/
      SKILL.md
      scripts/check_engagement.py
      references/deep-link-citability-checklist.md
```

## Output Format

### Sub-Skill Outputs

Each sub-skill emits JSON matching `schemas/check-output.schema.json`:

```json
{
  "skill": "render-extractability-audit",
  "target": {
    "site": "example.com",
    "start_url": "https://example.com",
    "site_type": "ecommerce"
  },
  "run": {
    "started_at": "2026-08-30T12:00:00Z",
    "finished_at": "2026-08-30T12:00:15Z",
    "pages_sampled": 25,
    "degraded": false
  },
  "checks": [
    {
      "check_id": "RE-01",
      "title": "Primary heading in raw HTML",
      "status": "pass",
      "evidence": "Primary heading present in raw HTML on all 25 sampled pages."
    }
  ]
}
```

### Final Audit Report

The orchestrator combines all checks into `audit-report.json` (matches `schemas/audit-report.schema.json`):

```json
{
  "site": "example.com",
  "audited_at": "2026-08-30T12:01:00Z",
  "summary": {
    "total_findings": 5,
    "critical": 1,
    "high": 2,
    "medium": 2,
    "low": 0,
    "site_type": "ecommerce",
    "pages_sampled": 25,
    "headline": "..."
  },
  "findings": [...],
  "inconclusive": [...],
  "proactive_recommendations": [...],
  "monitoring_plan": [...]
}
```

Plus `audit-report.md` with human-readable summary, findings list, recommendations, and monitoring plan.

## Validation

```bash
python validate_marketplace.py
```

Checks that every skill has a `SKILL.md` with valid frontmatter, that `name` matches its folder, that only spec-allowed frontmatter keys are used, that descriptions stay within 1024 characters, and that the manifest declares exactly one entrypoint.

## Troubleshooting

### Every finding says "1 page sampled"

**Symptom:** Evidence strings read `absent across 1-page sample` or `0/1 pages`, and findings look identical no matter which site you audit.

**Cause:** A sub-skill was run without `--urls-file`, so it audited only the start URL.

**Fix:** Run `crawl-access-audit` first and pass its output to the others:
```bash
python skills/crawl-access-audit/scripts/check_access.py --url https://example.com --out run/crawl-access.json
python skills/structured-data-entity-audit/scripts/check_structured_data.py \
  --url https://example.com --site-type editorial \
  --urls-file run/crawl-access.json --out run/structured-data.json
```
Or just use `run_audit.py`, which wires this automatically.

### Timeout Errors

**Symptom:** Scripts fail with timeout errors or incomplete samples.

**Fix:** Increase `--timeout` value:
```bash
python skills/.../check_*.py --url ... --timeout 30 ...
```

### Permission Errors

**Symptom:** Cannot write output files.

**Fix:** Ensure output directory exists and is writable:
```bash
mkdir -p run
chmod u+w run
```

### Site Type Uncertainty

**Symptom:** Unsure which `--site-type` to use.

**Fix:** Use `unknown` — it applies only basic checks and won't produce false positives:
```bash
--site-type unknown
```

## Guardrails

Read-only. GET and HEAD only. No authenticated areas, no form submission, no writes, no destructive operations. Obeys `Disallow` while crawling — reading and reporting on `robots.txt` itself is permitted, since that is the point of the access check. One retry per request. Identifies itself as a read-only diagnostic in the User-Agent. Page-sample caps and per-request timeouts keep a typical run inside five minutes.
