"""K4 Gmail adapter: SAFE search/read/draft only. All email bodies wrapped in UntrustedText."""

from __future__ import annotations

import uuid
from typing import Any, Callable, Dict, List, Optional

from kernel.orchestrator.reader import QuarantinedReader, ReaderExtraction
from security.untrusted_text import UntrustedText


class GmailReadDraftAdapter:
    """Thin API-first adapter isolating Gmail bodies behind UntrustedText + QuarantinedReader."""

    def __init__(
        self,
        *,
        reader: Optional[QuarantinedReader] = None,
        search_fn: Optional[Callable[[str], List[Dict[str, str]]]] = None,
        read_fn: Optional[Callable[[str], str]] = None,
        draft_fn: Optional[Callable[[str, str, str], str]] = None,
    ) -> None:
        self._reader = reader or QuarantinedReader()
        self._search_fn = search_fn
        self._read_fn = read_fn
        self._draft_fn = draft_fn

    def search(self, query: str) -> Dict[str, Any]:
        if self._search_fn is None:
            return {"messages": [], "configured": False}
        rows = self._search_fn(query)
        safe_rows = [
            {
                "id": str(r.get("id", "")),
                "sender": str(r.get("sender", "")),
                "subject": str(r.get("subject", "")),
            }
            for r in rows
        ]
        return {"messages": safe_rows, "configured": True}

    def read_extracted(self, message_id: str) -> tuple[UntrustedText, ReaderExtraction]:
        raw = self._read_fn(message_id) if self._read_fn is not None else ""
        wrapped = UntrustedText(raw, provenance=f"gmail:{message_id}")
        extracted = self._reader.extract(wrapped, source="reader")
        return wrapped, extracted

    def create_draft(self, *, to: str, subject: str, body: str) -> Dict[str, Any]:
        if self._draft_fn is not None:
            draft_id = self._draft_fn(to, subject, body)
        else:
            draft_id = f"local-draft-{uuid.uuid4().hex[:10]}"
        return {"draft_id": draft_id, "to": to, "subject": subject, "sent": False}
