# Proactive recommendations

Improvements offered where no defect was detected. Include only what applies to the site type and is not already covered by a finding — two to five well-chosen items beat a dump of the whole list. Each carries the mechanism it strengthens.

## Strengthen how facts get selected

**R: Canonical brand-facts page.** One plain-HTML page stating every durable fact in short, quotable, dated sentences: legal name, founding year, current tagline, current logo described in text, flagship products with current prices, store count, contact details. *Mechanism:* assistants select passages they can reach, read and quote a clear fact from. A page engineered to be quotable wins selection against prose that merely implies the fact.

**R: Explicit supersession statements.** Where a fact has changed, state the change and its date rather than silently replacing the old value — "the current tagline replaced the previous one in March 2024". *Mechanism:* updating your own page does not erase older copies elsewhere. Nothing retires a stale fact unless something explicitly says it expired.

**R: Answer-shaped pages in the query's own vocabulary.** Pages titled and written the way people ask: price pages, availability pages, comparison pages, "which model should I buy" pages. *Mechanism:* retrieval matches at passage level. If no sentence on the site answers the question as asked, no page is retrieved for that question, however authoritative the brand.

**R: Corroboration spread.** Publish the identical fact sentences to every surface the brand controls but does not own — retailer product feeds, marketplace listings, business profiles, app store entries, video descriptions, social bios. *Mechanism:* a claim in one place is fragile; the same claim repeated consistently across unrelated sources is far more likely to be believed and repeated back. Consistency is the mechanism, so never paraphrase your own facts differently per channel.

## Strengthen entity identity

**R: Entity anchoring.** A structured public entity record for the brand, plus `Organization` JSON-LD with `sameAs` linking every official profile. *Mechanism:* when several things share a name, a system mixes them up unless something clearly distinguishes them. Anchoring gives the brand a single node to attach facts to.

**R: One canonical brand descriptor.** A single sentence — name, category, country, founding year — repeated verbatim everywhere. *Mechanism:* identical phrasing across sources reads as corroboration; varied phrasing reads as several different entities.

## Strengthen machine access

**R: Publish an `llms.txt`.** A plain-text index at the root pointing to canonical fact pages and key documentation. *Mechanism:* a low-cost, high-signal entry point for retrieval systems that would otherwise crawl blind. Cheap to add, no downside.

**R: Bot-policy review as a standing task.** CDN and WAF rules are usually the accidental cause of invisibility, changed by someone with no view of the discoverability consequence. *Mechanism:* the block happens at the edge, is invisible in analytics, and no one is watching for it.

## Strengthen the post-click experience

**R: Deep-link citability.** Make the page that answers a question the canonical, indexable, self-contained unit — so assistants cite it instead of the homepage. *Mechanism:* assistants link the homepage when deeper pages are not independently citable, which puts an already-specific visitor on a generic page.

**R: Accept inbound intent.** Support `?q=` parameters and text fragments, and render an answer block at the top of the page addressing the question the visitor arrived with. *Mechanism:* the assistant's answer carries the question; the click carries nothing. Reconstructing intent at the top of the landing page closes that gap.

**R: Agent-executable surfaces.** Structured product feeds, a real-time availability endpoint, semantic HTML with stable hooks, guest checkout, deep-linkable cart URLs. *Mechanism:* assistants increasingly act rather than answer. A brand can be named in the answer and still lose the transaction when the agent cannot complete the task on its site and silently falls back to a competitor.

## Standing monitoring

**R: Assistant-visibility panel.** A fixed set of prompts run on a schedule across several assistants, sampled multiple times each because outputs are stochastic and personalized. Track mention rate, share of voice against a fixed competitor set, and citation rate. *Mechanism:* single-run checks measure noise. Only trends over a fixed panel measure the fix.

**R: Crawler-log review.** Server-log analysis of AI crawler user-agents — hit volume, status codes, error rate. *Mechanism:* the earliest available signal. If bots are not fetching, nothing downstream can improve, and this is visible in logs weeks before it is visible in assistant answers.
