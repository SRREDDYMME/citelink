#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Show what CiteLink extracts from one PDF (dev use)."""
import sys, json
sys.path.insert(0, '.')
from citelink.ingest import load_path
from citelink.pipeline import link_document
pid = sys.argv[1]
doc = load_path(f'data/pdfs/{pid}.pdf')
res = link_document(doc, model=None)
gold = next(json.loads(l) for l in open('data/gold_v1.jsonl') if json.loads(l)['id'] == pid)
print('STYLE gold:', __import__('collections').Counter(c['style'] for c in gold['citations']).most_common())
print('supers', len(doc.superscript or []), 'foot', len(doc.footnotes or []))
print('REFS', len(res['references']))
for r in res['references'][:6] + res['references'][-3:]:
    print('  R', r['index'], r.get('label'), repr(r['text'][:150]))
print('CITES', len(res['citations']))
for c in res['citations'][:25]:
    print('  C', c['style'], repr(c['text'][:60]), [l['reference_index'] for l in c.get('links') or []])
print('GOLD cites sample:', [c['text'] for c in gold['citations'][:15]])
if len(sys.argv) > 2:
    t = doc.text; i = t.find(sys.argv[2]); print(repr(t[max(0,i-300):i+900]))
