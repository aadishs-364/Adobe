#!/usr/bin/env python3
"""
render-extractability-audit: detect facts visible to humans but invisible to machines.

Stdlib only, read-only, GET/HEAD only. Emits the shared check-output contract
(schemas/check-output.schema.json) on stdout or to --out.

Design notes:
  * Diff by fact class, not byte count. Cookie banners and analytics differ
    between raw and rendered on every site; only content facts matter.
  * A render gap is when a fact class is present in rendered DOM but absent
    from raw HTML. Absent from both is not a gap.
  * Stdlib only. Render gaps are inferred from JS-framework signals in raw HTML
    (empty body + framework markers), not by comparing rendered DOM. RE-01
    through RE-04 report findings from raw HTML analysis alone.
  * One template = one finding. 20 product pages sharing a gap is one section-
    scope finding, not 20 single-page findings.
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


# --------------------------------------------------------------------------
# Fact extraction helpers
# --------------------------------------------------------------------------

# URL shapes that stores use for a single item's detail page.
PRODUCT_URL_RE = re.compile(r'/(?:products?|item|dp|sku|p)/[^/]+', re.IGNORECASE)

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


def extract_primary_heading(html: str) -> str | None:
    """Extract the primary heading: first h1 or og:title meta tag."""
    # Try h1 first
    h1_match = re.search(r'<h1[^>]*>(.*?)</h1>', html, re.IGNORECASE | re.DOTALL)
    if h1_match:
        text = re.sub(r'<[^>]+>', '', h1_match.group(1))
        text = text.strip()
        if text:
            return text
    
    # Try og:title
    og_title = tag_value(html, 'property', 'og:title')
    if og_title:
        return og_title.strip()

    return None


def extract_price(html: str) -> str | None:
    """Extract price: currency symbol near number or JSON-LD Offer.price."""
    # Check JSON-LD first
    jsonld_blocks = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', 
                               html, re.IGNORECASE | re.DOTALL)
    for block in jsonld_blocks:
        try:
            data = json.loads(block)
            price = _extract_price_from_jsonld(data)
            if price:
                return price
        except (json.JSONDecodeError, Exception):
            pass
    
    # Check for currency symbols near numbers
    currency_pattern = r'[\$£€¥₹]\s*\d+(?:[.,]\d+)?|(\d+(?:[.,]\d+)?)\s*[\$£€¥₹]'
    match = re.search(currency_pattern, html)
    if match:
        return match.group(0)
    
    return None


def _extract_price_from_jsonld(data: dict | list) -> str | None:
    """Recursively search JSON-LD for Offer.price."""
    if isinstance(data, dict):
        if 'offers' in data:
            offers = data['offers']
            if isinstance(offers, dict) and 'price' in offers:
                return str(offers['price'])
            elif isinstance(offers, list) and offers and isinstance(offers[0], dict) and 'price' in offers[0]:
                return str(offers[0]['price'])
        if 'price' in data:
            return str(data['price'])
        for val in data.values():
            result = _extract_price_from_jsonld(val)
            if result:
                return result
    elif isinstance(data, list):
        for item in data:
            result = _extract_price_from_jsonld(item)
            if result:
                return result
    return None


def extract_availability(html: str) -> str | None:
    """Extract availability: in-stock/out-of-stock text or Offer.availability."""
    # Check JSON-LD first
    jsonld_blocks = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', 
                               html, re.IGNORECASE | re.DOTALL)
    for block in jsonld_blocks:
        try:
            data = json.loads(block)
            avail = _extract_availability_from_jsonld(data)
            if avail:
                return avail
        except (json.JSONDecodeError, Exception):
            pass
    
    # Check for availability language
    availability_pattern = r'\b(in\s*stock|out\s*of\s*stock|available|unavailable|sold\s*out)\b'
    match = re.search(availability_pattern, html, re.IGNORECASE)
    if match:
        return match.group(0)
    
    return None


def _extract_availability_from_jsonld(data: dict | list) -> str | None:
    """Recursively search JSON-LD for Offer.availability."""
    if isinstance(data, dict):
        if 'offers' in data:
            offers = data['offers']
            if isinstance(offers, dict) and 'availability' in offers:
                return str(offers['availability'])
            elif isinstance(offers, list) and offers and isinstance(offers[0], dict) and 'availability' in offers[0]:
                return str(offers[0]['availability'])
        if 'availability' in data:
            return str(data['availability'])
        for val in data.values():
            result = _extract_availability_from_jsonld(val)
            if result:
                return result
    elif isinstance(data, list):
        for item in data:
            result = _extract_availability_from_jsonld(item)
            if result:
                return result
    return None


def extract_main_body_text(html: str) -> str | None:
    """Extract largest contiguous text block from main content."""
    # Remove script and style tags
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
    
    # Try to find main content area
    main_patterns = [
        r'<main[^>]*>(.*?)</main>',
        r'<article[^>]*>(.*?)</article>',
        r'<div[^>]*class=["\'][^"\']*content[^"\']*["\'][^>]*>(.*?)</div>',
    ]
    
    longest = ""
    for pattern in main_patterns:
        matches = re.findall(pattern, clean, re.IGNORECASE | re.DOTALL)
        for match in matches:
            text = re.sub(r'<[^>]+>', ' ', match)
            text = re.sub(r'\s+', ' ', text).strip()
            if len(text) > len(longest):
                longest = text
    
    # If no main area found, just get all text
    if not longest:
        text = re.sub(r'<[^>]+>', ' ', clean)
        text = re.sub(r'\s+', ' ', text).strip()
        if len(text) > 100:
            longest = text
    
    return longest if longest else None


def extract_specifications(html: str) -> bool:
    """Check if page has specification table or definition list."""
    # Look for tables in main content
    has_table = bool(re.search(r'<table[^>]*>.*?</table>', html, re.IGNORECASE | re.DOTALL))
    
    # Look for definition lists
    has_dl = bool(re.search(r'<dl[^>]*>.*?</dl>', html, re.IGNORECASE | re.DOTALL))
    
    return has_table or has_dl


# Anchor hrefs, quoted with " or ' or not quoted at all. HTML5 permits an
# unquoted attribute value and size-conscious sites use it: danluu.com ships
# `<a href=#pt>` throughout, so a quotes-only pattern found 0 of its 209 links
# and reported a plain-HTML page as navigation that is "script-driven without
# href attributes" -- a critical finding, on one of the simplest sites on the web.
HREF_RE = re.compile(
    r'''<a[^>]+?href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s">]+))''',
    re.IGNORECASE)


def extract_navigation_links(html: str, page_url: str = '') -> int:
    """Count internal navigation links (anchors pointing back into this site).

    `page_url` supplies the host to compare against. Without it, only relative
    hrefs count as internal, which misreads any site that writes its own links
    as absolute URLs -- a widespread CMS convention. lemonde.fr does this for
    every article link: 273 hrefs on the homepage, all of them
    'https://www.lemonde.fr/...', scored as zero internal links and produced a
    critical "navigation is script-driven without href attributes" on a page
    whose navigation is plain HTML anchors.
    """
    links = [m.group(1) or m.group(2) or m.group(3) for m in HREF_RE.finditer(html)]
    host = (parse.urlsplit(page_url).hostname or '').lower()
    # Compare on the registrable domain: a site's own sections routinely live on
    # subdomains, and www vs apex is not a change of site.
    own_domain = '.'.join(host.split('.')[-2:]) if host else ''

    internal = 0
    for link in links:
        if link.startswith(('mailto:', 'tel:', 'javascript:')):
            continue
        if not link.startswith(('http://', 'https://')):
            internal += 1  # relative, fragment, or protocol-relative-to-path
            continue
        link_host = (parse.urlsplit(link).hostname or '').lower()
        if own_domain and (link_host == own_domain or link_host.endswith('.' + own_domain)):
            internal += 1

    return internal


def has_extractable_answer(html: str, site_type: str) -> bool:
    """Check if page's central fact appears in a single extractable sentence."""
    # Remove tags but keep sentence structure
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<[^>]+>', ' ', clean)
    clean = re.sub(r'\s+', ' ', clean).strip()
    
    # Split into sentences
    sentences = re.split(r'[.!?]+', clean)
    
    # A substantial declarative sentence is the type-independent bar: if a page
    # contains one, an assistant has something it can quote. The previous
    # version only ever returned True for four named site types, so every page
    # of every site classified 'unknown' or 'local-business' failed by
    # construction -- no markup could have satisfied it. That fired RE-07 on 11
    # of 20 sites on a broad panel, all of them the unrecognised ones.
    for sentence in sentences:
        words = sentence.strip().split()
        if len(words) >= 15:
            return True
        # Product copy is written in fragments and spec lines rather than prose,
        # so a store gets a lower bar when the sentence is recognisably about
        # the item. Keyword matching is English-only, which is why it widens the
        # test rather than being the only way to pass it.
        if len(words) >= 10 and site_type == 'ecommerce':
            if any(w in sentence.lower() for w in
                   ('product', 'features', 'includes', 'specifications')):
                return True

    return False


# --------------------------------------------------------------------------
# Fetch helpers
# --------------------------------------------------------------------------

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


def fetch_raw_html(url: str, timeout: int) -> tuple[str | None, str | None]:
    """Fetch raw HTML via urllib. Returns (html, error). Memoized."""
    if url in _CACHE:
        return _CACHE[url]
    if out_of_time():
        return None, "budget exhausted before fetch"
    timeout = clamp_timeout(timeout)
    result = _fetch_raw_html_uncached(url, timeout)
    _CACHE[url] = result
    return result


def _fetch_raw_html_uncached(url: str, timeout: int) -> tuple[str | None, str | None]:
    try:
        req = request.Request(url, headers={
            'User-Agent': AUDIT_UA
        })
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or 'utf-8'
            html = raw.decode(charset, errors='replace')
            if is_bot_challenge(html):
                return None, 'bot-management interstitial returned instead of page content'
            return html, None
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def detect_js_render_signals(html: str) -> dict:
    """Inspect raw HTML for signals that a fact is likely JS-rendered.
    
    Returns a dict with boolean signal keys indicating client-side rendering patterns.
    """
    # Check for noscript tag
    has_noscript = bool(re.search(r'<noscript', html, re.IGNORECASE))
    
    # Extract body content and check if mostly empty
    body_match = re.search(r'<body[^>]*>(.*?)</body>', html, re.IGNORECASE | re.DOTALL)
    body_text = ""
    if body_match:
        body_content = body_match.group(1)
        # Remove script, style, noscript tags
        clean = re.sub(r'<script[^>]*>.*?</script>', '', body_content, flags=re.IGNORECASE | re.DOTALL)
        clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
        clean = re.sub(r'<noscript[^>]*>.*?</noscript>', '', clean, flags=re.IGNORECASE | re.DOTALL)
        # Extract text content
        body_text = re.sub(r'<[^>]+>', '', clean)
        body_text = re.sub(r'\s+', ' ', body_text).strip()
    body_is_mostly_empty = len(body_text) < 200
    
    # Check for JS framework markers
    framework_patterns = [
        r'data-reactroot',
        r'__NEXT_DATA__',
        r'ng-app',
        r'data-v-',
        r'__svelte',
    ]
    framework_detected = any(re.search(pattern, html, re.IGNORECASE) for pattern in framework_patterns)
    
    # Check for substantial content in noscript
    content_in_noscript = False
    if has_noscript:
        noscript_matches = re.findall(r'<noscript[^>]*>(.*?)</noscript>', html, re.IGNORECASE | re.DOTALL)
        for noscript_content in noscript_matches:
            text = re.sub(r'<[^>]+>', '', noscript_content)
            text = re.sub(r'\s+', ' ', text).strip()
            if len(text) > 50:
                content_in_noscript = True
                break
    
    # Check for SPA root pattern: single <div id="root"> or <div id="app"> with minimal content
    has_spa_root = False
    spa_root_patterns = [r'<div[^>]+id=["\']root["\'][^>]*>', r'<div[^>]+id=["\']app["\'][^>]*>']
    for pattern in spa_root_patterns:
        if re.search(pattern, html, re.IGNORECASE):
            has_spa_root = True
            break
    
    return {
        "has_noscript_fallback": has_noscript,
        "body_is_mostly_empty": body_is_mostly_empty,
        "framework_detected": framework_detected,
        "content_in_noscript": content_in_noscript,
        "has_spa_root": has_spa_root,
    }


# --------------------------------------------------------------------------
# Main check logic
# --------------------------------------------------------------------------

def run_checks(urls: list[str], site_type: str, max_pages: int, timeout: int) -> dict:
    """Run all render extractability checks on the sample."""
    
    checks = []
    pages_sampled = min(len(urls), max_pages)
    sample_urls = urls[:pages_sampled]
    
    # Track fact classes and JS render signals across pages
    raw_facts = {
        'heading': [],
        'body': [],
        'price': [],
        'availability': [],
        'specs': [],
        'nav_links': []
    }
    
    js_signals = []
    image_locked_count = 0
    no_answer_count = 0
    
    fetched_ok = 0
    for url in sample_urls:
        if out_of_time():
            break
        # Fetch raw HTML
        raw_html, raw_err = fetch_raw_html(url, timeout)
        if raw_err:
            continue
        fetched_ok += 1
        
        # Extract facts from raw HTML
        raw_facts['heading'].append(extract_primary_heading(raw_html))
        raw_facts['body'].append(extract_main_body_text(raw_html))
        raw_facts['price'].append(extract_price(raw_html))
        raw_facts['availability'].append(extract_availability(raw_html))
        raw_facts['specs'].append(extract_specifications(raw_html))
        raw_facts['nav_links'].append(extract_navigation_links(raw_html, url))
        
        # Detect JS render signals
        signals = detect_js_render_signals(raw_html)
        js_signals.append(signals)
        
        # RE-05: Check for image-locked facts
        # Look for images with price/spec keywords in alt text but no nearby text
        if '<img' in raw_html:
            img_pattern = r'<img[^>]+alt=["\']([^"\']*(?:price|spec|specification)[^"\']*)["\'][^>]*>'
            img_matches = re.findall(img_pattern, raw_html, re.IGNORECASE)
            if img_matches and not extract_price(raw_html):
                image_locked_count += 1
        
        # RE-07: Check for extractable answer
        if not has_extractable_answer(raw_html, site_type):
            no_answer_count += 1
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
                'check_id': 'RE-00',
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
    
    # RE-01: Primary heading in raw HTML
    missing_heading = sum(1 for h in raw_facts['heading'] if h is None)
    missing_with_js = sum(1 for i, h in enumerate(raw_facts['heading']) 
                          if h is None and i < len(js_signals) and 
                          js_signals[i]['framework_detected'] and js_signals[i]['body_is_mostly_empty'])
    
    if missing_heading == 0:
        checks.append({
            'check_id': 'RE-01',
            'title': 'Primary heading in raw HTML',
            'status': 'pass',
            'evidence': f'Primary heading present in raw HTML on all {pages_sampled} sampled pages.'
        })
    elif missing_with_js > 0:
        # Build signal list for evidence
        signal_list = []
        for i, h in enumerate(raw_facts['heading']):
            if h is None and i < len(js_signals):
                sig = js_signals[i]
                if sig['framework_detected'] and sig['body_is_mostly_empty']:
                    signals = []
                    if sig['framework_detected']: signals.append('framework')
                    if sig['body_is_mostly_empty']: signals.append('empty body')
                    if sig['has_spa_root']: signals.append('SPA root')
                    if signals and len(signal_list) < 3:  # limit to first 3 examples
                        signal_list.append(', '.join(signals))
        
        checks.append({
            'check_id': 'RE-01',
            'title': 'Primary heading in raw HTML',
            'status': 'fail',
            'evidence': f'Primary heading absent from raw HTML on {missing_heading}/{pages_sampled} pages; JS framework detected (signals: {signal_list[0] if signal_list else "framework, empty body"}), suggesting server-side rendering gap.',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'section' if missing_heading > pages_sampled * 0.5 else 'sampled',
                'affected_count': missing_heading,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Render primary heading in server HTML, not just via JavaScript.',
                'mechanism': 'Makes the page\'s topic visible to non-rendering crawlers, improving fact extraction.',
                'effort': 'medium'
            }
        })
    else:
        # Missing but no JS signals
        checks.append({
            'check_id': 'RE-01',
            'title': 'Primary heading in raw HTML',
            'status': 'fail',
            'evidence': f'Primary heading absent from raw HTML on {missing_heading}/{pages_sampled} pages; no JS render signals detected, may be a markup issue.',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'sampled',
                'affected_count': missing_heading,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Add primary heading (h1) to page markup.',
                'mechanism': 'Makes the page\'s topic visible to crawlers and improves accessibility.',
                'effort': 'low'
            }
        })
    
    # RE-02: Body content server-rendered
    minimal_body = sum(1 for b in raw_facts['body'] if b is None or len(b) < 200)
    minimal_with_js = sum(1 for i, b in enumerate(raw_facts['body']) 
                          if (b is None or len(b) < 200) and i < len(js_signals) and 
                          js_signals[i]['framework_detected'] and js_signals[i]['body_is_mostly_empty'])
    
    if minimal_body == 0:
        checks.append({
            'check_id': 'RE-02',
            'title': 'Body content server-rendered',
            'status': 'pass',
            'evidence': f'Main content present in raw HTML on all {pages_sampled} sampled pages.'
        })
    elif minimal_with_js > 0:
        # Build signal list for evidence
        signal_examples = []
        for i, b in enumerate(raw_facts['body']):
            if (b is None or len(b) < 200) and i < len(js_signals):
                sig = js_signals[i]
                if sig['framework_detected'] and sig['body_is_mostly_empty']:
                    signals = []
                    if sig['framework_detected']: signals.append('framework')
                    if sig['body_is_mostly_empty']: signals.append('empty body')
                    if sig['has_spa_root']: signals.append('SPA root')
                    if signals and len(signal_examples) < 1:  # Just first example
                        signal_examples.append(', '.join(signals))
        
        checks.append({
            'check_id': 'RE-02',
            'title': 'Body content server-rendered',
            'status': 'fail',
            'evidence': f'Main body text minimal or absent in raw HTML on {minimal_body}/{pages_sampled} pages; JS framework signals detected ({signal_examples[0] if signal_examples else "framework, empty body"}), indicating content is client-assembled.',
            'severity_input': {
                'impact': 'blocks',
                'scope': 'sitewide' if minimal_body > pages_sampled * 0.8 else 'section',
                'affected_count': minimal_body,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Server-render main content instead of client-side assembly.',
                'mechanism': 'Prevents complete invisibility to non-rendering crawlers.',
                'effort': 'high'
            }
        })
    else:
        # Minimal but no JS signals
        checks.append({
            'check_id': 'RE-02',
            'title': 'Body content server-rendered',
            'status': 'fail',
            'evidence': f'Main body text minimal on {minimal_body}/{pages_sampled} pages.',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'sampled',
                'affected_count': minimal_body,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Add substantial text content to page body.',
                'mechanism': 'Improves content extractability for crawlers.',
                'effort': 'medium'
            }
        })
    
    # RE-03: Price in raw HTML (ecommerce only)
    # Restricted to pages whose URL is a product detail page. Counting price as
    # "missing" on the homepage, the shipping policy and the careers page turns
    # a store's normal structure into a 24/25 defect rate.
    product_idx = [i for i, u in enumerate(sample_urls)
                   if PRODUCT_URL_RE.search(parse.urlsplit(u).path)]
    if site_type == 'ecommerce' and product_idx:
        missing_price = sum(1 for i in product_idx if raw_facts['price'][i] is None)
        missing_price_with_js = sum(1 for i in product_idx
                                    if raw_facts['price'][i] is None and i < len(js_signals) and
                                    js_signals[i]['framework_detected'] and js_signals[i]['body_is_mostly_empty'])
        pages_checked = len(product_idx)
        
        if missing_price == 0:
            checks.append({
                'check_id': 'RE-03',
                'title': 'Price in raw HTML',
                'status': 'pass',
                'evidence': f'Price present in raw HTML where expected ({pages_sampled} pages sampled).'
            })
        elif missing_price_with_js > pages_checked * 0.5:
            checks.append({
                'check_id': 'RE-03',
                'title': 'Price in raw HTML',
                'status': 'fail',
                'evidence': f'Price absent from raw HTML on {missing_price}/{pages_checked} product pages; JS signals suggest dynamic price injection.',
                'severity_input': {
                    'impact': 'distorts',
                    'scope': 'section',
                    'affected_count': missing_price,
                    'sample_size': pages_checked
                },
                'suggested_action': {
                    'summary': 'Include price in server-rendered HTML.',
                    'mechanism': 'Prevents crawlers from missing or misquoting product pricing.',
                    'effort': 'medium'
                }
            })
        elif missing_price > 0:
            checks.append({
                'check_id': 'RE-03',
                'title': 'Price in raw HTML',
                'status': 'fail',
                'evidence': f'Price absent from raw HTML on {missing_price}/{pages_checked} product pages.',
                'severity_input': {
                    'impact': 'distorts',
                    'scope': 'sampled',
                    'affected_count': missing_price,
                    'sample_size': pages_checked
                },
                'suggested_action': {
                    'summary': 'Include price in server-rendered HTML.',
                    'mechanism': 'Prevents crawlers from missing product pricing.',
                    'effort': 'medium'
                }
            })
    else:
        checks.append({
            'check_id': 'RE-03',
            'title': 'Price in raw HTML',
            'status': 'not_applicable',
            'evidence': f'Site type is {site_type}, not ecommerce.'
        })
    
    # RE-04: Availability in raw HTML (ecommerce only)
    if site_type == 'ecommerce' and product_idx:
        missing_avail = sum(1 for i in product_idx if raw_facts['availability'][i] is None)
        missing_avail_with_js = sum(1 for i in product_idx
                                    if raw_facts['availability'][i] is None and i < len(js_signals) and
                                    js_signals[i]['framework_detected'] and js_signals[i]['body_is_mostly_empty'])
        pages_checked = len(product_idx)
        
        if missing_avail == 0:
            checks.append({
                'check_id': 'RE-04',
                'title': 'Availability in raw HTML',
                'status': 'pass',
                'evidence': f'Availability status present in raw HTML where expected ({pages_sampled} pages sampled).'
            })
        elif missing_avail_with_js > pages_checked * 0.5:
            checks.append({
                'check_id': 'RE-04',
                'title': 'Availability in raw HTML',
                'status': 'fail',
                'evidence': f'Stock availability absent from raw HTML on {missing_avail}/{pages_checked} product pages; JS signals suggest dynamic availability injection.',
                'severity_input': {
                    'impact': 'distorts',
                    'scope': 'section',
                    'affected_count': missing_avail,
                    'sample_size': pages_checked
                },
                'suggested_action': {
                    'summary': 'Include availability status in server-rendered HTML.',
                    'mechanism': 'Prevents crawlers from reporting incorrect stock status.',
                    'effort': 'medium'
                }
            })
        elif missing_avail > 0:
            checks.append({
                'check_id': 'RE-04',
                'title': 'Availability in raw HTML',
                'status': 'fail',
                'evidence': f'Stock availability absent from raw HTML on {missing_avail}/{pages_checked} product pages.',
                'severity_input': {
                    'impact': 'distorts',
                    'scope': 'sampled',
                    'affected_count': missing_avail,
                    'sample_size': pages_checked
                },
                'suggested_action': {
                    'summary': 'Include availability status in server-rendered HTML.',
                    'mechanism': 'Prevents crawlers from missing stock status.',
                    'effort': 'medium'
                }
            })
    else:
        checks.append({
            'check_id': 'RE-04',
            'title': 'Availability in raw HTML',
            'status': 'not_applicable',
            'evidence': f'Site type is {site_type}, not ecommerce.'
        })
    
    # RE-05: Facts not locked in images
    if image_locked_count > 0:
        checks.append({
            'check_id': 'RE-05',
            'title': 'Facts not locked in images',
            'status': 'fail',
            'evidence': f'Price or specifications appear only in images on {image_locked_count}/{pages_sampled} pages, with no text equivalent.',
            'severity_input': {
                'impact': 'blocks',
                'scope': 'sampled',
                'affected_count': image_locked_count,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Provide text equivalents for all factual content currently in images.',
                'mechanism': 'Makes facts extractable by text-based crawlers and screen readers.',
                'effort': 'medium'
            }
        })
    else:
        checks.append({
            'check_id': 'RE-05',
            'title': 'Facts not locked in images',
            'status': 'pass',
            'evidence': f'No image-locked facts detected on {pages_sampled} sampled pages.'
        })
    
    # RE-06: Internal links crawlable
    script_only_nav = sum(1 for count in raw_facts['nav_links'] if count == 0)
    if script_only_nav > pages_sampled * 0.5:
        checks.append({
            'check_id': 'RE-06',
            'title': 'Internal links crawlable',
            'status': 'fail',
            'evidence': f'Navigation links absent from raw HTML on {script_only_nav}/{pages_sampled} pages; likely script-driven without href attributes.',
            'severity_input': {
                'impact': 'blocks',
                'scope': 'sitewide',
                'affected_count': script_only_nav,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Use standard <a href=""> elements for navigation, not JavaScript-only handlers.',
                'mechanism': 'Allows crawlers to discover and traverse the site structure.',
                'effort': 'high'
            }
        })
    else:
        checks.append({
            'check_id': 'RE-06',
            'title': 'Internal links crawlable',
            'status': 'pass',
            'evidence': f'Navigation links present in raw HTML on {pages_sampled - script_only_nav}/{pages_sampled} pages.'
        })
    
    # RE-07: Extractable answer sentence
    if no_answer_count > pages_sampled * 0.5:
        checks.append({
            'check_id': 'RE-07',
            'title': 'Extractable answer sentence',
            'status': 'fail',
            'evidence': f'No single extractable sentence states the central fact on {no_answer_count}/{pages_sampled} pages.',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'section' if no_answer_count > pages_sampled * 0.7 else 'sampled',
                'affected_count': no_answer_count,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'State key facts in complete, self-contained sentences suitable for quotation.',
                'mechanism': 'Improves extractability for AI systems that prefer direct quotable statements.',
                'effort': 'low'
            }
        })
    else:
        checks.append({
            'check_id': 'RE-07',
            'title': 'Extractable answer sentence',
            'status': 'pass',
            'evidence': f'Extractable answer sentences found on {pages_sampled - no_answer_count}/{pages_sampled} pages.'
        })
    
    return {
        'checks': checks,
        'pages_sampled': pages_sampled,
        'degraded': False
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
    parser = argparse.ArgumentParser(description='Render extractability audit')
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
        'skill': 'render-extractability-audit',
        'target': {
            'site': parse.urlparse(args.url).netloc,
            'start_url': args.url,
            'site_type': args.site_type
        },
        'run': {
            'started_at': started_at.isoformat(),
            'finished_at': finished_at.isoformat(),
            'pages_sampled': result['pages_sampled'],
            'degraded': result['degraded']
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
