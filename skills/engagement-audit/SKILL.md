---
name: engagement-audit
description: Check what happens after an AI assistant sends a visitor to a website — whether deep pages are independently citable or assistants are forced to link the generic homepage, whether the page answers its question above the fold, whether inbound intent from a query string or text fragment is used or discarded, whether on-site search and navigation let a primed visitor find one specific fact fast, and whether agents can complete tasks programmatically. Use when AI referral traffic bounces within seconds, when visitors arrive with a specific question and leave without engaging, or as the post-click stage of a brand AI-readiness audit.
license: MIT
allowed-tools: Bash
metadata:
  version: "1.0.0"
  funnel_stage: post-click
---

# Engagement audit

Answers: **does the visitor who arrives from an assistant orient, find what they came for, and stay?**

This is the other half of the problem, and it has a different shape from the discoverability half. The assistant's answer carries the user's specific question. The click carries nothing. A visitor arrives mid-journey, already primed, and lands on a site built for someone starting from zero. The gap between a specific promise and a generic landing page is an expectation violation, and the bounce is measured in seconds.

Two distinct root causes sit underneath, and separating them matters because they have different fixes:

1. **The wrong page is citable.** Assistants link the homepage because deeper pages are not canonical, indexable or self-contained. The landing page is a technical artefact, not a content choice.
2. **Arrival context is discarded.** Referrer, query parameters and text fragments are available and unused, so every visitor is treated identically regardless of what brought them.

## Inputs

`url`, the shared page sample, `site_type`.

## Procedure

1. **Test deep-page citability.** For a sample of detail pages: canonical, indexable, self-contained without navigation context, reachable directly without a redirect to the homepage.
2. **Test above-the-fold answers.** Does the page's central fact appear in the first screen of content, before navigation and marketing copy?
3. **Test inbound-intent handling.** Request pages with a `?q=` parameter and with a `#:~:text=` fragment. Does anything in the response acknowledge them?
4. **Test on-site search.** Is there a search affordance, and does a specific product or term query produce a relevant result?
5. **Test agent-executability.** Are there stable semantic hooks, a structured feed, guest checkout, deep-linkable state? Only where `site_type` implies transactions.
6. **Check orientation affordances** — breadcrumbs, clear next actions, related content.

## Checks

| ID | Check | Fails when |
|---|---|---|
| EN-01 | Deep pages independently citable | Detail pages non-canonical, noindexed, or redirect to a hub |
| EN-02 | Answer above the fold | Central fact is below several screens of chrome |
| EN-03 | Inbound query parameters used | `?q=` accepted and entirely ignored |
| EN-04 | Text-fragment deep links work | Fragment targets absent because content is client-rendered |
| EN-05 | On-site search present and useful | No search, or a specific query returns nothing relevant |
| EN-06 | Orientation affordances present | No breadcrumbs, no next actions on detail pages |
| EN-07 | Agent-executable surfaces | Transactional site with no stable hooks, feed, or guest path |

## EN-07 — the symptom most audits miss

Assistants are moving from answering to acting: checking stock, comparing live prices, completing purchases. An agent needs stable, structured, programmatic surfaces. A brand can be named correctly in the answer, with fresh facts, and still lose the transaction because the agent's run breaks partway through a client-rendered checkout and it silently falls back to a competitor it could complete the task on.

This is not invisibility (the brand was named), not staleness (the facts were right), and not bounce (no human ever landed). It is a fourth failure mode and it is worth calling out by name, because nothing else in the audit will surface it.

## False-positive discipline

**Not every site should personalize.** A brochure or documentation site failing EN-03 is fine — flag it at `sampled` scope at most, or not at all. Reserve the full weight for sites where a visitor arrives with a specific transactional question.

**Above-the-fold is a heuristic, not a measurement.** Without a real viewport you are estimating from DOM order and content length. Report it as `friction` at modest scope and say the estimate is structural.

**EN-07 applies only to transactional site types.** Never flag it on editorial or brochure sites.

**Never submit forms to test search.** Use GET-based search URLs where the pattern is discoverable; otherwise mark `inconclusive`. The recommend-only guardrail is not negotiable, and a skipped check is cheaper than a violated boundary.

**Personalization recommendations must stay privacy-sane.** Recommend first-party, consent-respecting context use with a visible reason and an easy reset. Never recommend cross-site tracking or fingerprinting.

**Never recommend serving different content to crawlers than to humans.** That is cloaking, it is detectable, and it damages the brand's standing at exactly the stage this marketplace is trying to repair. Reordering and emphasis for a known referrer is fine; substituting content is not.

## Output

The shared contract, with `category: engagement` so the orchestrator can report the two halves of the problem separately in the summary.
