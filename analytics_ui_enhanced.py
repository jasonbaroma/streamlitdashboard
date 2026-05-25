"""
Enhanced Analytics UI - Better Duplicate Display
"""

import streamlit as st
import pandas as pd
from typing import Dict, List, Optional


def display_duplicate_detection_enhanced(analytics_data: Dict):
    """Enhanced duplicate detection display with content previews"""
    duplicates = analytics_data.get('duplicates', {})
    
    st.markdown("### 🔍 Duplicate Detection (Enhanced)")
    
    tab1, tab2, tab3 = st.tabs([
        f"📝 Duplicate Titles ({len(duplicates.get('titles', []))})",
        f"📋 Duplicate Descriptions ({len(duplicates.get('descriptions', []))})",
        f"📄 Duplicate Content ({len(duplicates.get('content', []))})"
    ])
    
    with tab1:
        titles = duplicates.get('titles', [])
        if titles:
            st.warning(f"⚠️ Found {len(titles)} duplicate title groups affecting {sum(len(d['pages']) for d in titles)} pages")
            
            for i, dup in enumerate(titles, 1):
                with st.expander(f"Duplicate Group #{i}: \"{dup['title'][:80]}...\"", expanded=(i <= 3)):
                    st.markdown(f"**📝 Title:** `{dup['title']}`")
                    st.markdown(f"**🔗 Found on {len(dup['pages'])} pages:**")
                    
                    # Create table
                    df = pd.DataFrame(dup['pages'])
                    st.dataframe(df, use_container_width=True, hide_index=True)
                    
                    # Recommendation
                    st.markdown("**💡 Recommendation:**")
                    st.info("Each page should have a unique title tag. Consider making titles more specific to each page's content.")
        else:
            st.success("✅ No duplicate titles found! Each page has a unique title.")
    
    with tab2:
        descriptions = duplicates.get('descriptions', [])
        if descriptions:
            st.warning(f"⚠️ Found {len(descriptions)} duplicate description groups affecting {sum(len(d['pages']) for d in descriptions)} pages")
            
            for i, dup in enumerate(descriptions, 1):
                with st.expander(f"Duplicate Group #{i}: \"{dup['description'][:80]}...\"", expanded=(i <= 3)):
                    st.markdown(f"**📋 Meta Description:**")
                    st.code(dup['description'], language=None)
                    
                    st.markdown(f"**🔗 Found on {len(dup['pages'])} pages:**")
                    df = pd.DataFrame(dup['pages'])
                    st.dataframe(df, use_container_width=True, hide_index=True)
                    
                    st.markdown("**💡 Recommendation:**")
                    st.info("Unique meta descriptions improve click-through rates from search results. Customize each page's description to match its specific content.")
        else:
            st.success("✅ No duplicate meta descriptions found!")
    
    with tab3:
        content = duplicates.get('content', [])
        if content:
            st.error(f"🚨 Found {len(content)} duplicate content groups affecting {sum(len(d['pages']) for d in content)} pages")
            
            for i, dup in enumerate(content, 1):
                with st.expander(f"Duplicate Content Group #{i} ({len(dup['pages'])} pages, ~{dup.get('word_count', 0)} words)", expanded=(i <= 2)):
                    # Show content preview
                    st.markdown("**📄 Content Preview (first 200 chars used for hash):**")
                    st.code(dup.get('preview', 'No preview available')[:300] + '...', language=None)
                    
                    st.markdown(f"**🔑 Content Hash:** `{dup.get('hash', 'N/A')[:16]}...`")
                    st.caption("Pages with the same hash have identical content (first 500 words)")
                    
                    st.markdown(f"**🔗 Pages with identical content ({len(dup['pages'])}):**")
                    
                    # Group by domain
                    domains = {}
                    for page_info in dup['pages']:
                        domain = page_info['domain']
                        if domain not in domains:
                            domains[domain] = []
                        domains[domain].append(page_info['page'])
                    
                    # Display grouped by domain
                    for domain, pages in domains.items():
                        st.markdown(f"**{domain}:**")
                        for page in pages:
                            st.markdown(f"  - `{page}` → [{domain}{page}]({page_info['url']})")
                    
                    # Recommendation
                    st.markdown("**💡 Recommendation:**")
                    if len(domains) == 1:
                        st.warning("⚠️ **Same domain:** These pages on the same domain have identical content. This hurts SEO - consolidate or add unique content to each page.")
                    else:
                        st.error("🚨 **Cross-domain duplicates:** Multiple domains have identical content. Search engines may penalize this. Consider:")
                        st.markdown("""
                        - Use canonical tags to specify the original
                        - Add unique content to each domain
                        - Consolidate to one domain if they serve the same market
                        """)
        else:
            st.success("✅ No duplicate content found! All pages have unique content.")
