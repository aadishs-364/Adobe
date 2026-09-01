---
name: crawl-access-audit
description: Check whether AI crawlers can physically reach a website's pages — robots.txt directives for retrieval and training agents, CDN or WAF bot-blocking detected by comparing browser and bot user-agent responses, sitemap discoverability, HTTP status codes and noindex directives across a sampled crawl. Use when diagnosing why a brand never appears in AI assistant answers, when AI referral traffic is zero, when checking whether a site is crawlable or LLM-accessible, or as the first stage of a full brand AI-readiness audit. Run this before any other discoverability check, because every downstream stage is meaningless if the crawler cannot get in.
license: MIT
allowed-tools: Bash
metadata:
  version: "1.0.0"
  funnel_stage: accessible
---

# Crawl-access audit

Answers one question: **can an AI crawler reach this site's pages at all?**

This is stage one of the discovery funnel. A page must be fetched before it can be read, understood, trusted or cited. When this stage fails, every other check in the marketplace is reporting on content no machine will ever see — which is why the orchestrator runs this first and caps downstream severities when it fails.

## Inputs

- `url` (required) — any URL on the target site
- `site_type` (optional) — passed down by the orchestrator
- `max_pages` (default 25), `timeout` (default 10)

## Procedure

Run the bundled script. It is stdlib-only, read-only, and issues GET requests exclusively.

```bash
python scripts/check_access.py --url https://example.com --site-type ecommerce --max-pages 25 --out crawl-access.json
```

Then read its output and pass it to the orchestrator unchanged. Do not re-interpret or re-word the evidence strings — they are literal observations, and their value to the report is that they are verifiable.

## Checks

| ID | Check | Fails when |
|---|---|---|
| CA-00 | Site reachable | Origin does not respond, or 5xx twice. Everything else becomes inconclusive. |
| CA-01 | robots.txt present and parseable | Non-200 and non-404. A 404 is a **pass** — no file means no restrictions. |
| CA-02 | AI retrieval crawlers allowed | A live-retrieval agent is disallowed at root, cited with the exact robots.txt line |
| CA-03 | Training-crawler policy | Never fails. Reported as informational only. |
| CA-04 | Server serves AI crawler user-agents | Browser UA gets 200 and a bot UA gets 401/403/429 on the same URL, after retry |
| CA-05 | XML sitemap discoverable | No `Sitemap:` directive and nothing at conventional paths |
| CA-06 | Sitemap declared in robots.txt | A sitemap exists but is undeclared, so a crawler must guess |
| CA-07 | Sampled pages return 200 | Sampled URLs return errors |
| CA-08 | Content pages are indexable | `noindex` via meta tag or `X-Robots-Tag` on live content pages |

## False-positive discipline

These rules exist because each one is a mistake this check would otherwise make. They are the difference between a useful audit and a noisy one.

**A 404 on robots.txt is not a defect.** No robots.txt means nothing is disallowed. Flagging its absence as a crawl problem inverts the actual meaning.

**Never claim bot-blocking from a single request.** A 403 alone could be an outage, rate limiting, or geography. Only the *differential* is evidence: same URL, same moment, browser UA succeeds, bot UA fails, both after a retry. That difference isolates the user-agent as the cause.

**Distinguish retrieval crawlers from training crawlers.** Blocking training crawlers is a deliberate content-licensing decision that thousands of publishers make on purpose. Reporting it as a discoverability defect tells the brand to undo a choice it meant to make. Only blocked *retrieval* agents cause the invisibility symptom, so only those fail. See `references/ai-crawler-agents.md`.

**Confirm `noindex` is unintended before escalating.** Staging directives that shipped to production are the common case, but some pages are excluded on purpose. Report the observation; let the human confirm intent.

**Transport errors are inconclusive, never fail.** A DNS timeout is a fact about the network, not about the site's configuration.

## Output

Emits the shared contract in `../../schemas/check-output.schema.json`. Reports `impact` and `scope`; never assigns severity — the orchestrator does that from the shared matrix so severities stay comparable across skills.

Configuration-level checks (CA-02, CA-04, CA-05, CA-06) omit `sample_size`, because they are binary facts about the whole site rather than claims measured over sampled pages.

## Guardrails

GET and HEAD only. No authenticated areas, no forms, no writes. Obeys `Disallow` rules while crawling; reading robots.txt itself is always permitted, since reporting on it is the point. Identifies itself in the User-Agent string as a read-only diagnostic. One retry maximum, so a site is never hammered.
