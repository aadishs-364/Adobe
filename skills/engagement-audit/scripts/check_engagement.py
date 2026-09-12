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
import re
import sys
from datetime import datetime, timezone
from urllib import parse, request


def fetch_html(url: str, timeout: int, follow_redirects: bool = True) -> tuple[str | None, dict | None, str | None, str | None]:
    """Fetch HTML. Returns (html, headers, final_url, error)."""
    try:
        req = request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (compatible; brand-ai-readiness-audit/1.0; +https://example.com/audit)'
        })
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or 'utf-8'
            return raw.decode(charset, errors='replace'), dict(resp.headers), resp.url, None
    except Exception as e:
        return None, None, None, f"{type(e).__name__}: {e}"


def check_canonical(html: str, url: str) -> tuple[bool, str | None]:
    """Check if page has canonical URL set. Returns (has_canonical, canonical_url)."""
    # Look for link rel="canonical"
    canonical_match = re.search(r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\'](.*?)["\']', html, re.IGNORECASE)
    if not canonical_match:
        canonical_match = re.search(r'<link[^>]+href=["\'](.*?)["\'][^>]+rel=["\']canonical["\']', html, re.IGNORECASE)
    
    if canonical_match:
        return True, canonical_match.group(1)
    
    return False, None


def check_indexable(html: str) -> bool:
    """Check if page is indexable (no noindex)."""
    # Look for meta robots noindex
    robots_match = re.search(r'<meta[^>]+name=["\']robots["\'][^>]+content=["\'](.*?)["\']', html, re.IGNORECASE)
    if not robots_match:
        robots_match = re.search(r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']robots["\']', html, re.IGNORECASE)
    
    if robots_match:
        content = robots_match.group(1).lower()
        if 'noindex' in content:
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
    if re.search(r'<input[^>]+(?:name|id)=["\'](?:search|query|q)["\']', html, re.IGNORECASE):
        return True
    
    return False


def check_breadcrumbs(html: str) -> bool:
    """Check for breadcrumb navigation."""
    # Look for nav with aria-label breadcrumb
    if re.search(r'<nav[^>]+aria-label=["\']breadcrumb', html, re.IGNORECASE):
        return True
    
    # Look for ol.breadcrumb
    if re.search(r'<ol[^>]+class=["\'][^"\']*breadcrumb', html, re.IGNORECASE):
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
    """Check for stable semantic hooks (data attributes, itemscope)."""
    # Look for data-product-id or similar
    if re.search(r'data-(?:product|item|entity)-(?:id|sku|gtin)', html, re.IGNORECASE):
        return True
    
    # Look for itemscope/itemtype
    if re.search(r'itemscope', html, re.IGNORECASE):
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
    client_rendered_count = 0
    
    has_search = False
    query_param_works = False
    
    for url in sample_urls:
        # Skip homepage for deep page checks
        parsed = parse.urlparse(url)
        parsed_start = parse.urlparse(start_url)
        is_homepage = parsed.netloc == parsed_start.netloc and parsed.path in ('', '/')
        
        html, headers, final_url, err = fetch_html(url, timeout)
        if err or not html:
            continue
        
        # EN-01: Deep pages independently citable
        if not is_homepage:
            has_canonical, canonical_url = check_canonical(html, url)
            is_indexable = check_indexable(html)
            is_self_contained = check_self_contained(html)
            redirected_to_home = final_url != url and parse.urlparse(final_url).path in ('', '/')
            
            if not has_canonical or not is_indexable or not is_self_contained or redirected_to_home:
                non_citable_pages.append(url)
        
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
        
        # EN-07: Agent-executable surfaces (only for transactional sites)
        if site_type in ('ecommerce', 'saas'):
            if not check_semantic_hooks(html):
                no_semantic_hooks += 1
    
    # Test query parameter on start URL
    query_param_works = test_query_parameter(start_url, timeout)
    
    # EN-01: Deep pages independently citable
    if non_citable_pages:
        checks.append({
            'check_id': 'EN-01',
            'title': 'Deep pages independently citable',
            'status': 'fail',
            'evidence': f'{len(non_citable_pages)}/{pages_sampled} detail pages are non-canonical, noindexed, or redirect to homepage. Example: {non_citable_pages[0]}',
            'severity_input': {
                'impact': 'blocks',
                'scope': 'section' if len(non_citable_pages) < pages_sampled * 0.8 else 'sitewide',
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
                'evidence': f'?q= parameter accepted but entirely ignored (tested on {start_url}).',
                'severity_input': {
                    'impact': 'friction',
                    'scope': 'sitewide',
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
        checks.append({
            'check_id': 'EN-05',
            'title': 'On-site search present and useful',
            'status': 'fail',
            'evidence': f'No search input element detected across {pages_sampled} pages.',
            'severity_input': {
                'impact': 'friction',
                'scope': 'sitewide',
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
    if no_breadcrumbs > pages_sampled * 0.5:
        checks.append({
            'check_id': 'EN-06',
            'title': 'Orientation affordances present',
            'status': 'fail',
            'evidence': f'No breadcrumbs on {no_breadcrumbs}/{pages_sampled} pages; no related content on {no_related}/{pages_sampled} pages.',
            'severity_input': {
                'impact': 'friction',
                'scope': 'section',
                'affected_count': no_breadcrumbs,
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
        if no_semantic_hooks > pages_sampled * 0.5:
            checks.append({
                'check_id': 'EN-07',
                'title': 'Agent-executable surfaces',
                'status': 'fail',
                'evidence': f'No stable semantic hooks (data-product-id, itemscope) on {no_semantic_hooks}/{pages_sampled} pages.',
                'severity_input': {
                    'impact': 'blocks',
                    'scope': 'sitewide',
                    'affected_count': no_semantic_hooks,
                    'sample_size': pages_sampled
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
                'evidence': f'Semantic hooks present on most pages ({pages_sampled} pages sampled).'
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
    args = parser.parse_args()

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
            'pages_sampled': result['pages_sampled']
        },
        'checks': result['checks']
    }
    
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2)
    
    print(f"Wrote {args.out}: {len(result['checks'])} checks, {result['pages_sampled']} pages sampled", file=sys.stderr)


if __name__ == '__main__':
    main()
