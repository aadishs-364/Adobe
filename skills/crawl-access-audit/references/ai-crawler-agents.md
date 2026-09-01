# AI crawler user-agents

Two categories with completely different consequences. Conflating them produces this audit's most damaging false positive: telling a brand to undo a licensing decision it made deliberately.

## Live-retrieval agents — blocking these causes invisibility

These fetch pages *at answer time* to build a response and cite sources. Block them and the brand cannot appear in answers that involve a live lookup, no matter how good its content is.

| User-agent | Assistant |
|---|---|
| `OAI-SearchBot` | ChatGPT search index |
| `ChatGPT-User` | ChatGPT fetching a page on a user's behalf |
| `PerplexityBot` | Perplexity index |
| `Claude-User` | Claude fetching on a user's behalf |
| `Claude-SearchBot` | Claude search |

**These are the ones that matter for the invisibility symptom.** A disallow here is a genuine `blocks`-impact defect.

## Training agents — blocking these is a legitimate choice

These collect content for model training. Many publishers block them deliberately as a content-licensing position.

| User-agent | Operator |
|---|---|
| `GPTBot` | OpenAI |
| `ClaudeBot` | Anthropic |
| `Google-Extended` | Google |
| `CCBot` | Common Crawl |
| `Applebot-Extended` | Apple |

**Never report these as defects.** Report the policy as informational so the brand knows what it has chosen, and stop there.

The nuance worth stating in the report: blocking training crawlers means the brand's facts are less likely to be in a model's parametric memory, so answers about it will depend more heavily on live retrieval. That is a trade-off to be aware of, not an error to fix — and it makes the retrieval-agent permissions *more* important, not less.

## Verification note

User-agent strings are trivially spoofable, so allowlisting by UA string alone is weak security. When recommending an allowlist, recommend verification by reverse DNS or published IP ranges rather than string matching. The audit's job is to detect that legitimate crawlers are being turned away; how the brand safely lets them in is an implementation decision for its infrastructure team.

## Where the block usually lives

In order of how often it turns out to be the cause:

1. **CDN or WAF bot-management** — a managed rule set with an "AI bots" category toggled on, often enabled by someone with no view of the discoverability consequence. Invisible in site analytics because the request never reaches the application.
2. **A blanket `robots.txt` disallow** — frequently copied from a staging config.
3. **Rate limiting** — 429s under crawl bursts, which look like intermittent availability rather than a block.
4. **Geo or ASN blocking** — datacentre IP ranges rejected wholesale, which catches every crawler.

This ordering is why CA-04 (the differential probe) matters as much as CA-02 (robots.txt): the most common cause is invisible to anyone who only reads robots.txt.
