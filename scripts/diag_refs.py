# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

import json,sys,random,collections
sys.path.insert(0,'.')
from evaluate import load_docs, align, iou
from citelink.pipeline import link_text
from pathlib import Path
split=sys.argv[1]; n=int(sys.argv[2])
docs=load_docs(Path('data/gold.jsonl'),split); random.Random(0).shuffle(docs)
cat=collections.Counter(); ex=collections.defaultdict(list)
for doc in docs[:100]:
    pred=link_text(doc['text']); gr,pr=doc['references'],pred['references']
    rm=align(gr,pr); gm={g for g,_ in rm}
    for gi,g in enumerate(gr):
        if gi in gm: continue
        ov=[p for p in pr if min(p['end'],g['end'])-max(p['start'],g['start'])>0]
        if not ov: c='none'
        elif len(ov)>1: c='split'
        else:
            p=ov[0]; c='merged' if (p['end']-p['start'])>(g['end']-g['start'])*1.5 else 'offset'
        cat[(doc['journal'],c)]+=1
        ex[c].append((doc['journal'],g['text'][:90],[p['text'][:90] for p in ov][:2]))
for k,v in sorted(cat.items(),key=lambda x:-x[1])[:20]: print(v,k)
for c,l in ex.items():
    print('==',c,len(l))
    for x in random.Random(2).sample(l,min(n,len(l))): print('  ',x)
