"""
Analytics UI Components
Display functions for SEO analytics, duplicates, and performance metrics
"""

import streamlit as st
import pandas as pd
from typing import Dict, List, Optional
import json
import io
import subprocess
from pathlib import Path
from itertools import combinations
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle


def _find_latest_analytics_file() -> Optional[Path]:
    """Return newest analytics_quick.json file path."""
    output_dir = Path("Output")
    if not output_dir.exists():
        return None

    run_dirs = sorted([d for d in output_dir.iterdir() if d.is_dir()], reverse=True)
    for run_dir in run_dirs:
        analytics_file = run_dir / "analytics_quick.json"
        if analytics_file.exists():
            return analytics_file
    return None


@st.cache_data(ttl=30, show_spinner=False)
def _load_analytics_cached(file_path: str, mtime: float) -> Dict:
    """Cached JSON loader keyed by file path + mtime."""
    with open(file_path, 'r') as f:
        return json.load(f)


def load_latest_analytics(force_reload: bool = False) -> Optional[Dict]:
    """Load the most recent analytics results (cached for fast reruns)."""
    latest = _find_latest_analytics_file()
    if not latest:
        return None

    if force_reload:
        _load_analytics_cached.clear()

    stat = latest.stat()
    return _load_analytics_cached(str(latest), stat.st_mtime)


def _render_selectable_table(df: pd.DataFrame, key: str, height: int = 360):
    """Render a table with single-row click selection when supported."""
    try:
        evt = st.dataframe(
            df,
            use_container_width=True,
            hide_index=True,
            height=height,
            on_select="rerun",
            selection_mode="single-row",
            key=key,
        )
        try:
            rows = evt.selection.rows
        except Exception:
            rows = []
        if rows:
            return int(rows[0])
    except TypeError:
        # Older Streamlit fallback (no row selection support)
        st.dataframe(df, use_container_width=True, hide_index=True, height=height)
    return None


def display_analytics_summary(analytics_data: Dict):
    """Display summary metrics at the top of Analytics tab"""
    summary = analytics_data.get('summary', {})
    
    col1, col2, col3, col4 = st.columns(4)
    
    with col1:
        st.metric(
            "Pages Scanned",
            summary.get('total_pages_scanned', 0),
            delta=f"{summary.get('success', 0)} successful"
        )
    
    with col2:
        avg_score = summary.get('avg_seo_score', 0)
        st.metric(
            "Avg SEO Score",
            f"{avg_score}/100",
            delta="Good" if avg_score >= 80 else "Needs Work",
            delta_color="normal" if avg_score >= 80 else "inverse"
        )
    
    with col3:
        total_issues = summary.get('total_issues', 0)
        st.metric(
            "Total Issues",
            total_issues,
            delta="Review required" if total_issues > 50 else "Looking good"
        )
    
    with col4:
        # Count duplicate issues
        duplicates = analytics_data.get('duplicates', {})
        dup_count = (
            len(duplicates.get('titles', [])) +
            len(duplicates.get('descriptions', [])) +
            len(duplicates.get('content', []))
        )
        st.metric(
            "Duplicates Found",
            dup_count,
            delta="Critical" if dup_count > 10 else "OK"
        )


def display_domain_analytics_table(analytics_data: Dict):
    """Display table of domains with their analytics scores"""
    domains_data = analytics_data.get('domains', {})
    
    if not domains_data:
        st.warning("No domain analytics data available")
        return
    
    # Build table data
    table_rows = []
    for domain, domain_info in domains_data.items():
        summary = domain_info.get('summary', {})
        table_rows.append({
            'Domain': domain,
            'SEO Score': summary.get('avg_seo_score', 0),
            'Pages Scanned': summary.get('total_pages', 0),
            'Success': summary.get('success', 0),
            'Failed': summary.get('failed', 0),
            'Issues': summary.get('total_issues', 0)
        })
    
    df = pd.DataFrame(table_rows)
    
    df = df.sort_values(['SEO Score', 'Issues'], ascending=[False, True])

    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        height=400
    )


def _collect_success_pages_for_near_dup(analytics_data: Dict):
    rows = []
    domains_data = analytics_data.get('domains', {})
    for domain, domain_info in domains_data.items():
        pages = domain_info.get('pages', {})
        for page_key, page_data in pages.items():
            if page_data.get('status') != 'success':
                continue
            content = page_data.get('content', {})
            text = content.get('hash_source', '') or ''
            if not text:
                continue
            rows.append({
                'domain': domain,
                'page': page_key,
                'url': page_data.get('url', f'https://{domain}{page_key}'),
                'text': text,
                'word_count': int(content.get('word_count', 0) or 0),
            })
    return rows


@st.cache_data(ttl=300, show_spinner=False)
def _near_duplicate_rows(analytics_data: Dict, max_pages: int = 140, min_words: int = 80):
    """Compute near-duplicate phrase matches (3/4/5-gram + semantic proxy)."""
    try:
        import duplicate_comparison as dc
    except Exception:
        return []

    pages = [p for p in _collect_success_pages_for_near_dup(analytics_data) if p['word_count'] >= min_words]
    if len(pages) > max_pages:
        pages = pages[:max_pages]

    out = []
    for a, b in combinations(pages, 2):
        # candidate gating: same path only OR same first path segment
        pa = (a['page'] or '/').strip('/').split('/')
        pb = (b['page'] or '/').strip('/').split('/')
        same_key = a['page'] == b['page']
        same_family = (pa[:1] == pb[:1]) if (pa and pb) else False
        if not (same_key or same_family):
            continue

        phr = dc.phrasing_overlap(a['text'], b['text'])
        sem = dc.semantic_similarity_proxy(a['text'], b['text'])
        phrase_score = float(phr.get('phrasing_overlap', 0.0))
        near_score = round((sem * 0.6) + (phrase_score * 0.4), 1)

        if near_score < 55 and phrase_score < 45:
            continue

        out.append({
            'Domain 1': a['domain'],
            'Page 1': a['page'],
            'URL 1': a['url'],
            'Domain 2': b['domain'],
            'Page 2': b['page'],
            'URL 2': b['url'],
            'ngram_3': phr.get('ngram_3', 0.0),
            'ngram_4': phr.get('ngram_4', 0.0),
            'ngram_5': phr.get('ngram_5', 0.0),
            'phrase_score': phrase_score,
            'semantic_proxy': sem,
            'near_dup_score': near_score,
            'risk': dc.risk_label(near_score, False),
        })

    out.sort(key=lambda x: x['near_dup_score'], reverse=True)
    return out




def _build_duplicate_pdf_report(duplicates: Dict, near_rows: List[Dict]) -> bytes:
    """Build a team-style PDF duplicate report."""
    title_groups = duplicates.get('titles', [])
    desc_groups = duplicates.get('descriptions', [])
    content_groups = duplicates.get('content', [])

    title_pages = sum(len(g.get('pages', [])) for g in title_groups)
    desc_pages = sum(len(g.get('pages', [])) for g in desc_groups)
    content_pages = sum(len(g.get('pages', [])) for g in content_groups)

    near_high = [r for r in near_rows if str(r.get('risk','')).lower() in ('high','critical')]
    near_med = [r for r in near_rows if str(r.get('risk','')).lower() == 'medium']

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=28)
    styles = getSampleStyleSheet()
    story = []

    story.append(Paragraph('<b>SEO Duplicate & Similarity Report</b>', styles['Title']))
    story.append(Paragraph('Delivered for team visibility, prioritisation, and faster content fixes.', styles['Normal']))
    story.append(Paragraph(f'Report generated: {datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")}', styles['Normal']))
    story.append(Spacer(1, 10))

    story.append(Paragraph('<b>Quick read</b>', styles['Heading2']))
    story.append(Paragraph(f"- Exact duplicate groups: {len(content_groups)} content, {len(title_groups)} titles, {len(desc_groups)} descriptions", styles['Normal']))
    story.append(Paragraph(f"- Pages affected: {content_pages} content, {title_pages} title, {desc_pages} description", styles['Normal']))
    story.append(Paragraph(f"- Near-duplicate pairs: {len(near_rows)} (High: {len(near_high)}, Medium: {len(near_med)})", styles['Normal']))
    story.append(Spacer(1, 8))

    # Metrics table
    story.append(Paragraph('<b>Metrics</b>', styles['Heading2']))
    metrics = [
        ['Metric', 'Value'],
        ['Duplicate title groups', str(len(title_groups))],
        ['Duplicate description groups', str(len(desc_groups))],
        ['Duplicate content groups', str(len(content_groups))],
        ['Near-duplicate pairs', str(len(near_rows))],
        ['High-risk near-duplicates', str(len(near_high))],
    ]
    t = Table(metrics, colWidths=[260, 220])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#1f2937')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('GRID', (0,0), (-1,-1), 0.4, colors.grey),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTNAME', (0,1), (-1,-1), 'Helvetica'),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.whitesmoke, colors.white]),
    ]))
    story.append(t)
    story.append(Spacer(1, 10))

    # Top exact duplicate content groups
    if content_groups:
        story.append(Paragraph('<b>Top exact duplicate content groups</b>', styles['Heading2']))
        rows = [['Group', 'Pages', 'Domains', 'Hash', 'Preview']]
        top = sorted(content_groups, key=lambda g: len(g.get('pages', [])), reverse=True)[:15]
        for i, g in enumerate(top, 1):
            pages = g.get('pages', [])
            domains = sorted({p.get('domain','') for p in pages if p.get('domain')})
            rows.append([
                str(i),
                str(len(pages)),
                ', '.join(domains)[:40],
                str(g.get('hash',''))[:12],
                str(g.get('preview',''))[:80]
            ])
        tt = Table(rows, colWidths=[36, 42, 120, 70, 212])
        tt.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#111827')),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white),
            ('GRID', (0,0), (-1,-1), 0.3, colors.grey),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('FONTSIZE', (0,0), (-1,-1), 8),
        ]))
        story.append(tt)
        story.append(Spacer(1, 8))

    # Top near-duplicate pairs
    if near_rows:
        story.append(Paragraph('<b>Top near-duplicate phrase pairs</b>', styles['Heading2']))
        rows = [['Risk', 'Domain', 'Page 1', 'Page 2', 'Phrase', 'Semantic', 'Score']]
        for r in near_rows[:20]:
            rows.append([
                str(r.get('risk','')),
                str(r.get('Domain 1',''))[:28],
                str(r.get('Page 1',''))[:24],
                str(r.get('Page 2',''))[:24],
                f"{float(r.get('phrase_score',0)):.1f}",
                f"{float(r.get('semantic_proxy',0)):.1f}",
                f"{float(r.get('near_dup_score',0)):.1f}",
            ])
        nt = Table(rows, colWidths=[42, 95, 110, 110, 52, 52, 47])
        nt.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#1f2937')),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white),
            ('GRID', (0,0), (-1,-1), 0.3, colors.grey),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('FONTSIZE', (0,0), (-1,-1), 8),
        ]))
        story.append(nt)
        story.append(Spacer(1, 8))

    story.append(Paragraph('<b>Quick Wins</b>', styles['Heading2']))
    story.append(Paragraph('- Prioritise cross-domain exact duplicates first (canonical + rewrite secondary copy).', styles['Normal']))
    story.append(Paragraph('- For same-domain cannibalisation, merge or retarget one page per intent.', styles['Normal']))
    story.append(Paragraph('- Ignore low-risk legal/policy boilerplate overlap unless excessive.', styles['Normal']))

    story.append(Spacer(1, 12))
    story.append(Paragraph('<b>CONFIDENTIAL</b> - Internal SEO performance and analysis output.', styles['Italic']))

    doc.build(story)
    return buf.getvalue()



def _build_ai_duplicate_candidates(duplicates: Dict, near_rows: List[Dict], max_items: int = 25) -> List[Dict]:
    """Build de-duplicated candidate pairs for AI review."""
    candidates = []

    # From exact duplicate content groups
    for gidx, grp in enumerate(duplicates.get('content', []), 1):
        pages = grp.get('pages', [])
        if len(pages) < 2:
            continue
        # pair first page with others to keep token/cost bounded
        base = pages[0]
        for other in pages[1:]:
            candidates.append({
                'source': 'exact',
                'group': gidx,
                'domain1': base.get('domain',''),
                'url1': base.get('url',''),
                'page1': base.get('page',''),
                'domain2': other.get('domain',''),
                'url2': other.get('url',''),
                'page2': other.get('page',''),
                'risk': 'critical' if base.get('domain') != other.get('domain') else 'high',
                'content_hash_match': True,
                'content_hash': grp.get('hash',''),
                'exact_content_sample': (grp.get('exact_content') or grp.get('preview') or '')[:1200],
            })

    # From near-duplicate rows
    for r in near_rows:
        candidates.append({
            'source': 'near',
            'group': '',
            'domain1': r.get('Domain 1',''), 'url1': r.get('URL 1',''), 'page1': r.get('Page 1',''),
            'domain2': r.get('Domain 2',''), 'url2': r.get('URL 2',''), 'page2': r.get('Page 2',''),
            'risk': r.get('risk','medium'),
            'content_hash_match': False,
            'content_hash': '',
            'exact_content_sample': '',
            'ngram_3': r.get('ngram_3',0),
            'ngram_4': r.get('ngram_4',0),
            'ngram_5': r.get('ngram_5',0),
            'phrase_score': r.get('phrase_score',0),
            'semantic_proxy': r.get('semantic_proxy',0),
            'near_dup_score': r.get('near_dup_score',0),
        })

    # de-duplicate by url pair
    seen = set()
    out = []
    for c in candidates:
        key = tuple(sorted([c.get('url1',''), c.get('url2','')]))
        if key in seen:
            continue
        seen.add(key)
        out.append(c)

    # prioritize high risk and score
    def _k(x):
        r = str(x.get('risk','low'))
        rv = {'critical':3,'high':2,'medium':1}.get(r,0)
        sv = float(x.get('near_dup_score',0) or 0)
        return (rv, sv)

    out.sort(key=_k, reverse=True)
    return out[:max_items]


def _run_ai_duplicate_review(candidates: List[Dict]) -> Dict:
    """Run OpenClaw AI review for duplicate candidates and save report."""
    report = {
        'created_at': datetime.utcnow().isoformat() + 'Z',
        'total_candidates': len(candidates),
        'results': []
    }

    if not candidates:
        return report

    prompt = (
        "You are an SEO duplicate-content analyst. Return JSON only as an array. "
        "For each item, output fields: risk_assessment, confidence, primary_intent_collision, "
        "recommended_canonical_url, decision_summary, actions (list). "
        "Treat boilerplate/legal overlap as boilerplate_low_priority.\n\n"
        f"Input items (JSON):\n{json.dumps(candidates, ensure_ascii=False)}"
    )

    try:
        run = subprocess.run(
            ['openclaw','agent','--message',prompt,'--json','--session-id','analytics-dup-ai-worker'],
            capture_output=True, text=True, timeout=300
        )
        if run.returncode != 0:
            report['error'] = run.stderr or 'openclaw command failed'
        else:
            payload = json.loads(run.stdout)
            txt = ''
            for p in payload.get('result',{}).get('payloads',[]):
                if p.get('text'):
                    txt = p.get('text')
                    break
            if '```json' in txt:
                s = txt.split('```json',1)[1].split('```',1)[0].strip()
                parsed = json.loads(s)
            else:
                parsed = json.loads(txt) if txt.strip().startswith('[') or txt.strip().startswith('{') else {'raw': txt}
            report['results'] = parsed if isinstance(parsed, list) else [parsed]
    except Exception as e:
        report['error'] = str(e)

    # save report
    out_dir = Path('Output') / 'analytics_ai'
    out_dir.mkdir(parents=True, exist_ok=True)
    fp = out_dir / f"duplicate_review_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
    with open(fp,'w') as f:
        json.dump(report, f, indent=2)
    report['file'] = str(fp)
    return report



def _build_ai_duplicate_pdf_report(report: Dict) -> bytes:
    """Build a team-style PDF for AI duplicate analysis results."""
    results = report.get('results', []) if isinstance(report, dict) else []
    if not isinstance(results, list):
        results = []

    # Normalize rows for table rendering
    norm = []
    for r in results:
        if not isinstance(r, dict):
            continue
        norm.append({
            'risk_assessment': r.get('risk_assessment', ''),
            'confidence': r.get('confidence', ''),
            'primary_intent_collision': r.get('primary_intent_collision', ''),
            'recommended_canonical_url': r.get('recommended_canonical_url', ''),
            'decision_summary': r.get('decision_summary', ''),
        })

    total = len(norm)
    high = len([x for x in norm if str(x.get('risk_assessment','')).lower() in ('harmful_duplicate','high','critical')])
    boiler = len([x for x in norm if 'boilerplate' in str(x.get('risk_assessment','')).lower()])
    low = len([x for x in norm if str(x.get('risk_assessment','')).lower() in ('low_risk','low')])

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=28)
    styles = getSampleStyleSheet()
    story = []

    story.append(Paragraph('<b>SEO AI Duplicate Analysis Report</b>', styles['Title']))
    story.append(Paragraph('Delivered for team visibility, prioritisation, and implementation planning.', styles['Normal']))
    story.append(Paragraph(f"Report generated: {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}", styles['Normal']))
    story.append(Spacer(1, 10))

    story.append(Paragraph('<b>Quick read</b>', styles['Heading2']))
    story.append(Paragraph(f"- AI-reviewed items: {total}", styles['Normal']))
    story.append(Paragraph(f"- High/Harmful risk: {high}", styles['Normal']))
    story.append(Paragraph(f"- Boilerplate low-priority: {boiler}", styles['Normal']))
    story.append(Paragraph(f"- Low risk: {low}", styles['Normal']))
    story.append(Spacer(1, 8))

    metrics = [
        ['Metric', 'Value'],
        ['AI-reviewed items', str(total)],
        ['High/Harmful risk items', str(high)],
        ['Boilerplate low-priority items', str(boiler)],
        ['Low-risk items', str(low)],
    ]
    mt = Table(metrics, colWidths=[300, 180])
    mt.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#1f2937')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('GRID', (0,0), (-1,-1), 0.4, colors.grey),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.whitesmoke, colors.white]),
    ]))
    story.append(Paragraph('<b>Summary metrics</b>', styles['Heading2']))
    story.append(mt)
    story.append(Spacer(1, 10))

    story.append(Paragraph('<b>AI recommendations (top items)</b>', styles['Heading2']))
    rows = [['Risk', 'Conf', 'Intent?', 'Canonical URL', 'Decision summary']]
    for r in norm[:25]:
        rows.append([
            str(r.get('risk_assessment',''))[:20],
            str(r.get('confidence',''))[:6],
            str(r.get('primary_intent_collision',''))[:8],
            str(r.get('recommended_canonical_url',''))[:52],
            str(r.get('decision_summary',''))[:120],
        ])
    rt = Table(rows, colWidths=[70, 35, 45, 150, 180])
    rt.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#111827')),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('GRID', (0,0), (-1,-1), 0.3, colors.grey),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE', (0,0), (-1,-1), 8),
    ]))
    story.append(rt)
    story.append(Spacer(1, 10))

    story.append(Paragraph('<b>Quick Wins</b>', styles['Heading2']))
    story.append(Paragraph('- Implement canonical recommendations for harmful duplicate groups first.', styles['Normal']))
    story.append(Paragraph('- Execute rewrite actions for medium/high-risk near-duplicate pages.', styles['Normal']))
    story.append(Paragraph('- Track resolved items in the next scan and compare deltas.', styles['Normal']))

    story.append(Spacer(1, 12))
    story.append(Paragraph('<b>CONFIDENTIAL</b> - Internal SEO analysis for authorised team members only.', styles['Italic']))

    doc.build(story)
    return buf.getvalue()



def _load_latest_duplicate_ai_report() -> Optional[Dict]:
    out_dir = Path('Output') / 'analytics_ai'
    if not out_dir.exists():
        return None
    files = sorted(out_dir.glob('duplicate_review_*.json'), reverse=True)
    if not files:
        return None
    with open(files[0], 'r') as f:
        data = json.load(f)
    data['_file'] = str(files[0])
    return data





def _slug_tokens(path: str) -> set:
    p = (path or '/').strip('/').lower()
    if not p:
        return set()
    parts = [x for x in p.replace('-', ' ').replace('_', ' ').split('/') if x]
    toks = set()
    for part in parts:
        for t in part.split():
            if len(t) >= 3:
                toks.add(t)
    return toks


@st.cache_data(ttl=300, show_spinner=False)
def _build_cannibalization_candidates(analytics_data: Dict, limit_pairs: int = 200) -> List[Dict]:
    """Find same-domain page pairs likely targeting same intent."""
    try:
        import duplicate_comparison as dc
    except Exception:
        return []

    domains_data = analytics_data.get('domains', {})
    rows = []

    for domain, d_info in domains_data.items():
        pages = d_info.get('pages', {})
        items = []
        for page_key, pd in pages.items():
            if pd.get('status') != 'success':
                continue
            content = pd.get('content', {})
            txt = content.get('hash_source', '') or ''
            if len(txt.split()) < 80:
                continue
            title = pd.get('seo', {}).get('title', {}).get('content', '') or ''
            items.append({
                'domain': domain,
                'page': page_key,
                'url': pd.get('url', f'https://{domain}{page_key}'),
                'title': title,
                'tokens': _slug_tokens(page_key),
                'text': txt,
            })

        # pairwise same-domain
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i], items[j]
                # intent gate by path-token overlap or title keyword overlap
                token_overlap = len(a['tokens'] & b['tokens'])
                if token_overlap == 0:
                    at = set((a['title'] or '').lower().split())
                    bt = set((b['title'] or '').lower().split())
                    if len((at & bt) - {'the','and','for','with','hire','car','van'}) == 0:
                        continue

                phr = dc.phrasing_overlap(a['text'], b['text'])
                sem = dc.semantic_similarity_proxy(a['text'], b['text'])
                score = round((sem * 0.6) + (float(phr.get('phrasing_overlap', 0)) * 0.4), 1)
                if score < 55:
                    continue
                rows.append({
                    'Domain': domain,
                    'Page 1': a['page'],
                    'Page 2': b['page'],
                    'URL 1': a['url'],
                    'URL 2': b['url'],
                    'Title 1': a['title'],
                    'Title 2': b['title'],
                    'Intent Token Overlap': token_overlap,
                    'ngram_3': phr.get('ngram_3', 0),
                    'ngram_4': phr.get('ngram_4', 0),
                    'ngram_5': phr.get('ngram_5', 0),
                    'phrase_score': phr.get('phrasing_overlap', 0),
                    'semantic_proxy': sem,
                    'cannibalization_score': score,
                    'risk': 'high' if score >= 70 else 'medium'
                })

    rows.sort(key=lambda x: x['cannibalization_score'], reverse=True)
    return rows[:limit_pairs]


def _run_ai_rewrite_briefs(candidates: List[Dict], max_items: int = 10) -> Dict:
    """Generate rewrite briefs for cannibalization candidates."""
    report = {
        'created_at': datetime.utcnow().isoformat() + 'Z',
        'total_candidates': len(candidates),
        'results': []
    }
    if not candidates:
        return report

    payload = candidates[:max_items]
    prompt = (
        "You are an SEO strategist. For each cannibalization pair, return JSON array with: "
        "domain, primary_url, secondary_url, decision (merge|retarget|rewrite_both), "
        "primary_keyword_intent, secondary_keyword_intent, canonical_recommendation, "
        "rewrite_brief_secondary (title, meta, H1, 5-section outline, internal links to add), "
        "priority (high|medium). Keep practical and specific. JSON only.\n\n"
        f"Input pairs:\n{json.dumps(payload, ensure_ascii=False)}"
    )

    try:
        run = subprocess.run(
            ['openclaw','agent','--message',prompt,'--json','--session-id','analytics-cannibal-worker'],
            capture_output=True, text=True, timeout=300
        )
        if run.returncode != 0:
            report['error'] = run.stderr or 'openclaw command failed'
        else:
            data = json.loads(run.stdout)
            txt = ''
            for pl in data.get('result', {}).get('payloads', []):
                if pl.get('text'):
                    txt = pl.get('text')
                    break
            if '```json' in txt:
                txt = txt.split('```json',1)[1].split('```',1)[0].strip()
            parsed = json.loads(txt) if txt.strip() else []
            report['results'] = parsed if isinstance(parsed, list) else [parsed]
    except Exception as e:
        report['error'] = str(e)

    out_dir = Path('Output') / 'analytics_ai'
    out_dir.mkdir(parents=True, exist_ok=True)
    fp = out_dir / f"rewrite_briefs_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
    with open(fp, 'w') as f:
        json.dump(report, f, indent=2)
    report['file'] = str(fp)
    return report


def _load_latest_rewrite_briefs() -> Optional[Dict]:
    out_dir = Path('Output') / 'analytics_ai'
    if not out_dir.exists():
        return None
    files = sorted(out_dir.glob('rewrite_briefs_*.json'), reverse=True)
    if not files:
        return None
    with open(files[0], 'r') as f:
        data = json.load(f)
    data['_file'] = str(files[0])
    return data



def display_duplicate_detection(analytics_data: Dict):
    """Display duplicate title/description/content findings"""
    duplicates = analytics_data.get('duplicates', {})
    
    st.markdown("### 🔍 Duplicate Detection")

    # Global duplicate table + Excel export
    flat_rows = []
    for i, dup in enumerate(duplicates.get('titles', []), 1):
        for pg in dup.get('pages', []):
            flat_rows.append({
                'Type': 'title', 'Group': i, 'Pages in Group': len(dup.get('pages', [])),
                'Text': dup.get('title', ''), 'Hash': '',
                'Domain': pg.get('domain', ''), 'Page': pg.get('page', ''), 'URL': pg.get('url', '')
            })
    for i, dup in enumerate(duplicates.get('descriptions', []), 1):
        for pg in dup.get('pages', []):
            flat_rows.append({
                'Type': 'description', 'Group': i, 'Pages in Group': len(dup.get('pages', [])),
                'Text': dup.get('description', ''), 'Hash': '',
                'Domain': pg.get('domain', ''), 'Page': pg.get('page', ''), 'URL': pg.get('url', '')
            })
    for i, dup in enumerate(duplicates.get('content', []), 1):
        for pg in dup.get('pages', []):
            flat_rows.append({
                'Type': 'content', 'Group': i, 'Pages in Group': len(dup.get('pages', [])),
                'Text': dup.get('preview', ''), 'Hash': dup.get('hash', ''),
                'Domain': pg.get('domain', ''), 'Page': pg.get('page', ''), 'URL': pg.get('url', '')
            })

    # Heavy compute controls (avoid recompute on every rerun)
    run_summary = analytics_data.get('summary', {})
    run_key = f"{run_summary.get('total_pages_scanned',0)}:{run_summary.get('total_issues',0)}:{len(duplicates.get('content',[]))}"

    if st.session_state.get('near_rows_run_key') != run_key:
        st.session_state.pop('near_rows_cached', None)
        st.session_state['near_rows_run_key'] = run_key

    near_cols = st.columns([2, 2, 4])
    with near_cols[0]:
        if st.button('Compute near-duplicates', key='compute_near_dups_btn'):
            with st.spinner('Computing near-duplicates...'):
                st.session_state['near_rows_cached'] = _near_duplicate_rows(analytics_data)
    with near_cols[1]:
        if st.button('Refresh near-duplicates', key='refresh_near_dups_btn'):
            _near_duplicate_rows.clear()
            with st.spinner('Refreshing near-duplicates...'):
                st.session_state['near_rows_cached'] = _near_duplicate_rows(analytics_data)

    near_rows = st.session_state.get('near_rows_cached', [])

    if flat_rows:
        dup_df = pd.DataFrame(flat_rows)

        out = io.BytesIO()
        with pd.ExcelWriter(out, engine='openpyxl') as writer:
            dup_df.to_excel(writer, sheet_name='all_duplicates', index=False)

            # Type-specific sheets for easier review
            title_df = dup_df[dup_df['Type'] == 'title'] if 'Type' in dup_df.columns else pd.DataFrame()
            desc_df = dup_df[dup_df['Type'] == 'description'] if 'Type' in dup_df.columns else pd.DataFrame()
            content_df = dup_df[dup_df['Type'] == 'content'] if 'Type' in dup_df.columns else pd.DataFrame()
            near_df = pd.DataFrame(near_rows)

            title_df.to_excel(writer, sheet_name='titles', index=False)
            desc_df.to_excel(writer, sheet_name='descriptions', index=False)
            content_df.to_excel(writer, sheet_name='content', index=False)
            near_df.to_excel(writer, sheet_name='near_duplicates', index=False)

            pd.DataFrame([
                {'Metric': 'Duplicate title groups', 'Value': len(duplicates.get('titles', []))},
                {'Metric': 'Duplicate description groups', 'Value': len(duplicates.get('descriptions', []))},
                {'Metric': 'Duplicate content groups', 'Value': len(duplicates.get('content', []))},
                {'Metric': 'Near-duplicate pairs', 'Value': len(near_df)},
                {'Metric': 'Title rows in export', 'Value': len(title_df)},
                {'Metric': 'Description rows in export', 'Value': len(desc_df)},
                {'Metric': 'Content rows in export', 'Value': len(content_df)},
                {'Metric': 'Total duplicate rows', 'Value': len(dup_df)}
            ]).to_excel(writer, sheet_name='summary', index=False)

        cexp1, cexp2 = st.columns(2)
        with cexp1:
            st.download_button(
                "⬇️ Download duplicate report (Excel)",
                data=out.getvalue(),
                file_name='duplicate_detection_report.xlsx',
                mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                key='download_duplicates_excel'
            )
        with cexp2:
            if st.button('Prepare duplicate PDF', key='prep_dup_pdf'):
                with st.spinner('Building PDF...'):
                    st.session_state['dup_pdf_bytes'] = _build_duplicate_pdf_report(duplicates, near_rows)
            if st.session_state.get('dup_pdf_bytes'):
                st.download_button(
                    "⬇️ Download duplicate report (PDF)",
                    data=st.session_state.get('dup_pdf_bytes'),
                    file_name='duplicate_detection_report.pdf',
                    mime='application/pdf',
                    key='download_duplicates_pdf'
                )
    
    st.markdown("#### 🧩 Similar Phrases (Near-Duplicates)")
    if not near_rows:
        st.info('Near-duplicate table is not computed yet. Click "Compute near-duplicates".')
    if near_rows:
        ndf = pd.DataFrame(near_rows)
        st.dataframe(
            ndf[["Domain 1", "Page 1", "Domain 2", "Page 2", "ngram_3", "ngram_4", "ngram_5", "phrase_score", "semantic_proxy", "near_dup_score", "risk"]],
            use_container_width=True,
            hide_index=True,
            height=260
        )
        st.caption("Near-duplicate score = 60% semantic proxy + 40% phrase score (3/4/5-gram).")
    else:
        st.success("No near-duplicate phrase pairs above threshold.")

    tab1, tab2, tab3, tab4 = st.tabs([
        f"Duplicate Titles ({len(duplicates.get('titles', []))})",
        f"Duplicate Descriptions ({len(duplicates.get('descriptions', []))})",
        f"Duplicate Content ({len(duplicates.get('content', []))})",
        "🤖 AI Duplicate Review"
    ])
    
    with tab1:
        titles = duplicates.get('titles', [])
        if titles:
            st.warning(f"⚠️ Found {len(titles)} duplicate title groups affecting {sum(len(d['pages']) for d in titles)} pages")

            rows = []
            for i, dup in enumerate(titles, 1):
                sample_url = dup.get('pages', [{}])[0].get('url', '') if dup.get('pages') else ''
                rows.append({
                    'Group': i,
                    'Pages in Group': len(dup.get('pages', [])),
                    'Title': dup.get('title', ''),
                    'Sample URL': sample_url
                })

            tdf = pd.DataFrame(rows).sort_values(['Pages in Group', 'Group'], ascending=[False, True]).reset_index(drop=True)
            selected = _render_selectable_table(tdf, key='dup_titles_table', height=360)
            if selected is not None and 0 <= selected < len(tdf):
                row = tdf.iloc[selected]
                group_idx = int(row['Group']) - 1
                pages = titles[group_idx].get('pages', []) if 0 <= group_idx < len(titles) else []
                with st.expander('Selected row details', expanded=True):
                    st.markdown(f"**Group:** {int(row['Group'])}")
                    st.markdown(f"**Pages in Group:** {int(row['Pages in Group'])}")
                    st.code(str(row['Title']))
                    if row.get('Sample URL'):
                        st.markdown(f"**Sample URL:** [{row['Sample URL']}]({row['Sample URL']})")
                    if pages:
                        st.markdown("**All affected pages**")
                        st.dataframe(pd.DataFrame(pages), use_container_width=True, hide_index=True, height=220)
            st.caption("Tip: click a row to open details. If click-select is unavailable, update Streamlit for interactive table selection.")
        else:
            st.success("✅ No duplicate titles found! Each page has a unique title.")

    with tab2:
        descriptions = duplicates.get('descriptions', [])
        if descriptions:
            st.warning(f"⚠️ Found {len(descriptions)} duplicate description groups affecting {sum(len(d['pages']) for d in descriptions)} pages")

            rows = []
            for i, dup in enumerate(descriptions, 1):
                sample_url = dup.get('pages', [{}])[0].get('url', '') if dup.get('pages') else ''
                rows.append({
                    'Group': i,
                    'Pages in Group': len(dup.get('pages', [])),
                    'Description': dup.get('description', ''),
                    'Sample URL': sample_url
                })

            ddf = pd.DataFrame(rows).sort_values(['Pages in Group', 'Group'], ascending=[False, True]).reset_index(drop=True)
            selected = _render_selectable_table(ddf, key='dup_desc_table', height=360)
            if selected is not None and 0 <= selected < len(ddf):
                row = ddf.iloc[selected]
                group_idx = int(row['Group']) - 1
                pages = descriptions[group_idx].get('pages', []) if 0 <= group_idx < len(descriptions) else []
                with st.expander('Selected row details', expanded=True):
                    st.markdown(f"**Group:** {int(row['Group'])}")
                    st.markdown(f"**Pages in Group:** {int(row['Pages in Group'])}")
                    st.code(str(row['Description']))
                    if row.get('Sample URL'):
                        st.markdown(f"**Sample URL:** [{row['Sample URL']}]({row['Sample URL']})")
                    if pages:
                        st.markdown("**All affected pages**")
                        st.dataframe(pd.DataFrame(pages), use_container_width=True, hide_index=True, height=220)
        else:
            st.success("✅ No duplicate meta descriptions found!")

    with tab3:
        content = duplicates.get('content', [])
        if content:
            st.error(f"🚨 Found {len(content)} duplicate content groups affecting {sum(len(d['pages']) for d in content)} pages")

            rows = []
            for i, dup in enumerate(content, 1):
                pages = dup.get('pages', [])
                domains = sorted({p.get('domain', '') for p in pages if p.get('domain')})
                sample_url = pages[0].get('url', '') if pages else ''
                rows.append({
                    'Group': i,
                    'Pages in Group': len(pages),
                    'Domains': ', '.join(domains),
                    'Domain Count': len(domains),
                    'Word Count': dup.get('word_count', 0),
                    'Hash': (dup.get('hash', '')[:16] + '...') if dup.get('hash') else '',
                    'Preview': dup.get('preview', '')[:180],
                    'Sample URL': sample_url,
                    'Risk': 'cross-domain' if len(domains) > 1 else 'same-domain'
                })

            cdf = pd.DataFrame(rows).sort_values(['Pages in Group', 'Domain Count', 'Group'], ascending=[False, False, True]).reset_index(drop=True)
            selected = _render_selectable_table(cdf, key='dup_content_table', height=380)
            if selected is not None and 0 <= selected < len(cdf):
                row = cdf.iloc[selected]
                group_idx = int(row['Group']) - 1
                dup = content[group_idx] if 0 <= group_idx < len(content) else {}
                pages = dup.get('pages', [])
                with st.expander('Selected row details', expanded=True):
                    st.markdown(f"**Group:** {int(row['Group'])}  |  **Risk:** {row['Risk']}")
                    st.markdown(f"**Domains:** {row['Domains']}")
                    st.markdown(f"**Word Count:** {int(row['Word Count'])}")
                    st.markdown(f"**Hash:** `{dup.get('hash', '')}`")
                    exact_text = str(dup.get('exact_content', '') or '')
                    if exact_text:
                        st.markdown("**Exact matched content (normalized):**")
                        st.code(exact_text[:4000] + ('...' if len(exact_text) > 4000 else ''))
                    else:
                        st.code(str(dup.get('preview', row['Preview'])))
                    if row.get('Sample URL'):
                        st.markdown(f"**Sample URL:** [{row['Sample URL']}]({row['Sample URL']})")

                    if pages:
                        st.markdown("**All affected pages**")
                        pdf = pd.DataFrame(pages)
                        st.dataframe(pdf, use_container_width=True, hide_index=True, height=240)

                    # quick fix guidance
                    if int(row.get('Domain Count', 1)) > 1:
                        st.error("Cross-domain duplicate: prioritize canonical/original page selection and rewrite secondary copies.")
                    else:
                        st.warning("Same-domain duplicate: consolidate overlapping pages or differentiate content intent per page.")

            cross = int((cdf['Risk'] == 'cross-domain').sum()) if not cdf.empty else 0
            same = int((cdf['Risk'] == 'same-domain').sum()) if not cdf.empty else 0
            c1, c2 = st.columns(2)
            with c1:
                st.metric('Cross-domain groups', cross)
            with c2:
                st.metric('Same-domain groups', same)

            st.caption('Tip: use the Duplicate Table above for page-level rows and Excel export.')
        else:
            st.success("✅ No duplicate content found! All pages have unique content.")


    with tab4:
        st.markdown("#### 🤖 AI analysis for flagged duplicates only")
        st.caption("Runs AI only on exact duplicate-content groups + high/medium near-duplicate pairs.")

        max_items = st.number_input("Max pairs/groups to send to AI", min_value=1, max_value=200, value=25, step=1, key='dup_ai_max_items')
        candidates = _build_ai_duplicate_candidates(duplicates, near_rows, max_items=int(max_items))
        st.write(f"Candidate items: {len(candidates)}")
        if candidates:
            st.dataframe(pd.DataFrame(candidates)[['source','risk','domain1','page1','domain2','page2']].head(50), use_container_width=True, hide_index=True)

        if st.button("Run AI Analysis on Duplicate Pages Only", key='run_dup_ai', type='primary', disabled=(len(candidates)==0)):
            with st.spinner("Running AI duplicate review..."):
                rep = _run_ai_duplicate_review(candidates)
            if rep.get('error'):
                st.error(f"AI review failed: {rep['error']}")
            else:
                st.success(f"AI review complete. Saved: {rep.get('file','(unknown)')}")

        latest = _load_latest_duplicate_ai_report()
        if latest:
            st.markdown("##### Latest AI duplicate report")
            st.caption(latest.get('_file',''))
            results = latest.get('results', [])
            if isinstance(results, list) and results:
                st.dataframe(pd.DataFrame(results), use_container_width=True, hide_index=True, height=260)

                if st.button('Prepare AI analysis PDF', key='prep_ai_dup_pdf'):
                    with st.spinner('Building AI analysis PDF...'):
                        st.session_state['ai_dup_pdf_bytes'] = _build_ai_duplicate_pdf_report(latest)
                if st.session_state.get('ai_dup_pdf_bytes'):
                    st.download_button(
                        "⬇️ Download AI duplicate analysis (PDF)",
                        data=st.session_state.get('ai_dup_pdf_bytes'),
                        file_name='ai_duplicate_analysis_report.pdf',
                        mime='application/pdf',
                        key='download_ai_dup_pdf'
                    )
            else:
                st.info("No parsed AI results in latest report yet.")


        st.markdown("---")
        st.markdown("#### 🎯 Keyword Cannibalization (same-domain)")
        if st.session_state.get('cann_rows_run_key') != run_key:
            st.session_state.pop('cann_rows_cached', None)
            st.session_state['cann_rows_run_key'] = run_key

        ccols = st.columns([2,2,4])
        with ccols[0]:
            if st.button('Compute cannibalization', key='compute_cann_btn'):
                with st.spinner('Computing cannibalization...'):
                    st.session_state['cann_rows_cached'] = _build_cannibalization_candidates(analytics_data)
        with ccols[1]:
            if st.button('Refresh cannibalization', key='refresh_cann_btn'):
                _build_cannibalization_candidates.clear()
                with st.spinner('Refreshing cannibalization...'):
                    st.session_state['cann_rows_cached'] = _build_cannibalization_candidates(analytics_data)

        cann_rows = st.session_state.get('cann_rows_cached', [])
        if cann_rows:
            cdf = pd.DataFrame(cann_rows)
            st.dataframe(
                cdf[["Domain","Page 1","Page 2","cannibalization_score","risk","Intent Token Overlap","ngram_3","ngram_4","ngram_5","semantic_proxy"]],
                use_container_width=True,
                hide_index=True,
                height=260
            )

            max_briefs = st.number_input("Max rewrite briefs to generate", min_value=1, max_value=50, value=10, step=1, key='rw_brief_max')
            if st.button("Generate AI Rewrite Briefs", key='run_rewrite_briefs', type='primary'):
                with st.spinner("Generating rewrite briefs..."):
                    rep = _run_ai_rewrite_briefs(cann_rows, max_items=int(max_briefs))
                if rep.get('error'):
                    st.error(f"Rewrite brief generation failed: {rep['error']}")
                else:
                    st.success(f"Rewrite briefs generated. Saved: {rep.get('file','(unknown)')}")
        else:
            st.info("Cannibalization table is not computed yet. Click 'Compute cannibalization'.")

        latest_briefs = _load_latest_rewrite_briefs()
        if latest_briefs:
            st.markdown("##### Latest AI rewrite briefs")
            st.caption(latest_briefs.get('_file',''))
            r = latest_briefs.get('results', [])
            if isinstance(r, list) and r:
                st.dataframe(pd.DataFrame(r), use_container_width=True, hide_index=True, height=260)
            else:
                st.info("No parsed rewrite briefs found in latest report.")


def display_duplicate_detection_enhanced(analytics_data: Dict):
    """Backward-compatible alias for app.py; currently uses table-first duplicate view."""
    return display_duplicate_detection(analytics_data)



def display_issues_summary(analytics_data: Dict):
    """Display issues in a fast table-first view."""
    import streamlit as st
    import pandas as pd

    st.markdown("### ⚠️ Issues Summary")

    # Collect all issues across all domains
    all_issues = []
    domains_data = analytics_data.get('domains', {})

    for domain, domain_info in domains_data.items():
        pages = domain_info.get('pages', {})
        for page_key, page_data in pages.items():
            status = page_data.get('status', 'unknown')
            issues = page_data.get('issues', []) or []

            if status == 'failed' or issues:
                all_issues.append({
                    'Domain': domain,
                    'Page': page_key,
                    'Status': status,
                    'Issue Count': len(issues),
                    'Issues': ' | '.join(issues) if issues else '',
                    'URL': page_data.get('url', f"https://{domain}{page_key}")
                })

    if not all_issues:
        st.success("✅ No issues found! All pages scanned successfully.")
        return

    df = pd.DataFrame(all_issues)
    st.warning(f"⚠️ Found {len(df)} page(s) with issues")

    # Quick controls
    col1, col2, col3 = st.columns([2, 2, 3])
    with col1:
        status_filter = st.selectbox("Status", ["All"] + sorted(df['Status'].dropna().unique().tolist()), key="issues_status_filter")
    with col2:
        min_issues = st.number_input("Min issue count", min_value=0, max_value=50, value=0, step=1, key="issues_min_count")
    with col3:
        domain_q = st.text_input("Filter domain contains", "", key="issues_domain_filter")

    view = df.copy()
    if status_filter != 'All':
        view = view[view['Status'] == status_filter]
    view = view[view['Issue Count'] >= int(min_issues)]
    if domain_q.strip():
        view = view[view['Domain'].str.contains(domain_q.strip(), case=False, na=False)]

    view = view.sort_values(['Issue Count', 'Domain', 'Page'], ascending=[False, True, True])

    st.dataframe(
        view[['Domain', 'Page', 'Status', 'Issue Count', 'Issues', 'URL']],
        use_container_width=True,
        hide_index=True,
        height=380
    )

    with st.expander("Detailed issue cards (optional)"):
        issues_by_domain = {}
        for row in view.to_dict('records'):
            issues_by_domain.setdefault(row['Domain'], []).append(row)

        for domain, domain_issues in issues_by_domain.items():
            with st.expander(f"🔴 {domain} ({len(domain_issues)} issue{'s' if len(domain_issues) > 1 else ''})"):
                for issue in domain_issues:
                    st.markdown(f"**Page:** `{issue['Page']}`")
                    st.markdown(f"**URL:** [{issue['URL']}]({issue['URL']})")
                    st.markdown(f"**Status:** {issue['Status']}")
                    if issue['Issues']:
                        st.markdown("**Issues:**")
                        for iss in str(issue['Issues']).split(' | '):
                            st.markdown(f"  - {iss}")
                    st.markdown("---")


def display_duplicate_comparison_tools(analytics_data: Dict, domains_file: str = "domains.xlsx"):
    """Category and site-to-site duplicate comparison tools (shingle-based)."""
    import streamlit as st
    import pandas as pd
    
    st.markdown("### 🧩 Duplicate Comparison Tools")
    st.caption("Compare duplicates by category or directly between two sites")

    try:
        import duplicate_comparison as dc
    except Exception as e:
        st.error(f"Could not load comparison module: {e}")
        return

    domains_data = analytics_data.get('domains', {})
    if not domains_data:
        st.info("No domain data available for comparison yet.")
        return

    domain_list = sorted(domains_data.keys())

    # Load categories
    category_df = None
    categories = []
    try:
        category_df = pd.read_excel(domains_file)
        if 'Category' not in category_df.columns:
            category_df['Category'] = 'uncategorized'
        category_df['Category'] = category_df['Category'].fillna('uncategorized')
        # only categories that appear in current run
        present = set(domain_list)
        sub = category_df[category_df['Domain'].isin(present)]
        categories = sorted([c for c in sub['Category'].dropna().unique().tolist()])
    except Exception as e:
        st.warning(f"Could not load categories from {domains_file}: {e}")

    # Default workflow: Category comparison first
    if not categories:
        st.info("No categories available in current run. Run a wider scan or check domains.xlsx Category column.")
    else:
        cat = st.selectbox("Category", categories, key="dup_cmp_category")
        if st.button("Run Category Comparison", key="run_cat_cmp", type="primary"):
            result = dc.compare_category(domains_data, cat, category_df)

            if result.get('error'):
                st.error(result['error'])
            else:
                st.success(f"Compared {len(result.get('domains', []))} domains in '{cat}'")

                # Overlap matrix
                matrix = result.get('matrix', {})
                if matrix:
                    st.markdown("#### Overlap Matrix (%)")
                    mdf = pd.DataFrame(matrix).T
                    st.dataframe(mdf.round(1), use_container_width=True)

                # High / Medium risk tables
                high = result.get('high_risk_pairs', [])
                med = result.get('medium_risk_pairs', [])

                st.markdown("#### Risk Pairs")
                c1, c2 = st.columns(2)
                with c1:
                    st.markdown("**🚨 High Risk (critical/high score, usually ≥70)**")
                    if high:
                        hdf = pd.DataFrame([
                            {"Site 1": x['domain1'], "Site 2": x['domain2'], "Overlap %": x['overlap']}
                            for x in high
                        ])
                        st.dataframe(hdf.sort_values("Overlap %", ascending=False), use_container_width=True, hide_index=True)
                    else:
                        st.success("No high-risk pairs")

                with c2:
                    st.markdown("**⚠️ Medium Risk (score 55–69)**")
                    if med:
                        mdf2 = pd.DataFrame([
                            {"Site 1": x['domain1'], "Site 2": x['domain2'], "Overlap %": x['overlap']}
                            for x in med
                        ])
                        st.dataframe(mdf2.sort_values("Overlap %", ascending=False), use_container_width=True, hide_index=True)
                    else:
                        st.success("No medium-risk pairs")

    # Advanced drill-down only
    with st.expander("Advanced / Drill-down: Site1 vs Site2"):
        if len(domain_list) < 2:
            st.info("Need at least 2 domains in the current run.")
        else:
            c1, c2 = st.columns(2)
            with c1:
                site1 = st.selectbox("Site 1", domain_list, key="dup_cmp_site1")
            with c2:
                site2_options = [d for d in domain_list if d != site1]
                site2 = st.selectbox("Site 2", site2_options, key="dup_cmp_site2")

            if st.button("Compare Sites", key="run_site_cmp"):
                result = dc.compare_two_sites(site1, site2, domains_data)
                if result.get('error'):
                    st.error(result['error'])
                else:
                    ov = result.get('overall_overlap', 0.0)
                    st.metric("Overall Duplicate Score", f"{ov}%")
                    st.caption("Scoring: 60% semantic proxy + 40% phrasing overlap")

                    rows = result.get('page_comparisons', [])
                    if rows:
                        st.markdown("#### Page-Level Comparison")
                        pdf = pd.DataFrame(rows).sort_values('duplicate_score', ascending=False)
                        cols = [c for c in ["page", "duplicate_score", "risk", "ngram_3", "ngram_4", "ngram_5", "phrasing_overlap", "semantic_proxy", "overlap", "url1", "url2"] if c in pdf.columns]
                        st.dataframe(pdf[cols], use_container_width=True, hide_index=True)
                    else:
                        st.info("No comparable successful pages found between these two sites.")
