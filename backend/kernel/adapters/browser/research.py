"""Browser research adapter: wraps all fetched web pages in UntrustedText via QuarantinedReader."""

from __future__ import annotations

from typing import Callable, Optional

from kernel.orchestrator.reader import QuarantinedReader, ReaderExtraction
from security.untrusted_text import UntrustedText


class BrowserResearchAdapter:
    """SAFE web reader isolating external page content behind UntrustedText + tool-less Reader."""

    def __init__(
        self,
        *,
        reader: Optional[QuarantinedReader] = None,
        fetch_fn: Optional[Callable[[str], str]] = None,
    ) -> None:
        self._reader = reader or QuarantinedReader()
        self._fetch_fn = fetch_fn

    def read_page(self, url: str) -> tuple[UntrustedText, ReaderExtraction]:
        raw = self._fetch_fn(url) if self._fetch_fn is not None else ""
        wrapped = UntrustedText(raw, provenance=f"web:{url}")
        extracted = self._reader.extract(wrapped, source="web")
        return wrapped, extracted
