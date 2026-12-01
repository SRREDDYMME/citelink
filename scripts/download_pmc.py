#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Download PMC OA JATS XML for a fixed journal sample.

Raw XML is saved under data/raw/ so parsing can be rerun offline.
NCBI asks for <= 3 requests/second without an API key; this script stays under that.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
UA = {"User-Agent": "citelink-research/1.0 (citation-linking benchmark; local)"}
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
# NCBI E-utilities ask for a contact email. Set NCBI_EMAIL to yours.
# The fallback is a documentation placeholder, not a monitored inbox.
NCBI_EMAIL = os.environ.get("NCBI_EMAIL", "citelink@example.com")

# (journal label, esearch term, how many OA articles)
QUERIES = [
    ("PLoS One", '"PLoS One"[journal] AND open_access[filter]', 70),
    ("Nature Communications", '"Nat Commun"[journal] AND open_access[filter]', 60),
    ("Scientific Reports", '"Sci Rep"[journal] AND open_access[filter]', 50),
    ("Frontiers in Psychology", '"Front Psychol"[journal] AND open_access[filter]', 45),
    ("eLife", '"Elife"[journal] AND open_access[filter]', 45),
    ("BMC Biology", '"BMC Biol"[journal] AND open_access[filter]', 35),
    ("Ecology and Evolution", '"Ecol Evol"[journal] AND open_access[filter]', 35),
    ("Journal of Advanced Nursing", '"J Adv Nurs"[journal] AND open_access[filter]', 35),
    ("PeerJ", '"PeerJ"[journal] AND open_access[filter]', 35),
    ("Cell Reports", '"Cell Rep"[journal] AND open_access[filter]', 35),
    ("Science Advances", '"Sci Adv"[journal] AND open_access[filter]', 35),
    ("Frontiers in Neuroscience", '"Front Neurosci"[journal] AND open_access[filter]', 30),
    ("PhytoKeys", '"PhytoKeys"[journal] AND open_access[filter]', 25),
    ("Medical History", '"Med Hist"[journal] AND open_access[filter]', 25),
    ("European Journal for Philosophy of Science", '"Eur J Philos Sci"[journal] AND open_access[filter]', 20),
    ("Nucleic Acids Research", '"Nucleic Acids Res"[journal] AND open_access[filter]', 25),
    ("IEEE Access", '"IEEE Access"[journal] AND open_access[filter]', 25),
    ("GigaScience", '"Gigascience"[journal] AND open_access[filter]', 20),
    ("PLoS Computational Biology", '"PLoS Comput Biol"[journal] AND open_access[filter]', 25),
    ("mBio", '"mBio"[journal] AND open_access[filter]', 20),
    ("ibid", '"ibid." AND open_access[filter]', 30),
    ("opcit", '"op. cit." AND open_access[filter]', 15),
]


def _get(url: str, timeout: int = 120) -> bytes:
    last = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (429, 500, 502, 503, 504):
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"failed {url}: {last}")


def esearch(term: str, retmax: int) -> list[str]:
    ids: list[str] = []
    retstart = 0
    while len(ids) < retmax:
        batch = min(100, retmax - len(ids))
        qs = urllib.parse.urlencode(
            {
                "db": "pmc",
                "term": term,
                "retmax": batch,
                "retstart": retstart,
                "retmode": "json",
                "tool": "citelink",
                "email": NCBI_EMAIL,
            }
        )
        data = json.loads(_get(EUTILS + "esearch.fcgi?" + qs))
        got = data["esearchresult"].get("idlist") or []
        if not got:
            break
        ids.extend(got)
        retstart += len(got)
        if retstart >= int(data["esearchresult"].get("count", 0)):
            break
        time.sleep(0.4)
    return ids[:retmax]


def _local(tag: str) -> str:
    return tag.split("}")[-1] if tag else ""


def split_articles(blob: bytes) -> list[tuple[str, bytes]]:
    root = ET.fromstring(blob)
    out = []
    articles = []
    if _local(root.tag) == "article":
        articles = [root]
    else:
        articles = [el for el in list(root) if _local(el.tag) == "article"]
    for art in articles:
        pmcid = ""
        for el in art.iter():
            if _local(el.tag) == "article-id" and (el.get("pub-id-type") or "") in {"pmc", "pmcid"}:
                pmcid = (el.text or "").strip()
                break
        if pmcid and not pmcid.upper().startswith("PMC"):
            pmcid = "PMC" + pmcid
        xml = ET.tostring(art, encoding="utf-8", xml_declaration=False)
        out.append((pmcid, xml))
    return out


def efetch(ids: list[str]) -> list[tuple[str, bytes]]:
    qs = urllib.parse.urlencode(
        {
            "db": "pmc",
            "id": ",".join(ids),
            "rettype": "xml",
            "retmode": "xml",
            "tool": "citelink",
            "email": NCBI_EMAIL,
        }
    )
    blob = _get(EUTILS + "efetch.fcgi?" + qs, timeout=180)
    return split_articles(blob)


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    manifest_path = ROOT / "data" / "download_manifest.json"
    manifest = []
    seen: set[str] = set()
    for label, term, n in QUERIES:
        print(f"search {label} n={n}", flush=True)
        try:
            ids = esearch(term, n)
        except Exception as exc:  # noqa: BLE001
            print(f"  search failed: {exc}", flush=True)
            continue
        fresh = [i for i in ids if i not in seen and not (RAW / f"PMC{i}.xml").exists() and not (RAW / f"{i}.xml").exists()]
        # ids are numeric; files are PMC{id}.xml
        todo = []
        for i in ids:
            seen.add(i)
            path = RAW / f"PMC{i}.xml"
            if path.exists() and path.stat().st_size > 200:
                continue
            todo.append(i)
        print(f"  ids={len(ids)} to_fetch={len(todo)}", flush=True)
        for start in range(0, len(todo), 6):
            batch = todo[start : start + 6]
            try:
                articles = efetch(batch)
            except Exception as exc:  # noqa: BLE001
                print(f"  batch {batch[0]} failed: {exc}", flush=True)
                time.sleep(1.0)
                continue
            by_num = {}
            for pmcid, xml in articles:
                num = pmcid.upper().replace("PMC", "") if pmcid else ""
                by_num[num] = (pmcid, xml)
            for i in batch:
                item = by_num.get(i)
                if not item:
                    # fall back to any unmatched single
                    print(f"  missing article PMC{i} in batch response", flush=True)
                    continue
                pmcid, xml = item
                if not pmcid:
                    pmcid = f"PMC{i}"
                path = RAW / f"{pmcid}.xml"
                path.write_bytes(xml if xml.startswith(b"<") else b"<?xml version='1.0'?>\n" + xml)
                manifest.append({"pmcid": pmcid, "query": label, "bytes": path.stat().st_size})
            print(f"  saved {min(start+6, len(todo))}/{len(todo)}", flush=True)
            time.sleep(0.45)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2))
    nfiles = len(list(RAW.glob('*.xml')))
    print(f"done files={nfiles}", flush=True)


if __name__ == "__main__":
    main()
