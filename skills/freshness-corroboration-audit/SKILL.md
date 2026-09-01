---
name: freshness-corroboration-audit
description: Detect why outdated or contradictory facts about a brand survive into AI answers — stale content with no modification dates, discontinued products still presented as current, prices or claims that contradict each other across the site, superseded facts replaced silently with no statement that the old version expired, and claims that exist in only one place with no independent corroboration. Use when assistants repeat an old logo, dead tagline, discontinued product or wrong price, when a rebrand or relaunch has not propagated to AI answers, or as the trust stage of a brand AI-readiness audit.
license: MIT
allowed-tools: Bash
metadata:
  version: "1.0.0"
  funnel_stage: trusted
---

# Freshness and corroboration audit

Answers: **will a machine prefer these facts to older or competing versions?**

Updating your own page does not erase older versions elsewhere. An assistant may encounter an old article, a retailer page, a cached description, a directory listing, the new official page and a third-party review, all saying slightly different things — and it has to choose. Recency, clarity, source quality, consistency and agreement between sources all affect which version survives.

Two mechanisms drive the staleness symptom, and only one of them is about age:

1. **No supersession signal.** Nothing anywhere states that the old fact expired. Silently replacing a value on your own page gives a machine no reason to retire the copies it finds elsewhere.
2. **Corroboration asymmetry.** The old fact had years to be repeated across many independent sources. The new fact lives in one place. Agreement across sources is weighted heavily, so hundreds of consistent old mentions outweigh one recent correct one.

This is why "we updated our website" so often fails to move AI answers, and it is the single most useful thing this skill can explain to a non-technical leader.

## Inputs

`url`, the shared page sample, `site_type`.

## Procedure

1. **Collect date signals** — `dateModified` and `datePublished` in JSON-LD, `Last-Modified` headers, visible dates.
2. **Detect internal contradiction.** Same fact, different values, different pages. Contradiction is a stronger and far more checkable signal than age.
3. **Detect discontinued-but-live content** — pages reachable and reading as current while other site signals say otherwise.
4. **Check for supersession statements.** Where a fact appears to have changed, does anything explicitly state that the old value is retired, and when?
5. **Assess corroboration surface** — is there a canonical, quotable facts page, and are the brand's key facts stated identically wherever they appear on the site?

Off-site corroboration cannot be measured read-only within the runtime budget. Report the on-site preconditions for corroboration, and carry the off-site spread as a proactive recommendation rather than pretending to have measured it.

## Checks

| ID | Check | Fails when |
|---|---|---|
| FC-01 | Pages carry modification dates | No date signal anywhere on content pages |
| FC-02 | No internal factual contradictions | Same fact, conflicting values, across sampled pages |
| FC-03 | Discontinued items are marked | Old product pages live and reading as current |
| FC-04 | Supersession is stated explicitly | Changed facts replaced silently, with no dated statement |
| FC-05 | Canonical facts page exists | No single quotable page stating durable brand facts |
| FC-06 | Brand descriptor is consistent | The brand describes itself in materially different words across pages |
| FC-07 | Key facts are quotable | Facts only implied across paragraphs, never in one extractable sentence |

## On FC-03 — the counterintuitive fix

The instinct is to delete discontinued product pages. That is the wrong move and worth saying plainly in the report.

A deleted page 404s, which removes the only opportunity to correct the record — while the old price continues to live in caches, retailer listings and articles. A retained page stamped `availability: Discontinued` with a pointer to the replacement turns the stale URL into the correction. The URL that used to teach the error now teaches the fix.

## False-positive discipline

**Age alone is not staleness.** An undated page about a company's founding history is not stale. Only flag age where the content class is one that expires — pricing, availability, product lineup, personnel, contact details. Evergreen content fails FC-01 at most, never FC-03.

**A missing `dateModified` is `degrades`, not `distorts`.** It weakens the freshness signal; it does not make anything wrong.

**Contradiction requires both values quoted.** Cite both pages and both values in the evidence. An unquoted contradiction is unverifiable and will be dismissed.

**Do not infer discontinuation from stock language alone.** Out of stock is not discontinued. Require a corroborating signal — removal from navigation, absence from the sitemap, an explicit replacement product.

**Never speculate about off-site sources you did not fetch.** If corroboration was not measured, say so in `coverage_note`.

## Output

The shared contract. FC-02 evidence must quote both conflicting values with their URLs — that is what makes the finding actionable rather than merely alarming.
