#!/usr/bin/env python3
"""
engagement-audit: check what happens after an AI assistant sends a visitor to a website.

Stdlib only, read-only, GET/HEAD only. Emits the shared check-output contract
(schemas/check-output.schema.json) on stdout or to --out.

Design notes:
  * Test deep-page citability: canonical, indexable, self-contained, no redirect.
  * Above-the-fold is a structural heuristic, not a measured viewport.
  * Never submit forms - GET-based search only, inconclusive if pattern not discoverable.
  * EN-07 applies only to transactional site types.
  * Privacy-safe personalization only - first-party, consent-respecting, visible reason.
  * Never recommend cloaking (different content for crawlers vs humans).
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


def fetch_html(url: str, timeout: int, follow_redirects: bool = True) -> tuple[str | None, dict | None, str | None, str | None]:
    """Fetch HTML. Returns (html, headers, final_url, error). Memoized."""
    key = (url, follow_redirects)
    if key in _CACHE:
        return _CACHE[key]
    if out_of_time():
        return None, None, None, "budget exhausted before fetch"
    timeout = clamp_timeout(timeout)
    result = _fetch_html_uncached(url, timeout, follow_redirects)
    _CACHE[key] = result
    return result


def _fetch_html_uncached(url: str, timeout: int, follow_redirects: bool = True) -> tuple[str | None, dict | None, str | None, str | None]:
    try:
        req = request.Request(url, headers={
            'User-Agent': AUDIT_UA
        })
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or 'utf-8'
            html = raw.decode(charset, errors='replace')
            if is_bot_challenge(html):
                return None, dict(resp.headers), resp.url, 'bot-management interstitial returned instead of page content'
            return html, dict(resp.headers), resp.url, None
    except Exception as e:
        return None, None, None, f"{type(e).__name__}: {e}"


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


def check_canonical(html: str, url: str) -> tuple[bool, str | None]:
    """Check if page has canonical URL set. Returns (has_canonical, canonical_url)."""
    canonical = tag_value(html, 'rel', 'canonical', 'href')
    if canonical:
        return True, canonical
    return False, None


def check_indexable(html: str) -> bool:
    """Check if page is indexable (no noindex)."""
    content = tag_value(html, 'name', 'robots')
    if content and 'noindex' in content.lower():
        return False
    return True


def check_self_contained(html: str) -> bool:
    """Check if page has its own h1 and substantial body content."""
    # Check for h1
    h1_match = re.search(r'<h1[^>]*>.*?</h1>', html, re.IGNORECASE | re.DOTALL)
    if not h1_match:
        return False
    
    # Check for substantial body content
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<[^>]+>', ' ', clean)
    clean = re.sub(r'\s+', ' ', clean).strip()
    
    # At least 200 chars of text
    return len(clean) > 200


def estimate_above_fold(html: str) -> bool:
    """Estimate if central fact appears in first screen (~600px of content)."""
    # This is a heuristic based on DOM order
    # Look for main content before heavy navigation/footer
    
    # Find the first h1 or main content
    h1_pos = html.find('<h1')
    main_pos = html.find('<main')
    article_pos = html.find('<article')
    
    # Find where footer/nav typically starts (rough heuristic)
    footer_pos = html.find('<footer')
    
    start_pos = min([p for p in [h1_pos, main_pos, article_pos] if p != -1], default=0)
    
    if start_pos == -1:
        return False
    
    # If main content starts in first ~30% of document and before footer, likely above fold
    doc_len = len(html)
    
    if start_pos < doc_len * 0.3:
        return True
    
    return False


def test_query_parameter(url: str, timeout: int) -> bool:
    """Test if page accepts and acknowledges ?q= parameter."""
    parsed = parse.urlparse(url)
    
    # Try adding ?q=test parameter
    if parsed.query:
        test_url = url + '&q=test'
    else:
        test_url = url + '?q=test'
    
    html, _, _, err = fetch_html(test_url, timeout)
    if err or not html:
        return False
    
    # Check if 'test' appears in response (acknowledging the parameter)
    if 'test' in html.lower():
        return True
    
    # Check if URL in response contains the parameter
    if 'q=' in html:
        return True
    
    return False


def check_client_rendered(html: str) -> bool:
    """Check if content is client-rendered (minimal raw HTML + large scripts)."""
    # Remove script tags and count remaining content
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<[^>]+>', ' ', clean)
    clean = re.sub(r'\s+', ' ', clean).strip()
    
    # Count script tags
    script_count = len(re.findall(r'<script[^>]*>', html, re.IGNORECASE))
    
    # If body has <500 chars of visible text + many scripts + empty root container
    has_minimal_content = len(clean) < 500
    has_many_scripts = script_count > 5
    has_empty_root = bool(re.search(r'<div[^>]+id=["\'](?:root|app)["\'][^>]*>\s*</div>', html, re.IGNORECASE))
    
    return has_minimal_content and has_many_scripts and has_empty_root


def find_search_input(html: str) -> bool:
    """Check if page has a search input element."""
    # Look for input[type=search]
    if re.search(r'<input[^>]+type=["\']search["\']', html, re.IGNORECASE):
        return True
    
    # Look for role=search
    if re.search(r'<[^>]+role=["\']search["\']', html, re.IGNORECASE):
        return True
    
    # Look for common search input patterns
    if re.search(r'<input[^>]+(?:name|id)=["\'](?:search|query|q|s)["\']', html, re.IGNORECASE):
        return True

    # A form that submits to a search endpoint is a search box regardless of
    # how its input is named.
    if re.search(r'<form[^>]+action=["\'][^"\']*/(?:search|find)\b', html, re.IGNORECASE):
        return True

    # Many sites ship the search box behind a button that opens a modal, so the
    # input is not in the initial HTML. The trigger still is, and it is labelled
    # for screen readers -- which is the same signal a person uses to find it.
    if re.search(r'(?:aria-label|placeholder|title)=["\'][^"\']*\bsearch\b', html, re.IGNORECASE):
        return True

    return False


def check_breadcrumbs(html: str) -> bool:
    """Check for breadcrumb navigation.

    Matches any element that names itself a breadcrumb, rather than only the two
    idioms `<nav aria-label="breadcrumb">` and `<ol class="breadcrumb">`. Sites
    write the same component as `<div class="breadcrumbs">` or
    `<ul class="c-breadcrumb__list">` just as often, and treating those as
    absent reported missing orientation on sites that display a trail.
    """
    if re.search(r'<[a-z]+[^>]+(?:class|id|aria-label)=["\'][^"\']*breadcrumb',
                 html, re.IGNORECASE):
        return True

    # Look for BreadcrumbList JSON-LD
    jsonld_blocks = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', 
                               html, re.IGNORECASE | re.DOTALL)
    for block in jsonld_blocks:
        if 'BreadcrumbList' in block:
            return True
    
    return False


def check_related_content(html: str) -> bool:
    """Check for related content sections."""
    # Look for common related content indicators
    related_patterns = [
        r'<[^>]+class=["\'][^"\']*related[^"\']*["\']',
        r'<h[2-4][^>]*>Related',
        r'<section[^>]+id=["\']related',
        r'<aside[^>]*>',
    ]
    
    for pattern in related_patterns:
        if re.search(pattern, html, re.IGNORECASE):
            return True
    
    return False


def check_semantic_hooks(html: str) -> bool:
    """Check for stable semantic hooks (data attributes, microdata, JSON-LD)."""
    # Look for data-product-id or similar
    if re.search(r'data-(?:product|item|entity)-(?:id|sku|gtin)', html, re.IGNORECASE):
        return True

    # Look for itemscope/itemtype
    if re.search(r'itemscope', html, re.IGNORECASE):
        return True

    # JSON-LD identifying the offered thing is the modern equivalent of
    # microdata. Requiring itemscope specifically would fail sites that did the
    # more current thing correctly.
    if re.search(r'"@type"\s*:\s*"(?:Product|Offer|Service|SoftwareApplication)"', html, re.IGNORECASE):
        return True

    return False


def has_transactional_surface(html: str) -> bool:
    """True when the page offers something an agent could act on.

    EN-07 asks whether an agent can operate a transaction. Marketing, legal and
    policy pages have no transaction to operate, so their lack of product hooks
    is not a defect -- counting them flagged 25/25 pages on stripe.com, most of
    which were terms-of-service documents.
    """
    # A form or an explicit commerce action. Deliberately not matching "sign up"
    # or "get started" as bare text: those sit in the global navigation of every
    # SaaS site, which made a terms-of-service page count as transactional and
    # produced the claim "25/25 pages that offer a transaction".
    if re.search(r'<form\b', html, re.IGNORECASE):
        return True
    if re.search(r'add[-_ ]?to[-_ ]?(cart|bag|basket)|buy now|proceed to checkout',
                 html, re.IGNORECASE):
        return True
    return False


def run_checks(urls: list[str], site_type: str, max_pages: int, timeout: int, start_url: str) -> dict:
    """Run all engagement checks on the sample."""
    
    checks = []
    pages_sampled = min(len(urls), max_pages)
    sample_urls = urls[:pages_sampled]
    
    # Track issues across pages
    non_citable_pages = []
    below_fold_count = 0
    no_breadcrumbs = 0
    no_related = 0
    no_semantic_hooks = 0
    transactional_pages = 0
    client_rendered_count = 0
    
    has_search = False
    query_param_works = False
    
    fetched_ok = 0
    for url in sample_urls:
        if out_of_time():
            break
        # Skip homepage for deep page checks
        parsed = parse.urlparse(url)
        parsed_start = parse.urlparse(start_url)
        is_homepage = parsed.netloc == parsed_start.netloc and parsed.path in ('', '/')
        
        html, headers, final_url, err = fetch_html(url, timeout)
        if err or not html:
            continue
        fetched_ok += 1
        
        # EN-01: Deep pages independently citable
        if not is_homepage:
            is_self_contained = check_self_contained(html)
            redirected_to_home = final_url != url and parse.urlparse(final_url).path in ('', '/')

            # A missing canonical tag is deliberately not part of this test. A
            # page without one is still citable at its own URL -- treating its
            # absence as a citability failure marked 22 of 25 perfectly citable
            # pages on gutenberg.org as broken. Only noindex, a redirect to the
            # homepage, or a page that carries no standalone content actually
            # stop the page being quotable.
            # noindex is deliberately not counted here. crawl-access-audit's
            # CA-08 already reports it over the same sample, and listing the same
            # page twice under two check IDs presents one fix as two problems.
            reason = None
            if redirected_to_home:
                reason = 'redirects to the homepage'
            elif not is_self_contained:
                reason = 'has no standalone content of its own'
            if reason:
                non_citable_pages.append((url, reason))
        
        # EN-02: Answer above the fold
        if not estimate_above_fold(html):
            below_fold_count += 1
        
        # EN-04: Text fragment deep links (check if client-rendered)
        if check_client_rendered(html):
            client_rendered_count += 1
        
        # EN-05: On-site search
        if find_search_input(html):
            has_search = True
        
        # EN-06: Orientation affordances
        if not check_breadcrumbs(html):
            no_breadcrumbs += 1
        
        if not check_related_content(html):
            no_related += 1
        
        # EN-07: Agent-executable surfaces (only for transactional sites, and
        # only on the pages that actually carry a transaction).
        if site_type in ('ecommerce', 'saas') and has_transactional_surface(html):
            transactional_pages += 1
            if not check_semantic_hooks(html):
                no_semantic_hooks += 1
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
                'check_id': 'EN-00',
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
    
    # Test query parameter on start URL
    query_param_works = test_query_parameter(start_url, timeout)
    
    # EN-01: Deep pages independently citable
    if non_citable_pages:
        checks.append({
            'check_id': 'EN-01',
            'title': 'Deep pages independently citable',
            'status': 'fail',
            'evidence': f'{len(non_citable_pages)}/{pages_sampled} sampled detail pages cannot be cited on their own. '
                        + '; '.join(f'{u} {why}' for u, why in non_citable_pages[:3]) + '.',
            'severity_input': {
                # Only a redirect actually destroys the destination: the URL an
                # assistant cites stops existing. A thin page is still there and
                # still reachable, so it degrades citation quality rather than
                # blocking it -- treating the two the same made a site of index
                # pages, which are thin by design, read as a critical failure.
                'impact': ('blocks'
                           if any(why == 'redirects to the homepage' for _u, why in non_citable_pages)
                           else 'degrades'),
                # Proportional, not a single 80% cut. One affected page out of
                # twenty-five was being called a 'section', which the severity
                # matrix turns into high -- the same grade as a site where every
                # deep page is uncitable.
                'scope': ('sitewide' if len(non_citable_pages) >= pages_sampled * 0.8
                          else 'section' if len(non_citable_pages) >= pages_sampled * 0.3
                          else 'sampled' if len(non_citable_pages) > 1
                          else 'single-page'),
                'affected_count': len(non_citable_pages),
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Make detail pages canonical, indexable, and directly reachable without redirects.',
                'mechanism': 'Allows AI assistants to link directly to specific facts instead of generic homepage.',
                'effort': 'medium'
            }
        })
    else:
        checks.append({
            'check_id': 'EN-01',
            'title': 'Deep pages independently citable',
            'status': 'pass',
            'evidence': f'Detail pages are independently citable ({pages_sampled} pages sampled).'
        })
    
    # EN-02: Answer above the fold
    if below_fold_count > pages_sampled * 0.5:
        checks.append({
            'check_id': 'EN-02',
            'title': 'Answer above the fold',
            'status': 'fail',
            'evidence': f'Central fact appears below first screen on {below_fold_count}/{pages_sampled} pages (structural estimate).',
            'severity_input': {
                'impact': 'friction',
                'scope': 'section',
                'affected_count': below_fold_count,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Move key facts higher in DOM order, before navigation chrome and marketing copy.',
                'mechanism': 'Reduces bounce from visitors arriving with specific questions who cannot immediately see the answer.',
                'effort': 'medium'
            }
        })
    else:
        checks.append({
            'check_id': 'EN-02',
            'title': 'Answer above the fold',
            'status': 'pass',
            'evidence': f'Central facts appear in first screen on most pages ({pages_sampled} pages sampled).'
        })
    
    # EN-03: Inbound query parameters used
    if site_type in ('ecommerce', 'saas'):
        if not query_param_works:
            checks.append({
                'check_id': 'EN-03',
                'title': 'Inbound query parameters used',
                'status': 'fail',
                'evidence': f'{start_url}?q=test returned the same page with no acknowledgement '
                            'of the term, so an assistant cannot hand off what the visitor asked for.',
                'severity_input': {
                    'impact': 'friction',
                    # Scoped to the one URL actually probed. Calling a single
                    # observation sitewide graded this high on every site that
                    # does not implement an opportunity almost nobody implements,
                    # which buries the defects the site genuinely has.
                    'scope': 'single-page',
                    'affected_count': 1,
                    'sample_size': pages_sampled
                },
                'suggested_action': {
                    'summary': 'Use query parameters from AI referrals to pre-fill search or highlight relevant content.',
                    'mechanism': 'Bridges the gap between specific AI promise and generic landing page, reducing bounce.',
                    'effort': 'medium'
                }
            })
        else:
            checks.append({
                'check_id': 'EN-03',
                'title': 'Inbound query parameters used',
                'status': 'pass',
                'evidence': 'Query parameters acknowledged and used.'
            })
    else:
        checks.append({
            'check_id': 'EN-03',
            'title': 'Inbound query parameters used',
            'status': 'not_applicable',
            'evidence': f'Site type is {site_type}; query param handling not critical for this type.'
        })
    
    # EN-04: Text-fragment deep links work
    if client_rendered_count > 0:
        checks.append({
            'check_id': 'EN-04',
            'title': 'Text-fragment deep links work',
            'status': 'fail',
            'evidence': f'{client_rendered_count}/{pages_sampled} pages are client-rendered (empty raw HTML + large script bundles), breaking text fragment deep links.',
            'severity_input': {
                'impact': 'friction',
                'scope': 'section' if client_rendered_count > pages_sampled * 0.5 else 'sampled',
                'affected_count': client_rendered_count,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Server-render content so text fragments (#:~:text=) can target it.',
                'mechanism': 'Enables AI assistants to link directly to specific passages, improving specificity of citations.',
                'effort': 'high'
            }
        })
    else:
        checks.append({
            'check_id': 'EN-04',
            'title': 'Text-fragment deep links work',
            'status': 'pass',
            'evidence': f'Content is server-rendered, text fragment links should work ({pages_sampled} pages sampled).'
        })
    
    # EN-05: On-site search present and useful
    if not has_search:
        # How much a missing search box costs depends on how much there is to
        # search. On a catalogue or an archive it is the primary way a visitor
        # reaches a specific item; on a marketing site of a few dozen pages the
        # navigation already covers it, so reporting it as high severity there
        # would push a cosmetic gap above real extraction defects.
        catalogue_site = site_type in ('ecommerce', 'editorial')
        checks.append({
            'check_id': 'EN-05',
            'title': 'On-site search present and useful',
            'status': 'fail',
            'evidence': f'No search input element detected across {pages_sampled} pages'
                        + (f' on this {site_type} site, where visitors arrive looking for a '
                           'specific item.' if catalogue_site
                           else '. Navigation may be sufficient at this site size.'),
            'severity_input': {
                'impact': 'friction',
                'scope': 'sitewide' if catalogue_site else 'section',
                'affected_count': 1,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Add on-site search with GET-based URLs (e.g., /search?q=term).',
                'mechanism': 'Gives primed visitors arriving from AI a way to quickly find specific facts.',
                'effort': 'medium'
            }
        })
    else:
        checks.append({
            'check_id': 'EN-05',
            'title': 'On-site search present and useful',
            'status': 'pass',
            'evidence': 'Search input element found.'
        })
    
    # EN-06: Orientation affordances present
    # Breadcrumbs and related-content links are two ways to solve the same
    # problem: telling a mid-journey visitor where they are and where to go
    # next. Failing on the breadcrumb count alone condemned sites that orient
    # readers entirely through related links -- while printing evidence that
    # claimed both were missing, which was often not what was observed.
    no_orientation = min(no_breadcrumbs, no_related)
    if no_orientation > pages_sampled * 0.5:
        checks.append({
            'check_id': 'EN-06',
            'title': 'Orientation affordances present',
            'status': 'fail',
            'evidence': f'Neither breadcrumbs nor related-content links on {no_orientation}/{pages_sampled} pages '
                        f'(no breadcrumbs on {no_breadcrumbs}, no related content on {no_related}).',
            'severity_input': {
                'impact': 'friction',
                'scope': 'section',
                'affected_count': no_orientation,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Add breadcrumb navigation and related-content sections to detail pages.',
                'mechanism': 'Helps mid-journey visitors orient and find next actions without returning to homepage.',
                'effort': 'low'
            }
        })
    else:
        checks.append({
            'check_id': 'EN-06',
            'title': 'Orientation affordances present',
            'status': 'pass',
            'evidence': f'Breadcrumbs and related content present on most pages ({pages_sampled} pages sampled).'
        })
    
    # EN-07: Agent-executable surfaces (only for transactional site types)
    if site_type in ('ecommerce', 'saas'):
        if transactional_pages == 0:
            checks.append({
                'check_id': 'EN-07',
                'title': 'Agent-executable surfaces',
                'status': 'inconclusive',
                'evidence': f'No page in the {pages_sampled}-page sample carried a form or a purchase/signup '
                            'action, so there was no transactional surface to assess.'
            })
        elif no_semantic_hooks > transactional_pages * 0.5:
            checks.append({
                'check_id': 'EN-07',
                'title': 'Agent-executable surfaces',
                'status': 'fail',
                'evidence': f'{no_semantic_hooks}/{transactional_pages} pages that offer a transaction expose no '
                            'stable identifier for it (no data-product-id/-sku, no itemscope, no Product/Offer/Service JSON-LD).',
                'severity_input': {
                    # Degrades, not blocks: an agent can still read the page and
                    # hand the user a link. Missing hooks make automation
                    # unreliable, they do not make the brand uncitable.
                    'impact': 'degrades',
                    'scope': 'section' if no_semantic_hooks < transactional_pages else 'sitewide',
                    'affected_count': no_semantic_hooks,
                    'sample_size': transactional_pages
                },
                'suggested_action': {
                    'summary': 'Add stable semantic hooks (data-* attributes), structured feeds (sitemap, JSON feed), and guest checkout paths.',
                    'mechanism': 'Enables AI agents to complete tasks programmatically, capturing transactions that would otherwise fall back to competitors.',
                    'effort': 'high'
                }
            })
        else:
            checks.append({
                'check_id': 'EN-07',
                'title': 'Agent-executable surfaces',
                'status': 'pass',
                'evidence': f'Semantic hooks present on {transactional_pages - no_semantic_hooks}/{transactional_pages} '
                            f'pages that offer a transaction ({pages_sampled} pages sampled).'
            })
    else:
        checks.append({
            'check_id': 'EN-07',
            'title': 'Agent-executable surfaces',
            'status': 'not_applicable',
            'evidence': f'Site type is {site_type}, not transactional; agent execution not required.'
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
    parser = argparse.ArgumentParser(description='Engagement audit')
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

    result = run_checks(urls, args.site_type, args.max_pages, args.timeout, args.url)
    
    finished_at = datetime.now(timezone.utc)
    
    output = {
        'skill': 'engagement-audit',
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
