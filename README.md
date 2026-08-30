# brand-ai-readiness-audit

An Agent Skill Marketplace that audits any website for the problems keeping a brand from being found, cited and correctly described by AI assistants, and for the on-site problems that lose the visitor after they arrive.

**Recommend-only.** Nothing here modifies a live site. Every skill is read-only, issues GET requests only, respects `robots.txt`, and never touches authenticated areas or submits forms.

## Quick start

```bash
python skills/crawl-access-audit/scripts/check_access.py \
  --url https://example.com --max-pages 25 --out run/crawl-access.json

# ...run the other sub-skills into the same directory...

python skills/audit-orchestrator/scripts/compose_report.py \
  --checks-dir ./run --site example.com --out audit-report.json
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

## Layout

```
brand-ai-readiness-audit/
  marketplace.json              manifest: six skills, exactly one entrypoint
  README.md
  requirements.txt              stdlib-only core; optional extras noted
  validate_marketplace.py       checks spec compliance of every skill
  schemas/
    check-output.schema.json    the contract sub-skills emit
    audit-report.schema.json    the final report shape
  skills/
    audit-orchestrator/         SKILL.md + compose_report.py + severity rules
    crawl-access-audit/         SKILL.md + check_access.py + crawler reference
    render-extractability-audit/
    structured-data-entity-audit/
    freshness-corroboration-audit/
    engagement-audit/
```

## Validation

```bash
python validate_marketplace.py
```

Checks that every skill has a `SKILL.md` with valid frontmatter, that `name` matches its folder, that only spec-allowed frontmatter keys are used, that descriptions stay within 1024 characters, and that the manifest declares exactly one entrypoint.

## Guardrails

Read-only. GET and HEAD only. No authenticated areas, no form submission, no writes, no destructive operations. Obeys `Disallow` while crawling — reading and reporting on `robots.txt` itself is permitted, since that is the point of the access check. One retry per request. Identifies itself as a read-only diagnostic in the User-Agent. Page-sample caps and per-request timeouts keep a typical run inside five minutes.
