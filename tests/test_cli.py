# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""CLI and offline-inference checks. They load the bundled int8 model."""

import json
import socket
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def test_demo_pdf_covers_the_main_styles(self):
        import tempfile

        out = Path(tempfile.mkdtemp()) / "demo.json"
        subprocess.check_call(
            [sys.executable, "link_citations.py", "samples/demo.pdf", "-o", str(out), "--threads", "1"],
            cwd=ROOT,
        )
        payload = json.loads(out.read_text())
        styles = {item["style"] for item in payload["citations"]}
        self.assertTrue(
            {"superscript", "numeric_bracket", "author_year", "narrative", "alphanumeric"} <= styles
        )
        self.assertTrue(all(item["links"] for item in payload["citations"]))
        self.assertEqual(payload["generator"]["model"]["quantization"], "int8")
        self.assertEqual(payload["generator"]["model"]["parameters"], 11106053)
        out.unlink()

    def test_inference_does_not_open_a_socket(self):
        out = ROOT / "samples" / "offline.json"
        script = ROOT / "samples" / "_offline_check.py"
        script.write_text(
            "import socket, sys\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "def _denied(*args, **kwargs):\n"
            "    raise RuntimeError('network disabled')\n"
            "socket.socket = _denied\n"
            "socket.create_connection = _denied\n"
            "import runpy\n"
            f"sys.argv = ['link_citations.py', 'samples/demo.pdf', '-o', {str(out)!r}, '--threads', '1']\n"
            f"runpy.run_path({str(ROOT / 'link_citations.py')!r}, run_name='__main__')\n"
        )
        try:
            subprocess.check_call([sys.executable, str(script)], cwd=ROOT)
            payload = json.loads(out.read_text())
            self.assertTrue(payload["citations"])
        finally:
            script.unlink(missing_ok=True)
            out.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
