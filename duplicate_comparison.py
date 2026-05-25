"""
Site-to-Site Duplicate Content Comparison
Uses shingle-based overlap detection for category comparison
"""

from typing import Dict, Set
import pandas as pd
import re
from difflib import SequenceMatcher




def normalize_text(text: str) -> str:
    """Normalize text for reliable similarity checks."""
    if not text:
        return ""
    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def create_ngrams(text: str, size: int = 3) -> Set[str]:
    """Create n-grams from normalized text."""
    words = normalize_text(text).split()
    if not words:
        return set()
    if len(words) < size:
        return {' '.join(words)}
    return {' '.join(words[i:i + size]) for i in range(len(words) - size + 1)}


def overlap_pct(set1: Set[str], set2: Set[str]) -> float:
    """Jaccard overlap in percentage."""
    if not set1 or not set2:
        return 0.0
    inter = len(set1 & set2)
    union = len(set1 | set2)
    return round((inter / union) * 100, 1) if union else 0.0


def phrasing_overlap(text1: str, text2: str) -> Dict:
    """Multi-size n-gram phrasing overlap."""
    scores = {}
    for n in (3, 4, 5):
        s1 = create_ngrams(text1, n)
        s2 = create_ngrams(text2, n)
        scores[f'ngram_{n}'] = overlap_pct(s1, s2)

    combined = round((scores['ngram_3'] * 0.3) + (scores['ngram_4'] * 0.3) + (scores['ngram_5'] * 0.4), 1)
    scores['phrasing_overlap'] = combined
    return scores


def semantic_similarity_proxy(text1: str, text2: str) -> float:
    """Lightweight semantic-ish proxy using sequence ratio on normalized text."""
    t1 = normalize_text(text1)
    t2 = normalize_text(text2)
    if not t1 or not t2:
        return 0.0
    return round(SequenceMatcher(None, t1, t2).ratio() * 100, 1)


def risk_label(score: float, exact_duplicate: bool = False) -> str:
    if exact_duplicate or score >= 85:
        return 'critical'
    if score >= 70:
        return 'high'
    if score >= 55:
        return 'medium'
    return 'low'
def create_shingles(text: str, size: int = 5) -> Set[str]:
    """
    Create shingles (overlapping n-grams) from text
    
    Args:
        text: Input text
        size: Number of words per shingle
    
    Returns:
        Set of shingle strings
    """
    words = text.lower().split()
    
    if len(words) < size:
        return {' '.join(words)}
    
    shingles = set()
    for i in range(len(words) - size + 1):
        shingle = ' '.join(words[i:i+size])
        shingles.add(shingle)
    
    return shingles


def calculate_overlap(shingles1: Set[str], shingles2: Set[str]) -> float:
    """
    Calculate Jaccard similarity (overlap percentage)
    
    Args:
        shingles1: Set of shingles from first text
        shingles2: Set of shingles from second text
    
    Returns:
        Overlap percentage (0-100)
    """
    if not shingles1 or not shingles2:
        return 0.0
    
    intersection = len(shingles1 & shingles2)
    union = len(shingles1 | shingles2)
    
    return round((intersection / union) * 100, 1) if union > 0 else 0.0


def compare_domains(domain1_data: Dict, domain2_data: Dict) -> Dict:
    """Compare two domains for duplicate/near-duplicate content."""
    comparison = {
        'domain1': domain1_data['domain'],
        'domain2': domain2_data['domain'],
        'page_comparisons': [],
        'overall_overlap': 0.0,
        'high_overlap_pages': [],
        'scoring': '0.6*semantic_proxy + 0.4*phrasing_overlap'
    }

    pages1 = domain1_data.get('pages', {})
    pages2 = domain2_data.get('pages', {})
    overlaps = []

    common_pages = set(pages1.keys()) & set(pages2.keys())

    for page_key in common_pages:
        page1 = pages1[page_key]
        page2 = pages2[page_key]

        if page1.get('status') != 'success' or page2.get('status') != 'success':
            continue

        content1 = page1.get('content', {}).get('hash_source', '')
        content2 = page2.get('content', {}).get('hash_source', '')
        if not content1 or not content2:
            continue

        shingles1 = create_shingles(content1)
        shingles2 = create_shingles(content2)
        overlap = calculate_overlap(shingles1, shingles2)  # legacy metric

        phrasing = phrasing_overlap(content1, content2)
        semantic = semantic_similarity_proxy(content1, content2)
        exact_duplicate = normalize_text(content1) == normalize_text(content2)
        duplicate_score = round((semantic * 0.6) + (phrasing['phrasing_overlap'] * 0.4), 1)

        page_comparison = {
            'page': page_key,
            'overlap': overlap,
            'ngram_3': phrasing.get('ngram_3', 0.0),
            'ngram_4': phrasing.get('ngram_4', 0.0),
            'ngram_5': phrasing.get('ngram_5', 0.0),
            'phrasing_overlap': phrasing['phrasing_overlap'],
            'semantic_proxy': semantic,
            'duplicate_score': duplicate_score,
            'exact_duplicate': exact_duplicate,
            'risk': risk_label(duplicate_score, exact_duplicate),
            'url1': page1.get('url'),
            'url2': page2.get('url')
        }

        comparison['page_comparisons'].append(page_comparison)
        overlaps.append(duplicate_score)

        if page_comparison['risk'] in ('critical', 'high'):
            shared = shingles1 & shingles2
            page_comparison['shared_phrases'] = list(shared)[:5]
            comparison['high_overlap_pages'].append(page_comparison)

    if overlaps:
        comparison['overall_overlap'] = round(sum(overlaps) / len(overlaps), 1)

    return comparison


def compare_category(domains_data: Dict, category: str, domains_df: pd.DataFrame) -> Dict:
    """
    Compare all domains within a category
    
    Args:
        domains_data: All domain scan results
        category: Category name to compare
        domains_df: DataFrame with domain categories
    
    Returns:
        Category comparison matrix
    """
    # Get domains in this category
    category_domains = domains_df[domains_df['Category'] == category]['Domain'].tolist()
    
    # Filter to domains we have data for
    available_domains = [d for d in category_domains if d in domains_data]
    
    if len(available_domains) < 2:
        return {
            'category': category,
            'error': 'Not enough domains with scan data in this category'
        }
    
    # Build comparison matrix
    matrix = {}
    high_risk_pairs = []
    medium_risk_pairs = []
    
    for i, domain1 in enumerate(available_domains):
        matrix[domain1] = {}
        
        for j, domain2 in enumerate(available_domains):
            if i == j:
                # Same domain = 100% overlap
                matrix[domain1][domain2] = 100.0
            elif j < i:
                # Already computed (symmetric)
                matrix[domain1][domain2] = matrix[domain2][domain1]
            else:
                # Compare domains
                comparison = compare_domains(
                    domains_data[domain1],
                    domains_data[domain2]
                )
                
                overlap = comparison['overall_overlap']
                matrix[domain1][domain2] = overlap
                
                # Categorize risk
                if overlap >= 70:
                    high_risk_pairs.append({
                        'domain1': domain1,
                        'domain2': domain2,
                        'overlap': overlap,
                        'high_overlap_pages': comparison['high_overlap_pages']
                    })
                elif overlap >= 55:
                    medium_risk_pairs.append({
                        'domain1': domain1,
                        'domain2': domain2,
                        'overlap': overlap
                    })
    
    return {
        'category': category,
        'domains': available_domains,
        'matrix': matrix,
        'high_risk_pairs': high_risk_pairs,
        'medium_risk_pairs': medium_risk_pairs
    }


def compare_two_sites(domain1: str, domain2: str, domains_data: Dict) -> Dict:
    """
    Direct comparison of two specific sites
    
    Args:
        domain1: First domain name
        domain2: Second domain name
        domains_data: All domain scan results
    
    Returns:
        Detailed comparison
    """
    if domain1 not in domains_data or domain2 not in domains_data:
        return {'error': 'One or both domains not found in scan data'}
    
    return compare_domains(domains_data[domain1], domains_data[domain2])
