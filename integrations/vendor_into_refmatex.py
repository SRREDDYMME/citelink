#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Copy CiteLink into a RefMateX checkout (run it yourself; it never commits or pushes).

    python integrations/vendor_into_refmatex.py /path/to/RefMaster_v3 [--dry-run]

Writes:
    <refmatex>/citelink/                       the package (no __pycache__)
    <refmatex>/citelink/models/citelink-int8/  the 11.3 MB int8 ONNX model + vocab
    <refmatex>/core/citelink_bridge.py         this repo's integrations/refmatex_adapter.py
It does not edit RefMateX files; INTEGRATION.md lists the edits to make by hand.
"""
import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_FILES = ("model.onnx", "config.json", "vocab.txt", "tokenizer.json", "tokenizer_config.json")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("refmatex_root")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    dest = Path(args.refmatex_root).resolve()
    if not (dest / "core" / "database.py").exists():
        raise SystemExit(f"{dest} does not look like a RefMateX checkout (core/database.py missing)")
    plan = []
    for src in sorted((ROOT / "citelink").rglob("*")):
        if "__pycache__" in src.parts or src.is_dir() or src.suffix == ".pyc":
            continue
        rel = src.relative_to(ROOT)
        if rel.parts[:2] == ("citelink", "models"):
            continue
        plan.append((src, dest / rel))
    for name in MODEL_FILES:
        src = ROOT / "models" / "citelink-int8" / name
        if src.exists():
            plan.append((src, dest / "citelink" / "models" / "citelink-int8" / name))
    plan.append((ROOT / "integrations" / "refmatex_adapter.py", dest / "core" / "citelink_bridge.py"))
    total = 0
    for src, target in plan:
        total += src.stat().st_size
        print(("would copy " if args.dry_run else "copy ") + f"{src.relative_to(ROOT)} -> {target.relative_to(dest)}")
        if not args.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
    print(f"{len(plan)} files, {total / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
