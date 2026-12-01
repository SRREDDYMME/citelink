#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Parse downloaded PMC JATS into a JSONL corpus with a journal holdout."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from citelink.jats import parse_article  # noqa: E402

RAW = ROOT / "data" / "raw"
import os
OUT = Path(os.environ.get("GOLD_OUT", ROOT / "data" / "gold.jsonl"))


def main() -> None:
    files = sorted(RAW.glob("*.xml"))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    kept = 0
    failed = 0
    splits: Counter = Counter()
    styles: Counter = Counter()
    journals: Counter = Counter()
    with OUT.open("w", encoding="utf-8") as handle:
        for path in files:
            try:
                doc = parse_article(path.read_bytes())
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"fail {path.name}: {exc}", flush=True)
                continue
            if not doc:
                failed += 1
                continue
            handle.write(json.dumps(doc, ensure_ascii=False) + "\n")
            kept += 1
            splits[doc["split"]] += 1
            journals[doc["journal"]] += 1
            for cite in doc["citations"]:
                styles[cite["style"]] += 1
            if kept % 50 == 0:
                print(f"parsed {kept}", flush=True)
    summary = {
        "files": len(files),
        "kept": kept,
        "skipped_or_failed": failed,
        "splits": dict(splits),
        "styles": dict(styles),
        "journals": journals.most_common(30),
    }
    (OUT.with_name(OUT.stem + "_summary.json")).write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
