# Severity rules

Severity is derived, never judged. Sub-skills report two facts — `impact` and `scope` — and the orchestrator looks the answer up here. A rubric that lives in one place is what makes two different skills report comparable damage at comparable severity.

## Impact

What the defect does to the discovery funnel.

| Impact | Meaning | Typical examples |
|---|---|---|
| `blocks` | A stage of the funnel fails outright. Nothing downstream can succeed. | AI crawler disallowed sitewide; WAF returns 403 to every bot UA; main content absent from raw HTML with no server-side fallback |
| `distorts` | The machine reads something, but reads it wrong. Worse than silence, because a confident wrong answer propagates. | Discontinued SKU still advertised as in stock; two conflicting prices for one product; entity ambiguity merging the brand with an unrelated namesake |
| `degrades` | The facts are correct and reachable, but weakly positioned, so a competitor's page gets selected instead. | No structured data; facts only in prose, never in a quotable sentence; single-source claim with no corroboration |
| `friction` | Discovery worked; the human is losing. Post-click only. | Assistant cites the homepage because no deep page is citable; arrival context discarded; the answer the visitor came for is three clicks deep |

## Scope

How much of the site is affected. Always report `affected_count` and `sample_size` alongside.

| Scope | Meaning |
|---|---|
| `sitewide` | Affects the whole domain, or the sampled failure rate is at or above 80% |
| `section` | A whole template or path prefix, or a sampled rate of 30–79% |
| `sampled` | Observed on some pages, under 30% |
| `single-page` | One page, and that page is not the homepage or a primary template |

## Matrix

| Impact \ Scope | sitewide | section | sampled | single-page |
|---|---|---|---|---|
| `blocks` | **critical** | **high** | **medium** | low |
| `distorts` | **high** | **high** | **medium** | low |
| `degrades` | **medium** | **medium** | low | low |
| `friction` | **high** | **medium** | low | low |

## Overrides

Apply after the matrix lookup, in this order. Each exists because the plain matrix reads a specific situation wrong.

1. **Homepage exception.** Any `blocks` or `distorts` defect on the homepage or the primary product/service template is at least `high`, whatever the sample rate says. These pages carry most citation weight.
2. **Compounding upstream break.** If a `blocks` finding at an earlier funnel stage exists, cap all later-stage findings at `medium` and note the dependency. They cannot be independently confirmed while the upstream stage is broken, and reporting five criticals when there is one real one destroys the report's usefulness.
3. **Small sample floor.** With `sample_size` under 5, cap at `medium` and say so in the evidence string. Three pages is not a sitewide claim.

   This applies only to claims measured over a page sample. Configuration-level checks — a robots.txt directive, a CDN rule, a missing sitemap — are binary facts about the whole site, so they omit `sample_size` entirely and the floor does not apply. A sitewide WAF block observed once is still sitewide.
4. **Never escalate on suspicion.** If `status` is `inconclusive`, there is no severity — the item goes to the `inconclusive` array. Absence of evidence is not evidence.

## Priority vs severity

`severity` describes damage. `suggested_action.priority` describes what to do first, and combines severity with effort and funnel position:

- Upstream stage + low effort → priority above raw severity
- Downstream stage blocked by an upstream defect → priority below raw severity until the upstream fix lands

Ordering the work is the part a non-technical leader actually needs.
