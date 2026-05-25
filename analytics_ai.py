"""
AI-Powered Analytics using OpenClaw
Deep content analysis with GPT 5.3 Codex
"""

import subprocess
import json
from typing import Dict, List, Optional
from pathlib import Path
from datetime import datetime
import time


class AIAnalyzer:
    """AI-powered SEO and content analyzer using OpenClaw"""
    
    def __init__(self):
        self.ai_reports_dir = Path("Output") / "analytics_ai"
        self.ai_reports_dir.mkdir(parents=True, exist_ok=True)
    
    def analyze_page(self, domain: str, page_path: str = "") -> Dict:
        """
        Use OpenClaw to deeply analyze a page
        
        Args:
            domain: e.g., 'example.com'
            page_path: e.g., '/car-hire' or '' for homepage
        
        Returns:
            Dict with AI analysis results
        """
        url = f"https://{domain}{page_path}"
        page_key = page_path if page_path else 'home'
        
        print(f"  🤖 AI analyzing: {url}")
        
        # Create the analysis prompt
        prompt = self._create_analysis_prompt(url, domain, page_path)
        
        # Call OpenClaw with GPT
        try:
            result = subprocess.run([
                'openclaw', 'agent',
                '--message', prompt,
                '--json',
                '--session-id', 'analytics-ai-worker'
            ], 
            capture_output=True, 
            text=True, 
            timeout=120
            )
            
            if result.returncode == 0:
                # Parse the JSON response from OpenClaw agent
                try:
                    response_data = json.loads(result.stdout)
                    
                    # OpenClaw agent returns: {"status": "ok", "result": {"payloads": [{...}]}}
                    if response_data.get("status") == "ok":
                        payloads = response_data.get("result", {}).get("payloads", [])
                        
                        # Find the JSON response in payloads
                        for payload in payloads:
                            text = payload.get("text", "")
                            
                            # Check if text contains JSON
                            if "```json" in text:
                                # Extract JSON from code block
                                json_start = text.find("```json") + 7
                                json_end = text.find("```", json_start)
                                json_str = text[json_start:json_end].strip()
                                analysis = json.loads(json_str)
                            elif text.strip().startswith("{"):
                                # Direct JSON
                                analysis = json.loads(text)
                            else:
                                # Plain text response
                                analysis = {
                                    "status": "success",
                                    "raw_analysis": text,
                                    "parsed": False
                                }
                            
                            # Add metadata
                            analysis["url"] = url
                            analysis["domain"] = domain
                            analysis["page"] = page_key
                            analysis["analyzed_at"] = datetime.now().isoformat()
                            analysis["status"] = "success"
                            
                            return analysis
                    
                    # Fallback if no valid payload found
                    return {
                        "status": "error",
                        "error": "No valid analysis payload found",
                        "url": url,
                        "domain": domain,
                        "page": page_key
                    }
                    
                except json.JSONDecodeError:
                    # Response wasn't JSON - return as text
                    return {
                        'status': 'success',
                        'url': url,
                        'domain': domain,
                        'page': page_key,
                        'raw_analysis': result.stdout,
                        'parsed': False,
                        'analyzed_at': datetime.now().isoformat()
                    }
            else:
                return {
                    'status': 'error',
                    'error': result.stderr or 'OpenClaw command failed',
                    'url': url,
                    'domain': domain,
                    'page': page_key
                }
                
        except subprocess.TimeoutExpired:
            return {
                'status': 'error',
                'error': 'Analysis timeout (>2 minutes)',
                'url': url,
                'domain': domain,
                'page': page_key
            }
        except Exception as e:
            return {
                'status': 'error',
                'error': str(e),
                'url': url,
                'domain': domain,
                'page': page_key
            }
    
    def _create_analysis_prompt(self, url: str, domain: str, page_path: str) -> str:
        """Create the AI analysis prompt"""
        
        page_type = "homepage" if not page_path else f"{page_path.strip('/')} page"
        
        prompt = f"""Analyze the SEO and content quality of this vehicle hire website page:

URL: {url}
Domain: {domain}
Page Type: {page_type}

Please analyze and provide a structured assessment:

1. SEO HEALTH (score 0-100):
   - Title tag effectiveness
   - Meta description quality
   - Heading structure (H1, H2, H3)
   - Content depth and relevance
   - Internal linking
   - Mobile optimization

2. CONTENT QUALITY:
   - Clarity and value proposition
   - Target keyword usage (natural vs forced)
   - Readability and structure
   - Call-to-action effectiveness
   - Trust signals (reviews, guarantees, etc.)

3. TECHNICAL OBSERVATIONS:
   - Page speed indicators
   - Image optimization
   - Schema markup presence
   - Mobile responsiveness

4. TOP 3-5 ACTIONABLE RECOMMENDATIONS:
   Prioritized by impact (high/medium/low)

Return your analysis as JSON:
{{
  "seo_score": 0-100,
  "content_score": 0-100,
  "strengths": ["strength 1", "strength 2", ...],
  "weaknesses": ["weakness 1", "weakness 2", ...],
  "recommendations": [
    {{"priority": "high", "action": "...", "impact": "..."}}
  ],
  "summary": "Brief 2-3 sentence overview"
}}

If you cannot fetch/analyze the page, explain why briefly."""
        
        return prompt
    
    def analyze_domain_pages(self, domain: str, page_paths: List[str]) -> Dict:
        """
        Analyze multiple pages for a domain
        
        Args:
            domain: Domain to analyze
            page_paths: List of page paths to analyze
        
        Returns:
            Dict with all page analyses
        """
        results = {
            'domain': domain,
            'analyzed_at': datetime.now().isoformat(),
            'pages': {},
            'summary': {
                'total_pages': len(page_paths),
                'success': 0,
                'failed': 0,
                'avg_seo_score': 0,
                'avg_content_score': 0
            }
        }
        
        seo_scores = []
        content_scores = []
        
        for page_path in page_paths:
            page_key = page_path if page_path else 'home'
            
            analysis = self.analyze_page(domain, page_path)
            results['pages'][page_key] = analysis
            
            if analysis.get('status') == 'success':
                results['summary']['success'] += 1
                
                # Extract scores if available
                if 'seo_score' in analysis:
                    seo_scores.append(analysis['seo_score'])
                if 'content_score' in analysis:
                    content_scores.append(analysis['content_score'])
            else:
                results['summary']['failed'] += 1
        
        # Calculate averages
        if seo_scores:
            results['summary']['avg_seo_score'] = round(sum(seo_scores) / len(seo_scores), 1)
        if content_scores:
            results['summary']['avg_content_score'] = round(sum(content_scores) / len(content_scores), 1)
        
        # Save the results
        self._save_ai_report(domain, results)
        
        return results
    
    def _save_ai_report(self, domain: str, results: Dict):
        """Save AI analysis results to file"""
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"{domain.replace('.', '_')}_{timestamp}.json"
        filepath = self.ai_reports_dir / filename
        
        with open(filepath, 'w') as f:
            json.dump(results, f, indent=2)
        
        print(f"  💾 AI report saved: {filepath}")
    
    def load_latest_ai_report(self, domain: str) -> Optional[Dict]:
        """Load the most recent AI report for a domain"""
        domain_prefix = domain.replace('.', '_')
        
        # Find all reports for this domain
        reports = sorted(
            [f for f in self.ai_reports_dir.glob(f"{domain_prefix}_*.json")],
            reverse=True
        )
        
        if reports:
            with open(reports[0], 'r') as f:
                return json.load(f)
        
        return None
    
    def get_all_ai_reports(self) -> List[Dict]:
        """Get all AI reports with metadata"""
        reports = []
        
        for report_file in sorted(self.ai_reports_dir.glob("*.json"), reverse=True):
            try:
                with open(report_file, 'r') as f:
                    data = json.load(f)
                    reports.append({
                        'filename': report_file.name,
                        'domain': data.get('domain'),
                        'analyzed_at': data.get('analyzed_at'),
                        'summary': data.get('summary')
                    })
            except:
                continue
        
        return reports


def quick_ai_check(url: str) -> Dict:
    """Quick AI check for a single URL (for testing)"""
    analyzer = AIAnalyzer()
    domain = url.replace('https://', '').replace('http://', '').split('/')[0]
    page_path = '/' + '/'.join(url.split('/')[3:]) if len(url.split('/')) > 3 else ''
    
    return analyzer.analyze_page(domain, page_path)
