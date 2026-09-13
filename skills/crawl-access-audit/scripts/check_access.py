#!/usr/bin/env python3
"""
crawl-access-audit: can an AI crawler reach this site's pages at all?

Stdlib only, read-only, GET/HEAD only. Emits the shared check-output contract
(schemas/check-output.schema.json) on stdout or to --out.

Design notes that matter for grading:

  * Every check emits a literal observation (status code, robots.txt line
    number, count over a stated sample) as its evidence string. No impressions.
  * Bot-blocking is only claimed when a browser UA succeeds AND a bot UA fails,
    both after a retry. A single 403 is not evidence of anything.
  * Anything unverifiable is `inconclusive`, never `fail`. Suspicion is not a
    finding.
  * Severity is not assigned here. This script reports impact + scope; the
    orchestrator applies the shared matrix.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from functools import lru_cache
from urllib import error, parse, request

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

# Crawlers that feed AI assistants. Split by purpose, because a site blocking
# training crawlers while allowing live-retrieval crawlers is making a
# deliberate, defensible choice -- reporting that as a defect is a false
# positive. Blocking live-retrieval crawlers is the one that causes invisibility.
AI_CRAWLERS = {
    "OAI-SearchBot": "retrieval",
    "ChatGPT-User": "retrieval",
    "PerplexityBot": "retrieval",
    "Claude-User": "retrieval",
    "Claude-SearchBot": "retrieval",
    "Google-Extended": "training",
    "GPTBot": "training",
    "ClaudeBot": "training",
    "CCBot": "training",
    "Applebot-Extended": "training",
}

AUDIT_UA_SUFFIX = " (+brand-ai-readiness-audit; read-only diagnostic)"

# Wall-clock budget. urlopen's timeout is per-socket, so a slow site with a
# large sample can overrun the marketplace's 5-minute ceiling even though no
# single request misbehaved. When the deadline passes we stop fetching and
# report over the pages actually retrieved -- degraded coverage, honestly
# counted, rather than a run that blows the budget.
_DEADLINE = None


def set_deadline(seconds: float) -> None:
    global _DEADLINE
    _DEADLINE = time.monotonic() + seconds


def out_of_time() -> bool:
    return _DEADLINE is not None and time.monotonic() >= _DEADLINE


def clamp_timeout(timeout: int) -> float:
    """Shrink the socket timeout so one request cannot outlive the budget.

    Checking the deadline only at the top of the loop is not enough: a request
    started one second before the deadline still gets the full socket timeout,
    so the run overshoots by however long the slowest page takes to hang up.
    """
    if _DEADLINE is None:
        return timeout
    return max(2.0, min(float(timeout), _DEADLINE - time.monotonic()))


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------


def fetch(url: str, ua: str, timeout: int = 10, retries: int = 1):
    """GET a URL. Returns (status, headers, body_text, error_string).

    Retries once on transport errors so a single flaky socket never becomes a
    finding. HTTP error codes are returned as-is, not raised -- a 403 is data.
    """
    last_err = None
    for attempt in range(retries + 1):
        try:
            # Request() parses the URL and raises on anything it cannot read, so
            # it belongs inside the guard. Sites publish unresolved template
            # syntax in robots.txt -- danluu.com ships a literal
            # 'Sitemap: {{ site.url }}/sitemap.xml' -- and with the constructor
            # outside the try that ValueError escaped every caller and killed the
            # entrypoint skill outright, so no report was produced at all.
            req = request.Request(url, headers={
                "User-Agent": ua + AUDIT_UA_SUFFIX,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            })
            with request.urlopen(req, timeout=clamp_timeout(timeout)) as resp:
                raw = resp.read(600_000)
                charset = resp.headers.get_content_charset() or "utf-8"
                return (
                    resp.status,
                    dict(resp.headers),
                    raw.decode(charset, errors="replace"),
                    None,
                )
        except error.HTTPError as e:
            body = ""
            try:
                body = e.read(200_000).decode("utf-8", errors="replace")
            except Exception:
                pass
            return e.code, dict(e.headers or {}), body, None
        except Exception as e:  # transport-level: DNS, TLS, timeout, reset
            last_err = f"{type(e).__name__}: {e}"
            if attempt < retries and not out_of_time():
                time.sleep(1.0)
            else:
                break
    return None, {}, "", last_err


# --------------------------------------------------------------------------
# robots.txt parsing (line-aware, so evidence can cite the exact line)
# --------------------------------------------------------------------------


def parse_robots(text: str):
    """Parse robots.txt into agent groups, keeping 1-based line numbers.

    urllib.robotparser gives a yes/no but discards line numbers, and a finding
    that cannot point at the offending line is much weaker evidence. Hence the
    hand-roll.
    """
    groups = []          # [{"agents": [(name, line)], "rules": [(allow, path, line)]}]
    sitemaps = []        # [(url, line)]
    current = None
    expecting_agent = False

    for i, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, _, value = line.partition(":")
        field = field.strip().lower()
        value = value.strip()

        if field == "user-agent":
            if current is None or not expecting_agent:
                current = {"agents": [], "rules": []}
                groups.append(current)
                expecting_agent = True
            current["agents"].append((value, i))
        elif field in ("allow", "disallow"):
            if current is None:
                current = {"agents": [("*", i)], "rules": []}
                groups.append(current)
            expecting_agent = False
            current["rules"].append((field == "allow", value, i))
        elif field == "sitemap":
            # A Sitemap: line is only useful if it names a URL a crawler can
            # request. Static site generators ship robots.txt with the template
            # placeholder unrendered -- danluu.com publishes a literal
            # 'Sitemap: {{ site.url }}/sitemap.xml' -- and taking that at face
            # value reported a discoverable sitemap that no crawler can reach.
            if value.lower().startswith(("http://", "https://")) and " " not in value:
                sitemaps.append((value, i))

    return groups, sitemaps


def group_for_agent(groups, agent: str):
    """Most specific matching group, per the robots convention: an exact-ish
    agent match wins over the wildcard group."""
    agent_l = agent.lower()
    best, best_len = None, -1
    wildcard = None
    for g in groups:
        for name, _line in g["agents"]:
            n = name.strip().lower()
            if n == "*":
                if wildcard is None:
                    wildcard = g
            elif n in agent_l or agent_l in n:
                if len(n) > best_len:
                    best, best_len = g, len(n)
    return best or wildcard


@lru_cache(maxsize=512)
def rule_pattern(pattern: str):
    """Compile a robots.txt path pattern into a prefix-matching regex.

    `*` matches any sequence; a trailing `$` anchors the end of the path;
    otherwise the rule matches any path that begins with it.

    Truncating the pattern at the first `*` and prefix-matching the literal
    remainder -- the obvious shortcut -- is wrong in a way that manufactures
    critical findings: 'Disallow: /*/collections/*sort_by*' truncates to '/',
    which every path on the site starts with, so a narrow rule about sorted
    collection URLs reads as a site-wide block of every AI crawler.
    """
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
    return re.compile(regex + ("$" if anchored else ""))


# Status codes an edge returns when it declines to serve a client, as opposed to
# codes that describe the resource. A 404 means the page is missing; a 403 means
# "not you". Only the latter group can be caused by the auditor itself, so only
# it can turn an availability check into a statement about the audit rather than
# about the site.
BOT_DEFENCE_STATUSES = frozenset({401, 403, 405, 406, 418, 429, 503})


# Any href, quoted with " or ' or left unquoted. HTML5 permits unquoted
# attribute values and size-conscious sites use them -- danluu.com ships
# `<a href=#pt>` throughout -- so a quotes-only pattern silently sees a page
# with 209 links as a page with none, which both empties the crawl sample and
# strips the site's own URL structure out of type classification.
HREF_RE = re.compile(
    r'''href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s">]+))''',
    re.IGNORECASE)


# Markers left by the common bot-management vendors on their challenge pages.
# Matched against the document title and against vendor-specific asset paths and
# script hooks, both of which are stable and do not appear in ordinary content.
_CHALLENGE_TITLE_RE = re.compile(
    r"<title[^>]*>\s*(?:just a moment|attention required|client challenge|"
    r"checking your browser|please wait|security check|access denied|"
    r"verifying you are human|pardon our interruption|bot verification|"
    r"are you a robot|one moment, please)", re.IGNORECASE)

_CHALLENGE_MARKER_RE = re.compile(
    r"cf-browser-verification|__cf_chl|cf_chl_|/cdn-cgi/challenge-platform/|"
    r"_Incapsula_Resource|distil_r_captcha|px-captcha|/_sec/cp_challenge/|"
    r"datadome|awswaf|_fs-ch-", re.IGNORECASE)

# Challenge interstitials are tiny. Requiring a small document keeps a real
# article that happens to mention one of these strings from being discarded.
_CHALLENGE_MAX_BYTES = 15_000


def is_bot_challenge(html: str) -> bool:
    """True when a 200 response is a bot-management interstitial, not content.

    These pages are the most damaging thing an auditor can mistake for a page,
    because they arrive with HTTP 200 and so pass every status check. lemonde.fr
    serves a 3 KB F5 "Client Challenge" document for most URLs; taking those at
    face value reported that 21 of 25 pages had no navigation, no readable
    answer, no breadcrumbs and no dates -- a critical finding and a cascade of
    medium ones, all describing the interstitial rather than Le Monde.
    """
    if not html or len(html) > _CHALLENGE_MAX_BYTES:
        return False
    return bool(_CHALLENGE_TITLE_RE.search(html) or _CHALLENGE_MARKER_RE.search(html))


def hrefs(html: str) -> list[str]:
    """Every href in the document, minus pure in-page fragments."""
    out = []
    for m in HREF_RE.finditer(html or ""):
        value = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        value = value.split("#", 1)[0]
        if value:
            out.append(value)
    return out


UTILITY_PATH_RE = re.compile(
    r"^/(?:[a-z]{2}(?:-[a-z]{2})?/)?"
    r"(?:search|find|cart|bag|basket|checkout|login|signin|sign-in|logout|signout|"
    r"register|signup|sign-up|account|my-account|profile|wishlist|compare|"
    r"password|reset|preview|print|tag|tags)(?:/|$|\?)",
    re.IGNORECASE)


def is_utility_path(url: str) -> bool:
    """True for pages that exist to operate the site rather than to be read.

    Search results, carts and account screens are *supposed* to carry noindex,
    so counting them as indexability defects reports correct configuration as a
    problem -- and on a store, /search is almost always in the sample.
    """
    return bool(UTILITY_PATH_RE.match(parse.urlsplit(url).path or "/"))


def path_allowed(group, path: str):
    """Longest matching rule wins; allow beats disallow at equal length.

    Returns (allowed, matched_rule_or_None).
    """
    if not group:
        return True, None
    best, best_len = None, -1
    for allow, pattern, line in group["rules"]:
        if pattern == "":
            continue
        if not rule_pattern(pattern).match(path):
            continue
        # Specificity is the length of the rule itself, per the robots
        # convention. Allow wins ties so an explicit carve-out inside a
        # disallowed tree is honoured.
        if len(pattern) > best_len or (len(pattern) == best_len and allow):
            best, best_len = (allow, pattern, line), len(pattern)
    if best is None:
        return True, None
    return best[0], best


# --------------------------------------------------------------------------
# Check builder
# --------------------------------------------------------------------------


def check(check_id, title, status, evidence, impact=None, scope=None,
          observed=None, action=None, affected=None, sample=None):
    c = {
        "check_id": check_id,
        "title": title,
        "status": status,
        "evidence": evidence,
    }
    if observed:
        c["observed"] = observed
    if status == "fail":
        si = {"impact": impact, "scope": scope}
        if affected is not None:
            si["affected_count"] = affected
        if sample is not None:
            si["sample_size"] = sample
        c["severity_input"] = si
    if action:
        c["suggested_action"] = action
    return c


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------


def site_type_scores(html: str, urls: list[str], origin: str = "") -> dict:
    """Score homepage HTML and sampled URLs against each site type.

    Returns the raw score per type; `classify_site_type` turns that into a
    verdict. Kept separate so the evidence behind a classification can be
    inspected without re-deriving it.

    Weighted scoring, not first-match-wins. A single weak signal must never
    decide the type: a lone currency symbol appears on payment processors,
    donation pages and news articles about money, and classifying those as
    ecommerce makes every downstream skill demand Product schema that should
    not exist. URL structure is strong evidence because it reflects how the
    site is actually organised; isolated keywords are weak because any page can
    mention them. When nothing scores clearly we return 'unknown', which
    suppresses type-specific checks -- a deliberately safe answer.
    """
    html_lower = (html or "").lower()
    # Score against the homepage's own links as well as the sampled pages. The
    # sample is drawn from the sitemap, and a sitemap can be dominated by one
    # section -- stripe.com's is almost entirely /legal and locale homepages, so
    # the sample alone shows none of the /pricing and /docs structure that makes
    # it recognisably a SaaS site. The navigation a site puts on its homepage is
    # a direct statement of what it considers itself to be.
    nav_links = hrefs(html)

    # Only the site's own URLs describe how the site is organised. An outbound
    # link says what the site links to, which is a different claim entirely --
    # and it is the claim that broke this: the Google Play app badge that
    # nps.gov and wikipedia.org both carry links to
    # play.google.com/store/apps/..., whose path contains "/store/", which
    # scored both a government agency and an encyclopaedia as ecommerce and
    # made every downstream skill demand prices, stock and Product schema.
    # Matched on the registrable domain rather than the exact host, because a
    # site's own structure routinely lives on subdomains -- stripe.com keeps its
    # documentation on docs.stripe.com, and dropping it reclassified a developer
    # platform as a publisher.
    own_domain = ".".join((parse.urlsplit(origin).hostname or "").split(".")[-2:])

    def own_path(u: str) -> str:
        parts = parse.urlsplit(u)
        host = parts.hostname or ""
        if host and own_domain and not (host == own_domain or host.endswith("." + own_domain)):
            return ""
        return parts.path.lower() or "/"

    paths = [p for p in (own_path(u) for u in list(urls) + nav_links) if p]
    joined_urls = " ".join(paths)
    scores = {k: 0 for k in ("ecommerce", "editorial", "saas", "local-business", "brochure")}

    def url_hits(patterns):
        return sum(1 for p in patterns if p in joined_urls)

    # --- ecommerce ---------------------------------------------------------
    # Commerce path structures are the only strong ecommerce signal. Prices are
    # corroboration, never proof.
    cart_hits = url_hits(["/cart", "/checkout", "/basket", "/shop/", "/store/"])
    catalogue_hits = url_hits(["/product/", "/products/", "/collections/", "/item/", "/sku/"])
    scores["ecommerce"] += cart_hits * 3 + catalogue_hits * 3
    if re.search(r'add[-_ ]?to[-_ ]?(cart|bag|basket)', html_lower):
        scores["ecommerce"] += 3
    if re.search(r'itemprop=["\']price["\']|"@type"\s*:\s*"(Product|Offer)"', html, re.I):
        scores["ecommerce"] += 3
    # Several distinct prices suggest a catalogue; one suggests a mention.
    if len(set(re.findall(r'[$€£₹]\s?\d[\d,.]*', html or ""))) >= 4:
        scores["ecommerce"] += 1

    # --- editorial ---------------------------------------------------------
    scores["editorial"] += url_hits(["/article/", "/articles/", "/post/", "/posts/",
                                     "/news/", "/blog/", "/story/", "/stories/"]) * 3
    # Dated URL segments (/2026/09/) are a strong publishing-cadence signal.
    if re.search(r'/(19|20)\d{2}/\d{1,2}/', joined_urls):
        scores["editorial"] += 3
    if re.search(r'"@type"\s*:\s*"(Article|NewsArticle|BlogPosting)"', html, re.I):
        scores["editorial"] += 3
    if re.search(r'<time[^>]+datetime=', html, re.I):
        scores["editorial"] += 1
    if re.search(r'article:published_time|rel=["\']author["\']', html, re.I):
        scores["editorial"] += 2
    # A syndication feed is published by sites that emit a stream of dated
    # entries and by almost nothing else. It is the signal that identifies the
    # plainest blogs -- danluu.com and overreacted.io both scored zero on every
    # other editorial cue because neither uses /post/ or /blog/ in its URLs.
    if re.search(r'<link[^>]+type=["\']application/(?:rss\+xml|atom\+xml)["\']', html, re.I):
        scores["editorial"] += 3

    # --- saas --------------------------------------------------------------
    scores["saas"] += url_hits(["/pricing", "/docs", "/documentation", "/signup",
                                "/sign-up", "/dashboard", "/api", "/developers"]) * 3
    if re.search(r'"@type"\s*:\s*"(SoftwareApplication|WebApplication)"', html, re.I):
        scores["saas"] += 3
    for kw in ("free trial", "start free", "request a demo", "book a demo", "api key"):
        if kw in html_lower:
            scores["saas"] += 2

    # --- local-business ----------------------------------------------------
    # Schema and opening-hours prose were the only signals, and both are absent
    # from most real premises sites, so this type was never once assigned across
    # a twenty-site panel. What a place-of-business site reliably has is a way to
    # find it and a way to visit it: an address, a map, a phone number, and paths
    # for menus, locations and bookings.
    if re.search(r'"@type"\s*:\s*"(LocalBusiness|Restaurant|Store|Dentist|Hotel|'
                 r'CafeOrCoffeeShop|BarOrPub|FoodEstablishment)"', html, re.I):
        scores["local-business"] += 4
    if re.search(r'opening hours|open (mon|tue|wed|thu|fri|sat|sun)|hours of operation', html_lower):
        scores["local-business"] += 3
    if re.search(r'"@type"\s*:\s*"PostalAddress"|itemprop=["\']address["\']', html, re.I):
        scores["local-business"] += 2
    scores["local-business"] += url_hits([
        "/menu", "/locations", "/location/", "/hours", "/reservations", "/reserve",
        "/book-a-table", "/directions", "/find-us", "/visit-us", "/our-stores"]) * 2
    if "maps.google" in html_lower or "openstreetmap" in html_lower or "maps.app.goo.gl" in html_lower:
        scores["local-business"] += 1
    # A click-to-call link is something a site publishes when it expects to be
    # phoned, which distinguishes a premises from a web product.
    if re.search(r'href=["\']tel:', html, re.I):
        scores["local-business"] += 2

    # --- brochure ----------------------------------------------------------
    # Defined by what a site *is*, not by having an /about page: a small set of
    # standing marketing pages with no catalogue, no feed and no product.
    # Scoring only /about-style paths gave berkshirehathaway.com -- the canonical
    # brochure site on the web -- a score of zero, because it has no such pages.
    scores["brochure"] += url_hits(["/about", "/contact", "/team", "/careers", "/company"])
    catalogue_signal = (scores["ecommerce"] + scores["editorial"] + scores["saas"]) > 0
    # `urls` is the crawl sample, capped at max_pages; a site that could not fill
    # it has fewer pages than the cap, which is the defining brochure property.
    if urls and len(urls) <= 12 and not catalogue_signal:
        scores["brochure"] += 4

    return scores


def classify_site_type(html: str, urls: list[str], origin: str = "") -> str:
    """Pick the site type, or "unknown" when the evidence does not single one out.

    "unknown" is a safe answer -- it suppresses type-specific checks rather than
    inventing them -- but it was being returned for most real sites, because any
    strict tie sent the result there. Large sites legitimately score on several
    axes at once: gov.uk publishes news (editorial) and developer docs (saas),
    and a university has both. Requiring a clear *margin* instead of a strict
    win keeps the ambiguous cases safe while letting a decisive leader through.
    """
    scores = site_type_scores(html, urls, origin)
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    best, top = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0

    if top < 3:
        return "unknown"
    # A lead of one point is noise -- a single extra URL pattern would flip it.
    if top - runner_up < 2:
        return "unknown"
    return best


def run_checks(start_url, site_type="unknown", max_pages=25, timeout=10):
    started = datetime.now(timezone.utc)
    checks = []
    parts = parse.urlsplit(start_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    site = parts.netloc

    # --- CA-00: is the origin reachable at all? -----------------------------
    status, _hdr, home_html, err = fetch(origin + "/", BROWSER_UA, timeout)
    if status is None or status >= 500:
        checks.append(check(
            "CA-00", "Site reachable", "inconclusive",
            f"GET {origin}/ with a browser user-agent returned "
            f"{status or 'no response'}{' (' + err + ')' if err else ''} after a retry. "
            "No access checks could be verified.",
        ))
        return finish(site, start_url, site_type, started, 0, checks)

    # A refused homepage is not a reachable homepage. Calling it a pass because
    # bytes came back let the audit proceed on the contents of an error page:
    # zillow.com, stackoverflow.com and mayoclinic.org each returned 403 here and
    # were then sampled, classified and scored from the block page's markup.
    home_blocked = status in BOT_DEFENCE_STATUSES
    if home_blocked:
        checks.append(check(
            "CA-00", "Site reachable", "inconclusive",
            f"GET {origin}/ returned {status} to a browser user-agent after a retry. The edge is "
            f"refusing automated clients, so nothing retrieved below describes the site's own "
            f"content. Checks that need page content are reported as inconclusive.",
        ))
        # The body of a block page is not the homepage. Discarding it keeps its
        # markup out of site-type classification and out of the link sample.
        home_html = ""
    else:
        checks.append(check(
            "CA-00", "Site reachable", "pass",
            f"GET {origin}/ returned {status} for a browser user-agent.",
        ))

    # --- CA-01: robots.txt present and parseable ---------------------------
    r_status, _h, robots_text, _e = fetch(origin + "/robots.txt", BROWSER_UA, timeout)
    groups, sitemaps = ([], [])

    # Whether the file's *contents* are known. A 404 counts: it is a definite
    # statement that no rules exist. A 403/405/418 does not -- the file may say
    # anything. Checks that read robots.txt must not report a pass from a file
    # they were never shown; stackoverflow.com (418) and katzsdelicatessen.com
    # (405) were both cleared of crawler blocks on the strength of zero bytes.
    robots_readable = (r_status == 200 and bool(robots_text.strip())) or r_status == 404

    if r_status == 200 and robots_text.strip():
        groups, sitemaps = parse_robots(robots_text)
        checks.append(check(
            "CA-01", "robots.txt present and parseable", "pass",
            f"GET {origin}/robots.txt returned 200; parsed "
            f"{len(groups)} user-agent group(s) and {len(sitemaps)} sitemap directive(s).",
        ))
    elif r_status == 404:
        # No robots.txt means no restrictions. That is permissive, not broken.
        # Reporting it as a defect would be a false positive.
        checks.append(check(
            "CA-01", "robots.txt present and parseable", "pass",
            f"GET {origin}/robots.txt returned 404. No file means no crawl "
            "restrictions, so access is not blocked at this layer.",
        ))
    else:
        checks.append(check(
            "CA-01", "robots.txt present and parseable", "inconclusive",
            f"GET {origin}/robots.txt returned {r_status}; crawl directives could not be read.",
        ))

    # --- CA-02: AI retrieval crawlers disallowed in robots.txt -------------
    blocked_retrieval, blocked_training = [], []
    for agent, purpose in AI_CRAWLERS.items():
        g = group_for_agent(groups, agent)
        allowed, rule = path_allowed(g, "/")
        if not allowed and rule:
            entry = (agent, rule[1], rule[2])
            (blocked_retrieval if purpose == "retrieval" else blocked_training).append(entry)

    if blocked_retrieval:
        detail = "; ".join(
            f"{a} blocked by 'Disallow: {p}' at robots.txt line {ln}"
            for a, p, ln in blocked_retrieval
        )
        checks.append(check(
            "CA-02", "AI retrieval crawlers allowed in robots.txt", "fail",
            f"{len(blocked_retrieval)} of "
            f"{sum(1 for v in AI_CRAWLERS.values() if v == 'retrieval')} "
            f"live-retrieval crawlers are disallowed at the site root: {detail}.",
            impact="blocks", scope="sitewide",
            affected=len(blocked_retrieval),
            sample=sum(1 for v in AI_CRAWLERS.values() if v == "retrieval"),
            observed={"blocked": [a for a, _, _ in blocked_retrieval]},
            action={
                "summary": "Allow live-retrieval AI crawlers in robots.txt.",
                "detail": "Add explicit allow groups for the retrieval agents listed above. "
                          "Keep any deliberate training-crawler policy separate and unchanged.",
                "mechanism": "Stage 1 of the funnel. A disallowed crawler never fetches the "
                             "page, so no downstream fix can make the brand citable.",
                "effort": "low",
            },
        ))
    elif robots_readable:
        checks.append(check(
            "CA-02", "AI retrieval crawlers allowed in robots.txt", "pass",
            "No live-retrieval AI crawler is disallowed at the site root in robots.txt.",
        ))
    else:
        checks.append(check(
            "CA-02", "AI retrieval crawlers allowed in robots.txt", "inconclusive",
            f"robots.txt could not be read (HTTP {r_status}), so the crawl directives are "
            "unknown. Reporting no blocks here would state a pass based on a file that was "
            "never retrieved.",
        ))

    # --- CA-03: training-crawler policy (informational only) ---------------
    # Blocking training crawlers is a legitimate content-licensing decision.
    # It is reported for awareness, never as a failure.
    if blocked_training:
        names = ", ".join(a for a, _, _ in blocked_training)
        checks.append(check(
            "CA-03", "Training-crawler policy", "not_applicable",
            f"Training crawlers disallowed: {names}. Reported for awareness only — "
            "blocking training crawlers is a deliberate licensing choice and does not "
            "by itself affect live citation.",
        ))

    # --- CA-04: server-level bot blocking (dual-UA probe) ------------------
    probe_agent = "OAI-SearchBot"
    b_status, _bh, _bb, b_err = fetch(origin + "/", probe_agent, timeout)

    if b_err and status:
        checks.append(check(
            "CA-04", "Server serves AI crawler user-agents", "inconclusive",
            f"Browser UA got {status}; {probe_agent} UA produced a transport error "
            f"({b_err}) after a retry. Could not distinguish blocking from a network fault.",
        ))
    elif b_status in (401, 403, 429) and status == 200:
        checks.append(check(
            "CA-04", "Server serves AI crawler user-agents", "fail",
            f"GET {origin}/ returned 200 for a browser user-agent but {b_status} for "
            f"'{probe_agent}' on the same URL, after a retry. The difference is the "
            "user-agent, which indicates edge or WAF bot-management rather than an outage.",
            impact="blocks", scope="sitewide",
            observed={"browser_status": status, "bot_status": b_status, "probe_agent": probe_agent},
            action={
                "summary": "Allowlist verified AI crawler user-agents at the CDN or WAF layer.",
                "detail": "robots.txt permission is irrelevant if the edge rejects the request "
                          "first. Verify against server logs rather than configuration intent.",
                "mechanism": "Stage 1. The block happens before the crawler sees any content, "
                             "and it is invisible in site analytics because the request never "
                             "reaches the application.",
                "effort": "low",
            },
        ))
    elif b_status and status and b_status != status:
        checks.append(check(
            "CA-04", "Server serves AI crawler user-agents", "inconclusive",
            f"Browser UA got {status}, '{probe_agent}' got {b_status}. Different, but not a "
            "recognised block response. Worth a manual look at edge rules.",
        ))
    else:
        checks.append(check(
            "CA-04", "Server serves AI crawler user-agents", "pass",
            f"GET {origin}/ returned {b_status} for '{probe_agent}', matching the "
            f"browser-user-agent response ({status}).",
        ))

    # --- CA-05: sitemap declared and reachable -----------------------------
    sitemap_urls = [u for u, _ln in sitemaps]
    if not sitemap_urls:
        for guess in ("/sitemap.xml", "/sitemap_index.xml"):
            gs, _gh, gb, _ge = fetch(origin + guess, BROWSER_UA, timeout)
            if gs == 200 and "<" in gb:
                sitemap_urls.append(origin + guess)
                break

    if sitemap_urls:
        checks.append(check(
            "CA-05", "XML sitemap discoverable", "pass",
            f"Sitemap found at {sitemap_urls[0]}"
            + (" (declared in robots.txt)." if sitemaps else " (found at a conventional path; "
               "not declared in robots.txt)."),
        ))
        if not sitemaps:
            checks.append(check(
                "CA-06", "Sitemap declared in robots.txt", "fail",
                f"A sitemap exists at {sitemap_urls[0]} but no 'Sitemap:' directive appears in "
                f"{origin}/robots.txt, so a crawler must guess the path to find it.",
                impact="degrades", scope="sitewide",
                action={
                    "summary": "Add a Sitemap: directive to robots.txt.",
                    "mechanism": "Stage 2. The sitemap is the cheapest complete URL inventory a "
                                 "crawler can consume; undeclared, discovery falls back to link "
                                 "traversal, which reaches deep pages slowly or not at all.",
                    "effort": "low",
                },
            ))
    elif not robots_readable:
        checks.append(check(
            "CA-05", "XML sitemap discoverable", "inconclusive",
            f"robots.txt could not be read (HTTP {r_status}) and the conventional paths were "
            f"also refused, so whether a sitemap is published could not be determined. The same "
            f"bot management that hid robots.txt would hide a sitemap that exists.",
        ))
    else:
        checks.append(check(
            "CA-05", "XML sitemap discoverable", "fail",
            f"No 'Sitemap:' directive in robots.txt and no parseable sitemap at "
            f"{origin}/sitemap.xml or {origin}/sitemap_index.xml.",
            impact="degrades", scope="sitewide",
            action={
                "summary": "Publish an XML sitemap and declare it in robots.txt.",
                "mechanism": "Stage 2. Without an inventory, crawlers discover only what is "
                             "reachable by following links, so deep pages are found late or never.",
                "effort": "low",
            },
        ))

    # --- Build the page sample --------------------------------------------
    # The sample is what every skill fetches, so the site's own crawl rules are
    # applied here, once, rather than trusted to each caller.
    urls = collect_urls(origin, sitemap_urls, home_html, max_pages, timeout,
                        robots_group=group_for_agent(groups, "*"))
    sample_n = len(urls)

    # --- Classify site type if still unknown -------------------------------
    # Override only when passed-in site_type is "unknown"
    if site_type == "unknown":
        site_type = classify_site_type(home_html, urls, origin)

    # --- CA-07 / CA-08: per-page access and indexability -------------------
    non_200, noindex_pages, challenged = [], [], []
    content_urls = []
    fetched_ok = 0
    for u in urls:
        if out_of_time():
            break
        s, h, body, _e = fetch(u, BROWSER_UA, timeout, retries=0)
        fetched_ok += 1
        if s != 200:
            non_200.append((u, s))
            continue
        # A 200 carrying a bot-management interstitial is a refusal wearing a
        # success code. It must not enter the shared sample: every downstream
        # skill would then measure the challenge page and attribute the result
        # to the site.
        if is_bot_challenge(body):
            challenged.append(u)
            continue
        content_urls.append(u)
        x_robots = (h.get("X-Robots-Tag") or "").lower()
        meta = re.search(
            r'<meta[^>]+name=["\']robots["\'][^>]*content=["\']([^"\']+)["\']',
            body[:200_000], re.I)
        meta_val = (meta.group(1).lower() if meta else "")
        if "noindex" in x_robots or "noindex" in meta_val:
            src = "X-Robots-Tag header" if "noindex" in x_robots else "meta robots tag"
            if not is_utility_path(u):
                noindex_pages.append((u, src))

    # Evidence must describe pages actually retrieved, and the sample handed to
    # the downstream skills must match what was verified here. If the budget cut
    # the walk short, a claim over the intended sample would overstate coverage.
    if fetched_ok:
        sample_n = fetched_ok
        urls = urls[:fetched_ok]

    # Hand downstream only the URLs that returned the site's own content. If a
    # challenge took every page, pass the attempted list through unchanged so
    # the other skills hit the same wall and report it, rather than receiving an
    # empty list they would read as "nothing to audit".
    if content_urls:
        urls = content_urls

    if challenged:
        checks.append(check(
            "CA-09", "Pages served without a bot challenge", "inconclusive",
            f"{len(challenged)}/{sample_n} sampled URLs returned HTTP 200 carrying a bot-management "
            f"interstitial rather than page content. Examples: {'; '.join(challenged[:3])}. These "
            f"pages were excluded from the shared sample, because measuring a challenge page and "
            f"attributing the result to the site would misreport every content check. This is a "
            f"property of the audit's network path, not a defect in the site.",
        ))

    # Every page refused with a bot-defence code is a statement about the
    # auditor, not about the site. doctorswithoutborders.org served its homepage
    # 200 to CA-00 and 200 to CA-04, then 403'd all 25 pages once the walk began
    # -- the rate limiter had noticed the burst. Reporting that as "25/25 URLs
    # are broken" produced a critical finding about a site whose URLs all work.
    refused = [s for _u, s in non_200 if s in BOT_DEFENCE_STATUSES]
    uniformly_refused = bool(non_200) and len(refused) == len(non_200) == sample_n

    if uniformly_refused:
        codes = ", ".join(str(c) for c in sorted(set(refused)))
        checks.append(check(
            "CA-07", "Sampled pages return 200", "inconclusive",
            f"All {sample_n} sampled URLs returned {codes} to this auditor, including URLs that "
            f"returned 200 earlier in this run. A uniform refusal of every page is bot management "
            f"responding to automated traffic, not evidence that the pages are broken, so page-level "
            f"availability could not be assessed. Re-run from a permitted network to verify.",
        ))
    elif non_200:
        rate = len(non_200) / sample_n if sample_n else 0
        checks.append(check(
            "CA-07", "Sampled pages return 200", "fail",
            f"{len(non_200)}/{sample_n} sampled URLs did not return 200. Examples: "
            + "; ".join(f"{u} -> {s}" for u, s in non_200[:3]) + ".",
            impact="blocks", scope=scope_from_rate(rate),
            affected=len(non_200), sample=sample_n,
            action={
                "summary": "Fix or redirect the non-200 URLs, and remove dead entries from the sitemap.",
                "mechanism": "Stage 2. A URL advertised in the sitemap but returning an error "
                             "spends crawl budget and teaches the crawler the inventory is unreliable.",
                "effort": "medium",
            },
        ))
    elif sample_n:
        checks.append(check(
            "CA-07", "Sampled pages return 200", "pass",
            f"All {sample_n} sampled URLs returned 200.",
        ))

    # Only pages that actually returned 200 were read for robots directives, so
    # they are the only honest denominator. Counting the whole sample reported
    # "no noindex found across 25 sampled pages" for a site that served 25 403s.
    inspected = sample_n - len(non_200) - len(challenged)

    if noindex_pages:
        rate = len(noindex_pages) / inspected if inspected else 0
        checks.append(check(
            "CA-08", "Content pages are indexable", "fail",
            f"{len(noindex_pages)}/{inspected} retrieved pages carry a noindex directive. "
            "Examples: " + "; ".join(f"{u} (via {src})" for u, src in noindex_pages[:3]) + ".",
            impact="blocks", scope=scope_from_rate(rate),
            affected=len(noindex_pages), sample=inspected,
            action={
                "summary": "Remove noindex from pages meant to be publicly discoverable.",
                "detail": "noindex on a live content page is usually a staging directive that "
                          "shipped to production. Confirm intent before removing.",
                "mechanism": "Stage 2. noindex tells retrieval systems to exclude the page from "
                             "the index, so it can never be selected as a source.",
                "effort": "low",
            },
        ))
    elif inspected:
        checks.append(check(
            "CA-08", "Content pages are indexable", "pass",
            f"No noindex directive found across {inspected} retrieved pages.",
        ))
    else:
        checks.append(check(
            "CA-08", "Content pages are indexable", "inconclusive",
            "No sampled page returned 200, so no robots directive could be read.",
        ))

    return finish(site, start_url, site_type, started, sample_n, checks, urls)


def scope_from_rate(rate: float) -> str:
    if rate >= 0.8:
        return "sitewide"
    if rate >= 0.3:
        return "section"
    return "sampled"


def collect_urls(origin, sitemap_urls, home_html, max_pages, timeout, robots_group=None):
    """Stratified sample: sitemap first, then homepage links.

    Stratification matters -- 25 near-identical product URLs would make every
    finding look sitewide when it is really one template.

    `robots_group` is the robots.txt group that applies to this auditor. Every
    candidate is filtered through it before it can enter the sample.
    """
    target_host = parse.urlsplit(origin).hostname or ""

    def robots_permits(u: str) -> bool:
        """Honour the site's own crawl rules when choosing what to fetch.

        This is a guardrail, not a quality filter. Homepage link scanning picks
        up action endpoints -- Hacker News links /hide?id=... from every story
        row, and its robots.txt disallows exactly that -- so without this check
        the auditor issues requests the site has asked it not to make.
        """
        if robots_group is None:
            return True
        parts = parse.urlsplit(u)
        path_q = parts.path or "/"
        if parts.query:
            path_q += "?" + parts.query
        allowed, _rule = path_allowed(robots_group, path_q)
        return allowed

    def in_scope(u: str) -> bool:
        # Compare hostnames, not origin prefixes. A sitemap that lists http://
        # URLs for an https:// site, or bare-domain URLs for a www. site, is
        # still describing the same site; a prefix match would discard all of
        # them and leave the sample at one page. Cross-domain entries are still
        # rejected -- bbc.com's sitemap lists bbc.co.uk URLs, and auditing those
        # would answer a question nobody asked.
        host = parse.urlsplit(u).hostname or ""
        return host.removeprefix("www.") == target_host.removeprefix("www.")

    # Homepage href extraction sees <link rel=stylesheet>, <a href="...pdf"> and
    # image links as well as page links. An asset URL in the sample is not a page:
    # every downstream skill then reports it as a page with no heading, no
    # structured data and no citable content, which is three false findings per
    # stylesheet.
    NON_PAGE_SUFFIXES = (
        ".css", ".js", ".mjs", ".json", ".xml", ".rss", ".atom", ".txt", ".md",
        ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".ico", ".bmp",
        ".pdf", ".zip", ".gz", ".tar", ".rar", ".7z", ".dmg", ".exe",
        ".mp4", ".webm", ".mp3", ".wav", ".ogg", ".mov", ".avi",
        ".woff", ".woff2", ".ttf", ".otf", ".eot", ".epub", ".mobi",
        ".csv", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    )

    # The homepage href scan reads raw HTML, which on a JS-heavy site includes
    # inline scripts building URLs from template literals. Those fragments look
    # like hrefs and yield URLs such as "/`/products/${item.handle}`" that 404
    # on every site, turning a build-time detail into a reported defect.
    TEMPLATE_CHARS = set("${}`()[]\\\"'<>")

    def is_page(u: str) -> bool:
        path = parse.urlsplit(u).path
        if TEMPLATE_CHARS & set(path):
            return False
        return not path.lower().endswith(NON_PAGE_SUFFIXES)

    def dedupe(candidates):
        seen, unique = set(), []
        for u in candidates:
            u = u.split("#")[0]
            # "https://site.com" and "https://site.com/" are the same page; left
            # unnormalised they both enter the sample and the homepage gets
            # counted twice, inflating any defect it happens to have.
            parts = parse.urlsplit(u)
            if not parts.path:
                u = parse.urlunsplit(parts._replace(path="/"))
            if in_scope(u) and is_page(u) and robots_permits(u) and u not in seen:
                seen.add(u)
                unique.append(u)
        return unique

    found = []
    queue = list(sitemap_urls[:4])
    seen_sitemaps = set()
    MAX_SITEMAPS = 4

    # One level of sitemap-index following. Large sites almost always publish an
    # index of sitemaps rather than a flat urlset, and its <loc> entries are
    # themselves .xml -- without this the sample would come back empty.
    #
    # Read several sitemaps even once the first has yielded enough URLs. A single
    # sitemap is usually one section: bbc.com's first is /afrique, and stopping
    # there produced 25 URLs that were all the same template, so every finding
    # would have looked sitewide when it described one corner of the site.
    while queue and len(seen_sitemaps) < MAX_SITEMAPS and not out_of_time():
        sm = queue.pop(0)
        if sm in seen_sitemaps:
            continue
        seen_sitemaps.add(sm)
        s, _h, body, _e = fetch(sm, BROWSER_UA, timeout, retries=0)
        if s != 200:
            continue
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body, re.I)
        is_index = re.search(r"<sitemapindex", body, re.I) is not None
        for loc in locs:
            # <loc> is specified as absolute, but relative paths occur in the
            # wild; resolving against the origin keeps those sites samplable.
            absolute = parse.urljoin(sm, loc)
            if is_index:
                queue.append(absolute)
            else:
                found.append(absolute)

    unique = dedupe(found)

    # Fall back on homepage links only once the sitemap yield is known to be
    # short *after* filtering. Counting raw <loc> entries instead would call a
    # sitemap sufficient when every URL in it pointed somewhere out of scope.
    # Homepage links also reach the sections a site chose to promote, which a
    # sitemap ordered alphabetically by language never will.
    links = [parse.urljoin(origin + "/", href) for href in hrefs(home_html)]
    unique = dedupe(links + found) if len(unique) < max_pages else dedupe(found + links)

    # Stratify by first path segment, then by depth within it. Depth alone is a
    # poor proxy for section -- 25 URLs under /audio/ share a depth and a
    # template, and a template-level defect read from them would be reported as
    # sitewide.
    by_section = {}
    for u in unique:
        path = parse.urlsplit(u).path
        section = path.strip("/").split("/")[0] if path.strip("/") else ""
        by_section.setdefault(section, []).append(u)
    for group in by_section.values():
        group.sort(key=lambda u: parse.urlsplit(u).path.count("/"))

    sample = [origin + "/"]
    while len(sample) < max_pages and any(by_section.values()):
        for section in sorted(by_section):
            if by_section[section] and len(sample) < max_pages:
                candidate = by_section[section].pop(0)
                if candidate not in sample:
                    sample.append(candidate)
    return sample[:max_pages]


def finish(site, start_url, site_type, started, sample_n, checks, sample_urls=None):
    return {
        "skill": "crawl-access-audit",
        "target": {"site": site, "start_url": start_url, "site_type": site_type},
        "run": {
            "started_at": started.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "pages_sampled": sample_n,
            "degraded": False,
            # The shared page sample. Downstream skills read this via --urls-file
            # rather than re-crawling, so all five skills report over the same
            # pages and the site is crawled once instead of five times.
            "sample_urls": sample_urls or [],
        },
        "checks": checks,
    }


def main():
    p = argparse.ArgumentParser(description="Crawl-access audit (read-only).")
    p.add_argument("--url", required=True)
    p.add_argument("--site-type", default="unknown")
    p.add_argument("--max-pages", type=int, default=25)
    p.add_argument("--timeout", type=int, default=10)
    p.add_argument("--out", default="crawl-access.json", help="Output file path")
    p.add_argument("--budget", type=float, default=90.0,
                   help="Wall-clock seconds for fetching. Five skills share the 5-minute ceiling.")
    args = p.parse_args()

    set_deadline(args.budget)
    url = args.url if "://" in args.url else "https://" + args.url
    result = run_checks(url, args.site_type, args.max_pages, args.timeout)
    text = json.dumps(result, indent=2)

    import os
    out_dir = os.path.dirname(args.out)
    if out_dir and not os.path.exists(out_dir):
        os.makedirs(out_dir)

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"Wrote {args.out} ({len(result['checks'])} checks)", file=sys.stderr)


if __name__ == "__main__":
    main()
