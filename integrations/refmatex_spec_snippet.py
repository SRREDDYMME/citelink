# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 Phase Innovation Technologies Pvt Ltd

# Additions for RefMateX.spec (PyInstaller) after vendoring CiteLink with
# integrations/vendor_into_refmatex.py. No torch, no transformers: the runtime
# is onnxruntime + numpy + pypdfium2 (pypdf, which RefMateX already ships, is the
# fallback PDF engine).
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

added_datas += [
    ('citelink', 'citelink'),            # package source, JSON schema, and models/citelink-int8 (11.3 MB)
]
hiddenimports += [
    'citelink', 'citelink.api', 'citelink.pipeline', 'citelink.ingest', 'citelink.office',
    'citelink.jsoninput', 'citelink.refparse', 'citelink.export', 'citelink.tagger',
    'citelink.wordpiece', 'citelink.citations', 'citelink.references', 'citelink.linking',
    'core.citelink_bridge',
    'onnxruntime', 'onnxruntime.capi._pybind_state', 'numpy',
    'pypdfium2', 'pypdfium2_raw',
]
# onnxruntime's native library (onnxruntime_pybind11_state / onnxruntime.dll):
binaries = collect_dynamic_libs('onnxruntime')   # pass as Analysis(binaries=binaries)
# PDFium (libpdfium.so / pdfium.dll, BSD-3-Clause) and pypdfium2's version files:
binaries += collect_dynamic_libs('pypdfium2_raw')
added_datas += collect_data_files('pypdfium2') + collect_data_files('pypdfium2_raw')
