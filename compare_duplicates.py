#!/usr/bin/env python3
"""
Run duplicate-content comparisons from latest analytics output.

Usage examples:
  python compare_duplicates.py --category "vehicle hire"
  python compare_duplicates.py --site1 example.com --site2 other.com
  python compare_duplicates.py --latest-run Output/run_YYYYMMDD_HHMMSS/analytics_quick.json --category "solar"
"""

import argparse
import json
from pathlib import Path
import pandas as pd
import duplicate_comparison as dc


def latest_run_file() -> Path:
    runs = sorted(Path("Output").glob("run_*/analytics_quick.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not runs:
        raise FileNotFoundError("No analytics_quick.json found in Output/run_*/")
    return runs[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--latest-run", help="Path to analytics_quick.json")
    ap.add_argument("--category", help="Category to compare (from domains.xlsx Category)")
    ap.add_argument("--site1", help="Domain 1 for direct comparison")
    ap.add_argument("--site2", help="Domain 2 for direct comparison")
    ap.add_argument("--out", help="Output JSON file path")
    args = ap.parse_args()

    run_path = Path(args.latest_run) if args.latest_run else latest_run_file()

    with open(run_path, "r") as f:
        data = json.load(f)
    domains_data = data.get("domains", {})

    if not domains_data:
        raise ValueError("No domains data found in analytics file")

    df = pd.read_excel("domains.xlsx")
    if "Category" not in df.columns:
        df["Category"] = "uncategorized"
    df["Category"] = df["Category"].fillna("uncategorized")

    if args.category:
        result = dc.compare_category(domains_data, args.category, df)
    elif args.site1 and args.site2:
        result = dc.compare_two_sites(args.site1, args.site2, domains_data)
    else:
        present = set(domains_data.keys())
        sub = df[df["Domain"].isin(present)]
        if sub.empty:
            raise ValueError("No overlap between run domains and domains.xlsx")
        category = sub["Category"].value_counts().index[0]
        result = dc.compare_category(domains_data, category, df)

    out_path = Path(args.out) if args.out else Path("Output") / "duplicate_compare_result.json"
    with open(out_path, "w") as f:
        json.dump(result, f, indent=2)

    print(f"Run file: {run_path}")
    print(f"Saved comparison: {out_path}")

    if "error" in result:
        print("Error:", result["error"])
        return

    if "category" in result:
        print(f"Category: {result['category']}")
        print(f"Domains compared: {len(result.get('domains', []))}")
        print(f"High risk pairs (>50%): {len(result.get('high_risk_pairs', []))}")
        print(f"Medium risk pairs (30-50%): {len(result.get('medium_risk_pairs', []))}")
    else:
        print(f"Pair: {result.get('domain1')} vs {result.get('domain2')}")
        print(f"Overall overlap: {result.get('overall_overlap')}%")


if __name__ == "__main__":
    main()
