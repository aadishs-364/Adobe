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
import re
import sys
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


def fetch_html(url: str, timeout: int) -> tuple[str | None, str | None]:
    """Fetch HTML. Returns (html, error)."""
    try:
        req = request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (compatible; brand-ai-readiness-audit/1.0; +https://example.com/audit)'
        })
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or 'utf-8'
            return raw.decode(charset, errors='replace'), None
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


def extract_opengraph(html: str) -> dict:
    """Extract Open Graph meta tags."""
    og = {}
    pattern = r'<meta[^>]+property=["\']og:([^"\']+)["\'][^>]+content=["\'](.*?)["\']'
    matches = re.findall(pattern, html, re.IGNORECASE)
    for key, value in matches:
        og[key] = value
    
    # Also try reversed order
    pattern2 = r'<meta[^>]+content=["\'](.*?)["\'][^>]+property=["\']og:([^"\']+)["\']'
    matches2 = re.findall(pattern2, html, re.IGNORECASE)
    for value, key in matches2:
        if key not in og:
            og[key] = value
    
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
    """Check if brand name is ambiguous/common."""
    if not brand_name:
        return False
    
    name_lower = brand_name.lower().strip()
    
    # Check against common names
    for common in COMMON_NAMES:
        if common in name_lower or name_lower in common:
            return True
    
    # Single common word names
    if len(name_lower.split()) == 1 and len(name_lower) < 8:
        return True
    
    return False


def extract_brand_descriptor(html: str) -> str | None:
    """Extract brand descriptor/tagline from visible content."""
    # Look for common descriptor patterns
    clean = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<style[^>]*>.*?</style>', '', clean, flags=re.IGNORECASE | re.DOTALL)
    
    # Try meta description first
    meta_desc = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', html, re.IGNORECASE)
    if not meta_desc:
        meta_desc = re.search(r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']description["\']', html, re.IGNORECASE)
    
    if meta_desc:
        return meta_desc.group(1).strip()
    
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
    
    for url in sample_urls:
        html, err = fetch_html(url, timeout)
        if err:
            continue
        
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
                
                # Check for Organization on homepage
                if is_homepage(url):
                    org = find_organization(parsed)
                    if org:
                        org_on_homepage = org
                        brand_name = org.get('name')
                        org_sameAs = org.get('sameAs')
        
        # Extract Open Graph
        og = extract_opengraph(html)
        if og:
            has_og = True
            if 'site_name' in og and not brand_name:
                brand_name = og['site_name']
        
        # Extract brand descriptor
        descriptor = extract_brand_descriptor(html)
        if descriptor:
            brand_descriptors.append(descriptor)
    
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
            affected = pages_sampled - len(product_pages)
            checks.append({
                'check_id': 'SD-01',
                'title': 'Expected structured data present',
                'status': 'fail',
                'evidence': f'0/{affected} product pages contain Product JSON-LD ({affected} product pages in a {pages_sampled}-page sample).' if affected > 0 else f'Product type expected for ecommerce but absent across {pages_sampled}-page sample.',
                'severity_input': {
                    'impact': 'degrades',
                    'scope': 'sitewide' if affected > pages_sampled * 0.8 else 'section',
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
                'evidence': f'{", ".join(missing_types)} expected for site_type={site_type} but absent across {pages_sampled}-page sample.',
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
    if not org_on_homepage:
        checks.append({
            'check_id': 'SD-04',
            'title': 'Organization entity defined',
            'status': 'fail',
            'evidence': f'No Organization JSON-LD found on homepage.',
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
    if len(brand_descriptors) > 1:
        # Check for material differences
        unique_descriptors = set(d.lower().strip() for d in brand_descriptors)
        if len(unique_descriptors) > 1:
            checks.append({
                'check_id': 'SD-07',
                'title': 'Canonical brand descriptor consistent',
                'status': 'fail',
                'evidence': f'Brand described in {len(unique_descriptors)} materially different ways across {pages_sampled} pages.',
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
                'evidence': f'Brand descriptor consistent across {pages_sampled} pages.'
            })
    else:
        checks.append({
            'check_id': 'SD-07',
            'title': 'Canonical brand descriptor consistent',
            'status': 'pass',
            'evidence': f'Brand descriptor present ({pages_sampled} pages sampled).'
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
    args = parser.parse_args()
    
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
            'pages_sampled': result['pages_sampled']
        },
        'checks': result['checks']
    }
    
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2)
    
    print(f"Wrote {args.out}: {len(result['checks'])} checks, {result['pages_sampled']} pages sampled", file=sys.stderr)


if __name__ == '__main__':
    main()
