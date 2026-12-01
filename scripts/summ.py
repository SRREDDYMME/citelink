# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

import json,sys
for f in sys.argv[1:]:
    d=json.load(open(f)); c,r,l=d['citation_detection'],d['reference_detection'],d['linking_end_to_end']
    print(f"{f}: docs={d['documents']} cite P/R/F {c['precision']}/{c['recall']}/{c['f1']} | ref {r['precision']}/{r['recall']}/{r['f1']} | link {l['precision']}/{l['recall']}/{l['f1']} | acc@match {d['link_accuracy_on_matched']}")
    print("   "+"; ".join(f"{k}: n={v['gold']} det={v['detection_recall']} link={v['link_recall']}" for k,v in d['by_style'].items()))
