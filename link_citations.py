#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""Compatibility wrapper: same as ``python -m citelink`` (see citelink/cli.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from citelink.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
