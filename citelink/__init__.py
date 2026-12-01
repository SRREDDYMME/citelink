# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

"""CiteLink: small offline citation and reference linker.

Public API: ``link_document(path_or_text_or_json) -> dict`` (schema
``citelink.result`` v1, see INTEGRATION.md). ``link_path`` and ``link_text``
return the older internal result and remain for compatibility.
"""

__version__ = "1.1.0"

from citelink.api import link_document, load_any
from citelink.export import SCHEMA_NAME, SCHEMA_VERSION, to_schema
from citelink.pipeline import link_path, link_text

__all__ = ["__version__", "SCHEMA_NAME", "SCHEMA_VERSION", "link_document", "link_path", "link_text", "load_any", "to_schema"]
