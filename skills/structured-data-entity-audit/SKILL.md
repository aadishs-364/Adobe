---
name: structured-data-entity-audit
description: Check whether a machine can understand what a page's facts mean and which real-world entity they belong to — presence and validity of schema.org JSON-LD, coverage of the types that match the site's actual content, Organization markup with sameAs links, and entity disambiguation where the brand name collides with unrelated companies, places or products. Use when assistants describe a brand vaguely, attribute the wrong details to it, confuse it with a similarly named entity, or omit product facts that are plainly on the page. Run as the understanding stage of a brand AI-readiness audit, after access and readability are confirmed.
license: MIT
allowed-tools: Bash
metadata:
  version: "1.0.0"
  funnel_stage: understood
---

# Structured data and entity identity audit

Answers: **does a machine know what these facts mean, and whose they are?**

Two failures live at this stage and they are genuinely different. The first is semantic: text says `₹5,499` and a machine has to guess whether that is a price, a discount, a shipping threshold or a model number. Typed markup removes the guess. The second is referential: several real-world things share a name, and without a distinguishing signal a system merges them — so a brand inherits another company's facts, or its own facts are attributed elsewhere.

## Inputs

`url`, the shared page sample, `site_type`.

## Procedure

1. **Extract all structured data** — JSON-LD blocks, microdata, RDFa, plus Open Graph and Twitter card meta tags.
2. **Parse and validate.** A malformed block is worse than none: it looks like a signal and delivers nothing. Record parse errors with the page and the error.
3. **Map expected types to `site_type`** using the table below, then measure coverage over the sample.
4. **Check `Organization` identity** — is there a canonical brand entity with `name`, `url`, `logo`, `sameAs`?
5. **Assess name collision risk** — does the brand name plausibly collide with other entities? Report the risk and whether disambiguating signals exist.

## Expected types by site type

Only check what the site type warrants. This mapping is the primary false-positive guard for this skill.

| site_type | Expected | Never expected |
|---|---|---|
| `ecommerce` | `Product`, `Offer`, `BreadcrumbList`, `Organization` | `NewsArticle`, `Recipe` |
| `editorial` | `Article` or `NewsArticle`, `Person` author, `Organization` publisher | `Product`, `Offer` |
| `saas` | `SoftwareApplication` or `Service`, `Organization`, `FAQPage` where FAQs exist | `Product` with price, unless publicly priced |
| `local-business` | `LocalBusiness`, `PostalAddress`, `OpeningHoursSpecification` | `Product` |
| `brochure` | `Organization`, `WebSite` | most commerce types |
| `unknown` | `Organization`, `WebSite` only | everything else |

## Checks

| ID | Check | Fails when |
|---|---|---|
| SD-01 | Expected structured data present | Type expected for this site_type is absent across the sample |
| SD-02 | Structured data parses | JSON-LD present but malformed |
| SD-03 | Markup agrees with visible content | Marked-up price or availability contradicts the rendered page |
| SD-04 | Organization entity defined | No `Organization` on the homepage |
| SD-05 | sameAs links present | `Organization` exists but has no `sameAs` profile links |
| SD-06 | Entity disambiguation | Brand name collides and no distinguishing descriptor is published |
| SD-07 | Canonical brand descriptor consistent | The brand describes itself differently across sampled pages |

## Why SD-03 is the most valuable check here

Markup that contradicts the page is worse than missing markup. Missing markup means the machine falls back to prose and may get it right. Contradictory markup means the machine confidently extracts a wrong fact and repeats it — and because typed data is treated as authoritative, it is the version that survives into answers. Whenever both a marked-up value and a visible value exist, compare them.

## False-positive discipline

**Never flag a type the site type does not warrant.** Missing `Product` markup on a SaaS docs site is not a finding.

**Only flag SD-01 for pages of the matching kind.** A blog post inside an ecommerce site should not fail for lacking `Product`.

**Partial markup is a finding at reduced scope, not a pass or a sitewide fail.** `Product` without `Offer` means price and availability are still guesswork; report exactly the gap, not the whole category.

**Name collision needs evidence.** Do not assert ambiguity from the name alone. Establish that other prominent entities share it and that no distinguishing descriptor is published. Where you cannot establish this, mark `inconclusive`.

**Open Graph is not structured data for this purpose.** It helps social previews, not semantic extraction. Note its presence; do not accept it as satisfying SD-01.

## Output

The shared contract, with coverage stated as a ratio over the relevant page subset: `0/12 product pages contain Product JSON-LD (12 product pages in a 25-page sample).` The denominator is what makes the evidence checkable.
