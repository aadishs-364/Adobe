#!/usr/bin/env python3
"""
freshness-corroboration-audit: detect why outdated or contradictory facts survive
into AI answers.

Stdlib only, read-only, GET/HEAD only. Emits the shared check-output contract
(schemas/check-output.schema.json) on stdout or to --out.

Design notes:
  * Age alone is not staleness - only flag where content class expires.
  * Contradiction requires both values quoted with URLs.
  * Discontinued != out of stock; need corroborating signals.
  * Never speculate about off-site sources not fetched.
  * The counterintuitive fix: retain discontinued pages, stamp them, point to replacement.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from urllib import parse, request

# Content classes that expire (not evergreen)
EXPIRING_CONTENT = [
    'price', 'pricing', 'availability', 'stock', 'product', 'lineup',
    'personnel', 'contact', 'phone', 'email', 'address', 'team', 'staff'
]


# The same identity crawl-access uses to build the shared sample. Keeping one
# user-agent across all five skills is not cosmetic: the sample is validated
# with one UA and then re-fetched by each skill, so a different UA here means
# the pages that were checked are not the pages that get measured. lemonde.fr
# served 353 KB of content to the browser string and a 3 KB bot challenge to the
# audit string, which is why 21 of its 25 "pages" looked empty. The honest
# suffix is retained so the traffic remains attributable and the request is
# never disguised.
AUDIT_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
            " (+brand-ai-readiness-audit; read-only diagnostic)")


# Markers left by common bot-management vendors on their challenge pages. Such a
# page arrives with HTTP 200, so it passes every status check, and its contents
# then get measured and attributed to the site. lemonde.fr serves a 3 KB F5
# "Client Challenge" document for most URLs; auditing those reported that 21 of
# 25 pages had no navigation, no readable answer and no dates.
_CHALLENGE_TITLE_RE = re.compile(
    r"<title[^>]*>\s*(?:just a moment|attention required|client challenge|"
    r"checking your browser|please wait|security check|access denied|"
    r"verifying you are human|pardon our interruption|bot verification|"
    r"are you a robot|one moment, please)", re.IGNORECASE)

_CHALLENGE_MARKER_RE = re.compile(
    r"cf-browser-verification|__cf_chl|cf_chl_|/cdn-cgi/challenge-platform/|"
    r"_Incapsula_Resource|distil_r_captcha|px-captcha|/_sec/cp_challenge/|"
    r"datadome|awswaf|_fs-ch-", re.IGNORECASE)


def is_bot_challenge(html: str) -> bool:
    """True when a 200 response is a bot-management interstitial, not content.

    The size ceiling keeps a real article that happens to mention one of these
    strings from being discarded; interstitials are only a few kilobytes.
    """
    if not html or len(html) > 15_000:
        return False
    return bool(_CHALLENGE_TITLE_RE.search(html) or _CHALLENGE_MARKER_RE.search(html))


# Wall-clock budget. urlopen's timeout is per-socket, so a slow site with a
# large sample can overrun the marketplace's 5-minute ceiling even though no
# single request misbehaved. When the deadline passes we stop fetching and
# report over the pages actually retrieved -- degraded coverage, honestly
# counted, rather than a run that blows the budget.
_DEADLINE = None
_CACHE: dict = {}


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


def fetch_html(url: str, timeout: int) -> tuple[str | None, dict | None, str | None]:
    """Fetch HTML. Memoized -- this skill walks the sample more than once, and
    without the cache each pass would re-fetch every page."""
    if url in _CACHE:
        return _CACHE[url]
    if out_of_time():
        return None, None, "budget exhausted before fetch"
    timeout = clamp_timeout(timeout)
    result = _fetch_html_uncached(url, timeout)
    _CACHE[url] = result
    return result


def _fetch_html_uncached(url: str, timeout: int) -> tuple[str | None, dict | None, str | None]:
    """Fetch HTML. Returns (html, headers, error)."""
    try:
        req = request.Request(url, headers={
            'User-Agent': AUDIT_UA
        })
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or 'utf-8'
            html = raw.decode(charset, errors='replace')
            if is_bot_challenge(html):
                return None, dict(resp.headers), 'bot-management interstitial returned instead of page content'
            return html, dict(resp.headers), None
    except Exception as e:
        return None, None, f"{type(e).__name__}: {e}"


def extract_date_from_jsonld(html: str) -> tuple[str | None, str | None]:
    """Extract datePublished and dateModified from JSON-LD."""
    jsonld_blocks = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', 
                               html, re.IGNORECASE | re.DOTALL)
    
    date_published = None
    date_modified = None
    
    for block in jsonld_blocks:
        try:
            data = json.loads(block.strip())
            if isinstance(data, dict):
                if 'datePublished' in data and not date_published:
                    date_published = data['datePublished']
                if 'dateModified' in data and not date_modified:
                    date_modified = data['dateModified']
        except (json.JSONDecodeError, Exception):
            pass
    
    return date_published, date_modified


def extract_visible_dates(html: str) -> list[str]:
    """Extract visible date strings from HTML content."""
    # Remove script/style tags
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
    
    dates = []
    
    # Look for common date patterns
    date_patterns = [
        r'\b\d{4}-\d{2}-\d{2}\b',  # ISO format
        r'\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2},? \d{4}\b',  # Month DD, YYYY
        r'\b\d{1,2}/\d{1,2}/\d{4}\b',  # MM/DD/YYYY
        r'\bUpdated:?\s*[^<]{10,30}\b',  # "Updated: ..."
        r'\bLast modified:?\s*[^<]{10,30}\b',  # "Last modified: ..."
    ]
    
    for pattern in date_patterns:
        matches = re.findall(pattern, clean, re.IGNORECASE)
        dates.extend(matches)
    
    return dates[:5]  # Limit to first 5


def is_expiring_content(url: str, html: str) -> bool:
    """Check if this URL/content is the kind that expires."""
    url_lower = url.lower()
    html_lower = html.lower()
    
    for keyword in EXPIRING_CONTENT:
        if keyword in url_lower or keyword in html_lower:
            return True
    
    return False


def extract_price(html: str) -> str | None:
    """Extract price from HTML."""
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    
    currency_pattern = r'([\$£€¥₹]\s*\d+(?:[.,]\d+)?)'
    match = re.search(currency_pattern, clean)
    if match:
        return match.group(1).strip()
    
    return None


_HEAD_TAG_RE = re.compile(r'<(?:meta|link)\b[^>]*>', re.IGNORECASE)
_ATTR_RE = re.compile(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')


def tag_value(html: str, key_attr: str, key_value: str, want: str = 'content') -> str | None:
    """Read `want` off the first meta/link tag whose key_attr equals key_value.

    Isolates the tag first, then reads its attributes. Matching the key and the
    value in a single pattern requires allowing both attribute orders, and that
    alternation combined with a lazy value group backtracks catastrophically on
    real pages -- one large homepage took over nine minutes. This is linear, and
    it handles arbitrary attribute order for free.
    """
    for tag in _HEAD_TAG_RE.findall(html):
        attrs = {}
        for name, dq, sq in _ATTR_RE.findall(tag):
            attrs[name.lower()] = dq if dq else sq
        if attrs.get(key_attr, '').lower() == key_value and want in attrs:
            return attrs[want]
    return None


FACTS_PAGE_PATHS = ('/about', '/about-us', '/aboutus', '/company', '/who-we-are',
                    '/our-story', '/brand', '/press', '/newsroom', '/faq', '/info')

def _facts_page_candidates(origin: str, timeout: int) -> list[str]:
    """Candidate facts-page URLs, taken from the homepage's own links first.

    Guessing conventional paths only finds a facts page that lives at one. Sites
    routinely file theirs elsewhere -- gov.uk publishes it at /help/about-govuk --
    and reporting "no canonical facts page" at high severity for a site that has
    one is the kind of confident wrong answer that discredits the whole report.
    The site's own navigation is the authority on where its pages are, so it is
    consulted before falling back to the conventional list.
    """
    candidates = []
    try:
        req = request.Request(origin + '/', headers={'User-Agent': AUDIT_UA})
        with request.urlopen(req, timeout=clamp_timeout(timeout)) as resp:
            charset = resp.headers.get_content_charset() or 'utf-8'
            home = resp.read(600_000).decode(charset, errors='replace')
    except Exception:
        home = ''

    for m in re.finditer(r'''href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s">]+))''',
                         home, re.IGNORECASE):
        href = (m.group(1) or m.group(2) or m.group(3) or '').split('#')[0].strip()
        if not href:
            continue
        absolute = parse.urljoin(origin + '/', href)
        if parse.urlsplit(absolute).netloc != parse.urlsplit(origin).netloc:
            continue
        # Match on the path, which is stable across languages far more often
        # than link text: /a-propos, /sobre-nosotros and /ueber-uns all differ,
        # but "about"/"company"/"quienes" appear in the URL a site chose.
        if re.search(r'/(?:about|a-propos|apropos|ueber-uns|chi-siamo|sobre|'
                     r'quienes|company|who-we-are|our-story|overview)',
                     parse.urlsplit(absolute).path, re.IGNORECASE):
            if absolute not in candidates:
                candidates.append(absolute)

    return candidates[:6] + [origin + p for p in FACTS_PAGE_PATHS]


def probe_facts_page(start_url: str, brand_name: str, timeout: int):
    """Ask the site whether it has an about-style page.

    Returns (found, url_or_None). A page counts only if it returns 200 and
    carries enough prose to quote -- a redirect to the homepage or a stub does
    not give an assistant anything to cite.
    """
    parts = parse.urlsplit(start_url)
    origin = f'{parts.scheme}://{parts.netloc}'
    for candidate in _facts_page_candidates(origin, timeout):
        if out_of_time():
            break
        try:
            req = request.Request(candidate, headers={'User-Agent': AUDIT_UA})
            with request.urlopen(req, timeout=clamp_timeout(timeout)) as resp:
                if resp.status != 200:
                    continue
                # A site that redirects /about to / has no about page, it has a
                # homepage -- and urlopen follows the redirect silently, so the
                # 200 alone would be misread as a hit.
                if parse.urlsplit(resp.geturl()).path.rstrip('/') == '':
                    continue
                charset = resp.headers.get_content_charset() or 'utf-8'
                html = resp.read().decode(charset, errors='replace')
        except Exception:
            continue
        if len(html) < 1500:
            continue
        if brand_name and brand_name.split()[0].lower() not in html.lower():
            continue
        return True, candidate
    return False, None


def brand_name_variants(names: list[str]) -> set[str]:
    """Reduce site names to genuinely competing brand identities.

    Names that all begin with the same brand token are sub-brands or localised
    service names, not an inconsistency: bbc.com reports fifteen og:site_name
    values ("BBC News Gahuza", "BBC News Bangla", ...) that every reader and every
    retrieval system resolves to one entity. Treating those as fifteen competing
    identities flags correct multilingual publishing as a defect.
    """
    roots = set()
    for name in names:
        cleaned = name.strip()
        if not cleaned:
            continue
        # The leading token carries the identity; qualifiers follow it.
        roots.add(cleaned.split()[0].strip('-|,:').lower())
    return roots


def subject_key(html: str, url: str) -> str:
    """Identify what resource a page claims to describe.

    The canonical link is the site's own statement that two URLs are the same
    resource, which is exactly the grouping a contradiction check needs. Without
    one, the page is only comparable with itself, so the normalised URL is used
    and no cross-page comparison can fire.
    """
    canonical = tag_value(html, 'rel', 'canonical', 'href')
    key = (canonical or url).split('#')[0].split('?')[0]
    return key.rstrip('/') or key


def extract_brand_name(html: str) -> str | None:
    """Extract brand/company name from page."""
    # Try og:site_name first
    site_name = tag_value(html, 'property', 'og:site_name')
    if site_name:
        return site_name.strip()

    # Try to find in JSON-LD Organization
    jsonld_blocks = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', 
                               html, re.IGNORECASE | re.DOTALL)
    
    for block in jsonld_blocks:
        try:
            data = json.loads(block.strip())
            name = _find_org_name(data)
            if name:
                return name
        except (json.JSONDecodeError, Exception):
            pass
    
    return None


def _find_org_name(data: dict | list) -> str | None:
    """Recursively find Organization name in JSON-LD."""
    if isinstance(data, dict):
        if data.get('@type') == 'Organization' and 'name' in data:
            return data['name']
        for value in data.values():
            result = _find_org_name(value)
            if result:
                return result
    elif isinstance(data, list):
        for item in data:
            result = _find_org_name(item)
            if result:
                return result
    return None


def extract_tagline(html: str) -> str | None:
    """Extract tagline/descriptor from page."""
    # Try meta description
    content = tag_value(html, 'name', 'description')
    if content:
        desc = content.strip()
        if len(desc) < 200:  # Likely a tagline, not full description
            return desc

    return None


def has_supersession_statement(html: str) -> bool:
    """Check if page explicitly states old value is retired."""
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    
    supersession_patterns = [
        r'\b(?:discontinued|retired|replaced|superseded|deprecated)\b',
        r'\b(?:no longer|not available|end of life)\b',
        r'\b(?:new version|updated to|replaced by)\b'
    ]
    
    for pattern in supersession_patterns:
        if re.search(pattern, clean, re.IGNORECASE):
            return True
    
    return False


def run_checks(urls: list[str], site_type: str, max_pages: int, timeout: int) -> dict:
    """Run all freshness and corroboration checks on the sample."""
    
    checks = []
    pages_sampled = min(len(urls), max_pages)
    sample_urls = urls[:pages_sampled]
    
    # Track data across pages
    pages_with_dates = 0
    expiring_pages_without_dates = 0
    
    # Facts are grouped by the subject they describe, not by URL. Two different
    # pages showing two different prices is a catalogue, not a contradiction;
    # comparing across unrelated pages flags every site that sells more than one
    # thing. The same resource reached by two URLs showing two prices is a real
    # contradiction, and the canonical link is what tells the two apart.
    price_facts = {}    # canonical subject -> {value: url}
    taglines = {}       # canonical subject -> {normalised value: (url, original)}
    subject_pages = {}  # canonical subject -> number of sampled URLs reaching it
    brand_names = []

    contradictions = []
    discontinued_pages = []
    has_facts_page = False
    facts_url = None
    
    fetched_ok = 0
    for url in sample_urls:
        if out_of_time():
            break
        html, headers, err = fetch_html(url, timeout)
        if err:
            continue
        fetched_ok += 1
        
        # FC-01: Check for date signals
        date_pub, date_mod = extract_date_from_jsonld(html)
        last_modified = headers.get('Last-Modified') if headers else None
        visible_dates = extract_visible_dates(html)
        
        has_date_signal = bool(date_pub or date_mod or last_modified or visible_dates)
        
        if has_date_signal:
            pages_with_dates += 1
        elif is_expiring_content(url, html):
            expiring_pages_without_dates += 1
        
        # Extract facts for contradiction check, keyed by the subject the page
        # claims to be. A page without a canonical link is only comparable with
        # itself, so its own normalised URL is the key.
        subject = subject_key(html, url)
        subject_pages[subject] = subject_pages.get(subject, 0) + 1

        price = extract_price(html)
        if price:
            price_facts.setdefault(subject, {}).setdefault(price, url)

        brand_name = extract_brand_name(html)
        if brand_name:
            brand_names.append(brand_name)

        tagline = extract_tagline(html)
        if tagline:
            taglines.setdefault(subject, {}).setdefault(tagline.lower().strip(), (url, tagline))

        # FC-03: Check for discontinued-but-live content
        has_discontinued_marker = has_supersession_statement(html)
        if 'discontinued' in html.lower() or 'no longer available' in html.lower():
            discontinued_pages.append((url, has_discontinued_marker))
        
        # FC-05: Check for canonical facts page
        if 'about' in url.lower() or 'brand' in url.lower() or 'company' in url.lower():
            # Simple heuristic - could be a facts page
            if brand_name and len(html) > 1000:
                has_facts_page = True
    # Evidence must describe pages actually retrieved. If the budget cut the
    # walk short, a claim over the intended sample would overstate coverage.
    if fetched_ok:
        pages_sampled = fetched_ok
        sample_urls = sample_urls[:fetched_ok]

    # Nothing was retrieved, so nothing was observed. Continuing would emit
    # "absent across the sample" for every check, which reports an unreachable
    # site as a site with defects -- the worst false positive this tool can
    # produce, because it is indistinguishable from a real audit.
    if fetched_ok == 0:
        return {
            'checks': [{
                'check_id': 'FC-00',
                'title': 'Pages retrievable for analysis',
                'status': 'inconclusive',
                'evidence': f'None of the {len(sample_urls)} URL(s) in the sample could be fetched '
                            '(DNS failure, timeout, or the edge refused the request). No check in '
                            'this skill could be evaluated.',
            }],
            'pages_sampled': 0,
            'degraded': True,
            'degraded_reason': 'no page in the shared sample could be retrieved',
        }
    
    # FC-01: Pages carry modification dates
    if expiring_pages_without_dates > 0:
        checks.append({
            'check_id': 'FC-01',
            'title': 'Pages carry modification dates',
            'status': 'fail',
            'evidence': f'No date signal on {expiring_pages_without_dates}/{pages_sampled} pages with expiring content (pricing, products, contact details).',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'section' if expiring_pages_without_dates > pages_sampled * 0.5 else 'sampled',
                'affected_count': expiring_pages_without_dates,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Add dateModified to JSON-LD and/or Last-Modified headers on content that expires.',
                'mechanism': 'Provides freshness signals that help AI systems prefer recent facts over stale ones.',
                'effort': 'low'
            }
        })
    else:
        checks.append({
            'check_id': 'FC-01',
            'title': 'Pages carry modification dates',
            'status': 'pass',
            'evidence': f'Date signals present on pages with expiring content ({pages_sampled} pages sampled).'
        })
    
    # FC-02: No internal factual contradictions
    # A contradiction requires one subject with two answers. Comparing values
    # across different subjects reports a catalogue as a defect, and reporting a
    # pair without checking that the pair actually differs produces evidence
    # like 'conflicting values: "36" vs "36"'.
    comparable_subjects = 0
    for fact_name, grouped in (('price', price_facts), ('tagline', taglines)):
        for values in grouped.values():
            if len(values) < 2:
                continue
            comparable_subjects += 1
            pairs = list(values.items())
            (v1, first), (v2, second) = pairs[0], pairs[1]
            if fact_name == 'tagline':
                (url1, v1), (url2, v2) = first, second
            else:
                url1, url2 = first, second
            contradictions.append({
                'fact': fact_name,
                'url1': url1, 'value1': v1,
                'url2': url2, 'value2': v2,
            })

    if contradictions:
        example = contradictions[0]
        checks.append({
            'check_id': 'FC-02',
            'title': 'No internal factual contradictions',
            'status': 'fail',
            'evidence': f'Same fact ({example["fact"]}) has conflicting values: "{example["value1"]}" at {example["url1"]} vs "{example["value2"]}" at {example["url2"]}. {len(contradictions)} contradiction(s) found.',
            'severity_input': {
                'impact': 'distorts',
                'scope': 'sampled',
                'affected_count': len(contradictions),
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Reconcile contradictory facts and publish a single consistent value across all pages.',
                'mechanism': 'Internal contradictions undermine trust and make it unclear which value is authoritative.',
                'effort': 'medium'
            }
        })
    elif any(n >= 2 for n in subject_pages.values()):
        duplicated = sum(1 for n in subject_pages.values() if n >= 2)
        checks.append({
            'check_id': 'FC-02',
            'title': 'No internal factual contradictions',
            'status': 'pass',
            'evidence': f'{duplicated} resource(s) in the {pages_sampled}-page sample were reachable '
                        'at more than one URL, and the prices and descriptors on them agreed.'
        })
    else:
        # Saying "no contradictions found" here would be an overclaim: every
        # sampled page described a different resource, so there was never a pair
        # that could disagree.
        checks.append({
            'check_id': 'FC-02',
            'title': 'No internal factual contradictions',
            'status': 'inconclusive',
            'evidence': f'Every page in the {pages_sampled}-page sample described a distinct resource, '
                        'so no two pages made a competing claim about the same fact. A contradiction '
                        'check needs at least one resource reachable at two URLs.'
        })

    # FC-03: Discontinued items are marked
    unmarked_discontinued = [url for url, has_marker in discontinued_pages if not has_marker]
    
    if unmarked_discontinued:
        checks.append({
            'check_id': 'FC-03',
            'title': 'Discontinued items are marked',
            'status': 'fail',
            'evidence': f'{len(unmarked_discontinued)}/{len(discontinued_pages)} pages appear to be discontinued but lack explicit "discontinued" or "replaced by" statements. Example: {unmarked_discontinued[0]}',
            'severity_input': {
                'impact': 'distorts',
                'scope': 'sampled',
                'affected_count': len(unmarked_discontinued),
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Retain discontinued product pages but stamp them with availability: Discontinued and point to replacement.',
                'mechanism': 'Turns stale URLs into corrections rather than leaving old facts unchallenged in caches and third-party sites.',
                'effort': 'low'
            }
        })
    elif discontinued_pages:
        checks.append({
            'check_id': 'FC-03',
            'title': 'Discontinued items are marked',
            'status': 'pass',
            'evidence': f'Discontinued pages properly marked ({len(discontinued_pages)} found in sample).'
        })
    else:
        checks.append({
            'check_id': 'FC-03',
            'title': 'Discontinued items are marked',
            'status': 'inconclusive',
            'evidence': 'No discontinued products detected in sample; cannot verify marking.'
        })
    
    # FC-04: Supersession is stated explicitly
    # This is checked as part of FC-03 above; if we found discontinued pages without markers, FC-04 also fails
    if unmarked_discontinued:
        checks.append({
            'check_id': 'FC-04',
            'title': 'Supersession is stated explicitly',
            'status': 'fail',
            'evidence': f'Changed facts replaced silently on {len(unmarked_discontinued)} pages, with no dated supersession statement.',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'sampled',
                'affected_count': len(unmarked_discontinued),
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'When facts change, explicitly state the old value is retired and when.',
                'mechanism': 'Gives AI systems and cached sources a reason to retire old facts instead of continuing to repeat them.',
                'effort': 'low'
            }
        })
    else:
        checks.append({
            'check_id': 'FC-04',
            'title': 'Supersession is stated explicitly',
            'status': 'pass',
            'evidence': f'No silent replacements detected ({pages_sampled} pages sampled).'
        })
    
    # FC-05: Canonical facts page exists
    # The 25-page sample is stratified for coverage, not built to contain any
    # particular page, so /about is often simply not in it. Reporting that as
    # "no facts page exists" fired on four of nine real sites that all have one.
    # Ask the site directly instead.
    if not has_facts_page:
        has_facts_page, facts_url = probe_facts_page(sample_urls[0], brand_name, timeout)

    if not has_facts_page:
        checks.append({
            'check_id': 'FC-05',
            'title': 'Canonical facts page exists',
            'status': 'fail',
            'evidence': f'No page consolidating durable brand facts found: absent from the '
                        f'{pages_sampled}-page sample, and none of the conventional locations '
                        f'({", ".join(FACTS_PAGE_PATHS[:4])}, ...) returned one.',
            'severity_input': {
                'impact': 'friction',
                'scope': 'sitewide',
                'affected_count': 1,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Create a canonical /about or /brand-facts page stating core facts in quotable sentences.',
                'mechanism': 'Provides a single authoritative source for AI systems to cite, strengthening fact selection.',
                'effort': 'low'
            }
        })
    else:
        checks.append({
            'check_id': 'FC-05',
            'title': 'Canonical facts page exists',
            'status': 'pass',
            'evidence': (f'Canonical facts page found at {facts_url}.' if facts_url
                         else 'Canonical facts page detected in sample.')
        })
    
    # FC-06: Brand descriptor is consistent
    if len(brand_names) > 1:
        unique_names = brand_name_variants(brand_names)
        if len(unique_names) > 1:
            checks.append({
                'check_id': 'FC-06',
                'title': 'Brand descriptor is consistent',
                'status': 'fail',
                'evidence': f'Brand described in {len(unique_names)} different ways across pages: {", ".join(list(unique_names)[:3])}',
                'severity_input': {
                    'impact': 'degrades',
                    'scope': 'sampled',
                    'affected_count': len(unique_names),
                    'sample_size': pages_sampled
                },
                'suggested_action': {
                    'summary': 'Use a single canonical brand name/descriptor consistently across all pages.',
                    'mechanism': 'Inconsistent names dilute entity signals and can cause AI systems to treat different mentions as separate entities.',
                    'effort': 'low'
                }
            })
        else:
            checks.append({
                'check_id': 'FC-06',
                'title': 'Brand descriptor is consistent',
                'status': 'pass',
                'evidence': f'Brand name consistent across {pages_sampled} pages.'
            })
    else:
        checks.append({
            'check_id': 'FC-06',
            'title': 'Brand descriptor is consistent',
            'status': 'pass',
            'evidence': f'Brand name present ({pages_sampled} pages sampled).'
        })
    
    # FC-07: Key facts are quotable
    quotable_count = 0
    for url in sample_urls:
        html, _, err = fetch_html(url, timeout)
        if err:
            continue
        
        # Check if facts are in extractable sentences (simple heuristic)
        clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
        clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
        clean = re.sub(r'<[^>]+>', ' ', clean)
        
        # Look for substantial sentences
        sentences = re.split(r'[.!?]+', clean)
        has_quotable = any(len(s.strip().split()) >= 10 for s in sentences)
        
        if has_quotable:
            quotable_count += 1
    
    if quotable_count < pages_sampled * 0.5:
        checks.append({
            'check_id': 'FC-07',
            'title': 'Key facts are quotable',
            'status': 'fail',
            'evidence': f'Key facts only implied across paragraphs on {pages_sampled - quotable_count}/{pages_sampled} pages, never in one extractable sentence.',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'section',
                'affected_count': pages_sampled - quotable_count,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'State each key fact in a complete, self-contained sentence suitable for quotation.',
                'mechanism': 'AI systems strongly prefer facts they can quote directly over facts they must infer from context.',
                'effort': 'low'
            }
        })
    else:
        checks.append({
            'check_id': 'FC-07',
            'title': 'Key facts are quotable',
            'status': 'pass',
            'evidence': f'Quotable fact sentences found on {quotable_count}/{pages_sampled} pages.'
        })
    
    return {
        'checks': checks,
        'pages_sampled': pages_sampled
    }


def load_sample(urls_file, start_url: str, max_pages: int) -> list[str]:
    """Load the shared page sample emitted by crawl-access-audit.

    Falls back to the start URL alone when no sample is supplied, so the script
    still runs standalone -- but evidence will then read "1 page", which is why
    the orchestrator always passes --urls-file.
    """
    if not urls_file:
        return [start_url]
    try:
        with open(urls_file, encoding='utf-8') as f:
            urls = json.load(f).get('run', {}).get('sample_urls') or []
    except (OSError, ValueError, AttributeError):
        return [start_url]
    if not urls:
        return [start_url]
    if start_url not in urls:
        urls = [start_url] + urls
    return urls[:max_pages]


def main():
    parser = argparse.ArgumentParser(description='Freshness and corroboration audit')
    parser.add_argument('--url', required=True, help='Start URL')
    parser.add_argument('--out', required=True, help='Output JSON file')
    parser.add_argument('--site-type', required=True, choices=['ecommerce', 'editorial', 'saas', 'local-business', 'brochure', 'unknown'])
    parser.add_argument('--max-pages', type=int, default=25, help='Maximum pages to sample')
    parser.add_argument('--timeout', type=int, default=10, help='Request timeout in seconds')
    parser.add_argument('--urls-file', help='crawl-access-audit JSON holding the shared page sample')
    parser.add_argument('--budget', type=float, default=60.0,
                        help='Wall-clock seconds for fetching. Five skills share the 5-minute ceiling.')
    args = parser.parse_args()

    set_deadline(args.budget)

    started_at = datetime.now(timezone.utc)

    urls = load_sample(args.urls_file, args.url, args.max_pages)

    result = run_checks(urls, args.site_type, args.max_pages, args.timeout)
    
    finished_at = datetime.now(timezone.utc)
    
    output = {
        'skill': 'freshness-corroboration-audit',
        'target': {
            'site': parse.urlparse(args.url).netloc,
            'start_url': args.url,
            'site_type': args.site_type
        },
        'run': {
            'started_at': started_at.isoformat(),
            'finished_at': finished_at.isoformat(),
            'pages_sampled': result['pages_sampled'],
            'degraded': result.get('degraded', False),
            **({'degraded_reason': result['degraded_reason']} if result.get('degraded_reason') else {})
        },
        'checks': result['checks']
    }
    
    # The audited pages have already been fetched by this point, so a missing
    # output directory must not be what loses the run. crawl-access creates it
    # and normally runs first, which masked this everywhere except when a skill
    # is invoked on its own or asked to write somewhere new -- and then it did
    # the whole crawl and died on the final line.
    out_dir = os.path.dirname(args.out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2)
    
    print(f"Wrote {args.out}: {len(result['checks'])} checks, {result['pages_sampled']} pages sampled", file=sys.stderr)


if __name__ == '__main__':
    main()
