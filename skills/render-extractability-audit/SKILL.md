---
name: render-extractability-audit
description: Detect facts that are visible to a human but invisible to a machine — content injected only by client-side JavaScript and absent from the server-rendered HTML, prices and specifications locked inside images or PDFs with no text equivalent, key claims buried in unlabelled markup, and pages with no extractable answer sentence. Use when a brand's pages look complete in a browser but assistants misquote or omit their details, when a site is a single-page app or heavily client-rendered, or as the readability stage of a brand AI-readiness audit. Run after crawl-access-audit, since a page that cannot be fetched cannot be assessed for readability.
license: MIT
allowed-tools: Bash
metadata:
  version: "1.0.0"
  funnel_stage: readable
---

# Render and extractability audit

Answers: **once a crawler is in, can it actually read the facts?**

A page that looks complete to a person is not always complete to a machine. Content assembled after load, or locked in a form a simple reader cannot interpret, is invisible to a program that is not looking at it the same way. The more explicitly and unambiguously a fact is stated in plain readable text, the more likely it is extracted correctly; the more it is implied, buried, or non-textual, the more likely it is missed.

## Inputs

`url`, the shared page sample from the orchestrator, `site_type`.

## Procedure

1. **Fetch raw HTML** for each sampled page — no JavaScript execution. This is what a non-rendering crawler sees.
2. **Fetch the rendered DOM** with a headless browser if one is available.
3. **Diff by fact class, not by byte count.** This is the core of the check and the main defence against false positives here.
4. **Check for non-textual facts** — prices or specs present only inside images, canvas, or PDFs with no HTML equivalent.
5. **Check answer extractability** — does the page state its central fact in one self-contained sentence a machine could quote?

## The fact-class diff

Byte-count or DOM-node ratios produce constant noise: analytics tags, cookie banners and lazy-loaded footers all change the count without changing what is knowable. Compare *fact classes* instead. For each, record present-in-raw / present-in-rendered:

| Fact class | How to locate |
|---|---|
| Primary heading | first `h1`, or `og:title` |
| Price | currency symbol adjacent to a number, or `Offer.price` in JSON-LD |
| Availability | in-stock / out-of-stock language, or `Offer.availability` |
| Main body text | largest contiguous text block |
| Specifications | table or definition list in the main content region |
| Navigation links | internal anchors, which reveal whether the crawler can traverse the site at all |

Fail only when a class is **present in the rendered DOM and absent from raw HTML**. That is a real render gap. Anything else is noise.

## Graceful degradation

If no headless browser is available, do not fail the audit. Run raw-HTML checks only, set `run.degraded: true` with a reason, and mark the render-dependent checks `inconclusive`. A partial audit that completes beats a complete audit that crashes on the grader's machine — and a skipped check honestly reported is worth more than a guessed one.

You can still infer a likely render gap without a browser, and should report it as `inconclusive` rather than `fail`: a raw HTML body under roughly 500 characters of visible text combined with several large script bundles and an empty root container is a strong hint, but a hint is not evidence.

## Checks

| ID | Check | Fails when |
|---|---|---|
| RE-01 | Primary heading in raw HTML | `h1` present only after render |
| RE-02 | Body content server-rendered | Main text block only after render |
| RE-03 | Price in raw HTML | Ecommerce only. Price only after render |
| RE-04 | Availability in raw HTML | Ecommerce only. Stock state only after render |
| RE-05 | Facts not locked in images | Price or specs only inside images with no text or alt equivalent |
| RE-06 | Internal links crawlable | Navigation is script-driven with no `href` attributes |
| RE-07 | Extractable answer sentence | No single self-contained sentence states the page's central fact |

## False-positive discipline

**Apply `site_type`.** RE-03 and RE-04 fail on ecommerce only. A documentation site has no price, and reporting its absence is a wrong answer dressed as rigour.

**A missing fact is not a render gap.** If a class is absent from *both* raw and rendered, the page simply does not state it. That may be an RE-07 finding, but it is not RE-01 through RE-04.

**Ignore chrome.** Cookie banners, consent modals and analytics differ between raw and rendered on almost every site. Restrict the diff to the main content region.

**One template, one finding.** Twenty product pages sharing a render gap is one `section`-scope finding, not twenty `single-page` ones.

## Output

The shared contract. Every finding names the fact class and the page count: `Price absent from raw HTML on 8/8 sampled product pages; present in rendered DOM.`
