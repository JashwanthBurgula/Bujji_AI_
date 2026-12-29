"""K4 Calendar adapter: SAFE list + MODERATE create (verified by event_id_present)."""

from __future__ import annotations

import uuid
from typing import Any, Callable, Dict, List, Optional


class CalendarAdapter:
    """Thin API-first Calendar adapter supporting pluggable Google Calendar API or local test double."""

    def __init__(
        self,
        *,
        list_fn: Optional[Callable[[], List[Dict[str, str]]]] = None,
        create_fn: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self._list_fn = list_fn
        self._create_fn = create_fn

    def list_events(self) -> Dict[str, Any]:
        if self._list_fn is None:
            return {"events": [], "configured": False}
        return {"events": list(self._list_fn()), "configured": True}

    def create_event(self, *, title: str, when: str) -> Dict[str, Any]:
        if self._create_fn is not None:
            event_id = self._create_fn(title, when)
        else:
            event_id = f"local-evt-{uuid.uuid4().hex[:10]}"
        return {"event_id": event_id, "title": title, "when": when}
