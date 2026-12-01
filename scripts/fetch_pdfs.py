#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Fetch open-access PDFs from the PMC Open Access S3 bucket (no captcha, public).

Usage: python scripts/fetch_pdfs.py PMC123 PMC456 ...   (or --cases / --dev)
"""
import json, sys, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "pdfs"
BASE = "https://pmc-oa-opendata.s3.amazonaws.com"

def fetch(pmcid: str) -> bool:
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / f"{pmcid}.pdf"
    if dest.exists() and dest.stat().st_size > 1000:
        return True
    for version in range(1, 5):
        try:
            meta = json.loads(urllib.request.urlopen(f"{BASE}/metadata/{pmcid}.{version}.json", timeout=60).read())
        except Exception:
            continue
        url = (meta.get("pdf_url") or "").split("?")[0].replace("s3://pmc-oa-opendata", BASE)
        if not url:
            continue
        data = urllib.request.urlopen(url, timeout=120).read()
        if data[:4] == b"%PDF":
            dest.write_bytes(data)
            print(pmcid, len(data), flush=True)
            return True
    print(pmcid, "missing", flush=True)
    return False

if __name__ == "__main__":
    ids = sys.argv[1:]
    if "--cases" in ids:
        ids = [c["pmcid"] for c in json.load(open(ROOT / "eval" / "pdf_cases.json"))]
    for pmcid in ids:
        fetch(pmcid)
