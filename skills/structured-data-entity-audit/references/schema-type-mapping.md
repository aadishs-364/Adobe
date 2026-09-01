# Schema.org Type Mapping by Site Type

This document defines which schema.org types are expected for each `site_type`, which properties matter, how to detect site type from signals, and the entity disambiguation decision tree.

---

## Expected Types by Site Type

### Ecommerce

**Required types:**
- `Product` — every product detail page
- `Offer` — nested within `Product`, contains `price`, `availability`, `priceCurrency`
- `Organization` — on homepage, defines the seller/brand

**Optional but valuable:**
- `BreadcrumbList` — navigation context
- `AggregateRating` — product reviews
- `Brand` — nested within `Product`

**Never expected (flag if present as wrong usage):**
- `NewsArticle` — unless there's a separate blog; don't mark product pages as articles
- `Recipe` — unless selling food/cookware with recipes as content
- `Event` — unless selling tickets

**Key properties that matter:**
- `Product`: `name`, `description`, `image`, `sku` or `gtin`, `brand`, `offers`
- `Offer`: `price`, `priceCurrency`, `availability`, `url`
- `Organization`: `name`, `url`, `logo`, `sameAs`

**Detection signals:**
- URLs: `/product/`, `/item/`, `/shop/`, `/cart/`, `/checkout/`
- Visible elements: "Add to Cart", price with currency symbol, product images
- Meta tags: `og:type` = `product`

---

### Editorial

**Required types:**
- `Article` OR `NewsArticle` — on content pages (either satisfies the requirement)
- `Person` — author entity with `name`, optionally `sameAs`, `jobTitle`
- `Organization` — publisher entity on homepage

**Optional but valuable:**
- `ImageObject` — article images
- `WebPage` or `WebSite` — site-level metadata

**Never expected:**
- `Product` with `Offer` — unless it's a commerce + editorial hybrid; editorial alone has no products
- `Recipe` — unless food/lifestyle publication

**Key properties that matter:**
- `Article` / `NewsArticle`: `headline`, `author` (Person), `datePublished`, `dateModified`, `publisher` (Organization), `image`
- `Person`: `name`, `url`, `sameAs` (social profiles)
- `Organization`: `name`, `url`, `logo`, `sameAs`

**Detection signals:**
- URLs: `/article/`, `/news/`, `/blog/`, `/post/`, date-based paths (`/2024/01/...`)
- Visible elements: byline, publish date, social share buttons
- Multiple text-heavy pages with similar layout

---

### SaaS

**Required types:**
- `Organization` — on homepage

**Optional but valuable:**
- `SoftwareApplication` — describes the product/service; include `name`, `applicationCategory`, `offers` (if publicly priced)
- `Service` — alternative to SoftwareApplication for service-based offerings
- `FAQPage` with `Question` entities — where FAQs exist

**Never expected:**
- `Product` with inventory/stock — software isn't physical inventory unless it's a download/license sale
- `LocalBusiness` — SaaS is not location-dependent

**Key properties that matter:**
- `Organization`: `name`, `url`, `logo`, `sameAs`, `contactPoint`
- `SoftwareApplication`: `name`, `applicationCategory`, `operatingSystem`, `offers`
- `Service`: `name`, `provider` (Organization), `areaServed`

**Detection signals:**
- URLs: `/pricing/`, `/features/`, `/integrations/`, `/api/`, `/docs/`
- Visible elements: "Start Free Trial", pricing tiers, API documentation
- Lack of physical products or editorial content

---

### Local Business

**Required types:**
- `LocalBusiness` (or specific subtype: `Restaurant`, `Store`, `ProfessionalService`, etc.)
- `PostalAddress` — nested within `LocalBusiness`
- `Organization` — can be same entity as `LocalBusiness`

**Optional but valuable:**
- `OpeningHoursSpecification` — hours of operation
- `GeoCoordinates` — lat/long for maps
- `AggregateRating` — customer reviews

**Never expected:**
- `Product` — unless the local business also has ecommerce; local business alone focuses on location/hours

**Key properties that matter:**
- `LocalBusiness`: `name`, `address`, `telephone`, `openingHours`, `geo`, `priceRange`
- `PostalAddress`: `streetAddress`, `addressLocality`, `addressRegion`, `postalCode`, `addressCountry`
- `OpeningHoursSpecification`: `dayOfWeek`, `opens`, `closes`

**Detection signals:**
- URLs: `/location/`, `/contact/`, `/hours/`, `/directions/`
- Visible elements: physical address, phone number, map embed, "Open Now" indicator
- Single or few physical locations mentioned

---

### Brochure

**Required types:**
- `Organization` — on homepage

**Optional but valuable:**
- `WebSite` — site-level metadata

**Never expected:**
- Most commerce or content types — brochure sites describe the company, not products or articles

**Key properties that matter:**
- `Organization`: `name`, `url`, `logo`, `description`, `sameAs`, `contactPoint`
- `WebSite`: `name`, `url`, `potentialAction` (SiteNavigationElement for search)

**Detection signals:**
- Small site (typically <20 pages)
- URLs: `/about/`, `/services/`, `/contact/`, `/team/`
- Content focused on company description, not products or articles
- Lack of ecommerce, blog, or location-specific features

---

### Unknown

**Required types:**
- `Organization` — bare minimum
- `WebSite` — optional

**Never expected:**
- Everything else — when site type is unknown, only check for basic brand identity markup

**Rationale:** Flagging missing `Product` on a site we haven't classified is a false positive. Unknown type is a conservative fallback.

---

## How to Detect Site Type from URL Patterns and Page Signals

This is typically set by the orchestrator, but sub-skills can sanity-check or refine.

### URL Pattern Heuristics

| Pattern | Suggests |
|---|---|
| `/product/`, `/item/`, `/shop/`, `/cart/` | Ecommerce |
| `/article/`, `/news/`, `/blog/`, `/2024/01/` | Editorial |
| `/pricing/`, `/features/`, `/api/`, `/docs/` | SaaS |
| `/location/`, `/hours/`, `/directions/` | Local Business |
| `/about/`, `/services/`, `/team/` only | Brochure |

### Content Signal Heuristics

| Signal | Suggests |
|---|---|
| "Add to Cart", price tags, product SKUs | Ecommerce |
| Bylines, publish dates, "Read More" | Editorial |
| "Start Free Trial", API keys, integrations | SaaS |
| Physical address, phone, map, hours | Local Business |
| Company description, no products/articles | Brochure |

### Multi-type Sites

Some sites are hybrids (e.g., ecommerce + blog). The orchestrator should classify based on the *primary* purpose. A blog section on an ecommerce site doesn't make it editorial; it's still ecommerce with editorial content.

---

## Entity Disambiguation Decision Tree

### The Problem

Brand name collides with other entities → AI systems merge facts from different entities → brand inherits wrong information or its facts are attributed elsewhere.

### When to Flag SD-06 (Entity Disambiguation Risk)

**Step 1: Is the brand name ambiguous?**

Check against:
- **Common word list:** apple, amazon, mercury, atlas, phoenix, omega, delta, summit, vertex, axis, prime, nexus, fusion, quantum, etc.
- **Single common word:** if brand name is a single word ≤7 chars and appears in a standard dictionary
- **Generic descriptor:** "Tech Solutions", "Consulting Group", "Digital Agency" (descriptor but no distinctive name)

If YES → proceed to Step 2.  
If NO → PASS (name is sufficiently distinctive).

**Step 2: Are there disambiguating signals?**

Check for:
- `Organization.sameAs` with ≥1 link to Wikipedia, Wikidata, LinkedIn, or official social profiles
- Unique descriptor consistently used: "Apple Inc." not just "Apple", "Atlas Copco" not just "Atlas"
- `Organization.legalName` that differs from common name and is more specific

If YES (signals present) → PASS (collision risk mitigated).  
If NO (no signals) → FAIL.

**Step 3: Can you establish that other entities share the name?**

This requires external knowledge or search, which is out of scope for a read-only audit.

If you CANNOT establish this → mark `inconclusive`, not `fail`.

**Evidence format:**
- FAIL: `Brand name "Mercury" is ambiguous (common word), and no sameAs or distinguishing descriptor published.`
- PASS: `Brand name "Mercury Systems Inc." has low collision risk (includes disambiguating "Inc." and industry descriptor).`
- INCONCLUSIVE: `Cannot assess collision risk without external search; brand name is "Acme" but no other Acme entities confirmed.`

### What "Other Prominent Entities Share the Name" Means Operationally

For this audit:
- **Prominent = well-known enough to appear in Wikipedia, major news, or top search results.** Examples: Apple (fruit vs company), Mercury (planet vs car brand vs element), Amazon (river vs company).
- **Not prominent = small local businesses or niche products with same name.** Example: "Blue Ridge Coffee" (your café) vs "Blue Ridge Coffee" (another café in a different state) — this is low collision risk for AI systems that have geographic or domain context.

**Shortcut:** If the brand name appears in the common-word list above, assume collision risk exists. Otherwise, mark inconclusive unless you have evidence.

---

## Only Flag for Pages of Matching Kind

**Rule:** Only fail SD-01 (missing expected type) when the *page* matches the *type*.

**Examples:**
- Missing `Product` on an ecommerce site's blog post → NOT a finding (it's an article page)
- Missing `Article` on an ecommerce site's product page → NOT a finding (it's a product page)
- Missing `Product` on 12 product detail pages → FINDING (page kind matches type expectation)

**How to determine page kind:**
- URL patterns (`/product/`, `/article/`)
- Presence of other types in JSON-LD (if `Article` present, it's an article page)
- Visible signals ("Add to Cart" = product page, byline = article page)

**Evidence format:**
`0/12 product pages contain Product JSON-LD (12 product pages in a 25-page sample).`

This makes clear:
- **Denominator = pages of matching kind** (12 product pages)
- **Numerator = how many have the type** (0)
- **Context = total sample size** (25 pages)

---

## Open Graph Is Not Structured Data

`og:title`, `og:description`, `og:image` are Open Graph meta tags. They help social media previews (Facebook, Twitter cards).

**They do NOT satisfy SD-01.**

Why:
- OG tags lack semantic types — `og:title` doesn't tell you whether it's a product name, article headline, or organization name
- They're not consumed by AI fact extractors the same way JSON-LD is
- They're a rendering hint, not a knowledge graph entry

**What to do:**
- Note presence of OG tags in observability (shows the site understands markup)
- Do NOT accept them as satisfying `Article`, `Product`, etc.
- If OG tags present but JSON-LD absent → still FAIL SD-01

**Evidence format:**
`Open Graph tags present but no Product JSON-LD on 12/12 product pages.`
