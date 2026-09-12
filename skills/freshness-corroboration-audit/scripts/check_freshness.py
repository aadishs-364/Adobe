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
import re
import sys
from datetime import datetime, timezone
from urllib import parse, request

# Content classes that expire (not evergreen)
EXPIRING_CONTENT = [
    'price', 'pricing', 'availability', 'stock', 'product', 'lineup',
    'personnel', 'contact', 'phone', 'email', 'address', 'team', 'staff'
]


def fetch_html(url: str, timeout: int) -> tuple[str | None, dict | None, str | None]:
    """Fetch HTML. Returns (html, headers, error)."""
    try:
        req = request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (compatible; brand-ai-readiness-audit/1.0; +https://example.com/audit)'
        })
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or 'utf-8'
            return raw.decode(charset, errors='replace'), dict(resp.headers), None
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


def extract_brand_name(html: str) -> str | None:
    """Extract brand/company name from page."""
    # Try og:site_name first
    og_match = re.search(r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\'](.*?)["\']', html, re.IGNORECASE)
    if not og_match:
        og_match = re.search(r'<meta[^>]+content=["\'](.*?)["\'][^>]+property=["\']og:site_name["\']', html, re.IGNORECASE)
    
    if og_match:
        return og_match.group(1).strip()
    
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
    meta_match = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', html, re.IGNORECASE)
    if not meta_match:
        meta_match = re.search(r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']description["\']', html, re.IGNORECASE)
    
    if meta_match:
        desc = meta_match.group(1).strip()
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
    
    price_facts = {}  # url -> price
    brand_names = []
    taglines = []
    
    contradictions = []
    discontinued_pages = []
    has_facts_page = False
    
    for url in sample_urls:
        html, headers, err = fetch_html(url, timeout)
        if err:
            continue
        
        # FC-01: Check for date signals
        date_pub, date_mod = extract_date_from_jsonld(html)
        last_modified = headers.get('Last-Modified') if headers else None
        visible_dates = extract_visible_dates(html)
        
        has_date_signal = bool(date_pub or date_mod or last_modified or visible_dates)
        
        if has_date_signal:
            pages_with_dates += 1
        elif is_expiring_content(url, html):
            expiring_pages_without_dates += 1
        
        # Extract facts for contradiction check
        price = extract_price(html)
        if price:
            price_facts[url] = price
        
        brand_name = extract_brand_name(html)
        if brand_name:
            brand_names.append(brand_name)
        
        tagline = extract_tagline(html)
        if tagline:
            taglines.append((url, tagline))
        
        # FC-03: Check for discontinued-but-live content
        has_discontinued_marker = has_supersession_statement(html)
        if 'discontinued' in html.lower() or 'no longer available' in html.lower():
            discontinued_pages.append((url, has_discontinued_marker))
        
        # FC-05: Check for canonical facts page
        if 'about' in url.lower() or 'brand' in url.lower() or 'company' in url.lower():
            # Simple heuristic - could be a facts page
            if brand_name and len(html) > 1000:
                has_facts_page = True
    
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
    # Check for price contradictions
    if len(price_facts) >= 2:
        prices = list(price_facts.values())
        unique_prices = set(prices)
        
        if len(unique_prices) > 1:
            # Found contradiction
            urls_list = list(price_facts.keys())
            contradictions.append({
                'fact': 'price',
                'url1': urls_list[0],
                'value1': price_facts[urls_list[0]],
                'url2': urls_list[1],
                'value2': price_facts[urls_list[1]]
            })
    
    # Check for tagline contradictions
    if len(taglines) >= 2:
        unique_taglines = {}
        for url, tagline in taglines:
            normalized = tagline.lower().strip()
            if normalized not in unique_taglines:
                unique_taglines[normalized] = (url, tagline)
        
        if len(unique_taglines) > 1:
            items = list(unique_taglines.values())
            if items[0][1] != items[1][1]:  # Different original case
                contradictions.append({
                    'fact': 'tagline',
                    'url1': items[0][0],
                    'value1': items[0][1],
                    'url2': items[1][0],
                    'value2': items[1][1]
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
    else:
        checks.append({
            'check_id': 'FC-02',
            'title': 'No internal factual contradictions',
            'status': 'pass',
            'evidence': f'No contradictory facts detected across {pages_sampled} pages.'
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
    if not has_facts_page:
        checks.append({
            'check_id': 'FC-05',
            'title': 'Canonical facts page exists',
            'status': 'fail',
            'evidence': f'No single quotable page consolidating durable brand facts found in {pages_sampled}-page sample.',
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
            'evidence': 'Canonical facts page detected in sample.'
        })
    
    # FC-06: Brand descriptor is consistent
    if len(brand_names) > 1:
        unique_names = set(brand_names)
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
    args = parser.parse_args()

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
            'pages_sampled': result['pages_sampled']
        },
        'checks': result['checks']
    }
    
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2)
    
    print(f"Wrote {args.out}: {len(result['checks'])} checks, {result['pages_sampled']} pages sampled", file=sys.stderr)


if __name__ == '__main__':
    main()
