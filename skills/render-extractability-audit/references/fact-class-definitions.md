# Fact Class Definitions

This document defines the six fact classes used in render-extractability diffing, providing precise operational definitions for detecting render gaps while avoiding false positives.

---

## The Six Fact Classes

### 1. Primary Heading

**What it is:** The page's topic or title — the fact that tells a reader what this page is about.

**How to locate in raw HTML:**
- First `<h1>` element in document order
- If no `<h1>`, fall back to `<meta property="og:title" content="...">`
- Strip all inner HTML tags, keep only text content
- Trim whitespace

**How to locate in rendered DOM:**
- Same approach: first `<h1>` or `og:title`
- After JavaScript has executed and DOM has settled

**What "absent" means:**
- `<h1>` element exists but contains only whitespace or empty after stripping tags
- No `<h1>` element and no `og:title` meta tag
- NOT absent: heading present but styled with CSS display:none (still in raw HTML)

**Common false-positive traps:**
- Cookie banner headings appearing before main `<h1>` — restrict search to `<main>`, `<article>`, or skip first heading if it contains "cookie", "consent", "privacy"
- Multiple `<h1>` tags (poor practice but common) — take the first one in main content, not in header/nav
- Dynamic heading that changes text but element exists in raw HTML — this is NOT a render gap

**A render gap exists when:** `<h1>` or `og:title` is present in rendered DOM but completely absent from raw HTML.

---

### 2. Main Body Text

**What it is:** The largest contiguous block of readable text — the substance a user came for.

**How to locate in raw HTML:**
- Remove `<script>` and `<style>` tags entirely
- Search within `<main>`, `<article>`, or `<div class="content">` regions
- If no main region found, scan the entire `<body>`
- Strip all HTML tags, collapse whitespace
- Take the longest contiguous text block

**How to locate in rendered DOM:**
- Same approach after JavaScript execution
- Ignore lazy-loaded content that hasn't appeared yet

**What "absent" means:**
- Longest text block in raw HTML is under 100 characters
- No `<main>`, `<article>`, or substantial `<div>` content
- Only navigation links, footer text, and chrome remain

**Common false-positive traps:**
- Collapsed text (CSS hidden but present in HTML) — this is NOT a render gap
- Text split across many small elements in raw HTML but concatenated in rendered view — count total text, not element structure
- Footer or legal text being the longest block — restrict to content regions, exclude `<footer>`, `<nav>`, `<header>`

**A render gap exists when:** rendered DOM has >500 chars of main body text but raw HTML has <100 chars in the main content region.

---

### 3. Price (Ecommerce Only)

**What it is:** The monetary cost of the product or service described on the page.

**How to locate in raw HTML:**
- Currency symbol (`$`, `£`, `€`, `¥`, `₹`) adjacent to a number: `$49.99`, `49.99 USD`
- `<script type="application/ld+json">` → `Offer.price` or `Product.offers.price`
- Common data attributes: `data-price`, `itemprop="price"`

**How to locate in rendered DOM:**
- Same patterns after JavaScript execution
- Look in the main content area, not in nav or footer

**What "absent" means:**
- No currency symbol + number pattern found
- No JSON-LD `Offer.price` present
- NOT absent: price present as plain number without symbol if it's labeled ("Price: 49")

**Common false-positive traps:**
- Shipping thresholds, discounts, or MSRP comparisons — these are prices but not THE product price; check for "was/now" language or proximity to "Add to Cart"
- Currency conversion widgets — filter these by checking for multiple currency symbols or "convert" language nearby
- Out-of-stock pages legitimately have no price — do NOT flag as render gap if no price in either raw or rendered

**A render gap exists when:** price present in rendered DOM (currency symbol or JSON-LD `Offer.price`) but absent from raw HTML on a product page.

---

### 4. Availability (Ecommerce Only)

**What it is:** Whether the product is in stock, out of stock, or unavailable.

**How to locate in raw HTML:**
- Text patterns: "in stock", "out of stock", "available", "unavailable", "sold out", "ships in X days"
- `<script type="application/ld+json">` → `Offer.availability` (e.g., `https://schema.org/InStock`)
- Badges/labels: `<span class="badge">In Stock</span>`

**How to locate in rendered DOM:**
- Same patterns after JavaScript execution

**What "absent" means:**
- No availability text pattern found
- No JSON-LD `Offer.availability`
- NOT absent: availability implied by "Add to Cart" button being enabled (too indirect)

**Common false-positive traps:**
- Discontinued products — these may have no availability signal at all; do NOT flag as render gap
- Pre-order or backorder states — these ARE availability signals, just not in/out
- Delivery estimates without stock status — "ships tomorrow" implies in stock but is not the same as stating "in stock"

**A render gap exists when:** availability explicitly stated in rendered DOM (text or JSON-LD) but absent from raw HTML.

---

### 5. Specifications

**What it is:** Structured product or item details — dimensions, materials, features, technical specs.

**How to locate in raw HTML:**
- `<table>` within main content (not header/footer)
- `<dl>` (definition list) with `<dt>`/`<dd>` pairs
- Lists (`<ul>`, `<ol>`) with spec-like structure (e.g., "Color: Blue")

**How to locate in rendered DOM:**
- Same elements after JavaScript execution

**What "absent" means:**
- No `<table>`, `<dl>`, or structured list in main content
- Only narrative prose, no key-value pairs

**Common false-positive traps:**
- Data tables for pricing tiers or shipping rates — specs are about the product itself, not purchase logistics; restrict to main product description area
- Specs stated in prose ("This 15-inch laptop weighs 3.5 pounds") — this is present, just not structured; do NOT flag as render gap
- Empty table shells in raw HTML that get populated — this IS a render gap

**A render gap exists when:** `<table>` or `<dl>` present in rendered DOM but absent from raw HTML.

---

### 6. Navigation Links

**What it is:** Internal anchor links that let a crawler traverse the site.

**How to locate in raw HTML:**
- All `<a href="...">` elements where `href` is not external, `mailto:`, or `tel:`
- Count internal links: relative paths (`/about`), hash links (`#section`), same-domain absolute URLs

**How to locate in rendered DOM:**
- Same, after JavaScript execution

**What "absent" means:**
- No `<a>` elements with `href` attributes
- Links exist but only have `onclick` handlers with no `href` (JavaScript-only navigation)
- Zero internal links found

**Common false-positive traps:**
- External links, social media links, ads — exclude these; count only internal site navigation
- Hash links to on-page anchors — these are internal and should be counted
- `<a href="#">` with JavaScript handlers — these have an `href` (even if just `#`), so not absent; only flag when NO `href` attribute exists

**A render gap exists when:** rendered DOM has >10 internal navigation links but raw HTML has zero `<a href>` elements pointing to internal destinations.

---

## Diff Logic Summary

For each fact class on each sampled page:

1. Extract from raw HTML
2. Extract from the rendered DOM, when a rendered view is available
3. Compare:
   - **Pass:** present in raw, regardless of rendered state
   - **Pass:** absent from both (page doesn't contain this fact)
   - **Fail (render gap):** absent from raw, present in rendered
   - **Inconclusive:** cannot fetch rendered DOM

The bundled script does not execute JavaScript. It infers a render gap from
raw-HTML signals — a near-empty `<body>` beside a large hydration payload, or a
fact class the page's own markup claims but whose value never appears in raw
HTML. This matches what a non-rendering AI crawler sees. When the signals are
ambiguous the check reports `inconclusive` rather than guessing.

**Never flag:** 
- Differences in formatting, order, or styling
- Presence in both but slight text differences (e.g., "In Stock" vs "Available")
- Absence from both

**One template, one finding:** If 20 product pages share the same render gap, report it as one `section`-scope finding, not 20 `single-page` findings.
