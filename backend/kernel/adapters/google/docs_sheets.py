"""Google Docs & Sheets thin API-first adapters (reads wrapped in UntrustedText)."""

from __future__ import annotations

import uuid
from typing import Any, Callable, Dict, List, Optional

from security.untrusted_text import UntrustedText


class DocsSheetsAdapter:
    """Thin wrapper for Docs/Sheets operations keeping untrusted document text tainted."""

    def __init__(
        self,
        *,
        read_doc_fn: Optional[Callable[[str], str]] = None,
        create_doc_fn: Optional[Callable[[str, str], str]] = None,
        read_sheet_fn: Optional[Callable[[str, str], List[List[str]]]] = None,
        append_sheet_fn: Optional[Callable[[str, str, List[str]], str]] = None,
    ) -> None:
        self._read_doc_fn = read_doc_fn
        self._create_doc_fn = create_doc_fn
        self._read_sheet_fn = read_sheet_fn
        self._append_sheet_fn = append_sheet_fn

    def read_doc(self, doc_id: str) -> UntrustedText:
        raw = self._read_doc_fn(doc_id) if self._read_doc_fn is not None else ""
        return UntrustedText(raw, provenance=f"gdoc:{doc_id}")

    def create_doc(self, *, title: str, body: str) -> Dict[str, Any]:
        doc_id = self._create_doc_fn(title, body) if self._create_doc_fn else f"local-doc-{uuid.uuid4().hex[:10]}"
        return {"doc_id": doc_id, "title": title}

    def read_sheet_rows(self, sheet_id: str, cell_range: str) -> Dict[str, Any]:
        rows = self._read_sheet_fn(sheet_id, cell_range) if self._read_sheet_fn else []
        return {"sheet_id": sheet_id, "range": cell_range, "row_count": len(rows), "rows": rows}

    def append_sheet_row(self, *, sheet_id: str, cell_range: str, values: List[str]) -> Dict[str, Any]:
        upd_range = (
            self._append_sheet_fn(sheet_id, cell_range, values)
            if self._append_sheet_fn
            else f"{cell_range}!appended-{uuid.uuid4().hex[:6]}"
        )
        return {"sheet_id": sheet_id, "updated_range": upd_range, "values_count": len(values)}
