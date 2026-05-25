"""
Analytics Scanner - Quick SEO and Technical Analysis
Performs fast automated checks for SEO health, duplicates, and basic performance
"""

import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
import time
import hashlib
from typing import Dict, List, Optional
import re


class AnalyticsScanner:
    """Quick SEO scanner for domains"""
    
    def __init__(self, timeout: int = 10):
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
    
    def scan_page(self, url: str) -> Dict:
        """
        Scan a single page for SEO metrics
        Returns dict with SEO scores and issues
        """
        result = {
            'url': url,
            'status': 'error',
            'status_code': None,
            'load_time_ms': 0,
            'page_size_kb': 0,
            'seo': {},
            'issues': [],
            'content_hash': None,
            'checked_at': time.strftime('%Y-%m-%d %H:%M:%S')
        }
        
        try:
            # Fetch page with timing
            start = time.time()
            response = self.session.get(url, timeout=self.timeout, allow_redirects=True)
            load_time = (time.time() - start) * 1000  # ms
            
            result['status_code'] = response.status_code
            result['load_time_ms'] = round(load_time, 2)
            result['page_size_kb'] = round(len(response.content) / 1024, 2)
            
            if response.status_code != 200:
                result['status'] = 'failed'
                result['issues'].append(f'HTTP {response.status_code}')
                return result
            
            # Parse HTML
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # SEO Analysis
            seo = self._analyze_seo(soup, url)
            result['seo'] = seo
            
            # Generate content hash for duplicate detection
            text_content = soup.get_text(separator=' ', strip=True)
            result['content_hash'] = hashlib.md5(text_content.encode('utf-8')).hexdigest()
            
            # Collect issues
            issues = self._find_issues(seo, load_time, result['page_size_kb'])
            result['issues'] = issues
            
            # Calculate SEO score
            result['seo_score'] = self._calculate_seo_score(seo, issues)
            result['status'] = 'success'
            
        except requests.Timeout:
            result['issues'].append('Request timeout')
        except requests.RequestException as e:
            result['issues'].append(f'Request error: {str(e)[:100]}')
        except Exception as e:
            result['issues'].append(f'Analysis error: {str(e)[:100]}')
        
        return result
    
    def _analyze_seo(self, soup: BeautifulSoup, url: str) -> Dict:
        """Extract SEO elements from page"""
        seo = {}
        
        # Title tag
        title_tag = soup.find('title')
        seo['title'] = {
            'present': title_tag is not None,
            'content': title_tag.get_text(strip=True) if title_tag else None,
            'length': len(title_tag.get_text(strip=True)) if title_tag else 0
        }
        
        # Meta description
        meta_desc = soup.find('meta', attrs={'name': 'description'})
        desc_content = meta_desc.get('content', '').strip() if meta_desc else ''
        seo['meta_description'] = {
            'present': meta_desc is not None and len(desc_content) > 0,
            'content': desc_content if desc_content else None,
            'length': len(desc_content)
        }
        
        # Headings
        h1_tags = soup.find_all('h1')
        seo['headings'] = {
            'h1_count': len(h1_tags),
            'h1_content': [h.get_text(strip=True) for h in h1_tags[:3]],
            'h2_count': len(soup.find_all('h2')),
            'h3_count': len(soup.find_all('h3'))
        }
        
        # Content metrics
        text_content = soup.get_text(separator=' ', strip=True)
        words = re.findall(r'\w+', text_content)
        seo['content'] = {
            'word_count': len(words),
            'text_length': len(text_content)
        }
        
        # Images
        images = soup.find_all('img')
        images_without_alt = [img for img in images if not img.get('alt', '').strip()]
        seo['images'] = {
            'total': len(images),
            'missing_alt': len(images_without_alt)
        }
        
        # Schema markup
        schema_tags = soup.find_all('script', type='application/ld+json')
        seo['schema'] = {
            'present': len(schema_tags) > 0,
            'count': len(schema_tags)
        }
        
        # Canonical
        canonical = soup.find('link', rel='canonical')
        seo['canonical'] = {
            'present': canonical is not None,
            'href': canonical.get('href') if canonical else None
        }
        
        # Mobile viewport
        viewport = soup.find('meta', attrs={'name': 'viewport'})
        seo['mobile'] = {
            'viewport_present': viewport is not None
        }
        
        # Open Graph
        og_title = soup.find('meta', property='og:title')
        og_desc = soup.find('meta', property='og:description')
        seo['open_graph'] = {
            'title_present': og_title is not None,
            'description_present': og_desc is not None
        }
        
        return seo
    
    def _find_issues(self, seo: Dict, load_time: float, page_size: float) -> List[str]:
        """Identify SEO issues"""
        issues = []
        
        # Title issues
        if not seo['title']['present']:
            issues.append('Missing title tag')
        elif seo['title']['length'] < 30:
            issues.append('Title too short (<30 chars)')
        elif seo['title']['length'] > 60:
            issues.append('Title too long (>60 chars)')
        
        # Meta description issues
        if not seo['meta_description']['present']:
            issues.append('Missing meta description')
        elif seo['meta_description']['length'] < 120:
            issues.append('Meta description too short (<120 chars)')
        elif seo['meta_description']['length'] > 160:
            issues.append('Meta description too long (>160 chars)')
        
        # Heading issues
        if seo['headings']['h1_count'] == 0:
            issues.append('Missing H1 tag')
        elif seo['headings']['h1_count'] > 1:
            issues.append(f'Multiple H1 tags ({seo["headings"]["h1_count"]})')
        
        # Content issues
        if seo['content']['word_count'] < 300:
            issues.append(f'Low word count ({seo["content"]["word_count"]})')
        
        # Image issues
        if seo['images']['missing_alt'] > 0:
            issues.append(f'{seo["images"]["missing_alt"]} images missing alt text')
        
        # Technical issues
        if not seo['schema']['present']:
            issues.append('No schema markup detected')
        
        if not seo['mobile']['viewport_present']:
            issues.append('Missing viewport meta tag')
        
        # Performance issues
        if load_time > 3000:
            issues.append(f'Slow load time ({round(load_time/1000, 1)}s)')
        
        if page_size > 2000:
            issues.append(f'Large page size ({round(page_size/1024, 1)}MB)')
        
        return issues
    
    def _calculate_seo_score(self, seo: Dict, issues: List[str]) -> int:
        """Calculate SEO score 0-100"""
        score = 100
        
        # Deduct points for issues
        critical_issues = [
            'Missing title tag',
            'Missing meta description',
            'Missing H1 tag',
            'Missing viewport meta tag'
        ]
        
        for issue in issues:
            if any(crit in issue for crit in critical_issues):
                score -= 15
            elif 'too short' in issue or 'too long' in issue:
                score -= 5
            elif 'missing alt' in issue:
                score -= 10
            else:
                score -= 8
        
        # Bonus points
        if seo.get('schema', {}).get('present'):
            score += 5
        
        if seo.get('open_graph', {}).get('title_present'):
            score += 3
        
        return max(0, min(100, score))
    
    def scan_domain_pages(self, domain: str, page_paths: List[str]) -> Dict:
        """Scan multiple pages for a domain"""
        results = {
            'domain': domain,
            'pages': {},
            'summary': {
                'total_pages': len(page_paths),
                'success': 0,
                'failed': 0,
                'avg_seo_score': 0,
                'total_issues': 0
            }
        }
        
        scores = []
        total_issues = 0
        
        for path in page_paths:
            page_key = path if path else 'home'
            url = f'https://{domain}{path}'
            
            print(f'  Scanning: {url}')
            result = self.scan_page(url)
            results['pages'][page_key] = result
            
            if result['status'] == 'success':
                results['summary']['success'] += 1
                scores.append(result.get('seo_score', 0))
                total_issues += len(result.get('issues', []))
            else:
                results['summary']['failed'] += 1
        
        if scores:
            results['summary']['avg_seo_score'] = round(sum(scores) / len(scores), 1)
        
        results['summary']['total_issues'] = total_issues
        
        return results


def scan_all_domains(domains: List[str], page_paths: List[str] = None) -> Dict:
    """Scan all domains with their key pages"""
    if page_paths is None:
        page_paths = ['', '/car-hire', '/van-hire', '/minibus-hire', '/truck-hire']
    
    scanner = AnalyticsScanner()
    all_results = {
        'scanned_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'total_domains': len(domains),
        'domains': {},
        'duplicates': {'titles': [], 'descriptions': [], 'content': []},
        'summary': {
            'total_pages_scanned': 0,
            'success': 0,
            'failed': 0,
            'avg_seo_score': 0,
            'total_issues': 0
        }
    }
    
    for domain in domains:
        print(f'\nScanning domain: {domain}')
        result = scanner.scan_domain_pages(domain, page_paths)
        all_results['domains'][domain] = result
        
        all_results['summary']['total_pages_scanned'] += result['summary']['total_pages']
        all_results['summary']['success'] += result['summary']['success']
        all_results['summary']['failed'] += result['summary']['failed']
        all_results['summary']['total_issues'] += result['summary']['total_issues']
    
    all_scores = []
    for domain_data in all_results['domains'].values():
        for page_data in domain_data['pages'].values():
            if page_data.get('status') == 'success':
                all_scores.append(page_data.get('seo_score', 0))
    
    if all_scores:
        all_results['summary']['avg_seo_score'] = round(sum(all_scores) / len(all_scores), 1)
    
    all_results['duplicates'] = _detect_duplicates(all_results['domains'])
    
    return all_results


def _detect_duplicates(domains_data: Dict) -> Dict:
    """Detect duplicate titles, descriptions, and content"""
    duplicates = {'titles': [], 'descriptions': [], 'content': []}
    
    titles_map = {}
    descriptions_map = {}
    content_map = {}
    
    for domain, domain_data in domains_data.items():
        for page_key, page_data in domain_data['pages'].items():
            if page_data.get('status') != 'success':
                continue
            
            seo = page_data.get('seo', {})
            
            title = seo.get('title', {}).get('content')
            if title:
                if title not in titles_map:
                    titles_map[title] = []
                titles_map[title].append((domain, page_key))
            
            desc = seo.get('meta_description', {}).get('content')
            if desc:
                if desc not in descriptions_map:
                    descriptions_map[desc] = []
                descriptions_map[desc].append((domain, page_key))
            
            content_hash = page_data.get('content_hash')
            if content_hash:
                if content_hash not in content_map:
                    content_map[content_hash] = []
                content_map[content_hash].append((domain, page_key))
    
    for title, pages in titles_map.items():
        if len(pages) > 1:
            duplicates['titles'].append({
                'title': title,
                'pages': [{'domain': d, 'page': p} for d, p in pages]
            })
    
    for desc, pages in descriptions_map.items():
        if len(pages) > 1:
            duplicates['descriptions'].append({
                'description': desc[:100] + '...' if len(desc) > 100 else desc,
                'pages': [{'domain': d, 'page': p} for d, p in pages]
            })
    
    for content_hash, pages in content_map.items():
        if len(pages) > 1:
            duplicates['content'].append({
                'hash': content_hash,
                'pages': [{'domain': d, 'page': p} for d, p in pages]
            })
    
    return duplicates
