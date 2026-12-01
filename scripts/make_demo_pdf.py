#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Build a small offline demo PDF that exercises several citation styles.

Uses LibreOffice (headless) to print the HTML below to PDF; no Python PDF
writer is needed.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

HTML = """
<h2>A short note on lumen growth</h2>
<p>A model fluid may separate inner cells from the chamber<sup>1,2</sup>.
Later work found the same split in vitro<sup>3-5</sup>. Bracket styles are common
elsewhere [6, 8]. See also (Allen et al., 2020) and the narrative form used by
Ng et al. (2019). An alphabetic label appears as [Ada99].</p>
<h3>References</h3>
<p>1. Rowe A, Chen B. Lumen growth in a model chamber. Synth Biol Notes. 2020;1:1-10.</p>
<p>2. Patel RJ. Control of a model chamber. Test Reports. 2001;122:829.</p>
<p>3. Ortega KA. Onset of enzyme-like expression in a model. Synth Biol. 2002;66:906-916.</p>
<p>4. Kim JM. The overlooked unit. Model Reports. 2010;140:489.</p>
<p>5. Okada Y. Mapping the model fluid. J Model Res. 2024;17:237.</p>
<p>6. Smith J, Lee A. A bracketed citation. Synth J. 2018;13:e1.</p>
<p>7. Jones P. Unused entry. Journal. 2017;1:1.</p>
<p>8. Ada K. Another bracketed citation. Journal. 2016;2:2.</p>
<p>Allen, C. H. (2020). A co-cited narrative target. Journal, 22, 231-250.</p>
<p>Ng, B. (2019). A narrative target. Journal, 1, 1-5.</p>
<p>[Ada99] Ada, K. A short alphabetic target. 1899.</p>
"""


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "samples" / "demo.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise SystemExit("LibreOffice (soffice) is needed to build the demo PDF")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "demo.html"
        src.write_text("<html><body>" + HTML + "</body></html>", encoding="utf-8")
        subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf:writer_web_pdf_Export", "--outdir", tmp, str(src)],
            check=True, capture_output=True, timeout=120,
        )
        shutil.copyfile(Path(tmp) / "demo.pdf", out)
    print(out, out.stat().st_size)


if __name__ == "__main__":
    main()
