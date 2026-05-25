"""
Hybrid Analytics Scanner v3
- First: Tries sitemap discovery (fast)
- Fallback: Intelligent crawler (discovers by following links)
- Best of both worlds!
"""

import requests
from bs4 import BeautifulSoup
import hashlib
from typing import Dict, List, Optional, Set
import time
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse, urlunparse
import gzip
from collections import deque


def normalize_url(url: str) -> str:
    """Normalize URL for comparison (remove fragments, trailing slashes)"""
    parsed = urlparse(url)
    # Remove fragment, normalize path
    path = parsed.path.rstrip('/')
    if not path:
        path = '/'
    return urlunparse((parsed.scheme, parsed.netloc, path, '', '', ''))


def is_same_domain(url1: str, url2: str) -> bool:
    """Check if two URLs are on the same domain"""
    domain1 = urlparse(url1).netloc.replace('www.', '')
    domain2 = urlparse(url2).netloc.replace('www.', '')
    return domain1 == domain2


def fetch_sitemap_urls(domain: str, max_pages: int = 50) -> List[str]:
    """
    Discover pages from sitemap.xml
    Returns empty list if no sitemap found (crawler will take over)
    """
    sitemap_urls = [
        f"https://{domain}/sitemap.xml",
        f"https://{domain}/sitemap_index.xml",
        f"https://{domain}/sitemap.xml.gz",
        f"https://www.{domain}/sitemap.xml",
        f"https://www.{domain}/sitemap_index.xml"
    ]
    
    session = requests.Session()
    session.headers.update({'User-Agent': 'SEO-Analyzer/3.0'})
    
    discovered_urls = []
    
    for sitemap_url in sitemap_urls:
        try:
            response = session.get(sitemap_url, timeout=10)
            
            if response.status_code != 200:
                continue
            
            # Handle gzip
            content = response.content
            if sitemap_url.endswith('.gz'):
                content = gzip.decompress(content)
            
            # Parse XML
            root = ET.fromstring(content)
            
            # Handle sitemap index
            if 'sitemapindex' in root.tag:
                for sitemap in root.findall('.//{http://www.sitemaps.org/schemas/sitemap/0.9}loc'):
                    try:
                        sub_response = session.get(sitemap.text, timeout=10)
                        if sub_response.status_code == 200:
                            sub_root = ET.fromstring(sub_response.content)
                            for url_elem in sub_root.findall('.//{http://www.sitemaps.org/schemas/sitemap/0.9}loc'):
                                discovered_urls.append(url_elem.text)
                                if len(discovered_urls) >= max_pages:
                                    break
                    except:
                        continue
            else:
                # Regular sitemap
                for url_elem in root.findall('.//{http://www.sitemaps.org/schemas/sitemap/0.9}loc'):
                    discovered_urls.append(url_elem.text)
                    if len(discovered_urls) >= max_pages:
                        break
            
            if discovered_urls:
                break
                
        except Exception as e:
            continue
    
    return discovered_urls[:max_pages]


def crawl_site(start_url: str, max_pages: int = 50, max_depth: int = 3) -> List[str]:
    """
    Intelligent crawler - discovers pages by following internal links
    
    Args:
        start_url: Starting URL (usually homepage)
        max_pages: Maximum pages to discover
        max_depth: Maximum link depth to follow
    
    Returns:
        List of discovered URLs
    """
    session = requests.Session()
    session.headers.update({'User-Agent': 'SEO-Analyzer/3.0'})
    
    discovered_urls: Set[str] = set()
    visited_urls: Set[str] = set()
    queue = deque([(start_url, 0)])  # (url, depth)
    
    base_domain = urlparse(start_url).netloc
    
    while queue and len(discovered_urls) < max_pages:
        current_url, depth = queue.popleft()
        
        # Normalize URL
        normalized_url = normalize_url(current_url)
        
        # Skip if already visited
        if normalized_url in visited_urls:
            continue
        
        # Skip if max depth reached
        if depth > max_depth:
            continue
        
        visited_urls.add(normalized_url)
        discovered_urls.add(current_url)
        
        # Fetch and parse page to find more links
        try:
            response = session.get(current_url, timeout=10)
            
            if response.status_code != 200:
                continue
            
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # Find all links
            for link in soup.find_all('a', href=True):
                href = link['href']
                
                # Convert relative to absolute URL
                absolute_url = urljoin(current_url, href)
                
                # Only follow internal links
                if not is_same_domain(start_url, absolute_url):
                    continue
                
                # Skip common non-content URLs
                parsed = urlparse(absolute_url)
                if any(ext in parsed.path.lower() for ext in ['.pdf', '.jpg', '.png', '.gif', '.css', '.js', '.xml', '.zip']):
                    continue
                
                # Normalize and check if not visited
                normalized = normalize_url(absolute_url)
                if normalized not in visited_urls and len(discovered_urls) < max_pages:
                    queue.append((absolute_url, depth + 1))
            
            # Rate limiting
            time.sleep(0.3)
            
        except Exception as e:
            continue
    
    return list(discovered_urls)


def discover_pages(domain: str, max_pages: int = 50) -> tuple[List[str], str]:
    """
    Hybrid page discovery: tries sitemap first, falls back to crawler
    
    Returns:
        (list of URLs, discovery method)
    """
    # Try sitemap first
    sitemap_urls = fetch_sitemap_urls(domain, max_pages)
    
    if sitemap_urls:
        return sitemap_urls, 'sitemap'
    
    # Fallback to crawler
    start_url = f"https://{domain}"
    crawled_urls = crawl_site(start_url, max_pages=max_pages, max_depth=3)
    
    return crawled_urls, 'crawler'


def scan_page(url: str, timeout: int = 10) -> Dict:
    """Enhanced page scan with content snippets for duplicate tracking"""
    result = {
        'url': url,
        'status': 'failed',
        'issues': [],
        'seo': {},
        'content': {},
        'performance': {}
    }
    
    try:
        start_time = time.time()
        response = requests.get(url, timeout=timeout, headers={'User-Agent': 'SEO-Analyzer/3.0'})
        load_time = (time.time() - start_time) * 1000
        
        result['performance']['load_time_ms'] = round(load_time, 2)
        result['performance']['status_code'] = response.status_code
        result['performance']['page_size_kb'] = round(len(response.content) / 1024, 2)
        
        if response.status_code != 200:
            result['issues'].append(f"HTTP {response.status_code}")
            return result
        
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # === SEO ANALYSIS ===
        title_tag = soup.find('title')
        result['seo']['title'] = {
            'present': title_tag is not None,
            'content': title_tag.get_text(strip=True) if title_tag else None,
            'length': len(title_tag.get_text(strip=True)) if title_tag else 0
        }
        
        meta_desc = soup.find('meta', attrs={'name': 'description'})
        result['seo']['meta_description'] = {
            'present': meta_desc is not None,
            'content': meta_desc.get('content', '') if meta_desc else None,
            'length': len(meta_desc.get('content', '')) if meta_desc else 0
        }
        
        h1_tags = soup.find_all('h1')
        h2_tags = soup.find_all('h2')
        h3_tags = soup.find_all('h3')
        
        result['seo']['headings'] = {
            'h1_count': len(h1_tags),
            'h1_content': [h.get_text(strip=True) for h in h1_tags],
            'h2_count': len(h2_tags),
            'h2_content': [h.get_text(strip=True) for h in h2_tags][:5],
            'h3_count': len(h3_tags)
        }
        
        # === CONTENT ANALYSIS ===
        for tag in soup(['script', 'style', 'nav', 'header', 'footer']):
            tag.decompose()
        
        body_text = soup.get_text(separator=' ', strip=True)
        words = body_text.split()
        
        result['content']['word_count'] = len(words)
        result['content']['body_text_preview'] = ' '.join(words[:100])
        
        meaningful_text = ' '.join(words[:500]).lower()
        content_hash = hashlib.md5(meaningful_text.encode()).hexdigest()
        result['content']['content_hash'] = content_hash
        result['content']['hash_source'] = meaningful_text[:200] + '...'
        
        if title_tag:
            title_hash = hashlib.md5(title_tag.get_text(strip=True).lower().encode()).hexdigest()
            result['seo']['title']['hash'] = title_hash
        
        if meta_desc:
            desc_hash = hashlib.md5(meta_desc.get('content', '').lower().encode()).hexdigest()
            result['seo']['meta_description']['hash'] = desc_hash
        
        images = soup.find_all('img')
        result['content']['image_count'] = len(images)
        result['content']['images_with_alt'] = len([img for img in images if img.get('alt')])
        
        # SEO score
        seo_score = 0
        if result['seo']['title']['present'] and 30 <= result['seo']['title']['length'] <= 60:
            seo_score += 20
        if result['seo']['meta_description']['present'] and 120 <= result['seo']['meta_description']['length'] <= 160:
            seo_score += 20
        if result['seo']['headings']['h1_count'] == 1:
            seo_score += 20
        if result['seo']['headings']['h2_count'] >= 2:
            seo_score += 10
        if result['content']['word_count'] >= 300:
            seo_score += 15
        if result['content']['image_count'] > 0 and result['content']['images_with_alt'] / result['content']['image_count'] > 0.5:
            seo_score += 15
        
        result['seo_score'] = seo_score
        result['status'] = 'success'
        
        if not result['seo']['title']['present']:
            result['issues'].append("Missing title tag")
        if not result['seo']['meta_description']['present']:
            result['issues'].append("Missing meta description")
        if result['seo']['headings']['h1_count'] == 0:
            result['issues'].append("No H1 tag found")
        elif result['seo']['headings']['h1_count'] > 1:
            result['issues'].append(f"Multiple H1 tags ({result['seo']['headings']['h1_count']})")
        
        return result
        
    except requests.Timeout:
        result['issues'].append("Request timeout")
        return result
    except Exception as e:
        result['issues'].append(f"Error: {str(e)}")
        return result


def find_duplicates_enhanced(all_results: List[Dict]) -> Dict:
    """Enhanced duplicate detection with content previews"""
    
    duplicates = {
        'titles': [],
        'descriptions': [],
        'content': []
    }
    
    title_groups = {}
    desc_groups = {}
    content_groups = {}
    
    for result in all_results:
        if result.get('status') != 'success':
            continue
        
        parsed_url = urlparse(result['url'])
        domain = parsed_url.netloc
        page = parsed_url.path or '/'
        
        title_hash = result.get('seo', {}).get('title', {}).get('hash')
        if title_hash:
            if title_hash not in title_groups:
                title_groups[title_hash] = {
                    'title': result['seo']['title']['content'],
                    'pages': []
                }
            title_groups[title_hash]['pages'].append({
                'domain': domain,
                'page': page,
                'url': result['url']
            })
        
        desc_hash = result.get('seo', {}).get('meta_description', {}).get('hash')
        if desc_hash:
            if desc_hash not in desc_groups:
                desc_groups[desc_hash] = {
                    'description': result['seo']['meta_description']['content'],
                    'pages': []
                }
            desc_groups[desc_hash]['pages'].append({
                'domain': domain,
                'page': page,
                'url': result['url']
            })
        
        content_hash = result.get('content', {}).get('content_hash')
        if content_hash:
            if content_hash not in content_groups:
                content_groups[content_hash] = {
                    'preview': result['content']['hash_source'],
                    'hash': content_hash,
                    'word_count': result['content']['word_count'],
                    'pages': []
                }
            content_groups[content_hash]['pages'].append({
                'domain': domain,
                'page': page,
                'url': result['url']
            })
    
    duplicates['titles'] = [v for v in title_groups.values() if len(v['pages']) > 1]
    duplicates['descriptions'] = [v for v in desc_groups.values() if len(v['pages']) > 1]
    duplicates['content'] = [v for v in content_groups.values() if len(v['pages']) > 1]
    
    return duplicates


def scan_all_domains(domains: List[str], max_pages_per_domain: int = 50) -> Dict:
    """
    Hybrid scanner: sitemap + crawler fallback
    Discovers pages intelligently, scans what exists
    """
    
    all_results = []
    domains_data = {}
    
    for domain in domains:
        print(f"\n🔍 Scanning: {domain}")
        
        # Hybrid discovery
        discovered_urls, method = discover_pages(domain, max_pages=max_pages_per_domain)
        
        if method == 'sitemap':
            print(f"  🗺️  Found {len(discovered_urls)} pages via sitemap")
        else:
            print(f"  🕷️  Crawled & found {len(discovered_urls)} pages")
        
        domain_results = {
            'domain': domain,
            'discovery_method': method,
            'pages': {},
            'summary': {
                'total_pages': len(discovered_urls),
                'success': 0,
                'failed': 0,
                'total_issues': 0,
                'avg_seo_score': 0
            }
        }
        
        seo_scores = []
        
        for url in discovered_urls:
            parsed = urlparse(url)
            page_key = parsed.path or '/'
            
            print(f"  → {url}")
            result = scan_page(url)
            
            domain_results['pages'][page_key] = result
            all_results.append(result)
            
            if result['status'] == 'success':
                domain_results['summary']['success'] += 1
                seo_scores.append(result.get('seo_score', 0))
            else:
                domain_results['summary']['failed'] += 1
            
            domain_results['summary']['total_issues'] += len(result.get('issues', []))
            
            time.sleep(0.5)
        
        if seo_scores:
            domain_results['summary']['avg_seo_score'] = round(sum(seo_scores) / len(seo_scores), 1)
        
        domains_data[domain] = domain_results
    
    print("\n🔍 Analyzing duplicates...")
    duplicates = find_duplicates_enhanced(all_results)
    
    print(f"  Found {len(duplicates['titles'])} duplicate title groups")
    print(f"  Found {len(duplicates['descriptions'])} duplicate description groups")
    print(f"  Found {len(duplicates['content'])} duplicate content groups")
    
    return {
        'domains': domains_data,
        'duplicates': duplicates,
        'summary': {
            'total_pages_scanned': len(all_results),
            'success': sum(1 for r in all_results if r['status'] == 'success'),
            'failed': sum(1 for r in all_results if r['status'] == 'failed'),
            'avg_seo_score': round(sum(r.get('seo_score', 0) for r in all_results if r['status'] == 'success') / max(1, sum(1 for r in all_results if r['status'] == 'success')), 1),
            'total_issues': sum(len(r.get('issues', [])) for r in all_results)
        }
    }
