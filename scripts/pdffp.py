#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""List predicted citation groups not in gold (FP) and gold groups missed (FN) for one PDF."""
import sys, json
from collections import Counter
sys.path.insert(0, '.'); sys.path.insert(0, 'scripts')
from pdf_benchmark import map_refs
from citelink.pipeline import link_path
pid = sys.argv[1]
r = link_path(f'data/pdfs/{pid}.pdf', use_model=False)
g = next(json.loads(l) for l in open('data/gold_v1.jsonl') if f'"{pid}"' in l)
m = map_refs(r['references'], g['references'])
gold = Counter(frozenset(c['rids']) for c in g['citations'] if c['rids'])
gtext = {}
for c in g['citations']:
    gtext.setdefault(frozenset(c['rids']), c['text'])
pred = []
for c in r['citations']:
    k = frozenset(m.get(l['reference_index'], f"?{l['reference_index']}") for l in c['links'])
    pred.append((k, c))
left = Counter(gold)
fp = []
for k, c in pred:
    if left[k] > 0: left[k] -= 1
    else: fp.append(c)
print('FP', len(fp))
for c in fp: print('  ', c['style'], repr(c['text'][:90]), [l['reference_index'] for l in c['links']])
print('FN', sum(left.values()))
for k, n in left.items():
    if n > 0: print('  ', n, repr(gtext[k][:90]))
