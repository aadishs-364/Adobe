#!/usr/bin/env python3
"""
structured-data-entity-audit: check whether machines can understand what facts
mean and which entity they belong to.

Stdlib only, read-only, GET/HEAD only. Emits the shared check-output contract
(schemas/check-output.schema.json) on stdout or to --out.

Design notes:
  * Parse all JSON-LD blocks; a malformed block is worse than none.
  * Map expected types to site_type to avoid false positives.
  * Open Graph is noted but does NOT satisfy SD-01.
  * Name collision needs evidence; inconclusive when cannot establish.
  * Markup contradicting visible content (SD-03) is the highest-value check.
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

# Expected schema.org types by site_type
EXPECTED_TYPES = {
    'ecommerce': {
        'required': ['Product', 'Offer', 'Organization'],
        'optional': ['BreadcrumbList'],
        'never': ['NewsArticle', 'Article', 'Recipe']
    },
    'editorial': {
        'required': ['Article', 'Person', 'Organization'],
        'optional': ['NewsArticle'],
        'never': ['Product', 'Offer']
    },
    'saas': {
        'required': ['Organization'],
        'optional': ['SoftwareApplication', 'Service', 'FAQPage'],
        'never': []
    },
    'local-business': {
        'required': ['LocalBusiness', 'PostalAddress', 'Organization'],
        'optional': ['OpeningHoursSpecification'],
        'never': ['Product']
    },
    'brochure': {
        'required': ['Organization'],
        'optional': ['WebSite'],
        'never': []
    },
    'unknown': {
        'required': ['Organization'],
        'optional': ['WebSite'],
        'never': []
    }
}

# Common/ambiguous brand names that pose collision risk
COMMON_NAMES = [
    'apple', 'amazon', 'mercury', 'atlas', 'phoenix', 'omega', 'delta', 
    'summit', 'vertex', 'axis', 'prime', 'nexus', 'fusion', 'quantum'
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


def fetch_html(url: str, timeout: int) -> tuple[str | None, str | None]:
    """Fetch HTML. Returns (html, error). Memoized: each URL is fetched once."""
    if url in _CACHE:
        return _CACHE[url]
    if out_of_time():
        return None, "budget exhausted before fetch"
    timeout = clamp_timeout(timeout)
    result = _fetch_html_uncached(url, timeout)
    _CACHE[url] = result
    return result


def _fetch_html_uncached(url: str, timeout: int) -> tuple[str | None, str | None]:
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


def extract_jsonld_blocks(html: str) -> list[tuple[str, dict | None, str | None]]:
    """Extract all JSON-LD blocks. Returns list of (raw_text, parsed_dict, error)."""
    blocks = []
    pattern = r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>'
    matches = re.findall(pattern, html, re.IGNORECASE | re.DOTALL)
    
    for raw in matches:
        try:
            parsed = json.loads(raw.strip())
            blocks.append((raw.strip(), parsed, None))
        except json.JSONDecodeError as e:
            blocks.append((raw.strip(), None, str(e)))
    
    return blocks


# URL shapes that stores use for a single item's detail page. Listing paths
# like /collections/ and /category/ are deliberately excluded: they are
# supposed to carry ItemList, not Product.
PRODUCT_URL_RE = re.compile(r'/(?:products?|item|dp|sku|p)/[^/]+', re.IGNORECASE)

_HEAD_TAG_RE = re.compile(r'<(?:meta|link)\b[^>]*>', re.IGNORECASE)
_ATTR_RE = re.compile(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')


def head_tag_attrs(html: str):
    """Yield an attribute dict for every meta/link tag.

    Isolates the tag first, then reads its attributes. Matching a key attribute
    and its value in a single pattern requires allowing both attribute orders,
    and that alternation combined with a lazy value group backtracks
    catastrophically on real pages -- one large homepage took over nine minutes.
    This is linear, and it handles arbitrary attribute order for free.
    """
    for tag in _HEAD_TAG_RE.findall(html):
        attrs = {}
        for name, dq, sq in _ATTR_RE.findall(tag):
            attrs[name.lower()] = dq if dq else sq
        yield attrs


def tag_value(html: str, key_attr: str, key_value: str, want: str = 'content') -> str | None:
    """Read `want` off the first meta/link tag whose key_attr equals key_value."""
    for attrs in head_tag_attrs(html):
        if attrs.get(key_attr, '').lower() == key_value and want in attrs:
            return attrs[want]
    return None


def extract_opengraph(html: str) -> dict:
    """Extract Open Graph meta tags."""
    og = {}
    for attrs in head_tag_attrs(html):
        # Spec says og:* belongs on `property`, but `name` is common enough in
        # the wild that ignoring it would report absent tags that are present.
        key = attrs.get('property') or attrs.get('name') or ''
        if key.lower().startswith('og:') and 'content' in attrs:
            og.setdefault(key[3:], attrs['content'])
    return og


def get_types_from_jsonld(data: dict | list) -> set[str]:
    """Recursively extract all @type values from JSON-LD."""
    types = set()
    
    if isinstance(data, dict):
        if '@type' in data:
            t = data['@type']
            if isinstance(t, str):
                types.add(t)
            elif isinstance(t, list):
                types.update(t)
        
        for value in data.values():
            types.update(get_types_from_jsonld(value))
    
    elif isinstance(data, list):
        for item in data:
            types.update(get_types_from_jsonld(item))
    
    return types


def find_organization(data: dict | list) -> dict | None:
    """Find Organization entity in JSON-LD."""
    if isinstance(data, dict):
        if data.get('@type') == 'Organization':
            return data
        
        for value in data.values():
            result = find_organization(value)
            if result:
                return result
    
    elif isinstance(data, list):
        for item in data:
            result = find_organization(item)
            if result:
                return result
    
    return None


def extract_price_from_markup(data: dict | list) -> str | None:
    """Extract price from JSON-LD."""
    if isinstance(data, dict):
        if 'offers' in data:
            offers = data['offers']
            if isinstance(offers, dict) and 'price' in offers:
                return str(offers['price'])
            elif isinstance(offers, list) and offers and isinstance(offers[0], dict) and 'price' in offers[0]:
                return str(offers[0]['price'])
        
        if 'price' in data:
            return str(data['price'])
        
        for value in data.values():
            result = extract_price_from_markup(value)
            if result:
                return result
    
    elif isinstance(data, list):
        for item in data:
            result = extract_price_from_markup(item)
            if result:
                return result
    
    return None


def extract_price_from_visible(html: str) -> str | None:
    """Extract visible price from HTML."""
    # Remove script tags
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    
    # Look for currency symbols
    currency_pattern = r'[\$£€¥₹]\s*(\d+(?:[.,]\d+)?)'
    match = re.search(currency_pattern, clean)
    if match:
        return match.group(1)
    
    return None


def extract_availability_from_markup(data: dict | list) -> str | None:
    """Extract availability from JSON-LD."""
    if isinstance(data, dict):
        if 'offers' in data:
            offers = data['offers']
            if isinstance(offers, dict) and 'availability' in offers:
                avail = str(offers['availability'])
                # Normalize schema.org URLs
                if 'InStock' in avail:
                    return 'in stock'
                elif 'OutOfStock' in avail:
                    return 'out of stock'
                return avail
            elif isinstance(offers, list) and offers and isinstance(offers[0], dict) and 'availability' in offers[0]:
                avail = str(offers[0]['availability'])
                if 'InStock' in avail:
                    return 'in stock'
                elif 'OutOfStock' in avail:
                    return 'out of stock'
                return avail
        
        if 'availability' in data:
            avail = str(data['availability'])
            if 'InStock' in avail:
                return 'in stock'
            elif 'OutOfStock' in avail:
                return 'out of stock'
            return avail
        
        for value in data.values():
            result = extract_availability_from_markup(value)
            if result:
                return result
    
    elif isinstance(data, list):
        for item in data:
            result = extract_availability_from_markup(item)
            if result:
                return result
    
    return None


def extract_availability_from_visible(html: str) -> str | None:
    """Extract visible availability from HTML."""
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    
    availability_pattern = r'\b(in\s*stock|out\s*of\s*stock)\b'
    match = re.search(availability_pattern, clean, re.IGNORECASE)
    if match:
        return match.group(0).lower()
    
    return None


def check_name_collision_risk(brand_name: str) -> bool:
    """Check whether the brand name collides with an existing common noun.

    What makes a name ambiguous is that it is already a word with another
    referent -- Apple, Delta, Summit -- so a retrieval system has to decide which
    entity is meant. Length is unrelated to that and was previously the deciding
    test: any single-word name under eight characters was called ambiguous, which
    is precisely backwards. Coined short names like Zillow, Stripe and Kodak are
    among the most distinctive identifiers in existence, and calling them a
    collision risk raised a high-severity finding on most short-named brands.
    """
    if not brand_name:
        return False

    # Whole-word match only. Substring matching in both directions meant
    # 'prime' flagged "Primer" and a two-letter name matched by being contained
    # in an entry, neither of which is a name collision.
    words = set(re.findall(r'[a-z]+', brand_name.lower()))
    return bool(words & set(COMMON_NAMES))


def extract_brand_descriptor(html: str) -> str | None:
    """Extract brand descriptor/tagline from visible content."""
    # Look for common descriptor patterns
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
    
    # Try meta description first
    desc = tag_value(html, 'name', 'description')
    if desc:
        return desc.strip()

    return None


def run_checks(urls: list[str], site_type: str, max_pages: int, timeout: int, is_homepage: callable) -> dict:
    """Run all structured data checks on the sample."""
    
    checks = []
    pages_sampled = min(len(urls), max_pages)
    sample_urls = urls[:pages_sampled]
    
    # Track data across pages
    all_types = set()
    parse_errors = []
    markup_contradictions = []
    has_og = False
    org_on_homepage = None
    org_sameAs = None
    brand_name = None
    brand_descriptors = []
    
    product_pages = []
    article_pages = []
    
    fetched_ok = 0
    for url in sample_urls:
        if out_of_time():
            break
        html, err = fetch_html(url, timeout)
        if err:
            continue
        fetched_ok += 1
        
        # Extract JSON-LD
        jsonld_blocks = extract_jsonld_blocks(html)
        
        for raw, parsed, parse_err in jsonld_blocks:
            if parse_err:
                parse_errors.append((url, parse_err))
            elif parsed:
                types = get_types_from_jsonld(parsed)
                all_types.update(types)
                
                # Check if this is a product or article page
                if 'Product' in types:
                    product_pages.append(url)
                if 'Article' in types or 'NewsArticle' in types:
                    article_pages.append(url)
                
                # SD-03: Check markup vs visible content
                if site_type == 'ecommerce' and 'Product' in types:
                    markup_price = extract_price_from_markup(parsed)
                    visible_price = extract_price_from_visible(html)
                    
                    if markup_price and visible_price and markup_price != visible_price:
                        markup_contradictions.append((url, 'price', markup_price, visible_price))
                    
                    markup_avail = extract_availability_from_markup(parsed)
                    visible_avail = extract_availability_from_visible(html)
                    
                    if markup_avail and visible_avail and markup_avail != visible_avail:
                        markup_contradictions.append((url, 'availability', markup_avail, visible_avail))
                
                # Check for Organization
                org = find_organization(parsed)
                if org:
                    # The organisation's own description is the brand's canonical
                    # self-statement, and it should read the same wherever the
                    # entity is declared.
                    org_description = org.get('description')
                    if isinstance(org_description, str) and org_description.strip():
                        brand_descriptors.append(org_description.strip())
                    if is_homepage(url):
                        org_on_homepage = org
                        brand_name = org.get('name')
                        org_sameAs = org.get('sameAs')

        # Extract Open Graph
        og = extract_opengraph(html)
        if og:
            has_og = True
            if 'site_name' in og and not brand_name:
                brand_name = og['site_name']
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
                'check_id': 'SD-00',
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
    
    # SD-01: Expected structured data present
    expected = EXPECTED_TYPES.get(site_type, EXPECTED_TYPES['unknown'])
    missing_types = []
    
    for req_type in expected['required']:
        # Special handling for Article/NewsArticle (either satisfies)
        if req_type == 'Article' and 'NewsArticle' not in all_types and 'Article' not in all_types:
            missing_types.append(req_type)
        elif req_type != 'Article' and req_type not in all_types:
            missing_types.append(req_type)
    
    if missing_types:
        # Calculate affected pages
        if 'Product' in missing_types and site_type == 'ecommerce':
            # The denominator is pages that look like product detail pages, not
            # every page in the sample. Subtracting the marked-up pages from the
            # sample counts the homepage, the returns policy and the about page
            # as product pages missing Product markup -- a number that is both
            # wrong and unfixable, because those pages should not carry it.
            candidates = [u for u in sample_urls if PRODUCT_URL_RE.search(parse.urlsplit(u).path)]
            affected = len([u for u in candidates if u not in product_pages])
            checks.append({
                'check_id': 'SD-01',
                'title': 'Expected structured data present',
                'status': 'fail' if affected else 'inconclusive',
                'evidence': (f'0/{len(candidates)} product detail pages in the {pages_sampled}-page '
                             'sample contain Product JSON-LD.') if affected else
                            (f'Product JSON-LD is absent, but no product detail page appeared in the '
                             f'{pages_sampled}-page sample, so there was nothing to check it on.'),
                'severity_input': {
                    'impact': 'degrades',
                    'scope': 'section',
                    'affected_count': affected,
                    'sample_size': pages_sampled
                },
                'suggested_action': {
                    'summary': f'Add {", ".join(missing_types)} JSON-LD markup to relevant pages.',
                    'mechanism': 'Provides semantic context that helps AI systems understand and extract facts correctly.',
                    'effort': 'medium'
                }
            })
        elif 'Article' in missing_types and site_type == 'editorial':
            affected = pages_sampled - len(article_pages)
            checks.append({
                'check_id': 'SD-01',
                'title': 'Expected structured data present',
                'status': 'fail',
                'evidence': f'Article or NewsArticle type expected for editorial but absent across {pages_sampled}-page sample.',
                'severity_input': {
                    'impact': 'degrades',
                    'scope': 'sitewide' if affected > pages_sampled * 0.8 else 'section',
                    'affected_count': affected,
                    'sample_size': pages_sampled
                },
                'suggested_action': {
                    'summary': 'Add Article JSON-LD markup to content pages.',
                    'mechanism': 'Helps AI systems identify and attribute editorial content correctly.',
                    'effort': 'medium'
                }
            })
        else:
            checks.append({
                'check_id': 'SD-01',
                'title': 'Expected structured data present',
                'status': 'fail',
                # Naming an unresolved site type as the justification reads as a
                # non-reason ("expected for site_type=unknown"). Organization
                # applies to any site that represents an entity, so say that.
                'evidence': f'{", ".join(missing_types)} absent across the {pages_sampled}-page sample. '
                            + (f'Expected for a {site_type} site.' if site_type != 'unknown'
                               else 'Expected on any site that represents a named organisation, '
                                    'regardless of site type.'),
                'severity_input': {
                    'impact': 'degrades',
                    'scope': 'sitewide',
                    'affected_count': pages_sampled,
                    'sample_size': pages_sampled
                },
                'suggested_action': {
                    'summary': f'Add {", ".join(missing_types)} JSON-LD markup.',
                    'mechanism': 'Provides semantic context for AI fact extraction.',
                    'effort': 'medium'
                }
            })
    else:
        checks.append({
            'check_id': 'SD-01',
            'title': 'Expected structured data present',
            'status': 'pass',
            'evidence': f'Expected schema.org types present across {pages_sampled}-page sample.'
        })
    
    # SD-02: Structured data parses
    if parse_errors:
        example = parse_errors[0]
        checks.append({
            'check_id': 'SD-02',
            'title': 'Structured data parses',
            'status': 'fail',
            'evidence': f'Malformed JSON-LD on {len(parse_errors)}/{pages_sampled} pages. Example: {example[0]} - {example[1][:100]}',
            'severity_input': {
                'impact': 'distorts',
                'scope': 'sampled',
                'affected_count': len(parse_errors),
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Fix JSON-LD syntax errors.',
                'mechanism': 'Malformed markup is worse than none - it appears as a signal but delivers nothing, causing extraction failures.',
                'effort': 'low'
            }
        })
    else:
        checks.append({
            'check_id': 'SD-02',
            'title': 'Structured data parses',
            'status': 'pass',
            'evidence': f'All JSON-LD blocks parse successfully ({pages_sampled} pages sampled).'
        })
    
    # SD-03: Markup agrees with visible content
    if markup_contradictions:
        example = markup_contradictions[0]
        checks.append({
            'check_id': 'SD-03',
            'title': 'Markup agrees with visible content',
            'status': 'fail',
            'evidence': f'Marked-up {example[1]} contradicts visible content on {len(markup_contradictions)}/{pages_sampled} pages. Example: markup says "{example[2]}", page shows "{example[3]}" at {example[0]}',
            'severity_input': {
                'impact': 'distorts',
                'scope': 'sampled',
                'affected_count': len(markup_contradictions),
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Ensure structured data matches visible page content exactly.',
                'mechanism': 'Contradictory markup causes AI systems to confidently extract and repeat wrong facts.',
                'effort': 'medium'
            }
        })
    else:
        checks.append({
            'check_id': 'SD-03',
            'title': 'Markup agrees with visible content',
            'status': 'pass',
            'evidence': f'Structured data consistent with visible content ({pages_sampled} pages sampled).'
        })
    
    # SD-04: Organization entity defined
    if not org_on_homepage and 'Organization' in missing_types:
        # SD-01 already reports Organization as absent everywhere, and the
        # homepage is part of that sample. Raising SD-04 too would list one
        # missing block as two problems with two separate fixes.
        checks.append({
            'check_id': 'SD-04',
            'title': 'Organization entity defined',
            'status': 'not_applicable',
            'evidence': 'Organization is absent site-wide; reported once under SD-01 rather than '
                        'again for the homepage specifically.'
        })
    elif not org_on_homepage:
        checks.append({
            'check_id': 'SD-04',
            'title': 'Organization entity defined',
            'status': 'fail',
            'evidence': f'Organization JSON-LD appears elsewhere on the site but not on the homepage, '
                        f'which is the page most likely to be cited for brand facts.',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'sitewide',
                'affected_count': 1,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Add Organization JSON-LD to homepage with name, url, logo.',
                'mechanism': 'Establishes canonical brand identity for AI systems to reference.',
                'effort': 'low'
            }
        })
    else:
        checks.append({
            'check_id': 'SD-04',
            'title': 'Organization entity defined',
            'status': 'pass',
            'evidence': 'Organization entity present on homepage.'
        })
    
    # SD-05: sameAs links present
    if org_on_homepage and (not org_sameAs or len(org_sameAs) == 0):
        checks.append({
            'check_id': 'SD-05',
            'title': 'sameAs links present',
            'status': 'fail',
            'evidence': 'Organization exists but has no sameAs profile links.',
            'severity_input': {
                'impact': 'degrades',
                'scope': 'sitewide',
                'affected_count': 1,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Add sameAs array to Organization with links to official social profiles, Wikipedia, Wikidata.',
                'mechanism': 'Helps disambiguate the entity and establish authoritative identity signals.',
                'effort': 'low'
            }
        })
    elif not org_on_homepage:
        checks.append({
            'check_id': 'SD-05',
            'title': 'sameAs links present',
            'status': 'not_applicable',
            'evidence': 'No Organization entity to check.'
        })
    else:
        checks.append({
            'check_id': 'SD-05',
            'title': 'sameAs links present',
            'status': 'pass',
            'evidence': f'Organization has {len(org_sameAs)} sameAs links.'
        })
    
    # SD-06: Entity disambiguation
    collision_risk = check_name_collision_risk(brand_name) if brand_name else False
    
    if collision_risk and (not org_sameAs or len(org_sameAs) == 0):
        checks.append({
            'check_id': 'SD-06',
            'title': 'Entity disambiguation',
            'status': 'fail',
            'evidence': f'Brand name "{brand_name}" is ambiguous/common, and no sameAs or distinguishing descriptor published.',
            'severity_input': {
                'impact': 'distorts',
                'scope': 'sitewide',
                'affected_count': 1,
                'sample_size': pages_sampled
            },
            'suggested_action': {
                'summary': 'Add sameAs links and/or a consistent distinguishing descriptor (e.g., "Apple Inc." not just "Apple").',
                'mechanism': 'Prevents AI systems from merging this entity with other similarly-named entities.',
                'effort': 'low'
            }
        })
    elif not brand_name:
        checks.append({
            'check_id': 'SD-06',
            'title': 'Entity disambiguation',
            'status': 'inconclusive',
            'evidence': 'Cannot assess collision risk without brand name.'
        })
    else:
        checks.append({
            'check_id': 'SD-06',
            'title': 'Entity disambiguation',
            'status': 'pass',
            'evidence': f'Brand name "{brand_name}" has low collision risk or sufficient disambiguating signals.'
        })
    
    # SD-07: Brand descriptor is consistent
    # Compares the Organization's own description, not each page's meta
    # description. Per-page meta descriptions are supposed to differ -- reading
    # them as competing brand descriptors reported 22 of 25 pages as an
    # inconsistency on sites that were doing it correctly.
    if len(brand_descriptors) > 1:
        # Check for material differences
        unique_descriptors = set(d.lower().strip() for d in brand_descriptors)
        if len(unique_descriptors) > 1:
            example = sorted(unique_descriptors)[:2]
            checks.append({
                'check_id': 'SD-07',
                'title': 'Canonical brand descriptor consistent',
                'status': 'fail',
                'evidence': f'Organization.description differs between pages: "{example[0][:90]}" vs '
                            f'"{example[1][:90]}" ({len(unique_descriptors)} distinct values across {pages_sampled} pages).',
                'severity_input': {
                    'impact': 'degrades',
                    'scope': 'sampled',
                    'affected_count': len(unique_descriptors),
                    'sample_size': pages_sampled
                },
                'suggested_action': {
                    'summary': 'Use a single canonical brand descriptor consistently across all pages.',
                    'mechanism': 'Inconsistent descriptions confuse entity resolution and dilute brand signals.',
                    'effort': 'low'
                }
            })
        else:
            checks.append({
                'check_id': 'SD-07',
                'title': 'Canonical brand descriptor consistent',
                'status': 'pass',
                'evidence': f'Organization.description identical on all {len(brand_descriptors)} pages that declare it.'
            })
    elif brand_descriptors:
        checks.append({
            'check_id': 'SD-07',
            'title': 'Canonical brand descriptor consistent',
            'status': 'pass',
            'evidence': f'Organization.description declared on one page in the {pages_sampled}-page sample; '
                        'nothing contradicts it.'
        })
    else:
        checks.append({
            'check_id': 'SD-07',
            'title': 'Canonical brand descriptor consistent',
            'status': 'inconclusive',
            'evidence': f'No Organization.description found in the {pages_sampled}-page sample, so descriptor '
                        'consistency could not be assessed.'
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
    parser = argparse.ArgumentParser(description='Structured data and entity audit')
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
    
    # Simple homepage detection
    parsed_start = parse.urlparse(args.url)
    
    def is_homepage(url: str) -> bool:
        parsed = parse.urlparse(url)
        return parsed.netloc == parsed_start.netloc and parsed.path in ('', '/')
    
    urls = load_sample(args.urls_file, args.url, args.max_pages)

    result = run_checks(urls, args.site_type, args.max_pages, args.timeout, is_homepage)
    
    finished_at = datetime.now(timezone.utc)
    
    output = {
        'skill': 'structured-data-entity-audit',
        'target': {
            'site': parsed_start.netloc,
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
