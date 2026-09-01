# Staleness Taxonomy and Corroboration Strategy

This document defines which content expires vs. evergreen, explains the corroboration asymmetry problem, describes the counterintuitive fix for discontinued products, and provides off-site corroboration guidance.

---

## Content Classes: Expiring vs. Evergreen

Not all undated content is stale. Only flag absence of modification dates where the *content class* is one that expires.

### Expiring Content (Flag if Undated)

These content types change over time and must carry freshness signals:

| Content Class | Why It Expires | Examples |
|---|---|---|
| **Pricing** | Prices change with market, promotions, inflation | Product prices, subscription tiers, service rates |
| **Availability** | Stock status changes constantly | "In stock", "ships in 3 days", "discontinued" |
| **Product lineup** | Products are added, removed, replaced | Current model year, active SKUs, featured products |
| **Personnel** | People join, leave, change roles | Team page, leadership bios, contact owners |
| **Contact details** | Offices move, phone numbers change, emails reassigned | Addresses, phone numbers, support emails |
| **Promotions** | Limited-time offers expire | "Sale ends June 30", "20% off this week" |
| **Hours/schedule** | Business hours change seasonally or permanently | Store hours, support availability, event schedule |
| **Legal/compliance** | Laws change, policies update | Privacy policy, terms of service, compliance statements |

**What to flag:** Pages in these categories with no `dateModified` in JSON-LD, no `Last-Modified` HTTP header, and no visible "Updated: [date]" text.

**Impact:** `degrades` — missing date weakens freshness signal but doesn't make facts wrong.

### Evergreen Content (Do NOT Flag if Undated)

These content types remain valid indefinitely unless explicitly superseded:

| Content Class | Why It's Evergreen | Examples |
|---|---|---|
| **Founding history** | Company founding year doesn't change | "Founded in 1998", origin story |
| **Brand values** | Mission statements are durable | Company mission, core values, philosophy |
| **Product manuals** | For discontinued products still in use | User guides for old models (these ARE evergreen) |
| **How-to guides** | Unless technology changes | "How to tie a tie", basic technique guides |
| **Brand assets** | Logos, brand guidelines | Logo download page, brand kit |
| **Archived content** | Explicitly marked as historical | "Our 2015 Annual Report", blog archives |

**Exception:** If content is labeled "current", "latest", or "as of [date]", it transitions from evergreen to expiring. "Our current CEO" expires; "Founded by Jane Doe" does not.

---

## The Corroboration Asymmetry Problem

### The Symptom

"We updated our website two months ago, but ChatGPT still repeats the old tagline / discontinued product / wrong price."

### Why Updating Your Own Page Doesn't Work

**The old fact had years to spread:**
- Mentioned in 200 blog posts, reviews, directories, retailer listings, LinkedIn, press releases, Wikipedia
- Cached in 50 different sources
- Repeated across independent third-party domains

**The new fact lives in one place:**
- Only on your official site
- Published 60 days ago
- No external corroboration yet

**AI systems weight corroboration heavily:**
- Agreement across many independent sources signals reliability
- A fact stated identically in 200 places vs. a different fact stated in 1 place → the 200 wins
- Source authority matters, but volume + consistency matters more for ambiguous facts

**Result:** The system sees the old fact as "well-attested" and the new fact as "single-sourced", so it continues to repeat the old one.

### This Is Not a Bug

It's a feature. Corroboration is a strong anti-spam, anti-misinformation defense. A single site claiming a new fact is indistinguishable from a single site making an error or lying. The system is doing the right thing by preferring the consensus.

### The Fix

You cannot override corroboration asymmetry on your own site alone. The fix is to:

1. **State supersession explicitly** — tell the system the old fact is retired, not just replaced
2. **Spread the new fact** — publish it to independent corroborating sources
3. **Wait** — consensus takes time to shift

See sections below for operational details.

---

## FC-03: The Counterintuitive Fix for Discontinued Products

### The Instinct (Wrong)

Delete the old product page. It's discontinued, nobody should land there, and leaving it up is confusing.

### Why Deletion Fails

**The old page's URL is still out there:**
- Cached in Google, Bing, archive.org
- Linked from retailer sites, comparison engines, reviews
- Shared in forums, social media, support tickets

**A 404 removes the correction opportunity:**
- Someone lands on that URL (from a stale link) → 404
- They bounce, Google sees 404 → drops it from index
- The old price/description lives on in caches and third-party sites, **with no correction**

**AI systems still encounter the old URL:**
- Crawler fetches it → 404, so no new information
- Old cached description remains the last known state
- New product page is a different URL, so no connection established

### The Fix (Retain + Stamp + Redirect)

**Step 1: Retain the page**
- Keep the old product URL live (don't delete it)

**Step 2: Stamp it "Discontinued"**
- Add prominent text: "This product is no longer available."
- Update `Offer.availability` in JSON-LD to `https://schema.org/Discontinued`
- Add `dateModified` to JSON-LD showing when it was discontinued

**Step 3: Point to replacement**
- Link to the new/replacement product: "Replaced by [Product X]"
- If no direct replacement, link to category: "See our current lineup of [category]"

**Step 4: (Optional) 301 Redirect after a grace period**
- After 90–180 days, 301 redirect to the replacement
- This gives caches and crawlers time to fetch the "discontinued" state first
- The redirect then permanently teaches the new URL

**Why this works:**
- The old URL becomes the **source of the correction**, not just a dead end
- AI crawlers fetch it, see "discontinued", update their knowledge
- External links now lead to a page that explicitly teaches "this is retired, use this instead"
- The stale URL flips from propagating error to propagating fix

**Evidence format for FC-03 failure:**
`Old product pages deleted or 404; {N} stale URLs still referenced externally with no correction.`

**Evidence format for FC-03 pass:**
`Discontinued product pages retained and stamped with Discontinued status and replacement links.`

---

## Off-Site Corroboration: What to Publish and Where

This audit cannot measure off-site corroboration directly (read-only, runtime budget). But it can report the **on-site preconditions** and carry the off-site strategy as a proactive recommendation.

### On-Site Preconditions (What the Audit Checks)

1. **Canonical facts page exists** (FC-05) — a single, quotable source of durable brand facts
2. **Facts are quotable** (FC-07) — stated in complete extractable sentences
3. **Descriptor is consistent** (FC-06) — same phrasing across your own pages
4. **Supersession is explicit** (FC-04) — when facts change, state the old value is retired

If these fail, off-site corroboration won't help — there's no stable fact to spread.

### Off-Site Surfaces to Publish To

Where to spread the fact to build corroboration:

| Surface | Why It Matters | What to Publish |
|---|---|---|
| **Wikipedia** | High authority, heavily cited by AI systems | Brand description, founding facts, key products |
| **Wikidata** | Structured knowledge graph, consumed directly | Entity ID, official name, social profiles, founding date |
| **LinkedIn (company page)** | Verified brand identity, personnel facts | Tagline, employee count, headquarters, product descriptions |
| **Crunchbase** | Startup/business facts, funding, acquisitions | Official name, founding year, key products, leadership |
| **Schema.org sameAs links** | Establishes entity equivalence | Links to Wikipedia, Wikidata, LinkedIn, official social |
| **Industry directories** | Domain-specific authority | Membership, certifications, product listings |
| **Press releases** | Timestamped announcements, picked up by news aggregators | New products, rebrand announcements, leadership changes |
| **Retailer/marketplace listings** | For ecommerce, these are high-traffic fact sources | Product descriptions, prices, specs (keep in sync!) |

**Consistency is more important than volume.** One fact stated identically in 5 authoritative places beats the same fact phrased differently in 20 places.

### What to Spread

Focus on:
- **Durable facts** (not subject to frequent change): company name, founding year, primary product category, headquarters location
- **Changed facts** (when you rebrand, relaunch, discontinue): publish the new value + explicit statement that old value is retired
- **Disambiguating facts** (for collision-prone names): legal entity name, unique descriptor, Wikipedia link

**Do NOT spam.** AI systems penalize synthetic repetition. Publish to legitimate, relevant surfaces only.

### How to Measure (Not in This Audit)

Measuring off-site corroboration requires:
- Searching for the brand name across multiple sources
- Comparing extracted facts
- Counting mentions and checking consistency

This is expensive, not read-only, and beyond scope. The audit notes this limitation in `coverage_note`:

`Off-site corroboration was not measured. This audit checked only on-site preconditions for fact spread.`

---

## Supersession Statements: How to Do It Right

### The Problem

You change a fact — new logo, new tagline, new price, rebranded product name. You update your page. AI systems don't know the old version is retired, so they continue to repeat it.

### The Wrong Approach

Silently replace the value:
- Old page said "Tagline: Innovate Boldly"
- New page says "Tagline: Build the Future"
- No mention of the change, no date

**Why it fails:** Nothing tells external systems the old value expired. They keep repeating "Innovate Boldly" because it's still corroborated across 100 other sources.

### The Right Approach

**Explicitly state supersession:**

1. **On the updated page:**
   - "Our tagline changed from 'Innovate Boldly' to 'Build the Future' in March 2024."
   - "The Model X was replaced by Model Y in June 2025. [Link to Model Y]"
   - "Previous pricing: $49/month. Current pricing: $59/month as of January 2026."

2. **Add dateModified to JSON-LD:**
   ```json
   {
     "@type": "Organization",
     "name": "Acme Corp",
     "slogan": "Build the Future",
     "dateModified": "2024-03-15"
   }
   ```

3. **(Best) Publish a change log or press release:**
   - "Acme Announces New Brand Identity" with explicit before/after
   - Timestamped, authoritative, citable

**Why it works:**
- AI systems see the supersession statement and learn "the old value is retired"
- The statement itself becomes corroboration: "Acme says their old tagline was X, now it's Y"
- Timestamped changes allow systems to prefer newer facts over older ones

**Evidence format for FC-04:**
`Changed facts replaced silently on {N} pages, with no dated supersession statement.`

---

## Summary: What to Check, What to Recommend

### What the Audit Checks (On-Site Only)

- **FC-01:** Do expiring content pages carry date signals?
- **FC-02:** Are there internal contradictions (same fact, different values)?
- **FC-03:** Are discontinued items marked, or deleted?
- **FC-04:** When facts change, is supersession stated explicitly?
- **FC-05:** Is there a canonical facts page?
- **FC-06:** Is the brand descriptor consistent across pages?
- **FC-07:** Are key facts stated in quotable sentences?

### What to Recommend (Proactive)

- **On-site:** Fix the preconditions above
- **Off-site:** Publish facts to Wikipedia, Wikidata, LinkedIn, etc.
- **Monitoring:** Track whether AI answers shift after fixes (requires assistant-visibility panel, not part of this audit)

### The 80/20 Rule

If you fix only two things:
1. **Explicit supersession** (FC-04) — state when old facts are retired
2. **Canonical quotable facts page** (FC-05, FC-07) — single source for key facts in extractable sentences

...you address the majority of staleness/corroboration failures.
