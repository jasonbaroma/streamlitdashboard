"""
Enhanced Analytics Scanner with Better Duplicate Detection
Shows WHAT content is duplicated, not just which pages
"""

import requests
from bs4 import BeautifulSoup
import hashlib
from typing import Dict, List, Optional
import time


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
        response = requests.get(url, timeout=timeout, headers={'User-Agent': 'SEO-Analyzer/1.0'})
        load_time = (time.time() - start_time) * 1000
        
        result['performance']['load_time_ms'] = round(load_time, 2)
        result['performance']['status_code'] = response.status_code
        result['performance']['page_size_kb'] = round(len(response.content) / 1024, 2)
        
        if response.status_code != 200:
            result['issues'].append(f"HTTP {response.status_code}")
            return result
        
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # === SEO ANALYSIS ===
        # Title
        title_tag = soup.find('title')
        result['seo']['title'] = {
            'present': title_tag is not None,
            'content': title_tag.get_text(strip=True) if title_tag else None,
            'length': len(title_tag.get_text(strip=True)) if title_tag else 0
        }
        
        # Meta description
        meta_desc = soup.find('meta', attrs={'name': 'description'})
        result['seo']['meta_description'] = {
            'present': meta_desc is not None,
            'content': meta_desc.get('content', '') if meta_desc else None,
            'length': len(meta_desc.get('content', '')) if meta_desc else 0
        }
        
        # Headings
        h1_tags = soup.find_all('h1')
        h2_tags = soup.find_all('h2')
        h3_tags = soup.find_all('h3')
        
        result['seo']['headings'] = {
            'h1_count': len(h1_tags),
            'h1_content': [h.get_text(strip=True) for h in h1_tags],
            'h2_count': len(h2_tags),
            'h2_content': [h.get_text(strip=True) for h in h2_tags][:5],  # First 5
            'h3_count': len(h3_tags)
        }
        
        # === CONTENT ANALYSIS (ENHANCED) ===
        # Get main content text (remove scripts, styles)
        for tag in soup(['script', 'style', 'nav', 'header', 'footer']):
            tag.decompose()
        
        body_text = soup.get_text(separator=' ', strip=True)
        words = body_text.split()
        
        result['content']['word_count'] = len(words)
        result['content']['body_text_preview'] = ' '.join(words[:100])  # First 100 words
        
        # Content hash (for duplicate detection)
        # Use first 500 words for meaningful comparison (ignore trivial differences)
        meaningful_text = ' '.join(words[:500]).lower()
        content_hash = hashlib.md5(meaningful_text.encode()).hexdigest()
        result['content']['content_hash'] = content_hash
        result['content']['hash_source'] = meaningful_text[:200] + '...'  # Preview of hashed content
        
        # Title hash (separate - for duplicate title detection)
        if title_tag:
            title_hash = hashlib.md5(title_tag.get_text(strip=True).lower().encode()).hexdigest()
            result['seo']['title']['hash'] = title_hash
        
        # Meta description hash
        if meta_desc:
            desc_hash = hashlib.md5(meta_desc.get('content', '').lower().encode()).hexdigest()
            result['seo']['meta_description']['hash'] = desc_hash
        
        # Images
        images = soup.find_all('img')
        result['content']['image_count'] = len(images)
        result['content']['images_with_alt'] = len([img for img in images if img.get('alt')])
        
        # Calculate SEO score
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
        
        # Issue tracking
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
    
    # Group by hashes
    title_groups = {}
    desc_groups = {}
    content_groups = {}
    
    for result in all_results:
        if result.get('status') != 'success':
            continue
        
        domain = result['url'].split('/')[2]
        page = '/' + '/'.join(result['url'].split('/')[3:]) if len(result['url'].split('/')) > 3 else '/'
        
        # Title duplicates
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
        
        # Description duplicates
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
        
        # Content duplicates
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
    
    # Only keep groups with duplicates (2+ pages)
    duplicates['titles'] = [v for v in title_groups.values() if len(v['pages']) > 1]
    duplicates['descriptions'] = [v for v in desc_groups.values() if len(v['pages']) > 1]
    duplicates['content'] = [v for v in content_groups.values() if len(v['pages']) > 1]
    
    return duplicates


def scan_all_domains(domains: List[str], page_paths: List[str] = None) -> Dict:
    """Scan all domains with enhanced duplicate detection"""
    
    if page_paths is None:
        page_paths = ['', '/car-hire', '/van-hire', '/minibus-hire', '/truck-hire']
    
    all_results = []
    domains_data = {}
    
    for domain in domains:
        print(f"\n🔍 Scanning: {domain}")
        
        domain_results = {
            'domain': domain,
            'pages': {},
            'summary': {
                'total_pages': len(page_paths),
                'success': 0,
                'failed': 0,
                'total_issues': 0,
                'avg_seo_score': 0
            }
        }
        
        seo_scores = []
        
        for path in page_paths:
            url = f"https://{domain}{path}"
            page_key = path if path else 'home'
            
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
            
            time.sleep(0.5)  # Rate limiting
        
        if seo_scores:
            domain_results['summary']['avg_seo_score'] = round(sum(seo_scores) / len(seo_scores), 1)
        
        domains_data[domain] = domain_results
    
    # Enhanced duplicate detection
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
