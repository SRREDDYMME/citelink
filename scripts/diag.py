# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Error analysis on a split (never run on test for tuning)."""
import json,sys,random,collections,re
sys.path.insert(0,'.')
from evaluate import load_docs, align
from citelink.pipeline import link_text
from pathlib import Path
split=sys.argv[1]; styles=set(sys.argv[2].split(',')); n=int(sys.argv[3]) if len(sys.argv)>3 else 40
docs=load_docs(Path('data/gold.jsonl'),split)
random.Random(0).shuffle(docs)
miss=[];wrong=[];fp=[];refmiss=[]
cnt=collections.Counter()
for doc in docs[:int(__import__("os").environ.get("NDOC","80"))]:
    pred=link_text(doc['text'])
    gc,pc,gr,pr=doc['citations'],pred['citations'],doc['references'],pred['references']
    cm=align(gc,pc); rm=align(gr,pr)
    p2g={pr[pi]['index']:gr[gi]['rid'] for gi,pi in rm}
    rid2text={r['rid']:r['text'] for r in gr}
    mg={gi:pi for gi,pi in cm}; mp={pi for _,pi in cm}
    t=doc['text']
    for gi,g in enumerate(gc):
        if g.get('style') not in styles: continue
        if gi not in mg:
            cnt['miss']+=1; miss.append((doc['journal'],t[max(0,g['start']-60):g['start']]+'[['+t[g['start']:g['end']]+']]'+t[g['end']:g['end']+30],[rid2text.get(r,'?')[:110] for r in g['rids']][:2]))
        else:
            p=pc[mg[gi]]; ids={p2g.get(l['reference_index']) for l in p.get('links') or []}
            if ids!=set(g['rids']):
                cnt['wrong']+=1; wrong.append((doc['journal'],'GOLD['+t[g['start']:g['end']]+'] PRED['+p['text']+']', [rid2text.get(r,'?')[:110] for r in g['rids']][:3], [l['reference_text'][:110] for l in p.get('links') or []][:3], 'unaligned' if any(p2g.get(l['reference_index']) is None for l in p.get('links') or []) else ''))
            else: cnt['ok']+=1
    gm={gi for gi,_ in rm}
    for gi,g in enumerate(gr):
        if gi not in gm: refmiss.append((doc['journal'],g['text'][:150]))
    for pi,p in enumerate(pc):
        if pi not in mp: fp.append((doc['journal'],p.get('style'),t[max(0,p['start']-40):p['start']]+'[['+p['text']+']]'+t[p['end']:p['end']+20]))
print(cnt, 'refmiss',len(refmiss),'fp',len(fp))
R=random.Random(1)
for name,lst in [('MISS',miss),('WRONG',wrong),('FP',fp),('REFMISS',refmiss)]:
    print('=====',name,len(lst))
    for x in R.sample(lst,min(n,len(lst))): print(' |',x)
