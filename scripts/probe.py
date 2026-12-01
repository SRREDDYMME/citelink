# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

import json,sys
sys.path.insert(0,'.')
from citelink.pipeline import link_text
from citelink.references import parse_bibliography
from citelink.citations import detect_citations
needle=sys.argv[1]; split=sys.argv[2] if len(sys.argv)>2 else 'val'
for l in open('data/gold.jsonl'):
    d=json.loads(l)
    if d['split']!=split: continue
    i=d['text'].find(needle)
    if i<0: continue
    refs,span=parse_bibliography(d['text'])
    cs=[c for c in detect_citations(d['text'],refs) if c.start<=i+len(needle) and c.end>=i]
    for c in cs: print('DETECT',c.style,repr(c.text),[(k.authors,k.year,k.et_al) for k in c.keys])
    res=link_text(d['text'])
    for c in res['citations']:
        if c['start']<=i+len(needle) and c['end']>=i: print('FINAL',c['text'],[l['reference_text'][:80] for l in c['links']])
    w=needle.split()[0].strip('(,')
    for r in refs:
        if r.text.startswith(w) or w in r.text[:40]: print('REF',r.authors,r.year,'|',r.text[:100])
    break
