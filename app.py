import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import altair as alt
from openpyxl import load_workbook
from pathlib import Path
from datetime import datetime, date
import subprocess
import sys
import re
import os
import math
import time
import hmac
import hashlib

APP_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = APP_DIR / "Output"
ERROR_FILE = APP_DIR / "error_domains.xlsx"
PASSWORDS_FILE = APP_DIR / "passwords.txt"
AE_SYNC_SCRIPT = APP_DIR / "scripts" / "sync_ae_report.sh"
AE_SYNC_LOG_FILE = APP_DIR / "logs" / "ae_sync.log"
LOGS_DIR = APP_DIR / "Backup" / "Logs"

CHECKER_SCRIPT = APP_DIR / "domain_checker.py"
INPUT_FILE = APP_DIR / "domains.xlsx"

# Backup folder: Backup/Domains (relative to app folder)
BACKUP_DIR = APP_DIR / "Backup" / "Domains"

PROGRESS_RE = re.compile(r"\[(\d+)\s*/\s*(\d+)\]")


# ----------------- Auth -----------------

def load_users(passwords_path: Path) -> dict[str, str]:
    users: dict[str, str] = {}
    if not passwords_path.exists():
        return users

    for line in passwords_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        u, p = line.split(":", 1)
        u, p = u.strip(), p.strip()
        if u and p:
            users[u] = p
    return users


def _auth_secret() -> str:
    # Derive a local secret from passwords file + app path (lightweight persistence key)
    base = f"{PASSWORDS_FILE.resolve()}|{APP_DIR.resolve()}"
    pw = ""
    try:
        pw = PASSWORDS_FILE.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        pass
    return hashlib.sha256((base + "|" + pw).encode("utf-8")).hexdigest()


def _make_auth_token(username: str) -> str:
    secret = _auth_secret().encode("utf-8")
    msg = f"{username}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def _is_valid_auth_token(username: str, token: str) -> bool:
    if not username or not token:
        return False
    good = _make_auth_token(username)
    try:
        return hmac.compare_digest(good, token)
    except Exception:
        return False


def require_login():
    users = load_users(PASSWORDS_FILE)

    if not users:
        st.error("No users found. Create passwords.txt with lines like: admin:password")
        st.stop()

    # Refresh-safe auth via signed query params
    qp = st.query_params
    qp_user = str(qp.get("u", "")) if qp.get("u", None) is not None else ""
    qp_tok = str(qp.get("t", "")) if qp.get("t", None) is not None else ""

    if (not st.session_state.get("authenticated")) and qp_user in users and _is_valid_auth_token(qp_user, qp_tok):
        st.session_state["authenticated"] = True
        st.session_state["username"] = qp_user

    if st.session_state.get("authenticated"):
        return

    st.title("Domain Checker Dashboard")
    st.subheader("Login")

    username = st.text_input("Username")
    password = st.text_input("Password", type="password")

    col1, _ = st.columns([1, 3])
    with col1:
        login_clicked = st.button("Login")

    if login_clicked:
        if username in users and password == users[username]:
            st.session_state["authenticated"] = True
            st.session_state["username"] = username
            # persist auth across browser refresh by storing signed token in URL query params
            st.query_params["u"] = username
            st.query_params["t"] = _make_auth_token(username)
            st.success("Logged in.")
            st.rerun()
        else:
            st.error("Invalid username or password.")
            st.stop()

    st.stop()


def logout_button():
    if st.sidebar.button("Logout"):
        st.session_state["authenticated"] = False
        st.session_state["username"] = None
        try:
            st.query_params.clear()
        except Exception:
            pass
        st.rerun()


# ----------------- Run discovery -----------------

def list_run_folders(output_dir: Path) -> list[Path]:
    if not output_dir.exists():
        return []
    runs = [p for p in output_dir.iterdir() if p.is_dir() and p.name.startswith("DomainCheck_")]
    runs.sort(key=lambda p: p.name, reverse=True)  # newest first
    return runs


def parse_run_folder_name(name: str):
    try:
        parts = name.split("_")

        # New format: DomainCheck_YYYY_MM_DD_HHMMSS
        if len(parts) >= 5 and len(parts[1]) == 4 and len(parts[2]) == 2 and len(parts[3]) == 2:
            d = parts[1] + parts[2] + parts[3]
            t = parts[4]
            dt = datetime.strptime(d + t, "%Y%m%d%H%M%S")
            return dt.date(), dt.strftime("%H:%M:%S"), dt

        # Legacy format: DomainCheck_YYYYMMDD_HHMMSS
        if len(parts) >= 3:
            d = parts[1]
            t = parts[2]
            dt = datetime.strptime(d + t, "%Y%m%d%H%M%S")
            return dt.date(), dt.strftime("%H:%M:%S"), dt

        return None, None, None
    except Exception:
        return None, None, None


def build_date_index(runs: list[Path]):
    date_to_runs: dict[date, list[Path]] = {}
    for r in runs:
        d, _, dt_obj = parse_run_folder_name(r.name)
        if not d or not dt_obj:
            continue
        date_to_runs.setdefault(d, []).append(r)

    for d in date_to_runs.keys():
        date_to_runs[d].sort(key=lambda p: p.name, reverse=True)

    available_dates = sorted(date_to_runs.keys(), reverse=True)
    return date_to_runs, available_dates


def load_run_summary(run_dir: Path) -> dict:
    p = run_dir / "summary.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def stats_from_summary(summary: dict, view_option: str = "All Domains") -> dict:
    if not summary:
        return {}
    domains = summary.get("domains", {})

    if view_option == "All Domains":
        return {
            "total": int(domains.get("total", 0)),
            "live": int(domains.get("live", 0)),
            "dead": int(domains.get("dead", 0)),
            "keyword_yes": 0,
            "keyword_no": 0,
            "indexed_yes": int(domains.get("indexed_yes", 0)),
            "indexed_no": int(domains.get("indexed_no", 0)),
            "indexed_missing": int(domains.get("indexed_missing", 0)),
            "domains_in_ae_report": int(domains.get("domains_in_ae_report", 0)),
            "vehicle_hire": int(domains.get("vehicle_hire", 0)),
            "solar": int(domains.get("solar", 0)),
            "uncategorized": int(domains.get("uncategorized", 0)),
            "no_assigned_category": int(domains.get("no_assigned_category", 0)),
        }

    key = view_option.strip().lower()
    cb = domains.get("category_breakdown", {}).get(key, {})
    return {
        "total": int(cb.get("total", 0)),
        "live": int(cb.get("live", 0)),
        "dead": int(cb.get("dead", 0)),
        "keyword_yes": 0,
        "keyword_no": 0,
        "indexed_yes": int(cb.get("indexed_yes", 0)),
        "indexed_no": int(cb.get("indexed_no", 0)),
        "indexed_missing": 0,
        "domains_in_ae_report": int(cb.get("domains_in_ae_report", 0)),
        "vehicle_hire": 0,
        "solar": 0,
        "uncategorized": 0,
        "no_assigned_category": 0,
    }


def _run_dt_from_name(name: str) -> datetime | None:
    try:
        parts = name.split("_")
        if len(parts) >= 5 and len(parts[1]) == 4:
            return datetime.strptime(parts[1] + parts[2] + parts[3] + parts[4], "%Y%m%d%H%M%S")
        if len(parts) >= 3:
            return datetime.strptime(parts[1] + parts[2], "%Y%m%d%H%M%S")
    except Exception:
        return None
    return None


def build_domains_trend(output_dir: Path, max_runs: int = 21, view_option: str = "All Domains") -> pd.DataFrame:
    runs = [r for r in list_run_folders(output_dir) if r.is_dir()]
    rows = []

    for r in runs[:max_runs]:
        dt = _run_dt_from_name(r.name)

        summary = load_run_summary(r)
        if summary:
            stv = stats_from_summary(summary, view_option=view_option)
            rows.append({
                "Date": dt.date() if dt else r.name,
                "_sort_dt": dt,
                "Total Domains Checked": int(stv.get("total", 0)),
                "Live Domains": int(stv.get("live", 0)),
                "Dead Domains": int(stv.get("dead", 0)),
                "Domains in AE Report": int(stv.get("domains_in_ae_report", 0)),
                "Indexed": int(stv.get("indexed_yes", 0)),
                "Not Indexed": int(stv.get("indexed_no", 0)),
            })
            continue

        all_file = r / "ALLdomains.xlsx"
        total = live = dead = in_ae = indexed = not_indexed = 0
        if all_file.exists():
            df = read_excel_safe(all_file)
            if not df.empty:
                if view_option != "All Domains":
                    if "Category" in df.columns:
                        cat = df["Category"].astype(str).str.strip().str.lower()
                        df = df[cat == view_option.strip().lower()].copy()
                    else:
                        df = df.iloc[0:0].copy()

                total = len(df)
                if "Status" in df.columns:
                    stc = df["Status"].astype(str).str.upper().str.strip()
                    live = int((stc == "LIVE").sum())
                    dead = int((stc == "DEAD").sum())
                if "Indexed (GSC)" in df.columns:
                    idx = df["Indexed (GSC)"].astype(str).str.upper().str.strip()
                    indexed = int((idx == "YES").sum())
                    not_indexed = int((idx == "NO").sum())
                    in_ae = int(((idx == "YES") | (idx == "NO")).sum())

        rows.append({
            "Date": dt.date() if dt else r.name,
            "_sort_dt": dt,
            "Total Domains Checked": total,
            "Live Domains": live,
            "Dead Domains": dead,
            "Domains in AE Report": in_ae,
            "Indexed": indexed,
            "Not Indexed": not_indexed,
        })

    if not rows:
        return pd.DataFrame()

    tdf = pd.DataFrame(rows)
    if "_sort_dt" in tdf.columns:
        tdf = tdf.sort_values("_sort_dt").drop(columns=["_sort_dt"])
    return tdf


def build_quick_view_trend(output_dir: Path, max_runs: int = 14) -> pd.DataFrame:
    runs = [r for r in list_run_folders(output_dir) if r.is_dir()]
    rows = []
    for r in runs[:max_runs]:
        dt = _run_dt_from_name(r.name)
        all_file = r / "ALLdomains.xlsx"
        pages_file = r / "all_pages.xlsx"

        total = live = dead = 0
        sub_total = sub_live = sub_dead = 0

        if all_file.exists():
            df = read_excel_safe(all_file)
            if not df.empty:
                total = len(df)
                if "Status" in df.columns:
                    stc = df["Status"].astype(str).str.upper().str.strip()
                    live = int((stc == "LIVE").sum())
                    dead = int((stc == "DEAD").sum())

        if pages_file.exists():
            pf = read_excel_safe(pages_file)
            if not pf.empty:
                sub_total = len(pf)
                if "Page Status" in pf.columns:
                    pst = pf["Page Status"].astype(str).str.upper().str.strip()
                    sub_live = int((pst == "LIVE").sum())
                    sub_dead = int((pst == "DEAD").sum())

        rows.append({
            "Run": r.name,
            "Date": dt.date() if dt else r.name,
            "_sort_dt": dt,
            "Domains Checked": total,
            "Domains Live": live,
            "Domains Dead": dead,
            "SubPages Checked": sub_total,
            "SubPages Live": sub_live,
            "SubPages Dead": sub_dead,
        })

    if not rows:
        return pd.DataFrame()

    tdf = pd.DataFrame(rows)
    # oldest -> newest for line graph
    if "_sort_dt" in tdf.columns:
        tdf = tdf.sort_values("_sort_dt")
        tdf = tdf.drop(columns=["_sort_dt"])
    elif "Date" in tdf.columns:
        tdf = tdf.sort_values("Date")
    return tdf


def latest_run_files(run_dir: Path) -> dict[str, Path]:
    return {
        "ALL": run_dir / "ALLdomains.xlsx",
        "NOT_LIVE": run_dir / "not_live.xlsx",
        "NOT_LIVE_TXT": run_dir / "not_live.txt",
        "ALL_PAGES": run_dir / "all_pages.xlsx",
        "NOT_LIVE_PAGES": run_dir / "not_live_pages.xlsx",
    }


def read_excel_safe(path: Path) -> pd.DataFrame:
    try:
        return pd.read_excel(path)
    except Exception:
        return pd.DataFrame()


def compute_latest_stats(df_all: pd.DataFrame) -> dict:
    if df_all.empty:
        return {}

    total = len(df_all)
    live = int((df_all.get("Status") == "LIVE").sum())
    dead = int((df_all.get("Status") == "DEAD").sum())

    keyword_yes = keyword_no = 0
    if "Keyword Match" in df_all.columns:
        keyword_yes = int((df_all["Keyword Match"] == "YES").sum())
        keyword_no = int((df_all["Keyword Match"] == "NO").sum())

    indexed_yes = indexed_no = indexed_missing = domains_in_ae_report = 0
    if "Indexed (GSC)" in df_all.columns:
        idx = df_all["Indexed (GSC)"].astype(str).str.upper().str.strip()
        indexed_yes = int((idx == "YES").sum())
        indexed_no = int((idx == "NO").sum())
        indexed_missing = int((idx == "NOT FOUND IN AE REPORT").sum())
        domains_in_ae_report = int(((idx == "YES") | (idx == "NO")).sum())

    vehicle_hire = solar = uncategorized = no_assigned_category = 0
    if "Category" in df_all.columns:
        cat = df_all["Category"].astype(str).str.strip().str.lower()
        vehicle_hire = int((cat == "vehicle hire").sum())
        solar = int((cat == "solar").sum())
        uncategorized = int((cat == "uncategorized").sum())
        no_assigned_category = int(((cat == "") | (cat == "nan") | (cat == "none")).sum())

    return {
        "total": total,
        "live": live,
        "dead": dead,
        "keyword_yes": keyword_yes,
        "keyword_no": keyword_no,
        "indexed_yes": indexed_yes,
        "indexed_no": indexed_no,
        "indexed_missing": indexed_missing,
        "domains_in_ae_report": domains_in_ae_report,
        "vehicle_hire": vehicle_hire,
        "solar": solar,
        "uncategorized": uncategorized,
        "no_assigned_category": no_assigned_category,
    }




def apply_view_filter(df: pd.DataFrame, view_option: str) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    if view_option == "All Domains":
        return df
    if "Category" not in df.columns:
        return df.iloc[0:0].copy()
    target = view_option.strip().lower()
    cat = df["Category"].astype(str).str.strip().str.lower()
    return df[cat == target].copy()

# ----------------- Download helpers -----------------

def get_download_payload(file_path: Path) -> tuple[bytes, str]:
    ext = file_path.suffix.lower()

    if ext in [".xlsx", ".xls"]:
        return file_path.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    if ext == ".txt":
        return file_path.read_text(encoding="utf-8", errors="ignore").encode("utf-8"), "text/plain"

    return file_path.read_bytes(), "application/octet-stream"


def build_index_download_files(selected_run_dir: Path) -> tuple[Path, Path]:
    """
    Create indexed.xlsx and non-indexed.xlsx in the selected run folder
    from ALLdomains.xlsx. Returns both target paths.
    """
    all_path = selected_run_dir / "ALLdomains.xlsx"
    indexed_path = selected_run_dir / "indexed.xlsx"
    non_indexed_path = selected_run_dir / "non-indexed.xlsx"

    if not all_path.exists():
        return indexed_path, non_indexed_path

    try:
        df_all = read_excel_safe(all_path)
        if df_all.empty or "Indexed (GSC)" not in df_all.columns:
            return indexed_path, non_indexed_path

        idx = df_all["Indexed (GSC)"].astype(str).str.upper().str.strip()
        df_indexed = df_all[idx == "YES"].copy()
        df_non_indexed = df_all[
            (idx == "NO")
            | (idx == "NOT FOUND IN AE REPORT")
            | (idx == "")
            | (idx == "NAN")
            | (idx == "NONE")
        ].copy()

        df_indexed.to_excel(indexed_path, index=False)
        df_non_indexed.to_excel(non_indexed_path, index=False)
    except Exception:
        pass

    return indexed_path, non_indexed_path


# ----------------- domains.xlsx editor (stable + safe) -----------------

def read_domains_input_safe(path: Path) -> pd.DataFrame:
    """
    SAFE load:
    - Preserve ALL existing columns exactly as they are.
    - Convert to strings.
    - If file doesn't exist, create Domain + Keywords.
    """
    if not path.exists():
        return pd.DataFrame({"Domain": [], "Keywords": []})

    try:
        df = pd.read_excel(path, dtype=str)
    except Exception:
        return pd.DataFrame({"Domain": [], "Keywords": []})

    if df is None or df.columns is None or len(df.columns) == 0:
        return pd.DataFrame({"Domain": [], "Keywords": []})

    df = df.copy()
    for c in df.columns:
        df[c] = df[c].fillna("").astype(str)
    return df


def ensure_column(df: pd.DataFrame, col_name: str) -> pd.DataFrame:
    """
    Ensures a column exists; preserves all existing columns.
    """
    out = df.copy()
    if col_name not in out.columns:
        out[col_name] = ""
    return out


def clean_domains_df_for_save(df: pd.DataFrame) -> pd.DataFrame:
    """
    SAFE clean:
    - Trim whitespace in every cell
    - Drop rows fully empty across ALL columns
    - Keep all columns
    """
    out = df.copy()
    for c in out.columns:
        out[c] = out[c].fillna("").astype(str).str.strip()

    if len(out.columns) > 0:
        mask_all_empty = True
        for c in out.columns:
            mask_all_empty = mask_all_empty & (out[c] == "")
        out = out[~mask_all_empty].copy()

    out.reset_index(drop=True, inplace=True)
    return out


def compact_domains_and_keywords(df: pd.DataFrame) -> pd.DataFrame:
    """
    Editor clear action (safe for Category and future columns):
    - Trim whitespace in all columns
    - Remove only rows that are fully empty across ALL columns
    - Preserve row alignment between Domain/Keywords/Category/etc.
    """
    out = df.copy()
    out = ensure_column(out, "Domain")
    out = ensure_column(out, "Keywords")
    out = ensure_column(out, "Category")

    for c in out.columns:
        out[c] = out[c].fillna("").astype(str).str.strip()

    if len(out.columns) > 0:
        mask_all_empty = True
        for c in out.columns:
            mask_all_empty = mask_all_empty & (out[c] == "")
        out = out[~mask_all_empty].copy()

    # Keep one blank row for editor UX when everything is empty
    if out.empty:
        out = pd.DataFrame([{c: "" for c in df.columns}], columns=df.columns)

    out.reset_index(drop=True, inplace=True)
    return out


def backup_file_to_folder(src_path: Path) -> Path:
    """
    Creates a timestamped backup of src_path inside: Backup/Domains
    """
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_name = f"{src_path.stem}_backup_{stamp}{src_path.suffix}"
    backup_path = BACKUP_DIR / backup_name

    if src_path.exists():
        try:
            backup_path.write_bytes(src_path.read_bytes())
        except Exception:
            pass

    return backup_path


def save_domains_input(path: Path, df: pd.DataFrame) -> tuple[bool, str]:
    """
    Writes df to Excel. Makes a backup first.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        backup_path = backup_file_to_folder(path)
        df.to_excel(path, index=False, engine="openpyxl")
        return True, f"Saved successfully. Backup created: {backup_path}"
    except PermissionError:
        return False, "Cannot save. domains.xlsx is probably open in Excel. Close it and try again."
    except Exception as e:
        return False, f"Failed to save: {e}"


def parse_lines_to_items(raw: str) -> list[str]:
    """
    Turns a notepad-style input into a clean list of items.
    - one item per line
    - trims whitespace
    - skips blank lines
    """
    if not raw:
        return []
    items = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        items.append(s)
    return items


def normalize_domain_input(value: str) -> str:
    s = str(value or "").strip().lower()
    s = re.sub(r"^https?://", "", s, flags=re.I)
    s = re.sub(r"/.*$", "", s)
    return s.strip().strip("/")


def split_new_vs_existing_domains(df: pd.DataFrame, candidates: list[str]) -> tuple[list[str], list[str], list[str]]:
    if not candidates:
        return [], [], []
    existing = set()
    if df is not None and not df.empty and "Domain" in df.columns:
        for d in df["Domain"].fillna("").astype(str).tolist():
            nd = normalize_domain_input(d)
            if nd:
                existing.add(nd)
    new_domains, already_in_list, duplicate_in_paste = [], [], []
    seen_new = set()
    for raw in candidates:
        nd = normalize_domain_input(raw)
        if not nd:
            continue
        if nd in existing:
            already_in_list.append(nd); continue
        if nd in seen_new:
            duplicate_in_paste.append(nd); continue
        seen_new.add(nd); new_domains.append(nd)
    return new_domains, list(dict.fromkeys(already_in_list)), list(dict.fromkeys(duplicate_in_paste))


def normalize_keyword_input(value: str) -> str:
    return str(value or "").strip().lower()


def split_new_vs_existing_keywords(df: pd.DataFrame, candidates: list[str]) -> tuple[list[str], list[str], list[str]]:
    if not candidates:
        return [], [], []
    existing = set()
    if df is not None and not df.empty and "Keywords" in df.columns:
        for k in df["Keywords"].fillna("").astype(str).tolist():
            nk = normalize_keyword_input(k)
            if nk:
                existing.add(nk)
    new_keywords, already_in_list, duplicate_in_paste = [], [], []
    seen_new = set()
    for raw in candidates:
        nk = normalize_keyword_input(raw)
        if not nk:
            continue
        if nk in existing:
            already_in_list.append(nk); continue
        if nk in seen_new:
            duplicate_in_paste.append(nk); continue
        seen_new.add(nk); new_keywords.append(nk)
    return new_keywords, list(dict.fromkeys(already_in_list)), list(dict.fromkeys(duplicate_in_paste))


def add_values_fill_blanks_then_append(df: pd.DataFrame, target_col: str, values: list[str]) -> pd.DataFrame:
    """
    Fill existing blank cells in target_col first (top to bottom).
    If we still have values left, append new rows with only target_col filled.
    """
    if df is None or df.empty:
        out = pd.DataFrame(columns=["Domain", "Keywords"])
    else:
        out = df.copy()

    out = ensure_column(out, "Domain")
    out = ensure_column(out, "Keywords")
    out = ensure_column(out, target_col)

    if not values:
        return out

    vals = list(values)

    # 1) Fill existing blanks first
    for i in range(len(out)):
        if not vals:
            break
        cell = str(out.at[i, target_col]) if target_col in out.columns else ""
        if cell.strip() == "":
            out.at[i, target_col] = vals.pop(0)

    # 2) Append remaining as new rows (if any)
    if vals:
        cols = list(out.columns)
        new_rows = []
        for v in vals:
            row = {c: "" for c in cols}
            row[target_col] = v
            new_rows.append(row)
        out = pd.concat([out, pd.DataFrame(new_rows)], ignore_index=True)

    return out



def add_domains_with_category(df: pd.DataFrame, domains: list[str], category_value: str) -> pd.DataFrame:
    """
    Add domains while assigning Category for each inserted domain.
    - Fill blank Domain cells first; then append new rows.
    - Set Category on inserted rows only (do not overwrite existing non-blank categories).
    """
    out = add_values_fill_blanks_then_append(df, target_col="Domain", values=domains)
    out = ensure_column(out, "Category")

    cat = (category_value or "").strip()
    if not cat:
        return out

    dom_set = {str(d).strip().lower() for d in domains if str(d).strip()}
    if not dom_set:
        return out

    for i in range(len(out)):
        d = str(out.at[i, "Domain"]).strip().lower() if "Domain" in out.columns else ""
        c = str(out.at[i, "Category"]).strip() if "Category" in out.columns else ""
        if d in dom_set and c == "":
            out.at[i, "Category"] = cat

    return out


def dataframe_fingerprint(df: pd.DataFrame) -> str:
    if df is None:
        return ""
    try:
        tmp = df.copy()
        for c in tmp.columns:
            tmp[c] = tmp[c].fillna("").astype(str)
        tmp = tmp.reindex(sorted(tmp.columns), axis=1)
        return tmp.to_csv(index=False)
    except Exception:
        return ""


@st.dialog("Edit domains.xlsx")
def domains_editor_dialog():
    st.caption(f"File: {INPUT_FILE.name}")

    # ✅ Full-width message area (not inside a narrow column)
    msg_area = st.empty()

    _flash = st.session_state.pop("domains_editor_flash", [])
    if _flash:
        with msg_area.container():
            for lvl, txt in _flash:
                if lvl == "success": st.success(txt)
                elif lvl == "warning": st.warning(txt)
                elif lvl == "error": st.error(txt)
                else: st.info(txt)

    if st.session_state.get("domains_editor_dirty", False):
        st.warning("You have unsaved changes. Click **Save** before closing (X).")

    # Load once per dialog open
    if "domains_editor_df" not in st.session_state:
        st.session_state["domains_editor_df"] = read_domains_input_safe(INPUT_FILE)
        st.session_state["domains_editor_saved_fp"] = dataframe_fingerprint(st.session_state["domains_editor_df"])
        st.session_state["domains_editor_dirty"] = False

    st.session_state.setdefault("domains_add_expander_version", 0)
    st.session_state.setdefault("keywords_add_expander_version", 0)
    st.session_state.setdefault("domains_add_expanded", False)
    st.session_state.setdefault("keywords_add_expanded", False)

    # Ensure common columns exist (without deleting anything)
    st.session_state["domains_editor_df"] = ensure_column(st.session_state["domains_editor_df"], "Domain")
    st.session_state["domains_editor_df"] = ensure_column(st.session_state["domains_editor_df"], "Keywords")
    st.session_state["domains_editor_df"] = ensure_column(st.session_state["domains_editor_df"], "Category")

    # Alert: rows with domain but no category assigned
    _df_alert = st.session_state["domains_editor_df"].copy().reset_index(drop=True)
    _missing_rows = []
    if "Domain" in _df_alert.columns and "Category" in _df_alert.columns:
        dcol = _df_alert["Domain"].fillna("").astype(str).str.strip()
        ccol = _df_alert["Category"].fillna("").astype(str).str.strip()
        for i, (d, c) in enumerate(zip(dcol, ccol), start=1):
            if d and not c:
                _missing_rows.append(i)

    if _missing_rows:
        rows_text = ", ".join(map(str, _missing_rows[:30]))
        if len(_missing_rows) > 30:
            rows_text += " ..."
        st.error(f"Missing Category for row(s): {rows_text}")

    # Actions + bulk add panels (full width for better usability)
    a1, a2 = st.columns([1, 4])
    with a1:
        if st.button("Clear Empty Rows", key="domains_clear_empty", use_container_width=True):
            st.session_state["domains_editor_df"] = compact_domains_and_keywords(st.session_state["domains_editor_df"])
            st.session_state["domains_editor_dirty"] = True
    with a2:
        st.caption("Use the sections below to bulk paste domains/keywords.")

    _add_domain_label = "Add Domain" + ("​" if (st.session_state.get("domains_add_expander_version", 0) % 2) else "")
    with st.expander(_add_domain_label, expanded=st.session_state.get("domains_add_expanded", False)):
        st.caption("Paste domains (one per line), then click **Add**.")
        st.session_state.setdefault("bulk_domains_text", "")
        txt = st.text_area(
            "Domains",
            value=st.session_state["bulk_domains_text"],
            height=160,
            placeholder="example.com\nexample.org\nexample.net",
            label_visibility="collapsed",
            key="bulk_domains_text_area",
        )
        domain_cat = st.selectbox(
            "Category for added domains",
            options=["", "vehicle hire", "solar", "uncategorized"],
            index=0,
            key="bulk_domains_category",
            help="Optional: assign this category to domains you add in this batch.",
        )

        if st.button("Add", type="primary", key="bulk_domains_add_btn"):
            values = parse_lines_to_items(txt)
            flash_msgs = []
            if not values:
                flash_msgs.append(("warning", "Nothing to add."))
            else:
                current_df = st.session_state.get("domains_editor_df", pd.DataFrame())
                to_add, already_in_list, duplicate_in_paste = split_new_vs_existing_domains(current_df, values)
                if already_in_list:
                    sample = ", ".join(already_in_list[:8]); more = " ..." if len(already_in_list) > 8 else ""
                    flash_msgs.append(("warning", f"Already in list ({len(already_in_list)}): {sample}{more}"))
                if duplicate_in_paste:
                    sample = ", ".join(duplicate_in_paste[:8]); more = " ..." if len(duplicate_in_paste) > 8 else ""
                    flash_msgs.append(("warning", f"Duplicate in pasted input ({len(duplicate_in_paste)}): {sample}{more}"))
                if to_add:
                    st.session_state["domains_editor_df"] = add_domains_with_category(current_df, domains=to_add, category_value=domain_cat)
                    st.session_state["bulk_domains_text"] = ""
                    sample_added = ", ".join(to_add[:8]); more_added = " ..." if len(to_add) > 8 else ""
                    flash_msgs.append(("success", f"Added {len(to_add)} new domain(s): {sample_added}{more_added}"))
                else:
                    flash_msgs.append(("info", "No new domains added. All pasted domains were already in list or duplicates."))

            st.session_state["domains_editor_flash"] = flash_msgs
            st.session_state["domains_add_expanded"] = False
            st.session_state["domains_add_expander_version"] = st.session_state.get("domains_add_expander_version", 0) + 1
            st.session_state["domains_editor_dirty"] = True
            st.session_state["reopen_domains_editor_once"] = True
            st.rerun()

    _add_keywords_label = "Add Keywords" + ("​" if (st.session_state.get("keywords_add_expander_version", 0) % 2) else "")
    with st.expander(_add_keywords_label, expanded=st.session_state.get("keywords_add_expanded", False)):
        st.caption("Paste keywords (one per line), then click **Add**.")
        st.session_state.setdefault("bulk_keywords_text", "")
        txt = st.text_area(
            "Keywords",
            value=st.session_state["bulk_keywords_text"],
            height=140,
            placeholder="solar\npanels\ninstall",
            label_visibility="collapsed",
            key="bulk_keywords_text_area",
        )
        if st.button("Add", type="primary", key="bulk_keywords_add_btn"):
            values = parse_lines_to_items(txt)
            flash_msgs = []
            if not values:
                flash_msgs.append(("warning", "Nothing to add."))
            else:
                current_df = st.session_state.get("domains_editor_df", pd.DataFrame())
                to_add, already_in_list, duplicate_in_paste = split_new_vs_existing_keywords(current_df, values)
                if already_in_list:
                    sample = ", ".join(already_in_list[:8]); more = " ..." if len(already_in_list) > 8 else ""
                    flash_msgs.append(("warning", f"Keyword already in list ({len(already_in_list)}): {sample}{more}"))
                if duplicate_in_paste:
                    sample = ", ".join(duplicate_in_paste[:8]); more = " ..." if len(duplicate_in_paste) > 8 else ""
                    flash_msgs.append(("warning", f"Duplicate keyword in pasted input ({len(duplicate_in_paste)}): {sample}{more}"))
                if to_add:
                    st.session_state["domains_editor_df"] = add_values_fill_blanks_then_append(current_df, target_col="Keywords", values=to_add)
                    st.session_state["bulk_keywords_text"] = ""
                    sample_added = ", ".join(to_add[:8]); more_added = " ..." if len(to_add) > 8 else ""
                    flash_msgs.append(("success", f"Added {len(to_add)} new keyword(s): {sample_added}{more_added}"))
                else:
                    flash_msgs.append(("info", "No new keywords added. All pasted keywords were already in list or duplicates."))

            st.session_state["domains_editor_flash"] = flash_msgs
            st.session_state["keywords_add_expanded"] = False
            st.session_state["keywords_add_expander_version"] = st.session_state.get("keywords_add_expander_version", 0) + 1
            st.session_state["domains_editor_dirty"] = True
            st.session_state["reopen_domains_editor_once"] = True
            st.rerun()

    # Show 1-based row numbers via index (non-editable)
    base = st.session_state["domains_editor_df"].copy().reset_index(drop=True)
    base.index = range(1, len(base) + 1)
    base.index.name = "#"

    st.markdown("### Edit entries")

    # Using fixed rows avoids Streamlit's buggy “blank new row” behavior
    edited = st.data_editor(
        base,
        num_rows="fixed",
        width="stretch",
        hide_index=False,
        key="domains_editor_grid",
        column_config={
            "Category": st.column_config.SelectboxColumn(
                "Category",
                options=["", "vehicle hire", "solar", "uncategorized"],
                help="Pick a category for each domain",
            ),
        },
    )

    # Persist edits
    st.session_state["domains_editor_df"] = edited.reset_index(drop=True)
    _saved_fp = st.session_state.get("domains_editor_saved_fp", "")
    _curr_fp = dataframe_fingerprint(st.session_state["domains_editor_df"])
    st.session_state["domains_editor_dirty"] = (_curr_fp != _saved_fp)

    s1, s2 = st.columns([1, 3])
    with s1:
        if st.button("Save", type="primary", key="domains_save"):
            to_save = clean_domains_df_for_save(st.session_state["domains_editor_df"])
            ok, msg = save_domains_input(INPUT_FILE, to_save)

            # Clear old message so it doesn't keep stacking
            msg_area.empty()

            if ok:
                # ✅ Full-width green success box
                msg_area.success(msg)
                st.session_state["domains_editor_df"] = read_domains_input_safe(INPUT_FILE)
                st.session_state["domains_editor_saved_fp"] = dataframe_fingerprint(st.session_state["domains_editor_df"])
                st.session_state["domains_editor_dirty"] = False
                # Ensure sidebar indicators (e.g., missing category count) refresh immediately
                st.rerun()
            else:
                # ✅ Full-width red error box
                msg_area.error(msg)

    with s2:
        st.caption("If Save fails, close domains.xlsx in Excel and try again.")


# ----------------- Checker runner (background PID + log polling) -----------------

def can_run_checker() -> tuple[bool, str]:
    if not CHECKER_SCRIPT.exists():
        return False, f"Missing file: {CHECKER_SCRIPT.name}"
    if not INPUT_FILE.exists():
        return False, f"Missing file: {INPUT_FILE.name}"
    return True, ""


def init_checker_state():
    st.session_state.setdefault("checker_running", False)
    st.session_state.setdefault("checker_pid", None)
    st.session_state.setdefault("checker_log_path", "")
    st.session_state.setdefault("checker_last_progress_text", "**Progress:** 0%")
    st.session_state.setdefault("checker_last_pct", 0)

    # NEW: track transition running -> finished
    st.session_state.setdefault("checker_was_running", False)


def is_pid_running(pid: int) -> bool:
    if pid is None:
        return False

    if os.name == "nt":
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                stderr=subprocess.STDOUT,
                text=True,
            )
            return str(pid) in out
        except Exception:
            return False

    # Linux/Unix: reap finished direct child if available (prevents zombie stuck state)
    try:
        waited_pid, _ = os.waitpid(pid, os.WNOHANG)
        if waited_pid == pid:
            return False
    except ChildProcessError:
        # Not our child (or already reaped)
        pass
    except Exception:
        return False

    # If process exists but is zombie, treat as not running
    try:
        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.exists():
            stat_text = stat_path.read_text(encoding="utf-8", errors="ignore")
            parts = stat_text.split()
            if len(parts) > 2 and parts[2] == "Z":
                return False
    except Exception:
        pass

    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False




def run_ae_sync_for_checker(log_path: Path) -> tuple[bool, str]:
    if not AE_SYNC_SCRIPT.exists():
        return False, f"AE sync script not found: {AE_SYNC_SCRIPT}"
    try:
        with open(log_path, "a", encoding="utf-8", errors="ignore") as lf:
            lf.write("\n[AE Sync] Starting pre-run sync...\n")
            res = subprocess.run(
                ["bash", str(AE_SYNC_SCRIPT)],
                cwd=str(APP_DIR),
                stdout=lf,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=180,
            )
            if res.returncode != 0:
                lf.write(f"[AE Sync] Failed with code {res.returncode}\n")
                return False, f"AE sync failed (code {res.returncode})"
            lf.write("[AE Sync] Completed successfully.\n")
        return True, "AE sync complete"
    except Exception as e:
        return False, f"AE sync error: {e}"

def start_checker_background() -> tuple[bool, str]:
    ok, why = can_run_checker()
    if not ok:
        return False, why

    if st.session_state["checker_running"] and st.session_state.get("checker_pid"):
        return False, "Checker is already running."

    run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"live_checker_{run_stamp}.log"

    sync_ok, sync_msg = run_ae_sync_for_checker(log_path)
    if not sync_ok:
        return False, sync_msg

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    cmd = [sys.executable, "-u", str(CHECKER_SCRIPT), str(INPUT_FILE)]

    f = open(log_path, "w", encoding="utf-8", errors="ignore")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(APP_DIR),
            stdout=f,
            stderr=subprocess.STDOUT,
            env=env,
            text=True,
        )
    except Exception as e:
        try:
            f.close()
        except Exception:
            pass
        return False, f"Failed to start checker: {e}"

    st.session_state["checker_running"] = True
    st.session_state["checker_pid"] = proc.pid
    st.session_state["checker_log_path"] = str(log_path)
    st.session_state["checker_last_progress_text"] = "**Progress:** 0%"
    st.session_state["checker_last_pct"] = 0

    return True, "Started."


def stop_checker_background() -> tuple[bool, str]:
    pid = st.session_state.get("checker_pid")
    if not pid:
        return False, "No active run."

    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True)
        except Exception as e:
            return False, f"Failed to stop: {e}"
    else:
        try:
            os.kill(pid, 15)
        except Exception as e:
            return False, f"Failed to stop: {e}"

    return True, "Stop requested."


def read_log_tail(path_str: str, max_lines: int = 250) -> list[str]:
    if not path_str:
        return ["Starting checker..."]
    p = Path(path_str)
    if not p.exists():
        return ["Starting checker..."]

    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        tail = lines[-max_lines:]
        tail.reverse()
        return tail
    except Exception:
        return ["Starting checker..."]


def parse_progress_from_lines(lines_newest_first: list[str]) -> tuple[int, str]:
    for line in lines_newest_first:
        m = PROGRESS_RE.search(line)
        if m:
            idx = int(m.group(1))
            total = int(m.group(2))
            pct = int(math.ceil((idx / max(total, 1)) * 100))
            pct = max(0, min(100, pct))
            return pct, f"**Progress:** {pct}% ({idx}/{total})"
    return (
        st.session_state.get("checker_last_pct", 0),
        st.session_state.get("checker_last_progress_text", "**Progress:** 0%")
    )


def auto_select_newest_run():
    runs_now = list_run_folders(OUTPUT_DIR)
    if not runs_now:
        return

    newest = runs_now[0]  # list_run_folders() already sorts newest first
    newest_date, _, _ = parse_run_folder_name(newest.name)

    st.session_state["selected_run"] = newest.name
    if newest_date:
        st.session_state["picked_date"] = newest_date


def get_last_ae_sync_status() -> str:
    p = AE_SYNC_LOG_FILE
    if not p.exists():
        return "Last AE sync: no sync log yet"
    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        for line in reversed(lines):
            t = line.strip()
            if not t:
                continue
            if "Sync complete." in t:
                return f"Last AE sync: ✅ {t}"
            if "ERROR" in t or "failed" in t.lower():
                return f"Last AE sync: ❌ {t}"
        return "Last AE sync: log found"
    except Exception:
        return "Last AE sync: unable to read log"



def find_index_report_path(report_name: str) -> Path | None:
    if not report_name:
        return None
    candidates = [
        APP_DIR / "input_syn" / report_name,
        APP_DIR.parent / report_name,
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def load_index_report_rows_for_domain(report_path: Path, domain: str) -> pd.DataFrame:
    rows: list[dict] = []
    try:
        wb = load_workbook(report_path, read_only=True, data_only=True)
    except Exception:
        return pd.DataFrame()

    def _norm_host(v: str) -> str:
        h = str(v or "").strip().lower()
        h = re.sub(r"^https?://", "", h, flags=re.I)
        h = re.sub(r"/.*$", "", h)
        h = h.strip().strip(".")
        if h.startswith("www."):
            h = h[4:]
        return h

    try:
        target = _norm_host(domain)
        for ws in wb.worksheets:
            if ws.title.strip() == "ᴁ Analytics Edge Queries":
                continue

            current_header = None
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v).strip() for v in row]
                if not vals:
                    continue

                first = vals[0].strip().lower() if len(vals) else ""
                if first == "url":
                    current_header = vals
                    continue

                if current_header and (first.startswith("http://") or first.startswith("https://")):
                    rec = {current_header[i]: vals[i] if i < len(vals) else "" for i in range(len(current_header))}
                    d = _norm_host(rec.get("url", ""))
                    if d == target:
                        rec["Sheet"] = ws.title
                        rows.append(rec)
    finally:
        wb.close()

    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows)


@st.dialog("Index report details")
def show_index_report_dialog(domain: str, report_name: str):
    st.markdown(f"**Domain:** {domain}")
    st.markdown(f"**Report:** {report_name}")

    rp = find_index_report_path(report_name)
    if rp is None:
        st.error("Report file not found on disk.")
        return

    df_rep = load_index_report_rows_for_domain(rp, domain)
    if df_rep.empty:
        st.info("No matching rows found in this index report for the selected domain.")
        return

    preferred_cols = [
        "url",
        "indexStatusResult/verdict",
        "indexStatusResult/coverageState",
        "indexStatusResult/lastCrawlTime",
        "indexStatusResult/pageFetchState",
        "indexStatusResult/googleCanonical",
        "indexStatusResult/userCanonical",
        "Sheet",
    ]
    ordered = [c for c in preferred_cols if c in df_rep.columns] + [c for c in df_rep.columns if c not in preferred_cols]
    st.dataframe(df_rep[ordered], width="stretch", height=360)

def render_table_with_index_popup(display_df: pd.DataFrame, *, table_key: str, button_key: str, height: int = 320):
    if display_df is None or display_df.empty:
        st.dataframe(display_df, width="stretch", height=height)
        return

    work_df = display_df.copy()

    # Add row action column after Index Source File
    action_col = "View Report"
    work_df[action_col] = False

    cols = list(work_df.columns)
    if "Index Source File" in cols:
        cols.remove(action_col)
        idx_pos = cols.index("Index Source File") + 1
        cols.insert(idx_pos, action_col)
        work_df = work_df[cols]

    edited = st.data_editor(
        work_df,
        width="stretch",
        height=height,
        num_rows="fixed",
        key=table_key,
        column_config={
            action_col: st.column_config.CheckboxColumn(
                label="View Report",
                help="Tick to open report details for this row",
                default=False,
            )
        },
        disabled=[c for c in work_df.columns if c != action_col],
        hide_index=True,
    )

    checked_rows = edited.index[edited[action_col] == True].tolist()
    if not checked_rows:
        return

    # Use first checked row as action trigger
    row_i = checked_rows[0]
    if not (0 <= row_i < len(edited)):
        return

    sel = edited.iloc[row_i]
    sel_domain = str(sel.get("Domain", "")).strip()
    sel_report = str(sel.get("Index Source File", "")).strip()

    if sel_report:
        # Avoid reopening repeatedly on rerun without mutating widget state
        trigger_key = f"{table_key}__last_opened"
        trigger_val = f"{sel_domain}|{sel_report}|{row_i}"
        if st.session_state.get(trigger_key) != trigger_val:
            st.session_state[trigger_key] = trigger_val
            show_index_report_dialog(sel_domain, sel_report)
    else:
        st.caption("Selected row has no Index Source File.")



def count_missing_category_rows_in_input(path: Path) -> tuple[int, list[int]]:
    """
    Returns (count, row_numbers_1_based_in_sheet_data_area) for rows where
    Domain is present but Category is blank in domains.xlsx.
    """
    df = read_domains_input_safe(path)
    if df.empty:
        return 0, []

    df = ensure_column(df, "Domain")
    df = ensure_column(df, "Category")

    dcol = df["Domain"].fillna("").astype(str).str.strip()
    ccol = df["Category"].fillna("").astype(str).str.strip()

    rows = []
    for i, (d, c) in enumerate(zip(dcol, ccol), start=1):
        if d and not c:
            rows.append(i)
    return len(rows), rows


# ----------------- Sidebar selector -----------------





def sidebar_run_selector(runs: list[Path]) -> tuple[Path, date]:
    date_to_runs, available_dates = build_date_index(runs)

    st.sidebar.markdown("## View Option")
    view_options = ["All Domains", "Vehicle Hire", "Solar", "Uncategorized"]
    current_view = st.session_state.get("view_option", "All Domains")
    if current_view not in view_options:
        current_view = "All Domains"
    st.session_state["view_option"] = st.sidebar.selectbox(
        "View Option",
        options=view_options,
        index=view_options.index(current_view),
        label_visibility="collapsed",
        key="view_option_select",
    )

    st.sidebar.markdown("## Select run")

    if not available_dates:
        st.sidebar.warning("No valid run folders detected.")
        return runs[0], date.today()

    default_date = st.session_state.get("picked_date", available_dates[0])
    picked_date = st.sidebar.date_input(
        label="Run date",
        value=default_date,
        min_value=min(available_dates),
        max_value=max(available_dates),
        label_visibility="collapsed",
    )
    st.session_state["picked_date"] = picked_date

    runs_for_day = date_to_runs.get(picked_date, [])
    if not runs_for_day:
        st.sidebar.info("No runs found on that date. Showing newest run instead.")
        st.session_state["selected_run"] = runs[0].name
        selected_run_dir = runs[0]
    else:
        run_names = [p.name for p in runs_for_day]
        default_run = st.session_state.get("selected_run", run_names[0])
        if default_run not in run_names:
            default_run = run_names[0]

        picked_run_name = st.sidebar.selectbox(
            label="Run folder",
            options=run_names,
            index=run_names.index(default_run),
            label_visibility="collapsed",
        )
        st.session_state["selected_run"] = picked_run_name
        selected_run_dir = next((r for r in runs if r.name == picked_run_name), runs[0])

    st.sidebar.success(f"Selected: {selected_run_dir.name}")

    indexed_file, non_indexed_file = build_index_download_files(selected_run_dir)

    # Try to attach AE source report used in this run
    ae_report_file = None
    try:
        all_df = read_excel_safe(selected_run_dir / "ALLdomains.xlsx")
        if not all_df.empty and "Index Source File" in all_df.columns:
            vals = [str(v).strip() for v in all_df["Index Source File"].dropna().astype(str).tolist() if str(v).strip()]
            if vals:
                report_name = vals[0]
                cands = [
                    APP_DIR / "input_syn" / report_name,
                    APP_DIR.parent / report_name,
                    selected_run_dir / report_name,
                ]
                for c in cands:
                    if c.exists():
                        ae_report_file = c
                        break
    except Exception:
        ae_report_file = None

    pretty_to_file = {
        "All Domains (XLSX)": selected_run_dir / "ALLdomains.xlsx",
        "Dead Domains (XLSX)": selected_run_dir / "not_live.xlsx",
        "Dead Domains (TXT)": selected_run_dir / "not_live.txt",
        "All Pages (XLSX)": selected_run_dir / "all_pages.xlsx",
        "Dead Pages (XLSX)": selected_run_dir / "not_live_pages.xlsx",
        "Indexed Domains (XLSX)": indexed_file,
        "Non-Indexed Domains (XLSX)": non_indexed_file,
    }
    if ae_report_file is not None:
        pretty_to_file["AE Index Report (XLSX)"] = ae_report_file

    available_pretty = [label for label, p in pretty_to_file.items() if p.exists()]

    if not available_pretty:
        st.sidebar.warning("No report files found in this run folder.")
    else:
        picked_pretty = st.sidebar.selectbox(
            "File to download",
            options=available_pretty,
            index=0,
            label_visibility="collapsed",
            key="download_pretty_file",
        )

        chosen_path = pretty_to_file[picked_pretty]
        data_bytes, mime = get_download_payload(chosen_path)

        st.sidebar.download_button(
            label="Download",
            data=data_bytes,
            file_name=chosen_path.name,
            mime=mime,
            width="stretch",
        )

    return selected_run_dir, picked_date


def next_run_countdown_text(target_hour_utc: int = 23, target_minute_utc: int = 0) -> str:
    now = datetime.utcnow()
    target = now.replace(hour=target_hour_utc, minute=target_minute_utc, second=0, microsecond=0)
    if now >= target:
        target = target + pd.Timedelta(days=1)

    delta = target - now
    total_sec = int(max(delta.total_seconds(), 0))
    hh = total_sec // 3600
    mm = (total_sec % 3600) // 60
    ss = total_sec % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}"


def next_run_target_epoch_utc(target_hour_utc: int = 23, target_minute_utc: int = 0) -> int:
    now = datetime.utcnow()
    target = now.replace(hour=target_hour_utc, minute=target_minute_utc, second=0, microsecond=0)
    if now >= target:
        target = target + pd.Timedelta(days=1)
    return int(target.timestamp())


# ----------------- App -----------------

st.set_page_config(page_title="Domain Checker Dashboard", layout="wide")
require_login()
init_checker_state()

st.sidebar.title("Controls")
logout_button()

st.sidebar.markdown("---")
st.sidebar.markdown("## Actions")

_missing_cat_count, _missing_cat_rows = count_missing_category_rows_in_input(INPUT_FILE)
_edit_label = "Edit domains.xlsx"
if _missing_cat_count > 0:
    _edit_label = f"Edit domains.xlsx ⚠️ ({_missing_cat_count})"
if st.session_state.get("domains_editor_dirty", False):
    _edit_label += " • Unsaved"

if st.sidebar.button(_edit_label, use_container_width=True):
    domains_editor_dialog()
elif st.session_state.pop("reopen_domains_editor_once", False):
    domains_editor_dialog()

ok_to_run, why_not = can_run_checker()
if not ok_to_run:
    st.sidebar.warning(why_not)

pid = st.session_state.get("checker_pid")

# Track whether we were running on the previous rerun
was_running = st.session_state.get("checker_was_running", False)
is_running = bool(st.session_state.get("checker_running"))

# If we think we're running, verify PID is still alive
if is_running and pid:
    if not is_pid_running(pid):
        st.session_state["checker_running"] = False
        st.session_state["checker_pid"] = None
        is_running = False  # update local flag too

# Detect transition: RUNNING -> FINISHED
if was_running and (not is_running):
    auto_select_newest_run()
    st.session_state["checker_was_running"] = False
    st.rerun()

# Keep tracker updated
st.session_state["checker_was_running"] = is_running

run_disabled = (not ok_to_run) or st.session_state["checker_running"]
stop_disabled = not st.session_state["checker_running"]

colA, colB = st.sidebar.columns(2)

with colA:
    if st.button("Run Checker Now", disabled=run_disabled):
        started, msg = start_checker_background()
        if started:
            st.sidebar.success("Checker started.")
        else:
            st.sidebar.warning(msg)
        st.rerun()

with colB:
    if st.button("Stop", disabled=stop_disabled):
        stopped, msg = stop_checker_background()
        if stopped:
            st.sidebar.warning("Stop requested.")
        else:
            st.sidebar.info(msg)
        st.rerun()

runs = list_run_folders(OUTPUT_DIR)
if not runs:
    st.warning("No run folders found in Output/. Run the domain checker script first.")
    st.stop()

selected_run_dir, picked_date = sidebar_run_selector(runs)
files = latest_run_files(selected_run_dir)

# Header
st.title("Domain Checker Dashboard")
st.caption(f"Logged in as: {st.session_state.get('username')}")
st.caption(get_last_ae_sync_status())

# ========== TAB NAVIGATION (Session 1: Skeleton) ==========
# Initialize active tab in session state
if 'active_tab' not in st.session_state:
    st.session_state['active_tab'] = 'overview'

# Custom button-style tab navigation
st.markdown("")  # Spacing
col_tab1, col_tab2, col_tab3, col_spacer = st.columns([1.2, 1.2, 1.2, 5.4])

with col_tab1:
    overview_type = "primary" if st.session_state['active_tab'] == 'overview' else "secondary"
    if st.button("📊 Overview", key="tab_overview", use_container_width=True, type=overview_type):
        st.session_state['active_tab'] = 'overview'
        st.rerun()

with col_tab2:
    analytics_type = "primary" if st.session_state['active_tab'] == 'analytics' else "secondary"
    if st.button("🔍 Analytics", key="tab_analytics", use_container_width=True, type=analytics_type):
        st.session_state['active_tab'] = 'analytics'
        st.rerun()

with col_tab3:
    settings_type = "primary" if st.session_state['active_tab'] == 'settings' else "secondary"
    if st.button("⚙️ Settings", key="tab_settings", use_container_width=True, type=settings_type):
        st.session_state['active_tab'] = 'settings'
        st.rerun()

st.markdown("---")  # Visual separator between tabs and content

# Current active tab indicator
st.caption(f"📌 Current view: {st.session_state['active_tab'].title()}")
# ========== END TAB NAVIGATION ==========



# ========== TAB CONTENT ==========
if st.session_state['active_tab'] == 'overview':
        # ===== OVERVIEW TAB (All existing dashboard content) =====
    
    # Progress + log (show only while checker is running)
    if st.session_state["checker_running"]:
        tail = read_log_tail(st.session_state.get("checker_log_path", ""), max_lines=250)
        pct, ptxt = parse_progress_from_lines(tail)

        st.session_state["checker_last_pct"] = pct
        st.session_state["checker_last_progress_text"] = ptxt

        st.markdown("**Status:** Running")
        st.markdown(ptxt)
        st.progress(int(pct))

        st.markdown("### Live checker output")
        st.text_area(
            label="Live checker output log",
            value="\n".join(tail) if tail else "",
            height=420,
            disabled=True,
            label_visibility="collapsed",
        )

        # Auto-refresh while running
        time.sleep(1)
        st.rerun()
    else:
        st.markdown("**Status:** Idle")

        # Client-side countdown (no Streamlit rerun loop)
        _target_epoch = next_run_target_epoch_utc(23, 0)
        components.html(f"""
        <style>
          #countdown-wrap {{ color: #374151; }}
          @media (prefers-color-scheme: dark) {{
            #countdown-wrap {{ color: #E5E7EB; }}
          }}
        </style>
        <div id="countdown-wrap" style="font-family: sans-serif; font-size: 14px; margin-top: 4px;">
          <b>Next Scheduled Run:</b> <span id="next-run-countdown" style="color:#22C55E; font-weight:700;">--:--:--</span>
        </div>
        <script>
          (function() {{
            const targetEpoch = {_target_epoch};
            const el = document.getElementById('next-run-countdown');
            function pad(n) {{ return String(n).padStart(2, '0'); }}
            function tick() {{
              const now = Math.floor(Date.now() / 1000);
              let sec = targetEpoch - now;
              if (sec < 0) sec = 0;
              const hh = Math.floor(sec / 3600);
              const mm = Math.floor((sec % 3600) / 60);
              const ss = sec % 60;
              if (el) el.textContent = `${{pad(hh)}}:${{pad(mm)}}:${{pad(ss)}}`;
            }}
            tick();
            setInterval(tick, 1000);
          }})();
        </script>
        """, height=34)

    df_all = read_excel_safe(files["ALL"])
    df_not_live = read_excel_safe(files["NOT_LIVE"])
    df_all_pages = read_excel_safe(files["ALL_PAGES"])
    df_not_live_pages = read_excel_safe(files["NOT_LIVE_PAGES"])
    df_errors = read_excel_safe(ERROR_FILE)

    selected_view = st.session_state.get("view_option", "All Domains")
    df_all = apply_view_filter(df_all, selected_view)
    df_not_live = apply_view_filter(df_not_live, selected_view)
    df_errors = apply_view_filter(df_errors, selected_view)

    if not df_all_pages.empty and "Domain" in df_all_pages.columns and not df_all.empty and "Domain" in df_all.columns:
        allowed_domains = set(df_all["Domain"].astype(str).str.strip().str.lower().tolist())
        df_all_pages = df_all_pages[df_all_pages["Domain"].astype(str).str.strip().str.lower().isin(allowed_domains)].copy()
    if not df_not_live_pages.empty and "Domain" in df_not_live_pages.columns and not df_all.empty and "Domain" in df_all.columns:
        allowed_domains = set(df_all["Domain"].astype(str).str.strip().str.lower().tolist())
        df_not_live_pages = df_not_live_pages[df_not_live_pages["Domain"].astype(str).str.strip().str.lower().isin(allowed_domains)].copy()

    st.markdown(f"**{picked_date.strftime('%B %d, %Y')}**")
    st.subheader(f"Run: {selected_run_dir.name}")
    st.caption(f"View: {selected_view}")

    _run_date, _run_time, _run_dt = parse_run_folder_name(selected_run_dir.name)
    if _run_dt:
        run_label = _run_dt.strftime("%m-%d-%y %H:%M:%S")
    else:
        run_label = selected_run_dir.name

    domains_trend_df = build_domains_trend(OUTPUT_DIR, max_runs=21, view_option=selected_view)
    if not domains_trend_df.empty:
        st.markdown(f"### Domains Trend ({selected_view})")
        dplot = domains_trend_df.copy()
        try:
            dplot["Day"] = pd.to_datetime(dplot["Date"], errors="coerce").dt.strftime("%b %d")
        except Exception:
            dplot["Day"] = dplot["Date"].astype(str)

        # Chart 1: volume counts
        st.markdown("#### Volume")
        cplot = dplot[["Day", "Total Domains Checked", "Domains in AE Report"]].copy()
        c_long = cplot.melt(id_vars=["Day"], var_name="Metric", value_name="Value")
        c_chart = alt.Chart(c_long).mark_line(point=True).encode(
            x=alt.X("Day:N", title="Day"),
            y=alt.Y("Value:Q", title="Count", scale=alt.Scale(nice=True), axis=alt.Axis(tickCount=10)),
            color=alt.Color("Metric:N", legend=alt.Legend(title="")),
            tooltip=["Day", "Metric", "Value"],
        ).properties(height=220)
        st.altair_chart(c_chart, use_container_width=True)

        # Chart 2: health/quality counts
        st.markdown("#### Health")
        hplot = dplot[["Day", "Live Domains", "Dead Domains", "Indexed", "Not Indexed"]].copy()
        h_long = hplot.melt(id_vars=["Day"], var_name="Metric", value_name="Value")
        h_chart = alt.Chart(h_long).mark_line(point=True).encode(
            x=alt.X("Day:N", title="Day"),
            y=alt.Y("Value:Q", title="Count", scale=alt.Scale(nice=True), axis=alt.Axis(tickCount=12)),
            color=alt.Color("Metric:N", legend=alt.Legend(title="")),
            tooltip=["Day", "Metric", "Value"],
        ).properties(height=240)
        st.altair_chart(h_chart, use_container_width=True)

    run_summary = load_run_summary(selected_run_dir)
    stats = stats_from_summary(run_summary, view_option=selected_view) if run_summary else compute_latest_stats(df_all)
    if stats:
        st.markdown("#### Domains")
        total = max(int(stats.get("total", 0)), 1)

        def pct_text(v: int) -> str:
            return f"{(v / total) * 100:.1f}% of total"

        c1, c2, c3, c4, c5, c6, c7, c8, c9 = st.columns(9)
        c1.metric("Total Checked", stats["total"])
        c2.metric("LIVE", stats["live"], delta=pct_text(int(stats["live"])))
        c3.metric("DEAD", stats["dead"], delta=pct_text(int(stats["dead"])))
        c4.metric("Keyword Match YES", stats["keyword_yes"], delta=pct_text(int(stats["keyword_yes"])))
        c5.metric("Keyword Match NO", stats["keyword_no"], delta=pct_text(int(stats["keyword_no"])))
        c6.metric("Domains in AE Report", stats.get("domains_in_ae_report", 0), delta=pct_text(int(stats.get("domains_in_ae_report", 0))))
        c7.metric("Indexed (GSC)", stats.get("indexed_yes", 0), delta=pct_text(int(stats.get("indexed_yes", 0))))
        c8.metric("Not Indexed", stats.get("indexed_no", 0), delta=pct_text(int(stats.get("indexed_no", 0))))
        c9.metric("Domain Not found in AE Report", stats.get("indexed_missing", 0), delta=pct_text(int(stats.get("indexed_missing", 0))))

        if selected_view == "All Domains":
            st.markdown("#### Domains per Category")
            # Keep category metrics visually closer together (avoid full-width spread)
            vc1, vc2, vc3, vc4, _sp = st.columns([1, 1, 1, 1, 5])
            vc1.metric("Vehicle Hire", stats.get("vehicle_hire", 0), delta=pct_text(int(stats.get("vehicle_hire", 0))))
            vc2.metric("Solar", stats.get("solar", 0), delta=pct_text(int(stats.get("solar", 0))))
            vc3.metric("Uncategorized", stats.get("uncategorized", 0), delta=pct_text(int(stats.get("uncategorized", 0))))
            vc4.metric("No assigned Category", stats.get("no_assigned_category", 0), delta=pct_text(int(stats.get("no_assigned_category", 0))))

            # SubPages quick view
            subpages_total = len(df_all_pages) if 'df_all_pages' in locals() and not df_all_pages.empty else 0
            subpages_live = 0
            subpages_dead = 0
            if 'df_all_pages' in locals() and not df_all_pages.empty and "Page Status" in df_all_pages.columns:
                _ps = df_all_pages["Page Status"].astype(str).str.upper().str.strip()
                subpages_live = int((_ps == "LIVE").sum())
                subpages_dead = int((_ps == "DEAD").sum())

            domains_total_view = 0
            domains_with_sitemap = 0
            domains_without_sitemap = 0
            if 'df_all' in locals() and not df_all.empty and "Domain" in df_all.columns:
                _domains_all = set(df_all["Domain"].astype(str).str.strip().str.lower())
                _domains_all = {d for d in _domains_all if d}
                domains_total_view = len(_domains_all)

                if 'df_all_pages' in locals() and not df_all_pages.empty and "Domain" in df_all_pages.columns:
                    _domains_pages = set(df_all_pages["Domain"].astype(str).str.strip().str.lower())
                    _domains_pages = {d for d in _domains_pages if d}
                else:
                    _domains_pages = set()

                domains_with_sitemap = len(_domains_all.intersection(_domains_pages))
                domains_without_sitemap = max(domains_total_view - domains_with_sitemap, 0)

            st.markdown("#### SubPages")
            sp_total, sp_live, sp_dead, sp_with, sp_without, _spacer = st.columns([1, 1, 1, 1, 1, 4])

            def _pct_sub(v: int) -> str:
                if subpages_total <= 0:
                    return "0.0% of subpages"
                return f"{(v / subpages_total) * 100:.1f}% of subpages"

            def _pct_domains(v: int) -> str:
                if domains_total_view <= 0:
                    return "0.0% of domains"
                return f"{(v / domains_total_view) * 100:.1f}% of domains"

            sp_total.metric("SubPages Checked", subpages_total)
            sp_live.metric("SubPages Live", subpages_live, delta=_pct_sub(subpages_live))
            sp_dead.metric("SubPages Dead", subpages_dead, delta=_pct_sub(subpages_dead))
            sp_with.metric("Domains with Sitemap", domains_with_sitemap, delta=_pct_domains(domains_with_sitemap))
            sp_without.metric("Domains without Sitemap", domains_without_sitemap, delta=_pct_domains(domains_without_sitemap))
    else:
        st.info("No data found in ALLdomains.xlsx for this run.")

    st.markdown(f"### DEAD domains ({run_label})")
    if not df_not_live.empty:
        render_table_with_index_popup(
            df_not_live.rename(columns={"Indexed (GSC)": "GSC Status"}),
            table_key="dead_domains_table",
            button_key="open_dead_index_report",
            height=320,
        )
    else:
        st.write("No dead domains for this run (or file missing).")

    st.markdown(f"### Non-indexed domains ({run_label})")
    if not df_all.empty and "Indexed (GSC)" in df_all.columns:
        idx_series = df_all["Indexed (GSC)"].astype(str).str.upper().str.strip()
        # Treat blank/None/NaN as non-indexed for review visibility
        df_non_indexed = df_all[(idx_series == "NO") | (idx_series == "") | (idx_series == "NONE") | (idx_series == "NAN") | (idx_series == "NOT FOUND IN AE REPORT")]
        if not df_non_indexed.empty:
            nf1, nf2, nf3 = st.columns(3)

            ni_status_options = sorted(df_non_indexed["Status"].dropna().unique().tolist()) if "Status" in df_non_indexed.columns else []
            ni_status_filter = nf1.multiselect("Filter Status (Non-indexed)", ni_status_options, default=[], key="ni_status_filter")

            ni_gsc_filter = []
            if "Indexed (GSC)" in df_non_indexed.columns:
                ni_gsc_options = sorted(df_non_indexed["Indexed (GSC)"].dropna().astype(str).str.strip().unique().tolist())
                ni_gsc_filter = nf2.multiselect("Filter GSC Status (Non-indexed)", ni_gsc_options, default=[], key="ni_gsc_filter")

            ni_search = nf3.text_input("Search domain (Non-indexed)", key="ni_search")

            filtered_non_indexed = df_non_indexed.copy()
            if ni_status_filter and "Status" in filtered_non_indexed.columns:
                filtered_non_indexed = filtered_non_indexed[filtered_non_indexed["Status"].isin(ni_status_filter)]
            if ni_gsc_filter and "Indexed (GSC)" in filtered_non_indexed.columns:
                filtered_non_indexed = filtered_non_indexed[
                    filtered_non_indexed["Indexed (GSC)"].astype(str).str.strip().isin(ni_gsc_filter)
                ]
            if ni_search and "Domain" in filtered_non_indexed.columns:
                filtered_non_indexed = filtered_non_indexed[
                    filtered_non_indexed["Domain"].astype(str).str.contains(ni_search, case=False, na=False)
                ]

            render_table_with_index_popup(
                filtered_non_indexed.rename(columns={"Indexed (GSC)": "GSC Status"}),
                table_key="non_indexed_table",
                button_key="open_nonindexed_index_report",
                height=320,
            )
        else:
            st.write("No non-indexed domains for this run.")
    elif not df_all.empty:
        st.write("Index columns not found in this run (older output format).")
    else:
        st.write("ALLdomains.xlsx not found or empty.")

    st.markdown(f"### {selected_view} ({run_label})" if selected_view != "All Domains" else f"### All domains ({run_label})")
    if not df_all.empty:
        f1, f2, f3, f4 = st.columns(4)

        status_options = sorted(df_all["Status"].dropna().unique().tolist()) if "Status" in df_all.columns else []
        status_filter = f1.multiselect("Filter Status", status_options, default=[])

        keyword_filter = []
        if "Keyword Match" in df_all.columns:
            km_options = sorted(df_all["Keyword Match"].dropna().unique().tolist())
            keyword_filter = f2.multiselect("Filter Keyword Match", km_options, default=[])

        indexed_filter = []
        if "Indexed (GSC)" in df_all.columns:
            idx_options = sorted(df_all["Indexed (GSC)"].dropna().astype(str).str.strip().unique().tolist())
            indexed_filter = f3.multiselect("Filter Indexed (GSC)", idx_options, default=[])

        search = f4.text_input("Search domain contains")

        filtered = df_all.copy()
        if status_filter and "Status" in filtered.columns:
            filtered = filtered[filtered["Status"].isin(status_filter)]
        if keyword_filter and "Keyword Match" in filtered.columns:
            filtered = filtered[filtered["Keyword Match"].isin(keyword_filter)]
        if indexed_filter and "Indexed (GSC)" in filtered.columns:
            filtered = filtered[filtered["Indexed (GSC)"].astype(str).str.strip().isin(indexed_filter)]
        if search and "Domain" in filtered.columns:
            filtered = filtered[filtered["Domain"].astype(str).str.contains(search, case=False, na=False)]

        display_df = filtered.rename(columns={"Indexed (GSC)": "GSC Status"})
        render_table_with_index_popup(
            display_df,
            table_key="all_domains_table",
            button_key="open_selected_index_report",
            height=520,
        )
    else:
        st.write("ALLdomains.xlsx not found or empty.")


    # ----------------- Page checks (Phase 2 UI) -----------------
    st.markdown(f"### Page checks ({run_label})")
    if not df_all_pages.empty:
        p_total = len(df_all_pages)
        if "Page Status" in df_all_pages.columns:
            p_live = int((df_all_pages["Page Status"].astype(str).str.upper() == "LIVE").sum())
            p_dead = int((df_all_pages["Page Status"].astype(str).str.upper() == "DEAD").sum())
        else:
            p_live = p_dead = 0

        pc1, pc2, pc3 = st.columns(3)
        pc1.metric("Pages Checked", p_total)
        pc2.metric("Live Pages", p_live)
        pc3.metric("Dead Pages", p_dead)

        pf1, pf2, pf3, pf4 = st.columns(4)
        p_domain_options = sorted(df_all_pages["Domain"].dropna().astype(str).unique().tolist()) if "Domain" in df_all_pages.columns else []
        p_domain_filter = pf1.multiselect("Filter Domain (Pages)", p_domain_options, default=[])
        p_status_options = sorted(df_all_pages["Page Status"].dropna().astype(str).unique().tolist()) if "Page Status" in df_all_pages.columns else []
        p_status_filter = pf2.multiselect("Filter Page Status", p_status_options, default=[])
        p_source_options = sorted(df_all_pages["Source"].dropna().astype(str).unique().tolist()) if "Source" in df_all_pages.columns else []
        p_source_filter = pf3.multiselect("Filter Source", p_source_options, default=[])
        p_search = pf4.text_input("Search page URL contains")

        p_filtered = df_all_pages.copy()
        if p_domain_filter and "Domain" in p_filtered.columns:
            p_filtered = p_filtered[p_filtered["Domain"].astype(str).isin(p_domain_filter)]
        if p_status_filter and "Page Status" in p_filtered.columns:
            p_filtered = p_filtered[p_filtered["Page Status"].astype(str).isin(p_status_filter)]
        if p_source_filter and "Source" in p_filtered.columns:
            p_filtered = p_filtered[p_filtered["Source"].astype(str).isin(p_source_filter)]
        if p_search and "URL" in p_filtered.columns:
            p_filtered = p_filtered[p_filtered["URL"].astype(str).str.contains(p_search, case=False, na=False)]

        st.dataframe(p_filtered, width="stretch", height=380)

        st.markdown("#### Dead pages")
        if not df_not_live_pages.empty:
            dp1, dp2 = st.columns(2)
            dp_domain_filter = dp1.multiselect(
                "Filter Domain (Dead Pages)",
                sorted(df_not_live_pages["Domain"].dropna().astype(str).unique().tolist()) if "Domain" in df_not_live_pages.columns else [],
                default=[],
                key="dead_pages_domain_filter",
            )
            dp_search = dp2.text_input("Search dead page URL contains", key="dead_pages_search")

            dp_filtered = df_not_live_pages.copy()
            if dp_domain_filter and "Domain" in dp_filtered.columns:
                dp_filtered = dp_filtered[dp_filtered["Domain"].astype(str).isin(dp_domain_filter)]
            if dp_search and "URL" in dp_filtered.columns:
                dp_filtered = dp_filtered[dp_filtered["URL"].astype(str).str.contains(dp_search, case=False, na=False)]

            st.dataframe(dp_filtered, width="stretch", height=280)
        else:
            st.write("No dead pages for this run.")

        st.markdown("#### Domains without sitemap")
        if not df_all.empty and "Domain" in df_all.columns:
            _domains_all = set(df_all["Domain"].astype(str).str.strip().str.lower())
            _domains_all = {d for d in _domains_all if d}

            if not df_all_pages.empty and "Domain" in df_all_pages.columns:
                _domains_pages = set(df_all_pages["Domain"].astype(str).str.strip().str.lower())
                _domains_pages = {d for d in _domains_pages if d}
            else:
                _domains_pages = set()

            _without = sorted(_domains_all - _domains_pages)

            if _without:
                wd_df = pd.DataFrame({"Domain": _without})
                st.dataframe(wd_df, width="stretch", height=320)
            else:
                st.write("No domains without sitemap in this view.")
        else:
            st.write("No domain data available for this run.")
    else:
        st.write("No page-level data found for this run yet.")

    st.markdown("### Error log (error_domains.xlsx)")
    if not df_errors.empty:
        st.dataframe(df_errors, width="stretch", height=360)
    else:
        st.write("error_domains.xlsx not found yet (it will appear after a run with DEAD domains).")

elif st.session_state['active_tab'] == 'analytics':
    # ===== ANALYTICS TAB =====
    # Force reload modules to get latest code
    import importlib
    import sys
    if 'analytics_ui' in sys.modules:
        importlib.reload(sys.modules['analytics_ui'])
    if 'analytics_scanner' in sys.modules:
        importlib.reload(sys.modules['analytics_scanner'])
    
    
    import analytics_scanner
    import analytics_ui
    
    st.markdown("### 🔍 Analytics - SEO & Performance Insights")

    # Test-scan controls (category-first, optional subset)
    scan_subset_mode = st.checkbox(
        "🧪 Test mode: scan subset by category",
        value=st.session_state.get('scan_subset_mode', True),
        help="When enabled, Analytics scan is limited to selected category + domain cap."
    )
    st.session_state['scan_subset_mode'] = scan_subset_mode

    selected_scan_category = None
    scan_domain_cap = st.number_input(
        "Max domains to scan",
        min_value=1,
        max_value=500,
        value=int(st.session_state.get('scan_domain_cap', 50)),
        step=1,
        help="Temporary testing cap (you can raise/remove later)."
    )
    st.session_state['scan_domain_cap'] = int(scan_domain_cap)

    try:
        _df_scan = pd.read_excel("domains.xlsx") if Path("domains.xlsx").exists() else pd.DataFrame()
        if not _df_scan.empty and 'Category' in _df_scan.columns:
            _cats = sorted([c for c in _df_scan['Category'].fillna('uncategorized').astype(str).str.strip().unique().tolist() if c])
            if _cats:
                default_cat = st.session_state.get('selected_scan_category', _cats[0])
                if default_cat not in _cats:
                    default_cat = _cats[0]
                selected_scan_category = st.selectbox("Category to scan", _cats, index=_cats.index(default_cat))
                st.session_state['selected_scan_category'] = selected_scan_category
    except Exception:
        pass
    
    # Initialize analytics state
    if 'analytics_running' not in st.session_state:
        st.session_state['analytics_running'] = False
    
    # Control buttons
    col_btn1, col_btn2, col_spacer = st.columns([1.5, 1.5, 6])
    
    with col_btn1:
        if st.button("🔄 Run Analytics Scan", 
                    disabled=st.session_state.get('analytics_running', False),
                    use_container_width=True,
                    type="primary"):
            st.session_state['analytics_running'] = True
            st.rerun()
    
    with col_btn2:
        # Load latest results button
        if st.button("📊 Load Latest Results", use_container_width=True):
            st.session_state['analytics_force_reload'] = True
            st.rerun()
    
    st.markdown("---")
    
    # Run analytics scan if requested
    if st.session_state.get('analytics_running'):
        st.info("🔄 Running analytics scan... This may take a few minutes.")
        
        # Get domains from domains.xlsx
        try:
            import pandas as pd
            from pathlib import Path
            
            domains_file = Path("domains.xlsx")
            if domains_file.exists():
                df = pd.read_excel(domains_file)
                if 'Category' not in df.columns:
                    df['Category'] = 'uncategorized'

                if st.session_state.get('scan_subset_mode', False):
                    _cat = st.session_state.get('selected_scan_category')
                    if _cat:
                        df = df[df['Category'].fillna('uncategorized').astype(str).str.strip() == str(_cat)]
                    _cap = int(st.session_state.get('scan_domain_cap', 50))
                    df = df.head(_cap)

                domains_list = df['Domain'].dropna().astype(str).str.strip().tolist()

                if not domains_list:
                    st.error("❌ No domains found for current scan filter settings")
                    st.session_state['analytics_running'] = False
                    st.stop()

                if st.session_state.get('scan_subset_mode', False):
                    st.write(f"Scanning {len(domains_list)} domains (subset mode) with up to 50 pages each...")
                else:
                    st.write(f"Scanning {len(domains_list)} domains with up to 50 pages each...")
                
                # Progress UI
                progress_bar = st.progress(0)
                status_text = st.empty()
                eta_text = st.empty()

                import time
                scan_started_at = time.time()

                def _fmt_eta(seconds_left: float) -> str:
                    seconds_left = max(0, int(seconds_left))
                    h = seconds_left // 3600
                    m = (seconds_left % 3600) // 60
                    s = seconds_left % 60
                    if h > 0:
                        return f"{h}h {m}m {s}s"
                    if m > 0:
                        return f"{m}m {s}s"
                    return f"{s}s"

                def _progress_cb(p):
                    processed = int(p.get('processed_pages', 0))
                    expected = int(max(1, p.get('expected_pages', 1)))
                    frac = min(0.99, processed / expected) if expected else 0
                    progress_bar.progress(frac)

                    elapsed = float(p.get('elapsed_seconds', time.time() - scan_started_at))
                    rate = (processed / elapsed) if elapsed > 0 else 0
                    if rate > 0:
                        remaining = max(expected - processed, 0)
                        eta_text.caption(f"⏱ ETA: {_fmt_eta(remaining / rate)} • {processed}/{expected} pages • {rate:.2f} pg/s")
                    else:
                        eta_text.caption("⏱ ETA: calculating...")

                    msg = p.get('message') or 'Running analytics scan...'
                    domains_done = int(p.get('domains_done', 0))
                    total_domains = int(max(1, p.get('total_domains', len(domains_list))))
                    status_text.text(f"{msg} • Domains {domains_done}/{total_domains}")

                # Run the scan
                status_text.text("Starting analytics scanner...")
                eta_text.caption("⏱ ETA: calculating...")
                results = analytics_scanner.scan_all_domains(
                    domains_list,
                    max_pages_per_domain=50,  # Discover up to 50 pages per domain via sitemap
                    progress_callback=_progress_cb
                )
                
                # Save results
                from datetime import datetime
                output_dir = Path("Output") / f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                output_dir.mkdir(parents=True, exist_ok=True)
                
                import json
                analytics_file = output_dir / "analytics_quick.json"
                with open(analytics_file, 'w') as f:
                    json.dump(results, f, indent=2)
                
                progress_bar.progress(100)
                status_text.text("")
                eta_text.caption("⏱ ETA: done")
                
                st.success(f"✅ Analytics scan completed! Results saved to {output_dir}")
                st.session_state['analytics_running'] = False
                st.rerun()
                
            else:
                st.error("❌ domains.xlsx not found")
                st.session_state['analytics_running'] = False
                
        except Exception as e:
            st.error(f"❌ Analytics scan failed: {str(e)}")
            st.session_state['analytics_running'] = False
    
    # Display analytics results
    analytics_data = analytics_ui.load_latest_analytics(force_reload=st.session_state.pop('analytics_force_reload', False))
    
    if analytics_data:
        st.markdown("#### 📊 Analytics Summary")
        analytics_ui.display_analytics_summary(analytics_data)
        
        st.markdown("---")
        st.markdown("#### 📋 Domain Analytics")
        analytics_ui.display_domain_analytics_table(analytics_data)
        
        st.markdown("---")
        analytics_ui.display_issues_summary(analytics_data)
        
        
        st.markdown("---")
        analytics_ui.display_duplicate_detection_enhanced(analytics_data)

        st.markdown("---")
        analytics_ui.display_duplicate_comparison_tools(analytics_data)
        
        # Domain detail expanders (lazy render for speed)
        st.markdown("---")
        show_details = st.checkbox("Show detailed domain analysis (slower)", value=False)
        if show_details:
            st.markdown("#### 🔍 Detailed Domain Analysis")
            domains_data = analytics_data.get('domains', {})
            
            for domain, domain_info in domains_data.items():
                with st.expander(f"📊 {domain}"):
                    analytics_ui.display_domain_details(domain, domain_info)
    else:
        analytics_ui.display_analytics_not_run()
    
elif st.session_state['active_tab'] == 'settings':
    # ===== SETTINGS TAB =====
    st.markdown("### ⚙️ Settings")
    st.info("⚙️ Settings panel - Coming soon")
    
    st.markdown("#### Planned Features:")
    st.markdown("""
    - 🔧 **Analytics Configuration** - Set scan schedules, page paths
    - 🔔 **Alerts & Notifications** - Configure email/Telegram alerts
    - 📁 **Data Management** - Export/import settings, clear history
    - 🎨 **Dashboard Preferences** - Customize views, themes
    """)

# ========== END TAB CONTENT ==========
