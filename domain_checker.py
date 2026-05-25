#!/usr/bin/env python3
import csv
import re
import sys
import gzip
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime
from typing import Optional, Tuple
from urllib.parse import urlparse

import requests
import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

# ---- Tuning knobs ----
TIMEOUT_SECONDS = 10
CONNECT_TIMEOUT = 5
MAX_REDIRECTS = 5
USER_AGENT = "DomainLiveChecker/1.0"

# "Live" definition (HTTP response codes)
LIVE_MIN = 200
LIVE_MAX = 399

# Keyword fetch limits (avoid downloading huge pages)
MAX_HTML_BYTES = 500_000  # 0.5MB
MAX_PAGES_PER_DOMAIN = 200
MAX_SITEMAP_FILES_PER_DOMAIN = 20


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_domain(value: str) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None

    s = re.sub(r"^https?://", "", s, flags=re.I)
    s = re.sub(r"/.*$", "", s)
    s = s.strip().strip("/")

    if not s or "." not in s:
        return None
    return s.lower()


def detect_columns_from_headers(header_row: list) -> tuple[int, Optional[int]]:
    norm = [str(h or "").strip().lower() for h in header_row]
    domain_aliases = {"domain", "domains", "url", "website", "site", "host", "hostname"}
    keywords_aliases = {"keyword", "keywords", "kw", "key words"}

    domain_idx = None
    kw_idx = None

    for i, h in enumerate(norm):
        if h in domain_aliases and domain_idx is None:
            domain_idx = i
        if h in keywords_aliases and kw_idx is None:
            kw_idx = i

    if domain_idx is None:
        domain_idx = 0

    if kw_idx is not None and kw_idx == domain_idx:
        kw_idx = None

    return domain_idx, kw_idx


def dedupe_preserve_order(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for item in items:
        key = item.lower()
        if key not in seen:
            out.append(item)
            seen.add(key)
    return out


def read_txt_domains(file_path: Path) -> list[str]:
    domains = []
    for line in file_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        d = normalize_domain(line)
        if d:
            domains.append(d)
    return dedupe_preserve_order(domains)


def read_csv_domains(file_path: Path) -> list[str]:
    domains = []
    with file_path.open("r", encoding="utf-8", errors="ignore", newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            if not row:
                continue
            d = normalize_domain(row[0])
            if d:
                domains.append(d)
    return dedupe_preserve_order(domains)


def read_xlsx_domains_and_global_keywords(file_path: Path) -> tuple[list[str], list[str], dict[str, str]]:
    """
    XLSX behavior:
    - Domains read from the Domain/URL column (Column A typically), across all rows.
    - Keywords read from the Keywords column (Column B typically), one keyword per row.
    - Categories read from Category column (if present), per-domain.
    - Keywords are GLOBAL: every domain is checked against ALL keywords from the column.
    """
    wb = load_workbook(file_path, read_only=True, data_only=True)
    ws = wb.active

    header = [cell.value for cell in ws[1]]
    domain_idx, kw_idx = detect_columns_from_headers(header)
    norm_header = [str(h or "").strip().lower() for h in header]
    category_idx = norm_header.index("category") if "category" in norm_header else None

    domains: list[str] = []
    keywords: list[str] = []
    domain_category: dict[str, str] = {}

    for r in ws.iter_rows(min_row=2, values_only=True):
        if not r:
            continue

        d = None
        if domain_idx < len(r):
            d = normalize_domain(r[domain_idx])
            if d:
                domains.append(d)

        if kw_idx is not None and kw_idx < len(r):
            kw_cell = r[kw_idx]
            if kw_cell is not None:
                k = str(kw_cell).strip()
                if k:
                    keywords.append(k)

        if d and category_idx is not None and category_idx < len(r):
            cat_raw = r[category_idx]
            cat = str(cat_raw).strip().lower() if cat_raw is not None else ""
            if cat:
                # keep first seen category for a given domain
                domain_category.setdefault(d, cat)

    wb.close()
    return dedupe_preserve_order(domains), dedupe_preserve_order(keywords), domain_category


def find_latest_index_report(search_dirs: list[Path]) -> Optional[Path]:
    candidates: list[Path] = []
    for d in search_dirs:
        if not d.exists():
            continue
        candidates.extend(d.glob("index-report_*.xlsx"))

    if not candidates:
        return None

    candidates.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    return candidates[0]


def _to_text(v) -> str:
    return "" if v is None else str(v).strip()


def load_index_report_map(report_path: Path) -> dict[str, dict[str, str]]:
    """
    Parse Analytics Edge index report workbook (non-tabular block layout) and
    return domain -> index metadata map.
    """
    out: dict[str, dict[str, str]] = {}

    wb = load_workbook(report_path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            if ws.title.strip() == "ᴁ Analytics Edge Queries":
                continue

            current_header: list[str] | None = None

            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v).strip() for v in row]
                if not vals:
                    continue

                first = vals[0].strip().lower() if len(vals) else ""

                # Header row marker in AE exports
                if first == "url":
                    current_header = vals
                    continue

                # Data row (starts with URL) tied to latest header block
                if current_header and (first.startswith("http://") or first.startswith("https://")):
                    rec = {current_header[i]: vals[i] if i < len(vals) else "" for i in range(len(current_header))}

                    domain = normalize_domain(rec.get("url", ""))
                    if not domain:
                        continue

                    verdict = _to_text(rec.get("indexStatusResult/verdict", ""))
                    coverage = _to_text(rec.get("indexStatusResult/coverageState", ""))
                    crawl_time = _to_text(rec.get("indexStatusResult/lastCrawlTime", ""))
                    fetch_state = _to_text(rec.get("indexStatusResult/pageFetchState", ""))
                    gcanon = _to_text(rec.get("indexStatusResult/googleCanonical", ""))
                    ucanon = _to_text(rec.get("indexStatusResult/userCanonical", ""))

                    indexed = "YES" if (verdict.upper() == "PASS" and "indexed" in coverage.lower()) else "NO"

                    # keep first occurrence per domain
                    if domain not in out:
                        out[domain] = {
                            "Indexed (GSC)": indexed,
                            "Index Verdict": verdict,
                            "Coverage State": coverage,
                            "Last Crawl Time": crawl_time,
                            "Page Fetch State": fetch_state,
                            "Google Canonical": gcanon,
                            "User Canonical": ucanon,
                            "Index Source File": report_path.name,
                        }
    finally:
        wb.close()

    return out


def check_url(url: str, session: requests.Session) -> Tuple[bool, int, Optional[str]]:
    headers = {"User-Agent": USER_AGENT}
    try:
        resp = session.head(
            url,
            headers=headers,
            allow_redirects=True,
            timeout=(CONNECT_TIMEOUT, TIMEOUT_SECONDS),
        )
        status = resp.status_code

        if status == 405:
            resp = session.get(
                url,
                headers=headers,
                allow_redirects=True,
                timeout=(CONNECT_TIMEOUT, TIMEOUT_SECONDS),
                stream=True,
            )
            status = resp.status_code

        return True, status, None

    except requests.RequestException as e:
        return False, 0, str(e)


def is_live(status_code: int) -> bool:
    return LIVE_MIN <= status_code <= LIVE_MAX


def keyword_check(domain: str, session: requests.Session, keywords: list[str]) -> tuple[bool, str]:
    if not keywords:
        return False, ""

    urls = [f"https://{domain}/", f"http://{domain}/"]
    headers = {"User-Agent": USER_AGENT}
    kw_pairs = [(k, k.lower()) for k in keywords if str(k).strip()]

    for url in urls:
        try:
            r = session.get(
                url,
                headers=headers,
                allow_redirects=True,
                timeout=(CONNECT_TIMEOUT, TIMEOUT_SECONDS),
                stream=True,
            )

            content = b""
            for chunk in r.iter_content(chunk_size=8192):
                if not chunk:
                    break
                content += chunk
                if len(content) >= MAX_HTML_BYTES:
                    break

            text = content.decode(r.encoding or "utf-8", errors="ignore").lower()

            for original, lower_kw in kw_pairs:
                if lower_kw and lower_kw in text:
                    return True, original

        except requests.RequestException:
            continue

    return False, ""


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if tag else ""


def _normalize_page_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    u = re.sub(r"#.*$", "", u)
    return u


def _same_domain(url: str, domain: str) -> bool:
    try:
        host = urlparse(url).netloc
        host = host.split("@")[-1].split(":")[0].lower()
        if host.startswith("www."):
            host = host[4:]
        d = domain.lower().strip()
        return host == d
    except Exception:
        return False


def _fetch_xml_bytes(url: str, session: requests.Session) -> bytes:
    headers = {"User-Agent": USER_AGENT}
    r = session.get(url, headers=headers, allow_redirects=True, timeout=(CONNECT_TIMEOUT, TIMEOUT_SECONDS), stream=True)
    r.raise_for_status()
    content = b""
    for chunk in r.iter_content(chunk_size=16384):
        if not chunk:
            break
        content += chunk
        if len(content) >= 2_000_000:
            break
    if url.lower().endswith('.gz'):
        try:
            content = gzip.decompress(content)
        except Exception:
            pass
    return content


def fetch_sitemap_page_urls(domain: str, session: requests.Session, max_pages: int = MAX_PAGES_PER_DOMAIN) -> list[str]:
    candidates = [
        f"https://{domain}/sitemap.xml",
        f"https://{domain}/sitemap_index.xml",
        f"http://{domain}/sitemap.xml",
    ]

    sitemap_queue: list[str] = candidates[:]
    seen_sitemaps: set[str] = set()
    pages: list[str] = []
    seen_pages: set[str] = set()

    while sitemap_queue and len(seen_sitemaps) < MAX_SITEMAP_FILES_PER_DOMAIN and len(pages) < max_pages:
        sm_url = sitemap_queue.pop(0)
        if sm_url in seen_sitemaps:
            continue
        seen_sitemaps.add(sm_url)

        try:
            xml_bytes = _fetch_xml_bytes(sm_url, session)
            root = ET.fromstring(xml_bytes)
        except Exception:
            continue

        root_name = _xml_local_name(root.tag)

        # sitemap index -> queue child sitemaps
        if root_name == "sitemapindex":
            for sm in root.iter():
                if _xml_local_name(sm.tag) == "loc" and sm.text:
                    loc = sm.text.strip()
                    if loc and loc not in seen_sitemaps:
                        sitemap_queue.append(loc)
            continue

        # urlset -> collect page URLs
        if root_name == "urlset":
            for node in root.iter():
                if _xml_local_name(node.tag) != "loc" or not node.text:
                    continue
                loc = _normalize_page_url(node.text)
                if not loc:
                    continue
                if not (loc.startswith("http://") or loc.startswith("https://")):
                    continue
                if not _same_domain(loc, domain):
                    continue
                key = loc.lower()
                if key in seen_pages:
                    continue
                seen_pages.add(key)
                pages.append(loc)
                if len(pages) >= max_pages:
                    break

    return pages


def write_pages_xlsx(file_path: Path, rows: list[tuple]):
    wb = Workbook()
    ws = wb.active
    ws.title = "Pages"
    ws.append(["Domain", "URL", "Page Status", "Response Code", "Checked At", "Source"])
    for row in rows:
        ws.append(list(row))
    autosize_columns(ws)
    wb.save(file_path)


def autosize_columns(ws):
    for col_idx in range(1, ws.max_column + 1):
        max_len = 0
        col_letter = get_column_letter(col_idx)
        for cell in ws[col_letter]:
            val = "" if cell.value is None else str(cell.value)
            max_len = max(max_len, len(val))
        ws.column_dimensions[col_letter].width = min(max_len + 2, 60)


def write_run_xlsx(file_path: Path, rows: list[tuple]):
    wb = Workbook()
    ws = wb.active
    ws.title = "Results"

    ws.append([
        "Domain",
        "Category",
        "Status",
        "Response Code",
        "Keyword Match",
        "Matched Keyword",
        "Checked At",
        "Indexed (GSC)",
        "Index Verdict",
        "Coverage State",
        "Last Crawl Time",
        "Page Fetch State",
        "Google Canonical",
        "User Canonical",
        "Index Source File",
    ])
    for row in rows:
        ws.append(list(row))

    autosize_columns(ws)
    wb.save(file_path)


# ---------------- error_domains.xlsx (append-only log) ----------------

ERROR_HEADERS = ["Domain", "Status", "Response Code", "Timestamp", "Fixed", "Timestamp (Fixed)"]


def load_or_create_error_book(path: Path):
    """
    Returns (wb, ws). Ensures headers exist and adds TRUE/FALSE validation for Fixed column.
    """
    if path.exists():
        wb = load_workbook(path)
        ws = wb.active
        if ws.max_row < 1:
            ws.append(ERROR_HEADERS)
        else:
            # If header row is blank, add it (best effort, without wiping user data)
            if (ws.cell(row=1, column=1).value is None) and (ws.max_row == 1):
                ws.append(ERROR_HEADERS)
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "Errors"
        ws.append(ERROR_HEADERS)

    # Add a TRUE/FALSE selector to Fixed column (acts like checkbox-style)
    dv = DataValidation(type="list", formula1='"TRUE,FALSE"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.ranges.add("E2:E1048576")

    return wb, ws


def append_error_occurrences(error_path: Path, dead_rows: list[tuple[str, str, str, str]]):
    """
    Append every DEAD occurrence (no dedupe, no updates, no auto-fix).
    dead_rows entries: (domain, status, response_code, checked_at)
    Writes:
      Domain, Status, Response Code, Timestamp, Fixed, Timestamp (Fixed)
    Fixed + Timestamp(Fixed) are left blank for manual marking.
    """
    wb, ws = load_or_create_error_book(error_path)

    for domain, status, code, ts in dead_rows:
        ws.append([domain, status, code, ts, "", ""])

    autosize_columns(ws)
    wb.save(error_path)


def append_domains_to_input_xlsx(input_path: Path, domains_to_add: list[str]) -> int:
    """Append missing domains to input xlsx Domain column, preserving other columns.
    New AE-added domains default Category to 'uncategorized' when Category exists (or create it).
    """
    if not domains_to_add:
        return 0
    try:
        df = pd.read_excel(input_path, dtype=str)
    except Exception:
        return 0

    if df is None:
        return 0

    if len(df.columns) == 0:
        df = pd.DataFrame(columns=["Domain", "Keywords", "Category"])

    if "Domain" not in df.columns:
        cols = list(df.columns)
        if cols:
            cols[0] = "Domain"
            df.columns = cols
        else:
            df["Domain"] = ""

    if "Category" not in df.columns:
        df["Category"] = ""

    for c in df.columns:
        df[c] = df[c].fillna("").astype(str)

    added = 0
    for d in domains_to_add:
        row = {c: "" for c in df.columns}
        row["Domain"] = d
        row["Category"] = ""
        df.loc[len(df)] = row
        added += 1

    df.to_excel(input_path, index=False)
    return added


# ---------------- main ----------------

def main():
    if len(sys.argv) < 2:
        print("Usage: python domain_checker.py <domains.txt|domains.csv|domains.xlsx>")
        sys.exit(1)

    input_path = Path(sys.argv[1])
    if not input_path.exists():
        print(f"File not found: {input_path}")
        sys.exit(1)

    ext = input_path.suffix.lower()

    try:
        if ext == ".xlsx":
            domains, global_keywords, domain_category_map = read_xlsx_domains_and_global_keywords(input_path)
        elif ext == ".txt":
            domains = read_txt_domains(input_path)
            global_keywords = []
            domain_category_map = {}
        elif ext == ".csv":
            domains = read_csv_domains(input_path)
            global_keywords = []
            domain_category_map = {}
        else:
            raise ValueError("Unsupported file type. Use .txt, .csv, or .xlsx")
    except Exception as e:
        print(f"Error reading input: {e}")
        sys.exit(1)

    if not domains:
        print("No valid domains found.")
        sys.exit(1)

    total = len(domains)
    kw_count = len(global_keywords)

    if ext == ".xlsx":
        print(f"Loaded {total} domains and {kw_count} global keywords from XLSX.")
    else:
        print(f"Loaded {total} domains. (No keywords loaded for {ext} input.)")

    print(f"Checking {total} domains...")

    # Create Output/DomainCheck_YYYYMMDD_HHMMSS
    script_dir = Path(__file__).resolve().parent
    output_root = script_dir / "Output"
    output_root.mkdir(parents=True, exist_ok=True)

    run_stamp = datetime.now().strftime("%Y_%m_%d_%H%M%S")
    run_dir = output_root / f"DomainCheck_{run_stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    desktop_dir = script_dir.parent
    search_dirs = [
        script_dir / 'input_syn',
        desktop_dir,
    ]
    index_report_file = find_latest_index_report(search_dirs)
    index_map: dict[str, dict[str, str]] = {}
    if index_report_file:
        try:
            index_map = load_index_report_map(index_report_file)
            print(f"Loaded index report: {index_report_file.name} ({len(index_map)} domains)")
        except Exception as e:
            print(f"Warning: failed to parse index report '{index_report_file.name}': {e}")
    else:
        print("No index-report_*.xlsx found in sync/input folders; proceeding without index enrichment.")

    # Auto-append AE-only domains into domains.xlsx when input is XLSX
    if ext == ".xlsx" and index_map:
        existing_set = set(domains)
        ae_only = sorted([d for d in index_map.keys() if d not in existing_set])
        if ae_only:
            added = append_domains_to_input_xlsx(input_path, ae_only)
            if added:
                for d in ae_only:
                    domain_category_map.setdefault(d, "uncategorized")
                domains.extend(ae_only)
                domains = dedupe_preserve_order(domains)
                total = len(domains)
                print(f"Added {added} AE domain(s) into {input_path.name}: {', '.join(ae_only[:10])}")

    session = requests.Session()
    session.max_redirects = MAX_REDIRECTS

    all_rows: list[tuple] = []
    not_live_rows: list[tuple] = []
    all_page_rows: list[tuple] = []
    not_live_page_rows: list[tuple] = []

    # For append-only error log
    dead_occurrences: list[tuple[str, str, str, str]] = []

    live_count = 0
    domains_with_sitemap_set: set[str] = set()

    for idx, domain in enumerate(domains, start=1):
        checked_at = now_text()

        ok, status, err = check_url(f"https://{domain}", session)
        if not ok:
            ok, status, err = check_url(f"http://{domain}", session)

        if ok and is_live(status):
            live_count += 1
            status_text = "LIVE"
            code_text = str(status)

            if global_keywords:
                matched, matched_kw = keyword_check(domain, session, global_keywords)
                keyword_match = "YES" if matched else "NO"
                matched_kw_text = matched_kw
            else:
                keyword_match = ""
                matched_kw_text = ""

            msg = f"[{idx}/{total}] LIVE  {domain} ({status})"
            if global_keywords:
                msg += f" | KeywordMatch={keyword_match}"
                if matched_kw_text:
                    msg += f" ({matched_kw_text})"
            print(msg)

        else:
            status_text = "DEAD"
            if status and status > 0:
                code_text = str(status)
                reason = f"HTTP {status}"
            else:
                code_text = (err or "Unknown error")[:200]
                reason = code_text

            keyword_match = ""
            matched_kw_text = ""

            print(f"[{idx}/{total}] DEAD  {domain} ({reason})")

            # Record this dead occurrence for append-only error log
            dead_occurrences.append((domain, status_text, code_text, checked_at))

        idx_data = index_map.get(domain, {})
        category_text = domain_category_map.get(domain, "") if ext == ".xlsx" else "uncategorized"

        row = (
            domain,
            category_text,
            status_text,
            code_text,
            keyword_match,
            matched_kw_text,
            checked_at,
            idx_data.get("Indexed (GSC)", "Not found in AE Report"),
            idx_data.get("Index Verdict", ""),
            idx_data.get("Coverage State", ""),
            idx_data.get("Last Crawl Time", ""),
            idx_data.get("Page Fetch State", ""),
            idx_data.get("Google Canonical", ""),
            idx_data.get("User Canonical", ""),
            idx_data.get("Index Source File", ""),
        )
        all_rows.append(row)
        if status_text == "DEAD":
            not_live_rows.append(row)

        # Phase 1 page checks via sitemap.xml (live domains only)
        if status_text == "LIVE":
            page_urls = fetch_sitemap_page_urls(domain, session, max_pages=MAX_PAGES_PER_DOMAIN)
            if page_urls:
                domains_with_sitemap_set.add(domain)
                print(f"  └─ sitemap pages discovered: {len(page_urls)} (max {MAX_PAGES_PER_DOMAIN})")
            for purl in page_urls:
                p_checked = now_text()
                pok, pstatus, perr = check_url(purl, session)
                if pok and is_live(pstatus):
                    p_status_text = "LIVE"
                    p_code = str(pstatus)
                else:
                    p_status_text = "DEAD"
                    p_code = str(pstatus) if pstatus and pstatus > 0 else (perr or "Unknown error")[:200]

                prow = (domain, purl, p_status_text, p_code, p_checked, "sitemap.xml")
                all_page_rows.append(prow)
                if p_status_text == "DEAD":
                    not_live_page_rows.append(prow)

    # Write per-run outputs
    all_file = run_dir / "ALLdomains.xlsx"
    not_live_file = run_dir / "not_live.xlsx"
    all_pages_file = run_dir / "all_pages.xlsx"
    not_live_pages_file = run_dir / "not_live_pages.xlsx"

    write_run_xlsx(all_file, all_rows)
    write_run_xlsx(not_live_file, not_live_rows)
    write_pages_xlsx(all_pages_file, all_page_rows)
    write_pages_xlsx(not_live_pages_file, not_live_page_rows)

    # Write per-run not_live.txt: domain + response code only
    not_live_txt = run_dir / "not_live.txt"
    lines = [f"{row[0]},{row[3]}" for row in not_live_rows]
    not_live_txt.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    # Append-only root-level error_domains.xlsx
    error_book_path = script_dir / "error_domains.xlsx"
    append_error_occurrences(error_book_path, dead_occurrences)

    dead_count = len(not_live_rows)
    dead_page_count = len(not_live_page_rows)

    # Build summary.json (Phase 2a)
    total_domains = len(all_rows)
    indexed_yes = indexed_no = indexed_missing = in_ae = 0
    category_counts = {"vehicle hire": 0, "solar": 0, "uncategorized": 0, "no assigned category": 0}
    category_breakdown: dict[str, dict[str, int]] = {}

    for row in all_rows:
        cat = (str(row[1]).strip().lower() if row[1] is not None else "")
        status = str(row[2]).strip().upper()
        idxv = str(row[7]).strip().upper() if len(row) > 7 and row[7] is not None else ""

        if cat == "vehicle hire":
            category_counts["vehicle hire"] += 1
        elif cat == "solar":
            category_counts["solar"] += 1
        elif cat == "uncategorized":
            category_counts["uncategorized"] += 1
        else:
            category_counts["no assigned category"] += 1

        if idxv == "YES":
            indexed_yes += 1
        elif idxv == "NO":
            indexed_no += 1
        elif idxv == "NOT FOUND IN AE REPORT":
            indexed_missing += 1

        if idxv in ("YES", "NO"):
            in_ae += 1

        key = cat if cat else "no assigned category"
        if key not in category_breakdown:
            category_breakdown[key] = {
                "total": 0,
                "live": 0,
                "dead": 0,
                "domains_in_ae_report": 0,
                "indexed_yes": 0,
                "indexed_no": 0,
            }
        cb = category_breakdown[key]
        cb["total"] += 1
        if status == "LIVE":
            cb["live"] += 1
        elif status == "DEAD":
            cb["dead"] += 1
        if idxv in ("YES", "NO"):
            cb["domains_in_ae_report"] += 1
        if idxv == "YES":
            cb["indexed_yes"] += 1
        elif idxv == "NO":
            cb["indexed_no"] += 1

    summary = {
        "run": run_dir.name,
        "generated_at": now_text(),
        "domains": {
            "total": total_domains,
            "live": live_count,
            "dead": dead_count,
            "domains_in_ae_report": in_ae,
            "indexed_yes": indexed_yes,
            "indexed_no": indexed_no,
            "indexed_missing": indexed_missing,
            "vehicle_hire": category_counts["vehicle hire"],
            "solar": category_counts["solar"],
            "uncategorized": category_counts["uncategorized"],
            "no_assigned_category": category_counts["no assigned category"],
            "category_breakdown": category_breakdown,
        },
        "subpages": {
            "total": len(all_page_rows),
            "live": len([r for r in all_page_rows if str(r[2]).upper() == "LIVE"]),
            "dead": dead_page_count,
            "domains_with_sitemap": len(domains_with_sitemap_set),
            "domains_without_sitemap": max(total_domains - len(domains_with_sitemap_set), 0),
        },
    }

    try:
        (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    except Exception as e:
        print(f"Warning: could not write summary.json: {e}")

    print("\nDONE.")
    print(f"Total checked: {total}")
    print(f"Live:         {live_count}")
    print(f"Not live:     {dead_count}")
    print(f"Pages checked:{len(all_page_rows)}")
    print(f"Pages dead:   {dead_page_count}")
    if ext == ".xlsx":
        print(f"Keywords used: {kw_count}")
    print(f"Run folder:   {run_dir}")
    print(f"Saved:        {all_file.name}, {not_live_file.name}, {not_live_txt.name}")
    print(f"Saved pages:  {all_pages_file.name}, {not_live_pages_file.name}")
    print(f"Saved summary:{(run_dir / 'summary.json').name}")
    print(f"Updated:      {error_book_path.name} (append-only log)")


if __name__ == "__main__":
    main()