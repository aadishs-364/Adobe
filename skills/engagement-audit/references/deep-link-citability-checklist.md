# Deep-Link Citability and Privacy-Safe Personalization

This document provides the checklist for what makes a deep page independently citable, guidance on privacy-safe personalization, and the critical distinction between helpful context use and prohibited cloaking.

---

## Deep-Link Citability Checklist

AI assistants prefer linking directly to the specific page that answers the user's question. But they can only cite a page that is:

1. **Canonical**
2. **Indexable**
3. **Self-contained**
4. **Directly reachable (no redirect to hub)**
5. **Stable (URL doesn't change)**

If any of these fail, the assistant either links the homepage (generic, low value) or doesn't link at all.

---

### 1. Canonical URL Set

**What it means:** The page declares its own preferred URL via `<link rel="canonical">`.

**How to check:**
```html
<link rel="canonical" href="https://example.com/products/widget-pro" />
```

**Why it matters:**
- Pages accessible via multiple URLs (query params, tracking codes, session IDs) confuse link selection
- Canonical URL tells the assistant "this is the authoritative version to cite"
- Without it, `?utm_source=email` and `?ref=social` are treated as different pages

**Common failures:**
- No canonical tag at all
- Canonical points to homepage instead of the page itself
- Canonical points to a different page (copy-paste error)
- Canonical uses relative URL on a site with multiple domains

**Fix:**
Set `<link rel="canonical" href="[absolute URL of this page]">` on every detail page.

---

### 2. Indexable (No `noindex`)

**What it means:** The page does not block search engines or AI crawlers from indexing it.

**How to check:**
```html
<!-- FAIL: page is not indexable -->
<meta name="robots" content="noindex" />

<!-- PASS: page is indexable (or no robots meta tag) -->
<meta name="robots" content="index, follow" />
```

**Why it matters:**
- AI assistants rely on the same discoverability signals as search engines
- `noindex` says "don't remember this page exists"
- Even if the page is crawlable, `noindex` tells systems not to cite it

**Common failures:**
- Dev/staging tags left on production pages
- Overzealous SEO preventing "thin" content from indexing (but the content is exactly what an assistant wants to cite)
- Session-specific or personalized pages marked `noindex`

**Fix:**
Remove `noindex` from pages you want cited. If a page is truly not worth indexing (login page, cart, checkout), it's also not citable — that's fine.

---

### 3. Self-Contained

**What it means:** The page has its own `<h1>` heading and substantial body content. A visitor landing directly on this page (mid-journey, no navigation context) can understand what it's about.

**How to check:**
- Page has unique `<h1>` — not shared boilerplate, not "Welcome"
- Page has ≥200 chars of visible text describing its topic
- Page is not just a nav wrapper or redirect

**Why it matters:**
- AI assistants send visitors mid-journey (user asked a specific question, assistant answers + provides link)
- If the page requires homepage context to make sense, the visitor is confused
- Self-contained pages have independent value; nav-dependent pages do not

**Common failures:**
- Product pages with no description, just "Add to Cart" button (all content is in images or loaded via JS)
- Detail pages with generic h1 ("Product Details") instead of product name
- Landing pages that are just a nav menu with no content

**Fix:**
- Every detail page gets a unique, descriptive `<h1>` (product name, article title, etc.)
- Include the key fact directly on the page in text (not just in images, not just implied by nav)

---

### 4. Directly Reachable (No Redirect to Hub)

**What it means:** Requesting the detail page URL directly returns that page, not a redirect to the homepage or category page.

**How to check:**
```bash
curl -I https://example.com/products/widget-pro
```
- **PASS:** HTTP 200, page content returned
- **FAIL:** HTTP 301/302 to homepage

**Why it matters:**
- AI assistant links the URL → user clicks → lands on homepage → "this isn't what I was promised" → bounce
- Redirecting deep pages to hubs is a trust violation
- It also signals to crawlers "this page doesn't really exist"

**Common failures:**
- Session-dependent pages (user must arrive via homepage navigation, direct URL redirects)
- Pages behind login that redirect to login page (these are not citable — that's expected)
- Soft-deleted or discontinued pages that redirect to homepage instead of showing "discontinued" message

**Fix:**
- Deep pages should be directly accessible at their URL
- If a page is discontinued, **do not redirect to homepage** — show "discontinued, see replacement" (see FC-03)
- If a page requires login, return 401/403, not a redirect

---

### 5. Stable URL (Doesn't Change)

**What it means:** The URL remains the same over time, or changes are handled via 301 redirect.

**Why it matters:**
- AI assistants cache URLs and cite them in answers
- If the URL changes and no redirect exists, the citation breaks
- Broken citations damage the brand's reputation and the assistant's trust in citing you

**Common failures:**
- Product URLs include year or version (`/products/widget-2024`), changed to `/products/widget-2025`
- CMS regenerates URLs on every publish
- URL scheme changes (domain migration, path restructure) with no redirects

**Fix:**
- Use stable, semantic URLs (`/products/widget-pro`, not `/p/12345` or `/products/widget-v3`)
- When URLs must change, set up 301 redirects from old to new
- Avoid session IDs, timestamps, or version numbers in URLs

---

## Deep-Link Citability Scorecard

| Criterion | Pass | Fail |
|---|---|---|
| **Canonical** | `<link rel="canonical">` points to this page | No canonical, or points elsewhere |
| **Indexable** | No `noindex` meta tag | `<meta name="robots" content="noindex">` |
| **Self-contained** | Has unique `<h1>` and ≥200 chars content | Generic h1 or minimal content |
| **Directly reachable** | URL returns HTTP 200 with this page's content | Redirects to homepage or hub |
| **Stable** | URL hasn't changed, or 301 redirect exists | URL changed, no redirect |

**All 5 must pass** for the page to be independently citable.

**If even one fails:** AI assistants fall back to linking the homepage, or don't link at all.

---

## Privacy-Safe Personalization Guidance

### The Opportunity

A visitor arrives from an AI assistant with:
- **Referrer:** `https://chat.openai.com/` or `https://perplexity.ai/`
- **Query parameter:** `?q=best+wireless+headphones` (if assistant passes it)
- **Text fragment:** `#:~:text=noise-cancelling` (if assistant uses this feature)

You can use this context to improve the landing experience:
- Pre-fill search box with the query
- Highlight the relevant section
- Show a "You asked about X — here's our answer" banner
- Skip navigation chrome and jump to the answer

### The Rules (Privacy-Safe Only)

**✅ Allowed:**
- **First-party context use:** Use referrer, query params, text fragments from the current request
- **Visible reason:** Show the visitor why they're seeing personalized content ("You searched for X")
- **Easy reset:** One-click to clear personalization and see default view
- **Consent-respecting:** No tracking cookies without consent; use session-only or URL-based state
- **Same content, different presentation:** Reorder, highlight, pre-fill — but the facts are the same

**❌ Prohibited:**
- **Cross-site tracking:** Don't join this visit to other sites' data or third-party identifiers
- **Fingerprinting:** Don't use device/browser fingerprints to identify users
- **No visible reason:** Don't personalize without explaining why
- **No reset:** Don't trap users in a personalized state
- **Different content (cloaking):** Don't substitute facts based on user agent or referrer — see below

### Examples of Privacy-Safe Personalization

**1. Pre-fill search with query parameter:**
```html
<!-- URL: /products?q=wireless+headphones -->
<input type="search" name="q" value="wireless headphones" />
<p>Showing results for "wireless headphones" from your search.</p>
```

**2. Highlight text fragment:**
```javascript
// URL: /products/headphones#:~:text=noise-cancelling
// Scroll to and highlight "noise-cancelling" in page content
// Browser does this natively; you can add extra UI polish
```

**3. AI referral banner:**
```html
<!-- Detected referrer: chat.openai.com -->
<div class="ai-referral-banner">
  You arrived from an AI assistant. <a href="?view=default">See standard view</a>
</div>
```

**4. Skip-to-answer link:**
```html
<!-- Detected ?q= parameter -->
<a href="#answer" class="skip-nav">Jump to answer about [query]</a>
```

**5. Session-only state (no persistent tracking):**
```http
Set-Cookie: referrer=ai; Max-Age=3600; Secure; HttpOnly; SameSite=Strict
```
Use only to improve this session, clear after 1 hour, no cross-site join.

---

## The Cloaking Rule: Never Serve Different Content

### What Cloaking Is

**Cloaking = serving different *content* to crawlers vs. humans based on user agent or other detection.**

**Examples (PROHIBITED):**
- Detect `User-Agent: OAI-SearchBot` → serve premium content
- Detect `User-Agent: browser` → serve paywalled stub
- Detect AI referrer → show inflated prices
- Detect AI crawler → include facts that are hidden from human visitors

**Why it's prohibited:**
- Search engines penalize it (can result in de-indexing)
- It's deceptive — the crawler sees a different reality than the user
- It damages trust with both the AI system and the end user
- When detected, AI systems may stop citing you entirely

### What Is NOT Cloaking (Allowed)

**1. Reordering content for context:**
- Human visitor: facts in standard order
- AI referral with query: same facts, but queried section moved to top
- **Why this is OK:** Same content, different presentation based on visitor intent

**2. Highlighting or emphasizing:**
- Human visitor: plain text
- AI referral: relevant passage highlighted or bolded
- **Why this is OK:** No substitution, just visual emphasis

**3. Skipping navigation chrome:**
- Human visitor: sees full nav, header, footer
- AI referral: "Skip to answer" link, collapsed nav
- **Why this is OK:** Content is the same, just easier to find

**4. Adapting to device capabilities:**
- Mobile: simplified layout
- Desktop: full layout
- **Why this is OK:** This is responsive design, not deception

### The Line

**If a crawler and a human fetch the same URL and see materially different *facts*, that's cloaking.**

**If they see the same facts in different order, emphasis, or layout, that's personalization.**

### Test

To verify you're not cloaking:
1. Fetch page as AI crawler: `curl -A "OAI-SearchBot" https://example.com/page`
2. Fetch page as browser: `curl -A "Mozilla/5.0 ..." https://example.com/page`
3. Extract text facts from both
4. Compare facts (ignore HTML structure, CSS, order)

**PASS:** Facts are identical  
**FAIL:** Facts differ — this is cloaking

---

## Summary Checklist

### Deep-Link Citability (EN-01)
- [ ] Canonical URL set on every detail page
- [ ] No `noindex` meta tag (unless truly not citable)
- [ ] Unique `<h1>` and ≥200 chars content per page
- [ ] Direct URL request returns page (no redirect to hub)
- [ ] URLs stable, or 301 redirects in place

### Privacy-Safe Personalization (EN-03)
- [ ] Use only first-party context (referrer, query params)
- [ ] Show visible reason for personalization
- [ ] Provide easy reset to default view
- [ ] No cross-site tracking or fingerprinting
- [ ] No persistent tracking cookies (use session-only)

### No Cloaking (applies to all EN checks)
- [ ] Same content served to crawlers and humans
- [ ] Different presentation OK; different facts = cloaking
- [ ] Test with user-agent swaps to verify

**Priority:** Deep-link citability is **high** — it's the foundation of post-click engagement. Personalization is **medium** — nice to have, not critical. No cloaking is **critical** — violating this can result in complete de-indexing.
